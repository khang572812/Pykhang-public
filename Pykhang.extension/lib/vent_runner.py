# -*- coding: utf-8 -*-
"""
Module Động cơ Xử lý Thông hơi (Vent Runner Engine) cho Pykhang.extension.
Cung cấp các tính năng Create Vent chuyên dụng chuẩn thuật toán hình học 3D KeyMEP:
- Vent Branch 1 Tee + 1 Elbow 90
- Vent Branch 1 Tee + 2 Elbow 90
- Vent Branch 1 Tee + 1 Elbow 90 + 1 Elbow 45
- Vent Branch 2 Tee
- Vent Branch 2 Tee + 1 Elbow 90
- Vent Branch 2 Tee + 1 Elbow 45
- Vent Axis Middle
- Vent Axis Top

Tuân thủ kiến trúc TransactionGroup 3 tầng, chuẩn hóa đơn vị và hỗ trợ Revit 2020 - 2025+.
"""

import itertools
import math
from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.DB.Plumbing import Pipe, PlumbingUtils, PipeType, PipingSystemType
import conn_utils
from unit_converter import mm_to_feet, feet_to_mm

logger = script.get_logger()


class VentError(Exception):
    """Ngoại lệ điều kiện hình học hoặc đối tượng đầu vào."""
    pass


class WarningSwallower(DB.IFailuresPreprocessor):
    """Chặn popup modal cảnh báo tự động của Revit."""
    def PreprocessFailures(self, failuresAccessor):
        failuresAccessor.DeleteAllWarnings()
        return DB.FailureProcessingResult.Continue


class PipeSelectionFilter(UI.Selection.ISelectionFilter):
    """Bộ lọc chỉ cho phép chọn ống (Pipe)."""
    def AllowElement(self, elem):
        return isinstance(elem, Pipe)

    def AllowReference(self, reference, position):
        return True


def pick_two_pipes(uidoc,
                   prompt1="Bước 1: Click chọn ỐNG THÔNG HƠI (Vent Pipe):",
                   prompt2="Bước 2: Click chọn vị trí trích Tê trên ỐNG THOÁT NƯỚC (Drain Pipe):"):
    """
    Yêu cầu người dùng click chọn trực tiếp 2 ống bằng PickObject để lấy chính xác
    cả đối tượng Pipe lẫn tọa độ điểm click 3D (GlobalPoint: pick1, pick2).
    (Đã loại bỏ hoàn toàn Pre-selection vì Pre-selection không có GlobalPoint để dựng mặt phẳng cắt 3D).

    Nếu người dùng lỡ chọn ống thoát trước rồi mới chọn ống thông hơi (cao độ Z1 < Z2 đối với ống ngang),
    hàm tự động hoán đổi cặp (pipe_vent, pick_vent) và (pipe_drain, pick_drain) để luôn thuận tiện.

    Trả về: (pipe_vent, pipe_drain, pick_vent, pick_drain)
    """
    doc = uidoc.Document
    try:
        ref1 = uidoc.Selection.PickObject(
            UI.Selection.ObjectType.Element, PipeSelectionFilter(), prompt1)
        ref2 = uidoc.Selection.PickObject(
            UI.Selection.ObjectType.Element, PipeSelectionFilter(), prompt2)
    except OperationCanceledException:
        return None, None, None, None

    p1 = doc.GetElement(ref1)
    p2 = doc.GetElement(ref2)
    pt1 = ref1.GlobalPoint
    pt2 = ref2.GlobalPoint

    # Kiểm tra nếu cả 2 ống đều là ống ngang (không phải ống đứng), ống cao hơn là Vent, ống thấp hơn là Drain
    c1 = p1.Location.Curve
    c2 = p2.Location.Curve
    dir1 = (c1.GetEndPoint(1) - c1.GetEndPoint(0)).Normalize()
    dir2 = (c2.GetEndPoint(1) - c2.GetEndPoint(0)).Normalize()

    if abs(dir1.Z) < 0.8 and abs(dir2.Z) < 0.8:
        z1 = (c1.GetEndPoint(0).Z + c1.GetEndPoint(1).Z) * 0.5
        z2 = (c2.GetEndPoint(0).Z + c2.GetEndPoint(1).Z) * 0.5
        if z1 < z2 - mm_to_feet(10.0):
            # Người dùng đã click ống thoát (thấp hơn) ở Bước 1 và ống thông hơi (cao hơn) ở Bước 2
            return p2, p1, pt2, pt1

    return p1, p2, pt1, pt2


def get_pipe_line(pipe):
    """Lấy đường thẳng tim ống (Line)."""
    curve = pipe.Location.Curve
    if isinstance(curve, DB.Line):
        return curve
    p0 = curve.GetEndPoint(0)
    p1 = curve.GetEndPoint(1)
    return DB.Line.CreateBound(p0, p1)


def line_intersect_plane(line_or_pipe, plane):
    """
    Giao điểm giữa ĐƯỜNG THẲNG VÔ HẠN (Unbounded Line) của ống với mặt phẳng 3D (Plane).
    Chuẩn giải thuật KeyMEP (MEP_Library.lineIntersectPlan):
    - Không bị giới hạn (clamp) bởi 2 đầu mút của đoạn ống ngắn.
    - Tôn trọng chính xác 100% độ dốc (slope) của ống thoát và ống thông hơi.
    """
    return conn_utils.line_intersect_plane(line_or_pipe, plane)


def extend_pipe(pipe, target_pt):
    """
    Kéo dài hoặc thu ngắn ống về đúng điểm target_pt (Chuẩn KeyMEP: MEP_Library.extendPipe):
    - Luôn di chuyển đầu GẦN target_pt hơn về target_pt, và GIỮ NGUYÊN đầu XA target_pt.
    - Bảo toàn 100% hướng vector ban đầu p0 -> p1.
    """
    return conn_utils.extend_pipe(pipe, target_pt)


def get_upward_perp_vector(dir_drain):
    """
    Tính vector hướng lên vuông góc với trục ống thoát (nằm trong mặt phẳng cắt vuông góc với ống thoát).
    Chuẩn công thức KeyMEP:
        up_perp = (dir_drain x BasisZ).Normalize() x dir_drain
    Đảm bảo đoạn riser/nhánh luôn vuông góc 90.000° với ống thoát ngay cả khi ống thoát có độ dốc 1%-2%.
    """
    horiz_perp = dir_drain.CrossProduct(DB.XYZ.BasisZ)
    if horiz_perp.GetLength() < 1e-6:
        horiz_perp = dir_drain.CrossProduct(DB.XYZ.BasisX)
    horiz_perp = horiz_perp.Normalize()
    up_perp = horiz_perp.CrossProduct(dir_drain).Normalize()
    if up_perp.Z < 0:
        up_perp = up_perp.Negate()
    return up_perp


