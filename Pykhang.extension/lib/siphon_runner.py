# -*- coding: utf-8 -*-
"""
Module Động cơ Tạo Bẫy Nước Chống Hôi (Siphon / P-Trap Runner) cho Pykhang.extension:
Chuẩn 100% giải thuật hình học 3D của KeyMEP (KEYBIM2025.dll):
1. Elbow 90 To Siphon (run_elbow90_to_siphon): Thay thế 1 Cút 90° giữa ống đứng và ống ngang bằng Siphon P-Trap (KeyBIM.Siphon_Elbow90_Cmd).
2. Elbow 45 To Siphon (run_elbow45_to_siphon): Thay thế cặp 2 Cút 45° + đoạn ống xiên bằng Siphon P-Trap (KeyBIM.Siphon_Elbow45_Cmd).
3. 2 Pipes To Siphon (run_2pipes_to_siphon): Nối trực tiếp ống đứng và ống ngang bằng Siphon P-Trap (KeyBIM.Siphon_2Pipe_Cmd).
4. Connect Siphon 45 (run_connect_siphon_45): Cắt ống chính tạo Y 45° và đặt Siphon P-Trap nối vào ống đứng (KeyBIM.Siphon45_Cmd).
5. Connect Siphon 90 (run_connect_siphon_90): Cắt ống chính tạo Y 45° + Cút 45° vuông góc 90° tới Siphon P-Trap dưới ống đứng (KeyBIM.Siphon90_Cmd).
6. Connect Siphon 180 (run_connect_siphon_180): Cắt ống chính tạo Y 45° + Cút 45° song song 180° rồi vòng vào Siphon P-Trap dưới ống đứng (KeyBIM.Siphon180_Cmd).
"""

import itertools
import math
import unicodedata
from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.DB.Plumbing import Pipe, PlumbingUtils
import conn_utils
from unit_converter import mm_to_feet

logger = script.get_logger()


class PipeSelectionFilter(UI.Selection.ISelectionFilter):
    def AllowElement(self, elem):
        return isinstance(elem, Pipe)

    def AllowReference(self, ref, pos):
        return True


class PipeFittingSelectionFilter(UI.Selection.ISelectionFilter):
    def AllowElement(self, elem):
        if isinstance(elem, DB.FamilyInstance) and elem.Category:
            return conn_utils.get_id_val(elem.Category.Id) == int(DB.BuiltInCategory.OST_PipeFitting)
        return False

    def AllowReference(self, ref, pos):
        return True


class WarningSwallower(DB.IFailuresPreprocessor):
    def PreprocessFailures(self, failuresAccessor):
        failuresAccessor.DeleteAllWarnings()
        return DB.FailureProcessingResult.Continue


def _run_siphon_tx(doc, group_name, tx_name, action_fn, alert_title=None):
    return conn_utils.run_guarded_tx(
        doc,
        group_name,
        tx_name,
        action_fn,
        warning_preprocessor=WarningSwallower(),
        alert_title=alert_title or tx_name,
        logger=logger,
        revit_mod=revit,
        db_mod=DB,
        forms_mod=forms,
    )


def _normalize_text(s):
    if not s:
        return ""
    try:
        u = unicode(s)
    except NameError:
        u = str(s)
    u = u.replace(u"đ", u"d").replace(u"Đ", u"d").replace(u"-", u"").replace(u"_", u"").replace(u" ", u"")
    norm = unicodedata.normalize("NFD", u.lower())
    return "".join(ch for ch in norm if unicodedata.category(ch) != "Mn")


def find_trap_symbol(doc):
    """
    Tìm FamilySymbol P-Trap / Siphon trong dự án (Chuẩn KeyMEP: quét OST_PipeFitting chứa 'ptrap', 'siphon', 'trap', 'contho', 'baynuoc').
    """
    fams = list(
        DB.FilteredElementCollector(doc)
        .OfClass(DB.FamilySymbol)
        .OfCategory(DB.BuiltInCategory.OST_PipeFitting)
        .ToElements()
    )
    keywords = ("ptrap", "siphon", "syphon", "contho", "baynuoc", "trap")
    for kw in keywords:
        for fs in fams:
            fn = _normalize_text(fs.Family.Name)
            tn = _normalize_text(DB.Element.Name.__get__(fs))
            if kw in fn or kw in tn:
                return fs
    return None


def find_angle_parameter(fitting):
    """Tìm tham số góc nhánh (Angle) của phụ kiện Tee / Wye (Chuẩn KeyMEP: MEP_Library.FindAngleParameter)."""
    if fitting is None:
        return None
    for name in ("Angle", "Branch Angle", "Angle 1", "Góc", "goc"):
        p = fitting.LookupParameter(name)
        if p and not p.IsReadOnly and p.StorageType == DB.StorageType.Double:
            return p
    for p in fitting.Parameters:
        try:
            if p.StorageType == DB.StorageType.Double and not p.IsReadOnly and p.HasValue:
                val_str = p.AsValueString() or ""
                defn_name = (p.Definition.Name if p.Definition else "").lower()
                if "°" in val_str or "angle" in defn_name:
                    return p
        except Exception:
            continue
    return None


def get_unused_connector(fitting):
    """Lấy Connector đang hở (UnusedConnector) của phụ kiện (Chuẩn KeyMEP: MEP_Library.GetUnuseConnector)."""
    cm = conn_utils.get_manager(fitting)
    if not cm:
        return None
    for c in cm.UnusedConnectors:
        return c
    for c in cm.Connectors:
        if not c.IsConnected:
            return c
    return None


