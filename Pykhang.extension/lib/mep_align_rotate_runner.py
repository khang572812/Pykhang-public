# -*- coding: utf-8 -*-
"""Revit runners for Delete System LT, Align in 3D LT, Align Branch LT, and Rotate Clockwise/Anticlockwise.

Compatible with IronPython 2.7 inside pyRevit.
"""
import math
from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException
from System.Collections.Generic import List

import conn_utils
import mep_tools_core
import settings_manager
from pick_loop import run_until_cancel

logger = script.get_logger()


def _xyz_to_tuple(pt):
    return (float(pt.X), float(pt.Y), float(pt.Z))


def _tuple_to_xyz(t):
    return DB.XYZ(float(t[0]), float(t[1]), float(t[2]))


class MepCurveOnlyFilter(UI.Selection.ISelectionFilter):
    """Filter selecting MEPCurve elements (Pipe, Duct, CableTray, Conduit)."""

    def __init__(self, skip_id_val=None, allow_pinned=True):
        self.skip_id_val = skip_id_val
        self.allow_pinned = allow_pinned

    def AllowElement(self, elem):
        if not isinstance(elem, DB.MEPCurve):
            return False
        # Bảo ôn/lớp lót cũng là MEPCurve nhưng chỉ có connector Reference (Microdesk lọc theo category).
        insulation_cls = getattr(DB, "InsulationLiningBase", None)
        if insulation_cls is not None and isinstance(elem, insulation_cls):
            return False
        if self.skip_id_val is not None and conn_utils.get_id_val(elem.Id) == self.skip_id_val:
            return False
        if not self.allow_pinned and elem.Pinned:
            return False
        return True

    def AllowReference(self, reference, position):
        return True


class ConnectableExceptFilter(UI.Selection.ISelectionFilter):
    """Filter selecting MEP connectable elements while optionally skipping one element."""

    def __init__(self, skip_id_val=None):
        self.skip_id_val = skip_id_val
        self._base = conn_utils.MepSelectionFilter()

    def AllowElement(self, elem):
        if not self._base.AllowElement(elem):
            return False
        if self.skip_id_val is not None and conn_utils.get_id_val(elem.Id) == self.skip_id_val:
            return False
        return True

    def AllowReference(self, reference, position):
        return True


# ---------------------------------------------------------------------------
# 1. Delete System LT (Microdesk)
# ---------------------------------------------------------------------------
def _delete_systems_for_elements(doc, elements):
    raw_sys_ids = []
    for elem in elements:
        for conn in conn_utils.get_all_connectors(elem, ends_only=False, open_only=False):
            mep_sys = getattr(conn, "MEPSystem", None)
            if mep_sys is not None and mep_sys.IsValidObject:
                raw_sys_ids.append(conn_utils.get_id_val(mep_sys.Id))

    unique_ids = mep_tools_core.collect_unique_system_ids(raw_sys_ids)
    if not unique_ids:
        return 0

    id_list = List[DB.ElementId]([DB.ElementId(val) for val in unique_ids])
    with revit.Transaction("[GEN] Delete System", doc=doc):
        doc.Delete(id_list)
    return len(unique_ids)


def run_delete_system(uidoc):
    """Xóa MEP System khỏi đối tượng đã chọn (pre-select hoặc click chọn từng đối tượng)."""
    doc = uidoc.Document
    title = "Delete System"

    pre_ids = list(uidoc.Selection.GetElementIds())
    if pre_ids:
        elems = [doc.GetElement(eid) for eid in pre_ids]
        elems = [e for e in elems if e is not None]
        if elems:
            count = _delete_systems_for_elements(doc, elems)
            if count == 0:
                forms.alert(u"Các đối tượng đang chọn không thuộc hệ thống MEPSystem nào.", title=title)
            else:
                logger.info("Delete System: da xoa {} he thong.".format(count))
            return

    def _pick():
        ref = uidoc.Selection.PickObject(
            UI.Selection.ObjectType.Element,
            ConnectableExceptFilter(),
            u"Chọn đối tượng MEP cần xóa System (ESC để hoàn tất):"
        )
        return doc.GetElement(ref.ElementId)

    def _handle(elem):
        count = _delete_systems_for_elements(doc, [elem])
        if count == 0:
            forms.alert(u"Đối tượng này không có MEPSystem để xóa.", title=title)

    run_until_cancel(_pick, _handle, OperationCanceledException)