def split_pipe_at_point(doc, pipe, split_pt):
    """
    Cắt ống tại điểm split_pt bằng PlumbingUtils.BreakCurve.
    Tự động đảm bảo split_pt nằm trong phạm vi đoạn ống trước khi cắt.
    Trả về (pipe_orig, pipe_new).
    """
    conn_utils.ensure_point_on_pipe_for_break(pipe, split_pt, margin_ft=mm_to_feet(50.0))
    new_id = PlumbingUtils.BreakCurve(doc, pipe.Id, split_pt)
    if new_id == DB.ElementId.InvalidElementId:
        raise VentError("Không thể cắt ống tại vị trí giao nhau.")
    doc.Regenerate()
    pipe_new = doc.GetElement(new_id)
    return pipe, pipe_new


def create_pipe_segment(doc, p1, p2, sys_id, type_id, level_id, dia_ft):
    """Tạo một đoạn ống thẳng mới và đặt đường kính qua Parameter."""
    if p1.DistanceTo(p2) < mm_to_feet(2.54):
        raise VentError("Đoạn ống quá ngắn (< 2.54 mm), không thể tạo.")
    pipe = Pipe.Create(doc, sys_id, type_id, level_id, p1, p2)
    conn_utils.set_diameter(pipe, dia_ft)
    doc.Regenerate()
    return pipe


def ensure_junction_rule(doc, pipe):
    """
    Tạm đảm bảo Routing Preferences của PipeType có cấu hình Tê 90°
    để không bao giờ bị lỗi NewTeeFitting khi loại ống chỉ có sẵn Wye 45°.
    Trả về token khôi phục nếu đã tự thêm rule tạm, ngược lại trả về None.
    """
    try:
        pt = pipe.PipeType
        rp = pt.RoutingPreferenceManager
        _grp = DB.RoutingPreferenceRuleGroupType.Junctions
        cnt = rp.GetNumberOfRules(_grp)
        has_tee_90 = False
        for i in range(cnt):
            r = rp.GetRule(_grp, i)
            sym = doc.GetElement(r.MEPPartId)
            if sym:
                fn = sym.Family.Name.lower()
                if "tee" in fn and "wye" not in fn:
                    has_tee_90 = True
                    break

        if not has_tee_90:
            fs_candidates = []
            for fs in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol).OfCategory(DB.BuiltInCategory.OST_PipeFitting).ToElements():
                fn = fs.Family.Name.lower()
                if "tee" in fn and "wye" not in fn and "cross" not in fn:
                    fs_candidates.append(fs)

            best_fs = None
            for cand in fs_candidates:
                cfn = cand.Family.Name.lower()
                if "tienphong tee" in cfn or "tee vent" in cfn or "tee sanitary" in cfn:
                    best_fs = cand
                    break
            if not best_fs and fs_candidates:
                best_fs = fs_candidates[0]

            if best_fs:
                if not best_fs.IsActive:
                    best_fs.Activate()
                rule_desc = "Auto Tee Rule"
                new_rule = DB.RoutingPreferenceRule(best_fs.Id, rule_desc)
                rp.AddRule(_grp, new_rule, 0)
                doc.Regenerate()
                logger.info("Da tu dong bo sung Rule Te tam thoi vao PipeType: {}".format(
                    pt.LookupParameter("Type Name").AsString()))
                return (pt.Id, rule_desc, best_fs.Id)
    except Exception as ex:
        logger.warn("ensure_junction_rule: {}".format(ex))
    return None


def _restore_junction_rule(doc, token):
    """Gỡ bỏ rule Tê tạm thời đã chèn để trả lại Routing Preferences gốc của PipeType."""
    if not token:
        return
    try:
        pt_id, rule_desc, part_id = token
        pt = doc.GetElement(pt_id)
        if pt is None:
            return
        rp = pt.RoutingPreferenceManager
        _grp = DB.RoutingPreferenceRuleGroupType.Junctions
        for idx in range(rp.GetNumberOfRules(_grp) - 1, -1, -1):
            rule = rp.GetRule(_grp, idx)
            if rule is None:
                continue
            desc = getattr(rule, "Description", None)
            if rule.MEPPartId == part_id and (desc == rule_desc or desc is None):
                rp.RemoveRule(_grp, idx)
                doc.Regenerate()
                break
    except Exception as ex:
        logger.warn("_restore_junction_rule: {}".format(ex))


def _is_tx_started(tx):
    """Kiểm tra an toàn xem Transaction có đang ở trạng thái Started hay không."""
    try:
        if hasattr(tx, "GetStatus") and hasattr(DB, "TransactionStatus"):
            return tx.GetStatus() == DB.TransactionStatus.Started
        if hasattr(tx, "HasStarted"):
            return bool(tx.HasStarted())
    except Exception:
        pass
    return False


def _run_vent_tx(doc, group_name, tx_name, alert_title, action_fn):
    """Chạy một thao tác Vent trong TransactionGroup + Transaction an toàn, luôn kiểm tra Commit/RollBack."""
    try:
        with revit.TransactionGroup(group_name):
            t = DB.Transaction(doc, tx_name)
            start_status = t.Start()
            if hasattr(DB, "TransactionStatus") and start_status is not None and start_status != DB.TransactionStatus.Started:
                raise VentError("Không thể bắt đầu giao dịch Revit ({}).".format(start_status))
            try:
                fail_opts = t.GetFailureHandlingOptions()
                fail_opts.SetFailuresPreprocessor(WarningSwallower())
                t.SetFailureHandlingOptions(fail_opts)
            except Exception:
                pass
            try:
                success_msg = action_fn()
                commit_status = t.Commit()
                if hasattr(DB, "TransactionStatus") and commit_status is not None and commit_status != DB.TransactionStatus.Committed:
                    raise VentError("Giao dịch Revit không được xác nhận ({}).".format(commit_status))
                if success_msg:
                    logger.info(success_msg)
                return True
            except Exception:
                if _is_tx_started(t):
                    try:
                        t.RollBack()
                    except Exception:
                        pass
                raise
    except Exception as ex:
        logger.error("Loi tao {}: {}".format(tx_name, ex))
        forms.alert("Lỗi: {}".format(ex), title=alert_title)
        return False