def make_tee_at_point(doc, p1, p2, p_branch, pt):
    """Tạo Tê/Y tại điểm pt từ 3 đoạn ống (Chuẩn KeyMEP: MEP_Library.CreateTeeAtPoint)."""
    c1 = conn_utils.find_nearest_connector(p1, pt, open_only=True)
    c2 = conn_utils.find_nearest_connector(p2, pt, open_only=True)
    c3 = conn_utils.find_nearest_connector(p_branch, pt, open_only=True)
    if not (c1 and c2 and c3):
        raise Exception("Không tìm đủ 3 cổng hở để tạo phụ kiện Y-Tee.")

    for perm in itertools.permutations([c1, c2, c3]):
        st = DB.SubTransaction(doc)
        try:
            start_status = st.Start()
            if (
                hasattr(DB, "TransactionStatus")
                and start_status is not None
                and start_status != DB.TransactionStatus.Started
            ):
                continue
            tee = doc.Create.NewTeeFitting(perm[0], perm[1], perm[2])
            if tee:
                commit_status = st.Commit()
                if (
                    not hasattr(DB, "TransactionStatus")
                    or commit_status is None
                    or commit_status == DB.TransactionStatus.Committed
                ):
                    doc.Regenerate()
                    return tee
        except Exception:
            pass
        if conn_utils.is_tx_started(st, db_mod=DB):
            try:
                st.RollBack()
            except Exception:
                pass

    return doc.Create.NewTeeFitting(c1, c2, c3)


def make_elbow_between(doc, p1, p2, pt):
    """Tạo Cút nối giữa 2 đoạn ống tại điểm pt (Chuẩn KeyMEP: MEP_Library.CreatePipeElbowFiting)."""
    c1 = conn_utils.find_nearest_connector(p1, pt, open_only=True)
    c2 = conn_utils.find_nearest_connector(p1 if p2 is None else p2, pt, open_only=True)
    if not (c1 and c2):
        raise Exception("Không tìm đủ 2 cổng hở để tạo Cút 45°.")
    elb = doc.Create.NewElbowFitting(c1, c2)
    doc.Regenerate()
    return elb


def is_point_left(p1, p2, p3):
    """Kiểm tra điểm p3 nằm bên trái hay phải của vector p1 -> p2 trên mặt bằng XY (Chuẩn KeyMEP: IsPointLeft)."""
    v1 = DB.XYZ(p2.X - p1.X, p2.Y - p1.Y, 0.0)
    v2 = DB.XYZ(p3.X - p1.X, p3.Y - p1.Y, 0.0)
    if v1.GetLength() < 1e-9 or v2.GetLength() < 1e-9:
        return False
    v1 = v1.Normalize()
    v2 = v2.Normalize()
    return (v1.X * v2.Y - v1.Y * v2.X) > 0.0


def adjust_siphon(doc, fs_trap, p1, p2_target, level, ref_pipe, p_ref_turn=None, turn_angle=0.0):
    """
    Đặt và xoay FamilyInstance Siphon (P-Trap) chuẩn 100% KeyBIM.*.AdjustSiphon:
    - p1: Điểm tâm trục ống đứng (nơi đặt Siphon).
    - p2_target: Điểm hướng ra của miệng thoát ngang Siphon.
    - turn_angle: Góc xoay bổ sung quanh trục Z (dùng cho Siphon45 / Siphon180 khi có p_ref_turn).
    - Đặt bán kính cho tất cả các cổng tròn của Siphon bằng radius = dia / 2.0.
    """
    if not fs_trap.IsActive:
        fs_trap.Activate()
        doc.Regenerate()

    inst = doc.Create.NewFamilyInstance(p1, fs_trap, level, DB.Structure.StructuralType.NonStructural)
    doc.Regenerate()

    dia = conn_utils.get_diameter(ref_pipe)
    radius = dia * 0.5

    # Gán bán kính cho các connector hình tròn trên Siphon (chuẩn KeyMEP: Connector.set_Radius(dia / 2.0))
    cm = conn_utils.get_manager(inst)
    if cm:
        for c in cm.Connectors:
            try:
                if c.Shape == DB.ConnectorProfileType.Round:
                    c.Radius = radius
            except Exception:
                pass
    # Đồng thời thử gán tham số ND nếu Family có tham số ND độc lập
    p_nd = inst.LookupParameter("ND")
    if p_nd and not p_nd.IsReadOnly and p_nd.StorageType == DB.StorageType.Double:
        try:
            p_nd.Set(dia)
        except Exception:
            pass
    doc.Regenerate()

    # Vector hướng thoát ngang trên mặt bằng XY từ p1 tới p2_target
    v_dir = DB.XYZ(p2_target.X - p1.X, p2_target.Y - p1.Y, 0.0)
    if v_dir.GetLength() < 1e-6:
        v_dir = DB.XYZ.BasisX
    else:
        v_dir = v_dir.Normalize()

    # Nếu có góc xoay bổ sung quanh trục Z (cho Siphon45 / Siphon180 khi có p_ref_turn)
    angle_z = math.atan2(v_dir.Y, v_dir.X) - (math.pi / 2.0)
    if p_ref_turn is not None and abs(turn_angle) > 1e-6:
        extra = turn_angle if is_point_left(p1, p2_target, p_ref_turn) else -turn_angle
        angle_z += extra

    # Bước 1: Xoay quanh trục đứng Z (line_z) để định hướng mặt phẳng bẫy nước
    line_z = DB.Line.CreateBound(p1, p1 + DB.XYZ.BasisZ)
    if abs(angle_z) > 1e-6:
        DB.ElementTransformUtils.RotateElement(doc, inst.Id, line_z, angle_z)
        doc.Regenerate()

    # Bước 2: Dựng đứng Siphon từ mặt phẳng XY lên mặt phẳng đứng (+pi/2 quanh trục thoát ngang sau khi đã xoay Z)
    # Kết quả: Cổng vào (Conn 1) luôn hướng thẳng đứng lên +Z (0, 0, +1), cổng ra (Conn 2) hướng đúng theo góc thoát ngang!
    v_out_final = DB.XYZ(math.cos(angle_z + math.pi / 2.0), math.sin(angle_z + math.pi / 2.0), 0.0)
    line_dir = DB.Line.CreateBound(p1, p1 + v_out_final)
    DB.ElementTransformUtils.RotateElement(doc, inst.Id, line_dir, math.pi / 2.0)
    doc.Regenerate()

    # Kiểm tra an toàn: nếu Family Siphon khác chuẩn khiến cổng vào bị chúc xuống (-Z), lật ngược 180° quanh line_dir
    c_in, _ = get_siphon_inlet_and_outlet(inst, p1)
    if c_in.CoordinateSystem.BasisZ.Z < -0.1:
        DB.ElementTransformUtils.RotateElement(doc, inst.Id, line_dir, math.pi)
        doc.Regenerate()

    # Đưa tâm điểm đặt LocationPoint về đúng p1
    loc_pt = inst.Location.Point
    delta = p1 - loc_pt
    if delta.GetLength() > 1e-6:
        DB.ElementTransformUtils.MoveElement(doc, inst.Id, delta)
        doc.Regenerate()

    return inst