# ---------------------------------------------------------------------------
# 2. Align in 3D LT (Microdesk)
# ---------------------------------------------------------------------------
def _pick_align3d_pair(uidoc):
    doc = uidoc.Document
    ref1 = uidoc.Selection.PickObject(
        UI.Selection.ObjectType.Element,
        MepCurveOnlyFilter(allow_pinned=True),
        u"Align in 3D · Bước 1: Chọn ĐƯỜNG ỐNG CHÍNH cố định (ESC để thoát):"
    )
    e1 = doc.GetElement(ref1.ElementId)
    ref2 = uidoc.Selection.PickObject(
        UI.Selection.ObjectType.Element,
        MepCurveOnlyFilter(skip_id_val=conn_utils.get_id_val(e1.Id), allow_pinned=False),
        u"Align in 3D · Bước 2: Chọn ĐƯỜNG ỐNG NHÁNH cần căn (ESC để thoát):"
    )
    e2 = doc.GetElement(ref2.ElementId)
    return (e1, ref1.GlobalPoint, e2)


def _apply_move_and_rotate(doc, elem, plan, tx_name):
    if elem.Pinned:
        return u"Cấu kiện di chuyển đang bị ghim (Pinned). Hãy Unpin trước."

    trans = _tuple_to_xyz(plan["translation"])
    pivot = _tuple_to_xyz(plan["pivot"])
    axis_dir = plan["axis_dir"]
    angle_rad = plan["angle_rad"]

    with revit.Transaction(tx_name, doc=doc):
        if trans.GetLength() > 1e-6:
            DB.ElementTransformUtils.MoveElement(doc, elem.Id, trans)
            doc.Regenerate()
        if axis_dir is not None and abs(angle_rad) > 1e-6:
            axis_xyz = _tuple_to_xyz(axis_dir)
            rot_line = DB.Line.CreateBound(pivot, pivot + axis_xyz)
            DB.ElementTransformUtils.RotateElement(doc, elem.Id, rot_line, angle_rad)
    return None


def align_3d_elements(doc, e1, click1, e2):
    """Execute Align in 3D using Microdesk Align Colinear 3D (solve_align_colinear) logic."""
    conns1 = [
        c for c in conn_utils.get_all_connectors(e1, ends_only=True, open_only=False)
        if c.Domain != DB.Domain.DomainElectrical
    ]
    if not conns1:
        return u"Đoạn ống chính không có connector."

    ref_pt = click1 if click1 is not None else conns1[0].Origin
    c1 = min(conns1, key=lambda c: c.Origin.DistanceTo(ref_pt))

    all_conns2 = [
        c for c in conn_utils.get_all_connectors(e2, ends_only=True, open_only=False)
        if c.Domain != DB.Domain.DomainElectrical
    ]
    open_same_domain = [c for c in all_conns2 if not c.IsConnected and c.Domain == c1.Domain]
    pool2 = open_same_domain or [c for c in all_conns2 if c.Domain == c1.Domain] or all_conns2
    if not pool2:
        return u"Ống di chuyển không có đầu nối phù hợp."

    c2 = min(pool2, key=lambda c: c.Origin.DistanceTo(c1.Origin))
    basis_y = getattr(c1.CoordinateSystem, "BasisY", None)
    plan = mep_tools_core.solve_align_colinear(
        _xyz_to_tuple(c1.Origin),
        _xyz_to_tuple(c1.CoordinateSystem.BasisZ),
        _xyz_to_tuple(c2.Origin),
        _xyz_to_tuple(c2.CoordinateSystem.BasisZ),
        d1_basis_y=_xyz_to_tuple(basis_y) if basis_y is not None else None,
    )
    return _apply_move_and_rotate(doc, e2, plan, "[GEN] Align in 3D")


def run_align_3d(uidoc):
    """Căn nhánh MEP giao với trục ống chính trong 3D theo chuẩn Align Branch LT của Microdesk."""
    doc = uidoc.Document
    title = "Align in 3D"

    def _handle(picked):
        e1, click1, e2 = picked
        err = align_3d_elements(doc, e1, click1, e2)
        if err:
            forms.alert(err, title=title)

    run_until_cancel(lambda: _pick_align3d_pair(uidoc), _handle, OperationCanceledException)


# ---------------------------------------------------------------------------
# 3. Align Branch LT (Microdesk)
# ---------------------------------------------------------------------------
def _pick_align_branch_pair(uidoc):
    doc = uidoc.Document
    ref1 = uidoc.Selection.PickObject(
        UI.Selection.ObjectType.Element,
        MepCurveOnlyFilter(allow_pinned=True),
        u"Align Branch · Bước 1: Chọn ĐƯỜNG ỐNG CHÍNH cố định (ESC để thoát):"
    )
    e1 = doc.GetElement(ref1.ElementId)
    ref2 = uidoc.Selection.PickObject(
        UI.Selection.ObjectType.Element,
        MepCurveOnlyFilter(skip_id_val=conn_utils.get_id_val(e1.Id), allow_pinned=False),
        u"Align Branch · Bước 2: Chọn ĐƯỜNG ỐNG NHÁNH cần căn (ESC để thoát):"
    )
    e2 = doc.GetElement(ref2.ElementId)
    return (e1, ref1.GlobalPoint, e2)