def make_tee(doc, pipe_a, pipe_b, pipe_branch, split_pt):
    """
    Tạo Tê tại điểm giao nhau split_pt từ 3 đoạn ống (Chuẩn KeyMEP: CreateTeeAtPoint).
    Thử các hoán vị cổng trong SubTransaction để đảm bảo thành công với mọi Family Tee.
    """
    added_tokens = []
    try:
        for p in (pipe_a, pipe_b):
            tok = ensure_junction_rule(doc, p)
            if tok is not None:
                added_tokens.append(tok)

        c1 = conn_utils.find_nearest_connector(pipe_a, split_pt, open_only=True)
        c2 = conn_utils.find_nearest_connector(pipe_b, split_pt, open_only=True)
        c3 = conn_utils.find_nearest_connector(pipe_branch, split_pt, open_only=True)
        if not (c1 and c2 and c3):
            raise VentError("Không tìm đủ 3 cổng hở để tạo phụ kiện Tê.")

        for perm in [(c1, c2, c3), (c2, c1, c3), (c1, c3, c2), (c2, c3, c1), (c3, c1, c2), (c3, c2, c1)]:
            st = DB.SubTransaction(doc)
            st.Start()
            try:
                tee = doc.Create.NewTeeFitting(perm[0], perm[1], perm[2])
                if tee:
                    st.Commit()
                    doc.Regenerate()
                    return tee
                st.RollBack()
            except Exception:
                st.RollBack()

        return doc.Create.NewTeeFitting(c1, c2, c3)
    finally:
        for tok in reversed(added_tokens):
            _restore_junction_rule(doc, tok)


def make_elbow(doc, pipe_a, pipe_b, corner_pt):
    """Tạo Cút tại góc corner_pt giữa 2 đoạn ống (Chuẩn KeyMEP: CreatePipeElbowFiting)."""
    ca = conn_utils.find_nearest_connector(pipe_a, corner_pt, open_only=True)
    cb = conn_utils.find_nearest_connector(pipe_b, corner_pt, open_only=True)
    if not (ca and cb):
        raise VentError("Không tìm thấy cổng hở để tạo cút chuyển hướng.")
    elb = doc.Create.NewElbowFitting(ca, cb)
    doc.Regenerate()
    return elb


def get_vent_pipe_settings(doc, pipe_vent, pipe_drain, ref_z):
    """Lấy (sys_id, pipe_type_id, level_id, vent_dia_ft) chuẩn từ ống thông hơi."""
    sys_id = conn_utils.get_system_type_id_strict(pipe_vent)
    if sys_id == DB.ElementId.InvalidElementId:
        sys_id = conn_utils.get_system_type_id_strict(pipe_drain)
    pipe_type_id = pipe_vent.GetTypeId()
    level_id = pipe_vent.ReferenceLevel.Id if pipe_vent.ReferenceLevel else conn_utils.get_nearest_level_id(doc, ref_z)
    vent_dia_ft = conn_utils.get_diameter(pipe_vent)
    return sys_id, pipe_type_id, level_id, vent_dia_ft


# ==============================================================================
# 1. TÍNH NĂNG: VENT BRANCH 1 TEE + 1 ELBOW 90 (Chuẩn KeyMEP: Vent_Branch_1Tee1E90_Cmd)
# ==============================================================================
def run_vent_1tee_1elbow90(uidoc):
    """
    Tạo nhánh thông hơi 1 Tê + 1 Cút 90° chuẩn giải thuật hình học 3D KeyMEP (Lặp liên tục đến khi bấm ESC).
    """
    doc = uidoc.Document
    while True:
        pipe_vent, pipe_drain, pick_vent, pick_drain = pick_two_pipes(
            uidoc,
            "Bước 1: Click chọn ỐNG THÔNG HƠI (Vent Pipe) (Bấm ESC để hoàn tất):",
            "Bước 2: Click chọn vị trí trích Tê trên ỐNG THOÁT NƯỚC (Drain Pipe) (Bấm ESC để hoàn tất):")
        if pipe_vent is None or pipe_drain is None:
            break

        if pipe_vent.Id == pipe_drain.Id:
            forms.alert("Vui lòng chọn 2 ống khác nhau.", title="Vent 1Tee + 1Elbow 90")
            continue

        line_vent = get_pipe_line(pipe_vent)
        line_drain = get_pipe_line(pipe_drain)

        dir_vent = (line_vent.GetEndPoint(1) - line_vent.GetEndPoint(0)).Normalize()
        dir_drain = (line_drain.GetEndPoint(1) - line_drain.GetEndPoint(0)).Normalize()

        # Kiểm tra 2 ống song song hay vuông góc/cắt nhau:
        if abs(dir_vent.DotProduct(dir_drain)) > 0.5:
            plane = DB.Plane.CreateByNormalAndOrigin(dir_drain, pick_drain)
            pt_elbow = line_intersect_plane(line_vent, plane)
            pt_tee = line_intersect_plane(line_drain, plane)
        else:
            plane_vent = DB.Plane.CreateByNormalAndOrigin(dir_vent, pick_drain)
            pt_on_vent = line_intersect_plane(line_vent, plane_vent)
            plane_drain = DB.Plane.CreateByNormalAndOrigin(dir_drain, pt_on_vent)
            pt_tee = line_intersect_plane(line_drain, plane_drain)
            plane_elbow = DB.Plane.CreateByNormalAndOrigin(dir_vent, pt_tee)
            pt_elbow = line_intersect_plane(line_vent, plane_elbow)

        if pt_elbow is None or pt_tee is None:
            forms.alert("Không tìm được mặt phẳng giao cắt hợp lệ giữa 2 ống.", title="Vent 1Tee + 1Elbow 90")
            continue

        sys_id, pipe_type_id, level_id, vent_dia_ft = get_vent_pipe_settings(doc, pipe_vent, pipe_drain, pt_tee.Z)

        def _action():
            # 1. Kéo dài hoặc thu ngắn ống thông hơi về đúng pt_elbow (giữ đầu xa, dịch đầu gần)
            extend_pipe(pipe_vent, pt_elbow)

            # 2. Cắt ống thoát tại pt_tee
            pipe_d1, pipe_d2 = split_pipe_at_point(doc, pipe_drain, pt_tee)

            # 3. Tạo đoạn ống nối từ pt_elbow xuống pt_tee
            pipe_link = create_pipe_segment(
                doc, pt_elbow, pt_tee, sys_id, pipe_type_id, level_id, vent_dia_ft)

            # 4. Tạo Cút 90° khóa vector trước, sau đó tạo Tê trên ống thoát
            elb = make_elbow(doc, pipe_vent, pipe_link, pt_elbow)
            tee = make_tee(doc, pipe_d1, pipe_d2, pipe_link, pt_tee)
            return "Vent 1Tee + 1Elbow 90 thanh cong! Tee={}, Elbow={}".format(
                conn_utils.get_id_val(tee.Id), conn_utils.get_id_val(elb.Id))

        _run_vent_tx(
            doc,
            "[PYKHANG] Vent Branch 1T + 1E 90",
            "Vent 1Tee + 1Elbow 90",
            "Vent 1Tee + 1Elbow 90",
            _action,
        )