def get_siphon_inlet_and_outlet(siphon_inst, pt_vert_axis):
    """
    Phân loại 2 Connector của Siphon:
    - c_inlet: Cổng nối vào ống đứng (có hướng BasisZ gần thẳng đứng nhất hoặc gần trục ống đứng pt_vert_axis nhất).
    - c_outlet: Cổng thoát ngang (cổng còn lại).
    """
    conns = list(conn_utils.get_manager(siphon_inst).Connectors)
    if len(conns) < 2:
        raise Exception("Family Siphon không có đủ 2 Connector.")

    c0, c1 = conns[0], conns[1]
    z0 = abs(c0.CoordinateSystem.BasisZ.Z)
    z1 = abs(c1.CoordinateSystem.BasisZ.Z)
    if abs(z0 - z1) > 0.2:
        if z0 >= z1:
            return c0, c1
        return c1, c0

    def xy_dist(c):
        o = c.Origin
        return math.hypot(o.X - pt_vert_axis.X, o.Y - pt_vert_axis.Y)

    if xy_dist(c0) <= xy_dist(c1):
        return c0, c1
    return c1, c0


def _replace_vertical_and_horizontal_with_siphon(doc, pipe_vert, pipe_horiz, extra_elements_to_delete=None):
    """
    Hàm lõi chung cho cả 3 lệnh:
    - Elbow 90 To Siphon (KeyBIM.Siphon_Elbow90_Cmd)
    - Elbow 45 To Siphon (KeyBIM.Siphon_Elbow45_Cmd)
    - 2 Pipes To Siphon (KeyBIM.Siphon_2Pipe_Cmd)
    Lưu lại toàn bộ phụ kiện/Tê ở đầu xa của ống ngang, tái tạo ống ngang đồng trục với miệng Siphon và kết nối lại!
    """
    fs_trap = find_trap_symbol(doc)
    if fs_trap is None:
        raise Exception("Không tìm thấy Family Siphon / P-Trap trong dự án.")

    del_id_vals = set()
    if extra_elements_to_delete:
        for eid in extra_elements_to_delete:
            del_id_vals.add(conn_utils.get_id_val(eid))
            if doc.GetElement(eid):
                doc.Delete(eid)
        doc.Regenerate()

    # Lưu lại danh sách FamilyInstance phụ kiện đang kết nối với ống ngang (ở đầu xa) chuẩn KeyBIM.Siphon_2Pipe_Cmd
    connected_fittings = []
    cm_h = conn_utils.get_manager(pipe_horiz)
    if cm_h:
        seen_fits = set()
        for c in cm_h.Connectors:
            if c.IsConnected:
                for ref in c.AllRefs:
                    owner = ref.Owner
                    oid = conn_utils.get_id_val(owner.Id)
                    if oid != conn_utils.get_id_val(pipe_horiz.Id) and oid not in del_id_vals and oid not in seen_fits:
                        if isinstance(owner, DB.FamilyInstance):
                            seen_fits.add(oid)
                            connected_fittings.append(owner)

    # Tìm giao điểm 3D giữa ống đứng và ống ngang
    pt_intersect = conn_utils.line_intersect_line(pipe_vert, pipe_horiz)
    if pt_intersect is None:
        l_v = pipe_vert.Location.Curve
        l_h = pipe_horiz.Location.Curve
        d_v = (l_v.GetEndPoint(1) - l_v.GetEndPoint(0)).Normalize()
        d_h = (l_h.GetEndPoint(1) - l_h.GetEndPoint(0)).Normalize()
        n = d_v.CrossProduct(d_h)
        if n.GetLength() < 1e-6:
            n = DB.XYZ.BasisX if abs(d_v.X) < 0.9 else DB.XYZ.BasisY
        plane_h = DB.Plane.CreateByNormalAndOrigin(d_h.CrossProduct(n).Normalize(), l_h.GetEndPoint(0))
        pt_intersect = conn_utils.line_intersect_plane(l_v, plane_h)

    if pt_intersect is None:
        raise Exception("Không tìm được giao điểm giữa ống đứng và ống ngang.")

    # Lấy thông số ống ngang trước khi xóa và tái tạo chuẩn KeyMEP
    c_h = pipe_horiz.Location.Curve
    ph0, ph1 = c_h.GetEndPoint(0), c_h.GetEndPoint(1)
    pt_horiz_far = ph1 if ph0.DistanceTo(pt_intersect) < ph1.DistanceTo(pt_intersect) else ph0

    slope_param = pipe_horiz.get_Parameter(DB.BuiltInParameter.RBS_PIPE_SLOPE)
    slope = slope_param.AsDouble() if slope_param else 0.0
    h_type_id = pipe_horiz.GetTypeId()
    h_level_id = pipe_horiz.ReferenceLevel.Id if pipe_horiz.ReferenceLevel else pipe_horiz.get_Parameter(DB.BuiltInParameter.RBS_START_LEVEL_PARAM).AsElementId()
    h_sys_id = conn_utils.get_system_type_id_strict(pipe_horiz)
    h_dia = conn_utils.get_diameter(pipe_horiz)

    # Điểm chuẩn P1 trên trục ống đứng tại cao độ đầu xa ống ngang
    p1 = DB.XYZ(pt_intersect.X, pt_intersect.Y, pt_horiz_far.Z)
    p2_dir = DB.XYZ(pt_horiz_far.X, pt_horiz_far.Y, p1.Z)

    level = pipe_vert.ReferenceLevel if pipe_vert.ReferenceLevel else doc.GetElement(conn_utils.get_nearest_level_id(doc, p1.Z))
    siphon = adjust_siphon(doc, fs_trap, p1, p2_dir, level, pipe_vert)

    c_inlet, c_outlet = get_siphon_inlet_and_outlet(siphon, p1)

    # Tính cao độ chuẩn của c_outlet theo cao độ đầu xa ống ngang + độ dốc (chuẩn KeyMEP)
    dist_to_far = c_outlet.Origin.DistanceTo(pt_horiz_far)
    target_outlet_pos = DB.XYZ(c_outlet.Origin.X, c_outlet.Origin.Y, pt_horiz_far.Z + dist_to_far * slope)

    move_vec = target_outlet_pos - c_outlet.Origin
    if move_vec.GetLength() > 1e-6:
        DB.ElementTransformUtils.MoveElement(doc, siphon.Id, move_vec)
        doc.Regenerate()

    c_inlet, c_outlet = get_siphon_inlet_and_outlet(siphon, p1)

    # Kéo dài/thu ngắn ống đứng về đúng cổng vào c_inlet.Origin
    conn_utils.extend_pipe(pipe_vert, c_inlet.Origin)

    # Xóa ống ngang cũ và tạo ống ngang mới nối từ c_outlet.Origin tới pt_horiz_far (chuẩn KeyMEP)
    doc.Delete(pipe_horiz.Id)
    new_pipe_horiz = Pipe.Create(doc, h_sys_id, h_type_id, h_level_id, c_outlet.Origin, pt_horiz_far)
    conn_utils.set_diameter(new_pipe_horiz, h_dia)
    doc.Regenerate()

    conn_utils.connect_fitting_to_pipe(pipe_vert, siphon)
    conn_utils.connect_fitting_to_pipe(new_pipe_horiz, siphon)
    for fit in connected_fittings:
        if fit and fit.IsValidObject:
            conn_utils.connect_fitting_to_pipe(new_pipe_horiz, fit)
    doc.Regenerate()
    return siphon