def align_branch_elements(doc, main_elem, click_main, branch_elem, tx_name="[GEN] Align Branch"):
    """Execute Align Branch LT (ThreeDeeBranchAlignLiteCommand) between main curve and branch curve.

    Moves the branch in 3D so its centerline intersects the main centerline without
    changing the slope or angle of either element. Returns error msg or None.
    """
    main_conns = [
        c for c in conn_utils.get_all_connectors(main_elem, ends_only=True, open_only=False)
        if c.Domain != DB.Domain.DomainElectrical
    ]
    if not main_conns:
        return u"Đoạn ống chính không có connector."

    ref_pt = click_main if click_main is not None else main_conns[0].Origin
    c_main = min(main_conns, key=lambda c: c.Origin.DistanceTo(ref_pt))
    c_main_far = max(main_conns, key=lambda c: c.Origin.DistanceTo(c_main.Origin))

    branch_all = [
        c for c in conn_utils.get_all_connectors(branch_elem, ends_only=True, open_only=False)
        if c.Domain != DB.Domain.DomainElectrical
    ]
    branch_open = [c for c in branch_all if not c.IsConnected and c.Domain == c_main.Domain]
    pool = branch_open or [c for c in branch_all if c.Domain == c_main.Domain] or branch_all
    if not pool:
        return u"Ống nhánh không có đầu nối phù hợp."

    anchor_main = c_main.Origin
    non_coincident = [c for c in pool if c.Origin.DistanceTo(anchor_main) > 1e-9] or pool
    c_branch = min(non_coincident, key=lambda c: c.Origin.DistanceTo(anchor_main))
    c_branch_far = max(branch_all, key=lambda c: c.Origin.DistanceTo(c_branch.Origin))

    plan = mep_tools_core.solve_align_branch(
        _xyz_to_tuple(c_main.Origin),
        _xyz_to_tuple(c_main.CoordinateSystem.BasisZ),
        _xyz_to_tuple(c_branch.Origin),
        _xyz_to_tuple(c_branch_far.CoordinateSystem.BasisZ),
        main_far_origin=_xyz_to_tuple(c_main_far.Origin),
        branch_far_origin=_xyz_to_tuple(c_branch_far.Origin),
    )
    return _apply_move_and_rotate(doc, branch_elem, plan, tx_name)


def run_align_branch(uidoc):
    """Căn ống nhánh vuông góc tâm ống chính theo mặt bằng và độ dốc (Microdesk Align Branch LT)."""
    doc = uidoc.Document
    title = "Align Branch"

    def _handle(picked):
        e1, click1, e2 = picked
        err = align_branch_elements(doc, e1, click1, e2)
        if err:
            forms.alert(err, title=title)

    run_until_cancel(lambda: _pick_align_branch_pair(uidoc), _handle, OperationCanceledException)


# ---------------------------------------------------------------------------
# 4 & 5. Rotate Clockwise / Anticlockwise (CHC MEP)
# ---------------------------------------------------------------------------
ROTATE_KEY = "RotateMEP"
DEFAULT_ANGLE_DEG = 45.0
ANGLE_PRESETS = (22.5, 45.0, 90.0)
OTHER_ANGLE = u"Góc khác..."


def _angle_label(angle_deg):
    return u"{:g}°".format(angle_deg)


def load_rotate_angle():
    """Góc xoay (độ) đã lưu; chưa có hoặc hỏng thì 45."""
    saved = settings_manager.load_settings(ROTATE_KEY, {"angle_deg": DEFAULT_ANGLE_DEG})
    try:
        return mep_tools_core.parse_rotate_angle(saved.get("angle_deg"))
    except ValueError:
        return DEFAULT_ANGLE_DEG


def run_set_rotate_angle():
    """Chọn góc dùng chung cho hai nút Clockwise / Anticlockwise."""
    title = u"Góc xoay"
    current = load_rotate_angle()
    presets = dict((_angle_label(a), a) for a in ANGLE_PRESETS)
    picked = forms.CommandSwitchWindow.show(
        [_angle_label(a) for a in ANGLE_PRESETS] + [OTHER_ANGLE],
        message=u"Góc xoay hiện tại: {}. Chọn góc mới:".format(_angle_label(current)))
    if not picked:
        return
    angle = presets.get(picked)
    if angle is None:
        text = forms.ask_for_string(default=u"{:g}".format(current), prompt=u"Nhập góc xoay (độ):", title=title)
        if not text:
            return
        try:
            angle = mep_tools_core.parse_rotate_angle(text)
        except ValueError as ex:
            forms.alert(u"{}".format(ex), title=title)
            return
    settings_manager.save_settings(ROTATE_KEY, {"angle_deg": angle})