# ==============================================================================
# 2. TÍNH NĂNG: VENT BRANCH 1 TEE + 2 ELBOW 90 (Chuẩn KeyMEP: Vent_Branch_1Tee2E90_Cmd)
# ==============================================================================
def run_vent_1tee_2elbow90(uidoc):
    """
    Tạo nhánh thông hơi 1 Tê + 2 Cút 90° chuẩn giải thuật KeyMEP (Lặp liên tục đến khi bấm ESC).
    """
    doc = uidoc.Document
    while True:
        pipe_vent, pipe_drain, pick_vent, pick_drain = pick_two_pipes(
            uidoc,
            "Bước 1: Click chọn ỐNG THÔNG HƠI (Vent Pipe) (Bấm ESC để hoàn tất):",
            "Bước 2: Click chọn vị trí trích Tê trên ỐNG THOÁT NƯỚC (Drain Pipe) (Bấm ESC để hoàn tất):")
        if pipe_vent is None or pipe_drain is None:
            break

        if pipe_vent.Id == pipe_drain.Id:
            forms.alert("Vui lòng chọn 2 ống khác nhau.", title="Vent 1Tee + 2Elbow 90")
            continue

        line_vent = get_pipe_line(pipe_vent)
        line_drain = get_pipe_line(pipe_drain)
        dir_drain = (line_drain.GetEndPoint(1) - line_drain.GetEndPoint(0)).Normalize()

        plane = DB.Plane.CreateByNormalAndOrigin(dir_drain, pick_drain)
        pt_vent = line_intersect_plane(line_vent, plane)
        pt_drain = line_intersect_plane(line_drain, plane)

        if pt_vent is None or pt_drain is None:
            forms.alert("Hai ống không song song hoặc không tìm được mặt phẳng cắt.", title="Vent 1Tee + 2Elbow 90")
            continue

        dz = pt_vent.Z - pt_drain.Z
        if dz <= mm_to_feet(20.0):
            forms.alert("Ống thông hơi phải có cao độ cao hơn ống thoát nước.", title="Vent 1Tee + 2Elbow 90")
            continue

        up_perp = get_upward_perp_vector(dir_drain)
        pt_up = pt_drain + up_perp.Multiply(dz)
        pt_corner = DB.XYZ(pt_up.X, pt_up.Y, pt_vent.Z)

        sys_id, pipe_type_id, level_id, vent_dia_ft = get_vent_pipe_settings(doc, pipe_vent, pipe_drain, pt_drain.Z)

        def _action():
            # 1. Kéo dài / thu ngắn ống vent về đúng pt_vent
            extend_pipe(pipe_vent, pt_vent)

            # 2. Cắt ống thoát tại pt_drain
            pipe_d1, pipe_d2 = split_pipe_at_point(doc, pipe_drain, pt_drain)

            # 3. Tạo đoạn ngang trên cao (pt_vent -> pt_corner) và đoạn đứng (pt_corner -> pt_drain)
            pipe_horiz = create_pipe_segment(doc, pt_vent, pt_corner, sys_id, pipe_type_id, level_id, vent_dia_ft)
            pipe_riser = create_pipe_segment(doc, pt_corner, pt_drain, sys_id, pipe_type_id, level_id, vent_dia_ft)

            # 4. Tạo phụ kiện: Tê dưới + 2 Cút 90° trên
            tee = make_tee(doc, pipe_d1, pipe_d2, pipe_riser, pt_drain)
            elb1 = make_elbow(doc, pipe_horiz, pipe_riser, pt_corner)
            elb2 = make_elbow(doc, pipe_vent, pipe_horiz, pt_vent)
            return "Vent 1T + 2E 90 thanh cong! Tee={}, Elb1={}, Elb2={}".format(
                conn_utils.get_id_val(tee.Id), conn_utils.get_id_val(elb1.Id), conn_utils.get_id_val(elb2.Id))

        _run_vent_tx(
            doc,
            "[PYKHANG] Vent Branch 1T + 2E 90",
            "Vent 1Tee + 2Elbow 90",
            "Vent 1Tee + 2Elbow 90",
            _action,
        )


# ==============================================================================
# 3. TÍNH NĂNG: VENT BRANCH 2 TEE (Chuẩn KeyMEP: Vent_Branch_2Tee_Cmd)
# ==============================================================================
def run_vent_2tee(uidoc):
    """
    Tạo nhánh nối trực tiếp bằng 2 Tê giữa ống thông hơi và ống thoát nước song song (Lặp liên tục đến khi bấm ESC):
    """
    doc = uidoc.Document
    while True:
        pipe_vent, pipe_drain, pick_vent, pick_drain = pick_two_pipes(
            uidoc,
            "Bước 1: Click chọn ỐNG THÔNG HƠI (Vent Pipe) (Bấm ESC để hoàn tất):",
            "Bước 2: Click chọn vị trí trích Tê trên ỐNG THOÁT NƯỚC (Drain Pipe) (Bấm ESC để hoàn tất):")
        if pipe_vent is None or pipe_drain is None:
            break

        if pipe_vent.Id == pipe_drain.Id:
            forms.alert("Vui lòng chọn 2 ống khác nhau.", title="Vent 2 Tee")
            continue

        line_vent = get_pipe_line(pipe_vent)
        line_drain = get_pipe_line(pipe_drain)
        dir_drain = (line_drain.GetEndPoint(1) - line_drain.GetEndPoint(0)).Normalize()

        plane = DB.Plane.CreateByNormalAndOrigin(dir_drain, pick_drain)
        pt_vent = line_intersect_plane(line_vent, plane)
        pt_drain = line_intersect_plane(line_drain, plane)

        if pt_vent is None or pt_drain is None:
            forms.alert("Hai ống không song song hoặc không tìm được mặt phẳng cắt.", title="Vent 2 Tee")
            continue

        sys_id, pipe_type_id, level_id, vent_dia_ft = get_vent_pipe_settings(doc, pipe_vent, pipe_drain, pt_drain.Z)

        def _action():
            # 1. Cắt ống thông hơi và ống thoát tại mặt phẳng cắt
            pipe_v1, pipe_v2 = split_pipe_at_point(doc, pipe_vent, pt_vent)
            pipe_d1, pipe_d2 = split_pipe_at_point(doc, pipe_drain, pt_drain)

            # 2. Tạo đoạn ống nối trực tiếp pt_vent -> pt_drain
            pipe_riser = create_pipe_segment(doc, pt_vent, pt_drain, sys_id, pipe_type_id, level_id, vent_dia_ft)

            # 3. Gắn 2 Tê
            tee_drain = make_tee(doc, pipe_d1, pipe_d2, pipe_riser, pt_drain)
            tee_vent = make_tee(doc, pipe_v1, pipe_v2, pipe_riser, pt_vent)
            return "Vent 2 Tee thanh cong! TeeDrain={}, TeeVent={}".format(
                conn_utils.get_id_val(tee_drain.Id), conn_utils.get_id_val(tee_vent.Id))

        _run_vent_tx(
            doc,
            "[PYKHANG] Vent Branch 2 Tee",
            "Vent 2 Tee",
            "Vent 2 Tee",
            _action,
        )