def _separate_vert_and_horiz(pipe1, pipe2):
    """Phân biệt ống đứng (vertical) và ống ngang (horizontal) trong 2 ống."""
    c1 = pipe1.Location.Curve
    c2 = pipe2.Location.Curve
    dz1 = abs((c1.GetEndPoint(1) - c1.GetEndPoint(0)).Normalize().Z)
    dz2 = abs((c2.GetEndPoint(1) - c2.GetEndPoint(0)).Normalize().Z)
    if dz1 >= dz2:
        return pipe1, pipe2
    return pipe2, pipe1


# ==============================================================================
# 1. ELBOW 90 TO SIPHON (CHUẨN KEYMEP KeyBIM.Siphon_Elbow90_Cmd)
# ==============================================================================
def convert_elbow90_to_siphon(doc, old_elbow):
    pipes = conn_utils.get_pipes_from_elbow(old_elbow)
    if len(pipes) < 2:
        raise Exception("Phụ kiện Cút 90° được chọn phải kết nối với 2 đoạn ống.")
    pipe_vert, pipe_horiz = _separate_vert_and_horiz(pipes[0], pipes[1])
    return _replace_vertical_and_horizontal_with_siphon(doc, pipe_vert, pipe_horiz, [old_elbow.Id])


def run_elbow90_to_siphon(uidoc):
    """Lệnh Elbow 90 To Siphon: Click chọn 1 Cút 90° để thay bằng Siphon P-Trap (Lặp liên tục đến khi bấm ESC)."""
    doc = uidoc.Document
    while True:
        try:
            ref = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element,
                PipeFittingSelectionFilter(),
                "Click chọn phụ kiện Cút 90° cần chuyển thành Siphon (P-Trap) (Bấm ESC để hoàn tất):"
            )
        except OperationCanceledException:
            break

        old_elbow = doc.GetElement(ref)

        def _do_elbow90_to_siphon():
            convert_elbow90_to_siphon(doc, old_elbow)
            return "Elbow 90 To Siphon thanh cong!"

        _run_siphon_tx(doc, "[PYKHANG] Elbow 90 To Siphon", "Elbow 90 To Siphon", _do_elbow90_to_siphon)


# ==============================================================================
# 2. ELBOW 45 TO SIPHON (CHUẨN KEYMEP KeyBIM.Siphon_Elbow45_Cmd)
# ==============================================================================
def convert_elbow45_to_siphon(doc, elbow1, elbow2):
    pipes1 = conn_utils.get_pipes_from_elbow(elbow1)
    pipes2 = conn_utils.get_pipes_from_elbow(elbow2)
    common_id = conn_utils.get_common_pipe_id(pipes1, pipes2)
    if common_id is None:
        raise Exception("Hai phụ kiện Cút 45° được chọn không có chung đoạn ống nối ở giữa.")

    outer1 = [p for p in pipes1 if p.Id != common_id]
    outer2 = [p for p in pipes2 if p.Id != common_id]
    if not (outer1 and outer2):
        raise Exception("Không tìm thấy 2 ống chính ngoài cùng của cặp Cút 45°.")

    pipe_vert, pipe_horiz = _separate_vert_and_horiz(outer1[0], outer2[0])
    return _replace_vertical_and_horizontal_with_siphon(
        doc, pipe_vert, pipe_horiz, [elbow1.Id, elbow2.Id, common_id]
    )