def _build_adjacency_fn(doc, elem_cache):
    end_mask = int(DB.ConnectorType.End) | int(DB.ConnectorType.Physical)

    def _adjacency(elem_id_val):
        elem = elem_cache.get(elem_id_val)
        if elem is None:
            elem = doc.GetElement(DB.ElementId(elem_id_val))
            if elem is not None:
                elem_cache[elem_id_val] = elem
        if elem is None:
            return []
        links = []
        for conn in conn_utils.get_all_connectors(elem, ends_only=True, open_only=False):
            if conn.Domain == DB.Domain.DomainUndefined or not conn.IsConnected:
                continue
            for ref in conn.AllRefs:
                if not (int(ref.ConnectorType) & end_mask):
                    continue
                owner = ref.Owner
                if owner is None:
                    continue
                nb_id = conn_utils.get_id_val(owner.Id)
                if nb_id == elem_id_val:
                    continue
                is_round = False
                try:
                    is_round = (ref.Shape == DB.ConnectorProfileType.Round)
                except Exception:
                    is_round = False
                links.append({
                    "neighbor_id": nb_id,
                    "port_id": ref.Id,
                    "origin": _xyz_to_tuple(ref.Origin),
                    "basis_z": _xyz_to_tuple(ref.CoordinateSystem.BasisZ),
                    "is_round": is_round,
                })
        return links

    return _adjacency


def _plan_rotation(doc, element_ids, is_clockwise):
    """Trả (ids, axis_line, None) khi xoay được, hoặc (None, None, lý do)."""
    raw_ids = [eid for eid in (element_ids or []) if doc.GetElement(eid) is not None]
    if not raw_ids:
        return None, None, u"Chưa chọn đối tượng MEP nào để xoay."

    elem_cache = {}
    selected_vals = []
    for eid in raw_ids:
        el = doc.GetElement(eid)
        if el.Pinned:
            return None, None, u"Có đối tượng đang bị ghim (Pinned). Hãy Unpin trước khi xoay."
        val = conn_utils.get_id_val(eid)
        elem_cache[val] = el
        selected_vals.append(val)

    axis_info, _, err_msg = mep_tools_core.resolve_rotation_axis(
        selected_vals,
        _build_adjacency_fn(doc, elem_cache),
        is_clockwise=is_clockwise,
    )
    if err_msg:
        return None, None, err_msg

    origin = _tuple_to_xyz(axis_info["origin"])
    direction = _tuple_to_xyz(axis_info["direction"])
    return raw_ids, DB.Line.CreateBound(origin, origin + direction), None


def rotate_elements(doc, element_ids, is_clockwise, angle_deg):
    """Xoay cụm MEP quanh đầu nối ngoài. Lỗi thì báo, hoàn tác và trả False."""
    title = u"Rotate {} {}".format(u"Clockwise" if is_clockwise else u"Anticlockwise", _angle_label(angle_deg))
    raw_ids, axis_line, err = _plan_rotation(doc, element_ids, is_clockwise)
    if err:
        forms.alert(err, title=title)
        return False

    def _rotate():
        try:
            DB.ElementTransformUtils.RotateElements(
                doc, List[DB.ElementId](raw_ids), axis_line, math.radians(angle_deg))
        except Exception as ex:
            raise RuntimeError(u"Revit không xoay được cụm đang chọn, model giữ nguyên. Chi tiết: {}".format(ex))

    tx_name = u"[GEN] " + title
    return conn_utils.run_guarded_tx(
        doc, tx_name, tx_name, _rotate, alert_title=title, logger=logger, db_mod=DB, forms_mod=forms)


def run_rotate(uidoc, is_clockwise=True):
    """Xoay cụm MEP theo góc đã lưu, thuận/ngược chiều kim đồng hồ quanh đầu nối cố định (CHC MEP)."""
    doc = uidoc.Document
    angle_deg = load_rotate_angle()
    selected_ids = list(uidoc.Selection.GetElementIds())

    if not selected_ids:
        try:
            refs = uidoc.Selection.PickObjects(
                UI.Selection.ObjectType.Element,
                ConnectableExceptFilter(),
                u"Chọn cụm đối tượng MEP cần xoay {} rồi nhấn Finish (ESC để hủy):".format(_angle_label(angle_deg))
            )
        except OperationCanceledException:
            return
        if not refs:
            return
        selected_ids = [r.ElementId for r in refs]

    if not rotate_elements(doc, selected_ids, is_clockwise, angle_deg):
        return

    # Giữ vùng chọn như CHC MEP để bấm xoay thêm liên tiếp được ngay
    try:
        uidoc.Selection.SetElementIds(List[DB.ElementId](selected_ids))
    except Exception:
        pass