# ==============================================================================
# 4. TÍNH NĂNG: VENT BRANCH 2 TEE + 1 ELBOW 90 (Chuẩn KeyMEP: Vent_Branch_2Tee1E90_Cmd)
# ==============================================================================
def run_vent_2tee_1elbow90(uidoc):
    """
    Nối giữa 2 ống song song lệch tim bằng 2 Tê + 1 Cút 90° chuẩn giải thuật KeyMEP (Lặp liên tục đến khi bấm ESC):
    """
    doc = uidoc.Document
    while True:
        pipe_vent, pipe_drain, pick_vent, pick_drain = pick_two_pipes(
            uidoc,
            "Bước 1: Click chọn ỐNG THÔNG HƠI (Vent Pipe) (Bấm ESC để hoàn tất):",
            "Bước 2: Click chọn vị trí trích Tê trên ỐNG THOÁT NƯỚC (Drain Pipe) (Bấm ESC để hoàn tất):")
        if pipe_vent is None or pipe_drain is None:
            break

        if pipe_vent.Id == pipe_drain.Id:
            forms.alert("Vui lòng chọn 2 ống khác nhau.", title="Vent 2 Tee + 1 Elbow 90")
            continue

        line_vent = get_pipe_line(pipe_vent)
        line_drain = get_pipe_line(pipe_drain)
        dir_drain = (line_drain.GetEndPoint(1) - line_drain.GetEndPoint(0)).Normalize()

        plane = DB.Plane.CreateByNormalAndOrigin(dir_drain, pick_drain)
        pt_vent = line_intersect_plane(line_vent, plane)
        pt_drain = line_intersect_plane(line_drain, plane)

        if pt_vent is None or pt_drain is None:
            forms.alert("Hai ống không song song hoặc không tìm được mặt phẳng cắt.", title="Vent 2 Tee + 1 Elbow 90")
            continue

        dz = pt_vent.Z - pt_drain.Z
        if dz <= mm_to_feet(20.0):
            forms.alert("Ống thông hơi phải có cao độ cao hơn ống thoát nước.", title="Vent 2 Tee + 1 Elbow 90")
            continue

        up_perp = get_upward_perp_vector(dir_drain)
        pt_up = pt_drain + up_perp.Multiply(dz)
        pt_corner = DB.XYZ(pt_up.X, pt_up.Y, pt_vent.Z)

        sys_id, pipe_type_id, level_id, vent_dia_ft = get_vent_pipe_settings(doc, pipe_vent, pipe_drain, pt_drain.Z)

        def _action():
            # 1. Cắt ống thông hơi và ống thoát tại mặt phẳng cắt
            pipe_v1, pipe_v2 = split_pipe_at_point(doc, pipe_vent, pt_vent)
            pipe_d1, pipe_d2 = split_pipe_at_point(doc, pipe_drain, pt_drain)

            # 2. Tạo đoạn ngang (pt_vent -> pt_corner) và đoạn đứng (pt_corner -> pt_drain)
            pipe_horiz = create_pipe_segment(doc, pt_vent, pt_corner, sys_id, pipe_type_id, level_id, vent_dia_ft)
            pipe_riser = create_pipe_segment(doc, pt_corner, pt_drain, sys_id, pipe_type_id, level_id, vent_dia_ft)

            # 3. Tạo Cút 90° khóa góc trước, sau đó tạo 2 Tê
            elb = make_elbow(doc, pipe_horiz, pipe_riser, pt_corner)
            tee_drain = make_tee(doc, pipe_d1, pipe_d2, pipe_riser, pt_drain)
            tee_vent = make_tee(doc, pipe_v1, pipe_v2, pipe_horiz, pt_vent)
            return "Vent 2T + 1E 90 thanh cong! TeeDrain={}, Elb={}, TeeVent={}".format(
                conn_utils.get_id_val(tee_drain.Id), conn_utils.get_id_val(elb.Id), conn_utils.get_id_val(tee_vent.Id))

        _run_vent_tx(
            doc,
            "[PYKHANG] Vent Branch 2T + 1E 90",
            "Vent 2 Tee + 1 Elbow 90",
            "Vent 2 Tee + 1 Elbow 90",
            _action,
        )