def run_elbow45_to_siphon(uidoc):
    """Lệnh Elbow 45 To Siphon: Click chọn 2 Cút 45° để thay bằng Siphon P-Trap (Lặp liên tục đến khi bấm ESC)."""
    doc = uidoc.Document
    while True:
        try:
            ref1 = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element,
                PipeFittingSelectionFilter(),
                "Bước 1: Click chọn Cút 45° thứ nhất (Bấm ESC để hoàn tất):"
            )
            ref2 = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element,
                PipeFittingSelectionFilter(),
                "Bước 2: Click chọn Cút 45° thứ hai (Bấm ESC để hoàn tất):"
            )
        except OperationCanceledException:
            break

        elb1 = doc.GetElement(ref1)
        elb2 = doc.GetElement(ref2)
        if elb1.Id == elb2.Id:
            forms.alert("Vui lòng chọn 2 phụ kiện Cút 45° khác nhau.", title="Elbow 45 To Siphon")
            continue

        def _do_elbow45_to_siphon():
            convert_elbow45_to_siphon(doc, elb1, elb2)
            return "Elbow 45 To Siphon thanh cong!"

        _run_siphon_tx(doc, "[PYKHANG] Elbow 45 To Siphon", "Elbow 45 To Siphon", _do_elbow45_to_siphon)


# ==============================================================================
# 3. 2 PIPES TO SIPHON (CHUẨN KEYMEP KeyBIM.Siphon_2Pipe_Cmd)
# ==============================================================================
def convert_2pipes_to_siphon(doc, pipe1, pipe2):
    # Nếu giữa 2 ống đang có sẵn Cút 90° nối trực tiếp thì tự động xóa Cút đó trước khi gắn Siphon
    extra_del = []
    cm1 = conn_utils.get_manager(pipe1)
    cm2 = conn_utils.get_manager(pipe2)
    if cm1 and cm2:
        fit_ids1 = set()
        for c in cm1.Connectors:
            for r in c.AllRefs:
                if r.Owner.Id != pipe1.Id and isinstance(r.Owner, DB.FamilyInstance):
                    fit_ids1.add(r.Owner.Id.Value)
        for c in cm2.Connectors:
            for r in c.AllRefs:
                if r.Owner.Id.Value in fit_ids1:
                    extra_del.append(r.Owner.Id)

    pipe_vert, pipe_horiz = _separate_vert_and_horiz(pipe1, pipe2)
    return _replace_vertical_and_horizontal_with_siphon(doc, pipe_vert, pipe_horiz, extra_del)


def run_2pipes_to_siphon(uidoc):
    """Lệnh 2 Pipes To Siphon: Click chọn ống đứng và ống ngang để nối bằng Siphon P-Trap (Lặp liên tục đến khi bấm ESC)."""
    doc = uidoc.Document
    while True:
        try:
            ref1 = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element,
                PipeSelectionFilter(),
                "Bước 1: Click chọn ống thứ nhất (ống đứng hoặc ống ngang) (Bấm ESC để hoàn tất):"
            )
            ref2 = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element,
                PipeSelectionFilter(),
                "Bước 2: Click chọn ống thứ hai (Bấm ESC để hoàn tất):"
            )
        except OperationCanceledException:
            break

        p1 = doc.GetElement(ref1)
        p2 = doc.GetElement(ref2)
        if p1.Id == p2.Id:
            forms.alert("Vui lòng chọn 2 ống khác nhau.", title="2 Pipes To Siphon")
            continue

        def _do_2pipes_to_siphon():
            convert_2pipes_to_siphon(doc, p1, p2)
            return "2 Pipes To Siphon thanh cong!"

        _run_siphon_tx(doc, "[PYKHANG] 2 Pipes To Siphon", "2 Pipes To Siphon", _do_2pipes_to_siphon)


# ==============================================================================
# 4. CONNECT SIPHON 45 / 90 / 180 (CHUẨN KEYMEP Siphon45_Cmd / Siphon90_Cmd / Siphon180_Cmd)
# ==============================================================================
def _create_y_tee_on_main_pipe(doc, pipe_main, pt_split, pt_target_side, desired_branch_dir_along=None):
    """
    Cắt ống chính pipe_main tại pt_split, đặt ống mồi về phía pt_target_side,
    tạo Y-Tee 45° và đảm bảo miệng nhánh 45° (c_branch.CoordinateSystem.BasisZ)
    luôn chĩa đúng về phía ống đứng (desired_branch_dir_along)!
    """
    line_m = pipe_main.Location.Curve
    pm0, pm1 = line_m.GetEndPoint(0), line_m.GetEndPoint(1)
    dir_main = (pm1 - pm0).Normalize()

    type_id = pipe_main.GetTypeId()
    level_id = pipe_main.ReferenceLevel.Id if pipe_main.ReferenceLevel else pipe_main.get_Parameter(DB.BuiltInParameter.RBS_START_LEVEL_PARAM).AsElementId()
    sys_id = conn_utils.get_system_type_id_strict(pipe_main)
    dia_main = conn_utils.get_diameter(pipe_main)

    # Hướng vuông góc trong mặt phẳng ngang về phía ống đứng pt_target_side
    v_to_side = pt_target_side - pt_split
    v_perp = v_to_side - dir_main.Multiply(v_to_side.DotProduct(dir_main))
    v_perp = DB.XYZ(v_perp.X, v_perp.Y, 0.0)
    if v_perp.GetLength() < 1e-6:
        v_perp = dir_main.CrossProduct(DB.XYZ.BasisZ)
    v_perp = v_perp.Normalize()

    # Hướng dọc ống chính mà miệng nhánh Y 45° cần chĩa về (mặc định là từ pt_split về phía pt_target_side)
    if desired_branch_dir_along is None:
        along_proj = (pt_target_side - pt_split).DotProduct(dir_main)
        desired_branch_dir_along = dir_main if along_proj >= 0.0 else -dir_main

    conn_utils.ensure_point_on_pipe_for_break(pipe_main, pt_split, margin_ft=mm_to_feet(50.0))
    new_id = PlumbingUtils.BreakCurve(doc, pipe_main.Id, pt_split)
    doc.Regenerate()
    pipe_main_2 = doc.GetElement(new_id)

    # Trong Family uPVC TienPhong Tee, khi giảm DSC_Angle = 45°, miệng nhánh Y sẽ nghiêng về phía c_second (connector thứ hai trong NewTeeFitting(c_first, c_second, c_branch)).
    # Do đó ta chọn đoạn ống nằm ở phía NGƯỢC với desired_branch_dir_along làm p_first, và đoạn ống nằm CÙNG phía desired_branch_dir_along làm p_second!
    mid_1 = (pipe_main.Location.Curve.GetEndPoint(0) + pipe_main.Location.Curve.GetEndPoint(1)) * 0.5
    if (mid_1 - pt_split).DotProduct(desired_branch_dir_along) <= 0.0:
        p_first, p_second = pipe_main, pipe_main_2
    else:
        p_first, p_second = pipe_main_2, pipe_main

    temp_pipe = Pipe.Create(doc, sys_id, type_id, level_id, pt_split, pt_split + v_perp.Multiply(1.0))
    conn_utils.set_diameter(temp_pipe, dia_main)
    doc.Regenerate()

    c_first = conn_utils.find_nearest_connector(p_first, pt_split, open_only=True)
    c_second = conn_utils.find_nearest_connector(p_second, pt_split, open_only=True)
    c_temp = conn_utils.find_nearest_connector(temp_pipe, pt_split, open_only=True)
    tee = doc.Create.NewTeeFitting(c_first, c_second, c_temp)
    doc.Regenerate()
    doc.Delete(temp_pipe.Id)

    angle_param = find_angle_parameter(tee)
    if angle_param and not angle_param.IsReadOnly:
        try:
            angle_param.Set(math.pi / 4.0)
        except Exception:
            pass
    doc.Regenerate()

    # Nhích nhẹ Tê dọc trục (+0.1 * dir_main rồi -0.1 * dir_main) đúng chuẩn KeyMEP
    DB.ElementTransformUtils.MoveElement(doc, tee.Id, dir_main.Multiply(0.1))
    doc.Regenerate()
    DB.ElementTransformUtils.MoveElement(doc, tee.Id, dir_main.Multiply(-0.1))
    doc.Regenerate()

    return tee


def _cleanup_existing_siphon_on_vert(doc, pipe_vert):
    """
    Nếu đầu dưới của ống đứng pipe_vert đang dính Siphon (P-Trap) cũ từ lần chạy trước,
    tự động thu hồi Siphon cũ để tránh xung đột mạng lưới.
    """
    cm_v = conn_utils.get_manager(pipe_vert)
    if not cm_v:
        return
    ids_to_del = []
    seen = set()
    for c in cm_v.Connectors:
        if c.IsConnected:
            for ref in c.AllRefs:
                owner = ref.Owner
                oid = conn_utils.get_id_val(owner.Id)
                if oid != conn_utils.get_id_val(pipe_vert.Id) and isinstance(owner, DB.FamilyInstance):
                    fn = _normalize_text(owner.Symbol.Family.Name)
                    if any(k in fn for k in ("ptrap", "siphon", "syphon", "contho", "trap")):
                        if oid not in seen:
                            seen.add(oid)
                            ids_to_del.append(owner.Id)
    for eid in ids_to_del:
        if doc.GetElement(eid):
            doc.Delete(eid)
    if ids_to_del:
        doc.Regenerate()


def connect_siphon_to_main(doc, pipe_vert, pipe_main, mode="45", slope=0.02):
    """
    Hàm lõi kết nối ống đứng chờ thoát nước (pipe_vert) vào ống chính ngang (pipe_main)
    kèm Siphon P-Trap dưới chân ống đứng theo 3 kiểu của KeyMEP:
    - mode == "45"  (KeyBIM.Siphon45_Cmd): Y-Tee 45° trên ống chính phóng thẳng 45° vào miệng Siphon.
    - mode == "90"  (KeyBIM.Siphon90_Cmd): Y-Tee 45° + ống xiên 45° + Cút 45° bẻ vuông góc 90° vào miệng Siphon.
    - mode == "180" (KeyBIM.Siphon180_Cmd): Y-Tee 45° + Cút 45° rồi đi về miệng Siphon quay 180° ngược chiều.
    """
    fs_trap = find_trap_symbol(doc)
    if fs_trap is None:
        raise Exception("Không tìm thấy Family Siphon / P-Trap trong dự án.")

    # Hỗ trợ người dùng click theo thứ tự bất kỳ (ống đứng trước hoặc ống ngang trước)
    pipe_vert, pipe_main = _separate_vert_and_horiz(pipe_vert, pipe_main)

    # Nếu chân ống đứng đang gắn Siphon cũ thì dọn sạch trước khi tạo Siphon mới
    _cleanup_existing_siphon_on_vert(doc, pipe_vert)

    c_v = pipe_vert.Location.Curve
    pv_low = c_v.GetEndPoint(0) if c_v.GetEndPoint(0).Z <= c_v.GetEndPoint(1).Z else c_v.GetEndPoint(1)

    line_m = pipe_main.Location.Curve
    pm0, pm1 = line_m.GetEndPoint(0), line_m.GetEndPoint(1)
    dir_main = (pm1 - pm0).Normalize()

    # Chiếu vị trí ống đứng pv_low vuông góc xuống đường thẳng vô hạn chứa trục ống chính (chuẩn KeyMEP Plane + lineIntersectPlan)
    pt_mid = DB.XYZ((pm0.X + pm1.X) * 0.5, (pm0.Y + pm1.Y) * 0.5, (pm0.Z + pm1.Z) * 0.5)
    c_v_dir = (c_v.GetEndPoint(1) - c_v.GetEndPoint(0)).Normalize()
    plane_h = DB.Plane.CreateByNormalAndOrigin(c_v_dir, pt_mid)
    pt_vert_on_plane = conn_utils.line_intersect_plane(c_v, plane_h)
    if pt_vert_on_plane is None:
        pt_vert_on_plane = pv_low

    t_proj = (pt_vert_on_plane - pm0).DotProduct(dir_main)
    pt_proj = pm0 + dir_main.Multiply(t_proj)

    # Khoảng cách ngang D từ tâm ống đứng tới trục ống chính trên mặt bằng XY
    p1_at_main_z = DB.XYZ(pt_vert_on_plane.X, pt_vert_on_plane.Y, pt_proj.Z)
    dist_perp = DB.XYZ(pt_vert_on_plane.X - pt_proj.X, pt_vert_on_plane.Y - pt_proj.Y, 0.0).GetLength()

    # Xác định chiều dòng chảy dọc ống chính:
    # - Nếu ống chính có độ dốc (pm0.Z != pm1.Z), dòng chảy đi từ đầu cao về đầu thấp.
    # - Nếu ống chính phẳng (pm0.Z == pm1.Z), ưu tiên hướng về đầu xa hơn để đủ chiều dài đặt Y-Tee (hoặc đầu có sẵn Tê thu chính).
    if abs(pm0.Z - pm1.Z) > 1e-4:
        pt_low_end = pm1 if pm1.Z < pm0.Z else pm0
    else:
        pt_low_end = pm0 if pt_proj.DistanceTo(pm0) >= pt_proj.DistanceTo(pm1) else pm1

    flow_dir = (pt_low_end - pt_proj)
    if flow_dir.GetLength() < 1e-6:
        flow_dir = dir_main
    else:
        flow_dir = flow_dir.Normalize()

    level = pipe_main.ReferenceLevel if pipe_main.ReferenceLevel else doc.GetElement(conn_utils.get_nearest_level_id(doc, pt_proj.Z))
    type_id = pipe_vert.GetTypeId()
    level_id = level.Id
    sys_id = conn_utils.get_system_type_id_strict(pipe_vert)
    dia_vert = conn_utils.get_diameter(pipe_vert)

    if mode == "45":
        # Chuẩn KeyMEP Siphon45_Cmd:
        # 1. Điểm cắt Y-Tee nằm xuôi dòng một đoạn bằng dist_perp (tạo góc 45° từ p1_at_main_z về pt_split)
        pt_split = pt_proj + flow_dir.Multiply(dist_perp)
        tee = _create_y_tee_on_main_pipe(doc, pipe_main, pt_split, p1_at_main_z, desired_branch_dir_along=-flow_dir)
        c_branch = get_unused_connector(tee)

        # 2. Đặt Siphon tại p1_branch_z: hướng miệng thoát của Siphon thẳng về phía c_branch.Origin (hoặc pt_split)
        # (Ngược hướng 180° với c_branch.CoordinateSystem.BasisZ để đoạn ống nối từ c_branch tới c_outlet đồng trục tuyệt đối 100%!)
        p1_branch_z = DB.XYZ(p1_at_main_z.X, p1_at_main_z.Y, c_branch.Origin.Z)
        siphon = adjust_siphon(doc, fs_trap, p1_branch_z, pt_split, level, pipe_vert)
        c_inlet, c_outlet = get_siphon_inlet_and_outlet(siphon, p1_branch_z)

        # 3. Tính độ chênh cao theo slope từ c_branch tới c_outlet
        dist_branch = c_branch.Origin.DistanceTo(c_outlet.Origin)
        target_z = c_branch.Origin.Z + dist_branch * slope
        DB.ElementTransformUtils.MoveElement(doc, siphon.Id, DB.XYZ(0.0, 0.0, target_z - c_outlet.Origin.Z))
        doc.Regenerate()

        c_inlet, c_outlet = get_siphon_inlet_and_outlet(siphon, p1_branch_z)
        conn_utils.extend_pipe(pipe_vert, c_inlet.Origin)
        doc.Regenerate()

        pipe_branch = Pipe.Create(doc, sys_id, type_id, level_id, c_branch.Origin, c_outlet.Origin)
        conn_utils.set_diameter(pipe_branch, dia_vert)
        doc.Regenerate()

        conn_utils.connect_fitting_to_pipe(pipe_vert, siphon)
        conn_utils.connect_fitting_to_pipe(pipe_branch, siphon)
        conn_utils.connect_fitting_to_pipe(pipe_branch, tee)
        doc.Regenerate()
        return siphon, tee

    elif mode == "90":
        # Chuẩn KeyMEP Siphon90_Cmd:
        # 1. Từ pt_proj, lùi xuôi dòng một khoảng kc2 = get_kc2(pipe_vert, pipe_main) để đặt Y-Tee!
        kc2 = conn_utils.get_kc2(pipe_vert, pipe_main)
        offset_along = min(kc2, dist_perp * 0.55) if dist_perp > 1e-6 else kc2
        pt_split = pt_proj + flow_dir.Multiply(offset_along)

        tee = _create_y_tee_on_main_pipe(doc, pipe_main, pt_split, p1_at_main_z, desired_branch_dir_along=-flow_dir)
        c_branch = get_unused_connector(tee)

        # 2. Điểm gãy góc 45° -> 90° (loc_39 / loc_42) nằm trên đường vuông góc từ pt_proj về p1_at_main_z,
        # cách pt_proj đúng bằng khoảng cách offset_along (= pt_proj.DistanceTo(pt_split)) để đoạn ống nhánh đầu tiên đi đúng góc 45°!
        v_perp_to_vert = (p1_at_main_z - pt_proj).Normalize()
        pt_knee_xy = pt_proj + v_perp_to_vert.Multiply(offset_along)
        len1 = pt_knee_xy.DistanceTo(c_branch.Origin)
        z_knee = c_branch.Origin.Z + len1 * slope
        pt_knee = DB.XYZ(pt_knee_xy.X, pt_knee_xy.Y, z_knee)

        p_diag = Pipe.Create(doc, sys_id, type_id, level_id, c_branch.Origin, pt_knee)
        conn_utils.set_diameter(p_diag, dia_vert)
        doc.Regenerate()

        # 3. Đặt Siphon tại p1_knee_z hướng vuông góc về pt_proj
        p1_knee_z = DB.XYZ(p1_at_main_z.X, p1_at_main_z.Y, z_knee)
        siphon = adjust_siphon(doc, fs_trap, p1_knee_z, pt_proj, level, pipe_vert)
        c_inlet, c_outlet = get_siphon_inlet_and_outlet(siphon, p1_knee_z)

        len2 = pt_knee.DistanceTo(c_outlet.Origin)
        target_z = z_knee + len2 * slope
        DB.ElementTransformUtils.MoveElement(doc, siphon.Id, DB.XYZ(0.0, 0.0, target_z - c_outlet.Origin.Z))
        doc.Regenerate()

        c_inlet, c_outlet = get_siphon_inlet_and_outlet(siphon, p1_knee_z)
        p_perp = Pipe.Create(doc, sys_id, type_id, level_id, pt_knee, c_outlet.Origin)
        conn_utils.set_diameter(p_perp, dia_vert)
        doc.Regenerate()

        make_elbow_between(doc, p_perp, p_diag, pt_knee)
        conn_utils.extend_pipe(pipe_vert, c_inlet.Origin)
        conn_utils.connect_fitting_to_pipe(p_diag, tee)
        conn_utils.connect_fitting_to_pipe(p_perp, siphon)
        conn_utils.connect_fitting_to_pipe(pipe_vert, siphon)
        doc.Regenerate()
        return siphon, tee

    else:
        # Mode "180" (Chuẩn KeyMEP Siphon180_Cmd):
        # 1. Tính loc_22 = (1.0 + sqrt(2.0)) * kc1 + dia_vert
        kc1 = conn_utils.get_kc1(pipe_vert)
        offset_180 = (1.0 + math.sqrt(2.0)) * kc1 + dia_vert
        # Điểm cắt Y-Tee nằm xuôi dòng một đoạn (dist_perp + offset_180) từ pt_proj
        pt_split = pt_proj + flow_dir.Multiply(dist_perp + offset_180)

        tee = _create_y_tee_on_main_pipe(doc, pipe_main, pt_split, p1_at_main_z, desired_branch_dir_along=-flow_dir)
        c_branch = get_unused_connector(tee)

        # 2. Điểm gãy góc 45° -> song song ống chính (loc_42):
        # Vì pt_split = pt_proj + (dist_perp + offset_180) * flow_dir, để đường chéo từ pt_split lên pt_knee đi đúng góc 45° (-flow_dir + v_perp),
        # hình chiếu của pt_knee dọc trục ống chính phải dịch chuyển một đoạn dist_perp theo hướng -flow_dir từ pt_split,
        # tức nằm tại: pt_proj + offset_180 * flow_dir (= p1_at_main_z + offset_180 * flow_dir)!
        pt_knee_xy = p1_at_main_z + flow_dir.Multiply(offset_180)
        len1 = pt_knee_xy.DistanceTo(c_branch.Origin)
        z_knee = c_branch.Origin.Z + len1 * slope
        pt_knee = DB.XYZ(pt_knee_xy.X, pt_knee_xy.Y, z_knee)

        p_diag = Pipe.Create(doc, sys_id, type_id, level_id, c_branch.Origin, pt_knee)
        conn_utils.set_diameter(p_diag, dia_vert)
        doc.Regenerate()

        # 3. Đặt Siphon tại p1_knee_z hướng miệng thoát về phía pt_knee (tức hướng +flow_dir, song song ống chính)
        p1_knee_z = DB.XYZ(p1_at_main_z.X, p1_at_main_z.Y, z_knee)
        siphon = adjust_siphon(doc, fs_trap, p1_knee_z, pt_knee, level, pipe_vert)
        c_inlet, c_outlet = get_siphon_inlet_and_outlet(siphon, p1_knee_z)

        len2 = pt_knee.DistanceTo(c_outlet.Origin)
        target_z = z_knee + len2 * slope
        DB.ElementTransformUtils.MoveElement(doc, siphon.Id, DB.XYZ(0.0, 0.0, target_z - c_outlet.Origin.Z))
        doc.Regenerate()

        c_inlet, c_outlet = get_siphon_inlet_and_outlet(siphon, p1_knee_z)
        p_short = Pipe.Create(doc, sys_id, type_id, level_id, pt_knee, c_outlet.Origin)
        conn_utils.set_diameter(p_short, dia_vert)
        doc.Regenerate()

        make_elbow_between(doc, p_short, p_diag, pt_knee)
        conn_utils.extend_pipe(pipe_vert, c_inlet.Origin)
        conn_utils.connect_fitting_to_pipe(p_diag, tee)
        conn_utils.connect_fitting_to_pipe(p_short, siphon)
        conn_utils.connect_fitting_to_pipe(pipe_vert, siphon)
        doc.Regenerate()
        return siphon, tee