# ==============================================================================
# 5. TÍNH NĂNG: VENT BRANCH 1 TEE + 1 ELBOW 90 + 1 ELBOW 45 (Chuẩn KeyMEP: Vent_Branch_1Tee1E901E45_Cmd)
# ==============================================================================
def run_vent_1tee_1elbow90_1elbow45(uidoc):
    """
    Tạo nhánh thông hơi kết nối 2 ống song song lệch tim bằng 1 Tê + 1 Cút 90° + 1 Cút 45° (Chuẩn KeyMEP, Lặp liên tục đến khi bấm ESC):
    """
    doc = uidoc.Document
    while True:
        pipe_vent, pipe_drain, pick_vent, pick_drain = pick_two_pipes(
            uidoc,
            "Bước 1: Click chọn ỐNG THÔNG HƠI (Vent Pipe) (Bấm ESC để hoàn tất):",
            "Bước 2: Click chọn vị trí trích Tê trên ỐNG THOÁT NƯỚC (Drain Pipe) (Bấm ESC để hoàn tất):")
        if pipe_vent is None or pipe_drain is None:
            break

        if pipe_vent.Id == pipe_drain.Id:
            forms.alert("Vui lòng chọn 2 ống khác nhau.", title="Vent 1T + 1E90 + 1E45")
            continue

        line_vent = get_pipe_line(pipe_vent)
        line_drain = get_pipe_line(pipe_drain)
        dir_drain = (line_drain.GetEndPoint(1) - line_drain.GetEndPoint(0)).Normalize()

        plane = DB.Plane.CreateByNormalAndOrigin(dir_drain, pick_drain)
        pt_vent = line_intersect_plane(line_vent, plane)
        pt_drain = line_intersect_plane(line_drain, plane)

        if pt_vent is None or pt_drain is None:
            forms.alert("Hai ống không song song hoặc không tìm được mặt phẳng cắt.", title="Vent 1T + 1E90 + 1E45")
            continue

        dz = pt_vent.Z - pt_drain.Z
        if dz <= mm_to_feet(20.0):
            forms.alert("Ống thông hơi phải có cao độ cao hơn ống thoát nước.", title="Vent 1T + 1E90 + 1E45")
            continue

        up_perp = get_upward_perp_vector(dir_drain)
        pt_up = pt_drain + up_perp.Multiply(dz)
        pt_corner = DB.XYZ(pt_up.X, pt_up.Y, pt_vent.Z)

        horiz_len = pt_vent.DistanceTo(pt_corner)
        if horiz_len <= dz + mm_to_feet(15.0):
            forms.alert(
                "Khoảng cách ngang giữa 2 ống ({:.0f} mm) phải lớn hơn chênh cao độ ({:.0f} mm) để đặt Cút 45°.".format(
                    feet_to_mm(horiz_len), feet_to_mm(dz)),
                title="Vent 1T + 1E90 + 1E45")
            continue

        dir_corner_to_vent = (pt_vent - pt_corner).Normalize()
        pt_elbow45 = pt_corner + dir_corner_to_vent.Multiply(dz)

        sys_id, pipe_type_id, level_id, vent_dia_ft = get_vent_pipe_settings(doc, pipe_vent, pipe_drain, pt_drain.Z)

        def _action():
            # 1. Kéo dài / thu ngắn ống thông hơi về pt_vent
            extend_pipe(pipe_vent, pt_vent)

            # 2. Cắt ống thoát tại pt_drain
            pipe_d1, pipe_d2 = split_pipe_at_point(doc, pipe_drain, pt_drain)

            # 3. Tạo đoạn ngang (pt_vent -> pt_elbow45) và đoạn xiên 45° (pt_elbow45 -> pt_drain)
            pipe_horiz = create_pipe_segment(doc, pt_vent, pt_elbow45, sys_id, pipe_type_id, level_id, vent_dia_ft)
            pipe_slope = create_pipe_segment(doc, pt_elbow45, pt_drain, sys_id, pipe_type_id, level_id, vent_dia_ft)

            # 4. Tạo Cút 90° và Cút 45° trước để khóa vector, sau đó tạo Tê xoay 45° trên ống thoát
            elb90 = make_elbow(doc, pipe_vent, pipe_horiz, pt_vent)
            elb45 = make_elbow(doc, pipe_horiz, pipe_slope, pt_elbow45)
            tee = make_tee(doc, pipe_d1, pipe_d2, pipe_slope, pt_drain)
            return "Vent 1T + 1E90 + 1E45 thanh cong! Tee={}, E45={}, E90={}".format(
                conn_utils.get_id_val(tee.Id), conn_utils.get_id_val(elb45.Id), conn_utils.get_id_val(elb90.Id))

        _run_vent_tx(
            doc,
            "[PYKHANG] Vent 1T + 1E90 + 1E45",
            "Vent 1Tee + 1Elbow 90 + 1Elbow 45",
            "Vent 1T + 1E90 + 1E45",
            _action,
        )