def _run_connect_siphon_mode(uidoc, mode):
    doc = uidoc.Document
    title = "Connect Siphon {}".format(mode)
    while True:
        try:
            ref1 = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element,
                PipeSelectionFilter(),
                "Bước 1 ({}): Click chọn ỐNG ĐỨNG chờ thoát nước (Bấm ESC để hoàn tất):".format(title)
            )
            ref2 = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element,
                PipeSelectionFilter(),
                "Bước 2 ({}): Click chọn ỐNG CHÍNH NGANG (Bấm ESC để hoàn tất):".format(title)
            )
        except OperationCanceledException:
            break

        p1 = doc.GetElement(ref1)
        p2 = doc.GetElement(ref2)
        if p1.Id == p2.Id:
            forms.alert("Vui lòng chọn 2 ống khác nhau.", title=title)
            continue

        def _do_connect_siphon():
            connect_siphon_to_main(doc, p1, p2, mode=mode, slope=0.02)
            return "{} thanh cong!".format(title)

        _run_siphon_tx(doc, "[PYKHANG] " + title, title, _do_connect_siphon)


def run_connect_siphon_45(uidoc):
    _run_connect_siphon_mode(uidoc, "45")


def run_connect_siphon_90(uidoc):
    _run_connect_siphon_mode(uidoc, "90")


def run_connect_siphon_180(uidoc):
    _run_connect_siphon_mode(uidoc, "180")


# Bí danh tương thích ngược
run_ptrap = run_elbow90_to_siphon
run_strap = run_elbow90_to_siphon