# ==============================================================================
# 6. TÍNH NĂNG: VENT BRANCH 2 TEE + 1 ELBOW 45 (Chuẩn KeyMEP: Vent_Branch_2Tee1E45_Cmd)
# ==============================================================================
def run_vent_2tee_1elbow45(uidoc):
    """
    Nối giữa 2 ống song song lệch trục bằng 2 Tê và 1 Cút 45° (Chuẩn KeyMEP, Lặp liên tục đến khi bấm ESC):
    """
    doc = uidoc.Document
    while True:
        pipe_vent, pipe_drain, pick_vent, pick_drain = pick_two_pipes(
            uidoc,
            "Bước 1: Click chọn ỐNG THÔNG HƠI (Vent Pipe) (Bấm ESC để hoàn tất):",
            "Bước 2: Click chọn vị trí trích Tê trên ỐNG THOÁT NƯỚC (Drain Pipe) (Bấm ESC để hoàn tất):")
        if pipe_vent is None or pipe_drain is None:
            break

        if pipe_vent.Id == pipe_drain.Id:
            forms.alert("Vui lòng chọn 2 ống khác nhau.", title="Vent 2 Tee + 1 Elbow 45")
            continue

        line_vent = get_pipe_line(pipe_vent)
        line_drain = get_pipe_line(pipe_drain)
        dir_drain = (line_drain.GetEndPoint(1) - line_drain.GetEndPoint(0)).Normalize()

        plane = DB.Plane.CreateByNormalAndOrigin(dir_drain, pick_drain)
        pt_vent = line_intersect_plane(line_vent, plane)
        pt_drain = line_intersect_plane(line_drain, plane)

        if pt_vent is None or pt_drain is None:
            forms.alert("Hai ống không song song hoặc không tìm được mặt phẳng cắt.", title="Vent 2 Tee + 1 Elbow 45")
            continue

        dz = pt_vent.Z - pt_drain.Z
        if dz <= mm_to_feet(20.0):
            forms.alert("Ống thông hơi phải có cao độ cao hơn ống thoát nước.", title="Vent 2 Tee + 1 Elbow 45")
            continue

        up_perp = get_upward_perp_vector(dir_drain)
        pt_up = pt_drain + up_perp.Multiply(dz)
        pt_corner = DB.XYZ(pt_up.X, pt_up.Y, pt_vent.Z)

        horiz_len = pt_vent.DistanceTo(pt_corner)
        if horiz_len <= dz + mm_to_feet(15.0):
            forms.alert(
                "Khoảng cách ngang giữa 2 ống ({:.0f} mm) phải lớn hơn chênh cao độ ({:.0f} mm) để đặt Cút 45°.".format(
                    feet_to_mm(horiz_len), feet_to_mm(dz)),
                title="Vent 2 Tee + 1 Elbow 45")
            continue

        dir_corner_to_vent = (pt_vent - pt_corner).Normalize()
        pt_elbow45 = pt_corner + dir_corner_to_vent.Multiply(dz)

        sys_id, pipe_type_id, level_id, vent_dia_ft = get_vent_pipe_settings(doc, pipe_vent, pipe_drain, pt_drain.Z)

        def _action():
            # 1. Cắt ống thông hơi và ống thoát tại mặt phẳng cắt
            pipe_v1, pipe_v2 = split_pipe_at_point(doc, pipe_vent, pt_vent)
            pipe_d1, pipe_d2 = split_pipe_at_point(doc, pipe_drain, pt_drain)

            # 2. Tạo đoạn ngang (pt_vent -> pt_elbow45) và đoạn xiên 45° (pt_elbow45 -> pt_drain)
            pipe_horiz = create_pipe_segment(doc, pt_vent, pt_elbow45, sys_id, pipe_type_id, level_id, vent_dia_ft)
            pipe_slope = create_pipe_segment(doc, pt_elbow45, pt_drain, sys_id, pipe_type_id, level_id, vent_dia_ft)

            # 3. Tạo Cút 45° khóa góc trước, sau đó tạo 2 Tê
            elb45 = make_elbow(doc, pipe_horiz, pipe_slope, pt_elbow45)
            tee_drain = make_tee(doc, pipe_d1, pipe_d2, pipe_slope, pt_drain)
            tee_vent = make_tee(doc, pipe_v1, pipe_v2, pipe_horiz, pt_vent)
            return "Vent 2T + 1E 45 thanh cong! TeeDrain={}, Elb45={}, TeeVent={}".format(
                conn_utils.get_id_val(tee_drain.Id), conn_utils.get_id_val(elb45.Id), conn_utils.get_id_val(tee_vent.Id))

        _run_vent_tx(
            doc,
            "[PYKHANG] Vent 2T + 1E 45",
            "Vent 2 Tee + 1 Elbow 45",
            "Vent 2 Tee + 1 Elbow 45",
            _action,
        )


# ==============================================================================
# 7. TÍNH NĂNG: VENT AXIS MIDDLE (Chuẩn KeyMEP: Vent_Axis_Middle_Cmd)
# ==============================================================================
def run_vent_axis_middle(uidoc):
    """
    Tạo nhánh thông hơi giải áp trục đứng (Yoke / Relief Vent) chuẩn KeyMEP (Lặp liên tục đến khi bấm ESC):
    """
    doc = uidoc.Document
    while True:
        try:
            ref_vent = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element, PipeSelectionFilter(),
                "Bước 1: Click chọn vị trí đấu nối trên ỐNG ĐỨNG THÔNG HƠI (Vent Stack) (Bấm ESC để hoàn tất):")
            ref_drain = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element, PipeSelectionFilter(),
                "Bước 2: Click chọn vị trí trích trên ỐNG ĐỨNG THOÁT NƯỚC (Drain Stack) (Bấm ESC để hoàn tất):")
        except OperationCanceledException:
            break

        pipe_vent = doc.GetElement(ref_vent)
        pipe_drain = doc.GetElement(ref_drain)
        pick_vent = ref_vent.GlobalPoint
        pick_drain = ref_drain.GlobalPoint

        if pipe_vent.Id == pipe_drain.Id:
            forms.alert("Vui lòng chọn 2 ống đứng khác nhau.", title="Vent Axis Middle")
            continue

        line_vent = get_pipe_line(pipe_vent)
        line_drain = get_pipe_line(pipe_drain)
        dir_vent = (line_vent.GetEndPoint(1) - line_vent.GetEndPoint(0)).Normalize()
        dir_drain = (line_drain.GetEndPoint(1) - line_drain.GetEndPoint(0)).Normalize()

        plane_top = DB.Plane.CreateByNormalAndOrigin(dir_vent, pick_vent)
        pt_vent = line_intersect_plane(line_vent, plane_top)
        pt_drain_top = line_intersect_plane(line_drain, plane_top)

        plane_bot = DB.Plane.CreateByNormalAndOrigin(dir_drain, pick_drain)
        pt_vent_bot = line_intersect_plane(line_vent, plane_bot)
        pt_drain = line_intersect_plane(line_drain, plane_bot)

        if pt_vent is None or pt_drain is None or pt_drain_top is None or pt_vent_bot is None:
            forms.alert("Không xác định được mặt phẳng cắt vuông góc với 2 trục đứng.", title="Vent Axis Middle")
            continue

        # Tự động đảo nếu người dùng click điểm thấp trước, điểm cao sau
        if pt_vent.Z < pt_drain.Z - mm_to_feet(50.0):
            pipe_vent, pipe_drain = pipe_drain, pipe_vent
            line_vent, line_drain = line_drain, line_vent
            pt_vent, pt_drain = pt_drain, pt_vent
            pt_drain_top, pt_vent_bot = pt_vent_bot, pt_drain_top

        dist_axes = pt_vent.DistanceTo(pt_drain_top)
        dz = pt_vent.Z - pt_drain.Z

        sys_id, pipe_type_id, level_id, vent_dia_ft = get_vent_pipe_settings(doc, pipe_vent, pipe_drain, pt_drain.Z)

        def _action():
            # Khoảng cách lùi chuẩn KeyMEP: 1/3 khoảng cách giữa 2 trục (hoặc tối thiểu 120mm)
            offset_d = max(mm_to_feet(120.0), dist_axes / 3.0)
            if offset_d >= dist_axes * 0.8 or dz <= offset_d + mm_to_feet(50.0):
                # Trường hợp 2 điểm gần ngang cao độ: nối thẳng bằng 2 Tê
                pt_drain_same = pt_drain_top
                pipe_v1, pipe_v2 = split_pipe_at_point(doc, pipe_vent, pt_vent)
                pipe_d1, pipe_d2 = split_pipe_at_point(doc, pipe_drain, pt_drain_same)
                pipe_link = create_pipe_segment(doc, pt_vent, pt_drain_same, sys_id, pipe_type_id, level_id, vent_dia_ft)
                make_tee(doc, pipe_d1, pipe_d2, pipe_link, pt_drain_same)
                make_tee(doc, pipe_v1, pipe_v2, pipe_link, pt_vent)
            else:
                # Chuẩn KeyMEP Vent_Axis_Middle_Cmd:
                dir_v_to_d_top = (pt_drain_top - pt_vent).Normalize()
                pt_top_corner = pt_vent + dir_v_to_d_top.Multiply(offset_d)

                dir_d_to_v_bot = (pt_vent_bot - pt_drain).Normalize()
                pt_bot_horiz = pt_drain + dir_d_to_v_bot.Multiply(dist_axes - offset_d)
                pt_bot_elbow45 = pt_bot_horiz + DB.XYZ.BasisZ.Multiply(dist_axes - offset_d)

                pipe_v1, pipe_v2 = split_pipe_at_point(doc, pipe_vent, pt_vent)
                pipe_d1, pipe_d2 = split_pipe_at_point(doc, pipe_drain, pt_drain)

                pipe_horiz = create_pipe_segment(doc, pt_vent, pt_top_corner, sys_id, pipe_type_id, level_id, vent_dia_ft)
                pipe_vert = create_pipe_segment(doc, pt_top_corner, pt_bot_elbow45, sys_id, pipe_type_id, level_id, vent_dia_ft)
                pipe_slope = create_pipe_segment(doc, pt_bot_elbow45, pt_drain, sys_id, pipe_type_id, level_id, vent_dia_ft)

                make_elbow(doc, pipe_horiz, pipe_vert, pt_top_corner)
                make_elbow(doc, pipe_vert, pipe_slope, pt_bot_elbow45)
                make_tee(doc, pipe_v1, pipe_v2, pipe_horiz, pt_vent)
                make_tee(doc, pipe_d1, pipe_d2, pipe_slope, pt_drain)
            return "Vent Axis Middle thanh cong!"

        _run_vent_tx(
            doc,
            "[PYKHANG] Vent Axis Middle",
            "Vent Axis Middle",
            "Vent Axis Middle",
            _action,
        )


# ==============================================================================
# 8. TÍNH NĂNG: VENT AXIS TOP (Chuẩn KeyMEP: Vent_Axis_Top_Cmd)
# ==============================================================================
def run_vent_axis_top(uidoc):
    """
    Gom đỉnh ống đứng thông hơi vào ống đứng thoát nước xuyên mái (hoặc ngược lại) chuẩn KeyMEP (Lặp liên tục đến khi bấm ESC):
    """
    doc = uidoc.Document
    while True:
        try:
            ref_vent = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element, PipeSelectionFilter(),
                "Bước 1: Click chọn đỉnh ỐNG ĐỨNG NHÁNH (gắn Cút 90°) (Bấm ESC để hoàn tất):")
            ref_drain = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element, PipeSelectionFilter(),
                "Bước 2: Click chọn vị trí đấu Tê trên ỐNG ĐỨNG TRỤC CHÍNH (Bấm ESC để hoàn tất):")
        except OperationCanceledException:
            break

        pipe_vent = doc.GetElement(ref_vent)
        pipe_drain = doc.GetElement(ref_drain)
        pick_vent = ref_vent.GlobalPoint
        pick_drain = ref_drain.GlobalPoint

        if pipe_vent.Id == pipe_drain.Id:
            forms.alert("Vui lòng chọn 2 ống đứng khác nhau.", title="Vent Axis Top")
            continue

        line_vent = get_pipe_line(pipe_vent)
        line_drain = get_pipe_line(pipe_drain)
        dir_vent = (line_vent.GetEndPoint(1) - line_vent.GetEndPoint(0)).Normalize()
        dir_drain = (line_drain.GetEndPoint(1) - line_drain.GetEndPoint(0)).Normalize()

        plane_bot = DB.Plane.CreateByNormalAndOrigin(dir_vent, pick_vent)
        pt_vent = line_intersect_plane(line_vent, plane_bot)
        pt_drain_bot = line_intersect_plane(line_drain, plane_bot)

        plane_top = DB.Plane.CreateByNormalAndOrigin(dir_drain, pick_drain)
        pt_drain = line_intersect_plane(line_drain, plane_top)

        if pt_vent is None or pt_drain is None or pt_drain_bot is None:
            forms.alert("Không xác định được mặt phẳng cắt trên 2 trục đứng.", title="Vent Axis Top")
            continue

        dist_axes = pt_vent.DistanceTo(pt_drain_bot)
        dz = pt_drain.Z - pt_vent.Z

        sys_id, pipe_type_id, level_id, vent_dia_ft = get_vent_pipe_settings(doc, pipe_vent, pipe_drain, pt_vent.Z)

        def _action():
            # Kéo dài / thu ngắn đỉnh ống nhánh về pt_vent
            extend_pipe(pipe_vent, pt_vent)

            if dz > mm_to_feet(50.0) and dist_axes > dz + mm_to_feet(20.0):
                dir_d_to_v = (pt_vent - pt_drain_bot).Normalize()
                pt_elbow45 = pt_drain_bot + dir_d_to_v.Multiply(dz)

                pipe_d1, pipe_d2 = split_pipe_at_point(doc, pipe_drain, pt_drain)
                pipe_horiz = create_pipe_segment(doc, pt_vent, pt_elbow45, sys_id, pipe_type_id, level_id, vent_dia_ft)
                pipe_slope = create_pipe_segment(doc, pt_elbow45, pt_drain, sys_id, pipe_type_id, level_id, vent_dia_ft)

                make_elbow(doc, pipe_vent, pipe_horiz, pt_vent)
                make_elbow(doc, pipe_horiz, pipe_slope, pt_elbow45)
                make_tee(doc, pipe_d1, pipe_d2, pipe_slope, pt_drain)
            else:
                pipe_d1, pipe_d2 = split_pipe_at_point(doc, pipe_drain, pt_drain_bot)
                pipe_bridge = create_pipe_segment(doc, pt_vent, pt_drain_bot, sys_id, pipe_type_id, level_id, vent_dia_ft)
                make_elbow(doc, pipe_vent, pipe_bridge, pt_vent)
                make_tee(doc, pipe_d1, pipe_d2, pipe_bridge, pt_drain_bot)
            return "Vent Axis Top thanh cong!"

        _run_vent_tx(
            doc,
            "[PYKHANG] Vent Axis Top",
            "Vent Axis Top",
            "Vent Axis Top",
            _action,
        )
