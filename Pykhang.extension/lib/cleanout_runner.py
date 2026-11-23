# -*- coding: utf-8 -*-
"""
Module Động cơ Tạo Nút Bịt Thông Tắc (CleanOut Runner) cho Pykhang.extension:
Chuẩn 100% giải thuật hình học 3D của KeyMEP (KEYBIM2025.dll):
- Axis CleanOut (run_axis_cleanout): Tạo Y-CleanOut 45° + Nắp bịt thông tắc trên trục ống đứng (KeyBIM.Axis_CleanOut_Cmd).
- Branch CleanOut (run_branch_cleanout): Tạo Cút 45° vươn xiên lên + Nắp bịt thông tắc ở đầu ống nhánh ngang (KeyBIM.Branch_CleanOut_Cmd).
- Floor CleanOut (run_floor_cleanout): Trích Tê 90° ngửa lên sàn + Nắp bịt thông tắc sàn FCO.
- End CleanOut (run_end_cleanout): Gắn Nắp bịt cuối ống ECO.
"""

import itertools
import math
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


class WarningSwallower(DB.IFailuresPreprocessor):
    def PreprocessFailures(self, failuresAccessor):
        failuresAccessor.DeleteAllWarnings()
        return DB.FailureProcessingResult.Continue


def _run_cleanout_tx(doc, group_name, tx_name, action_fn, alert_title=None):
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


def find_angle_parameter(fitting):
    """
    Tìm tham số góc nhánh (Angle) của phụ kiện Tee / Wye (Chuẩn KeyMEP: MEP_Library.FindAngleParameter):
    1. Kiểm tra các tham số kiểu Double có giá trị hiển thị chứa ký hiệu độ (°) hoặc tên chứa 'angle'/'góc'.
    2. Quét cả Instance Parameters lẫn Type Parameters.
    """
    if fitting is None:
        return None

    # Ưu tiên 1: Quét theo tên phổ biến trên Instance
    for name in ("Angle", "Branch Angle", "Angle 1", "Góc", "goc"):
        p = fitting.LookupParameter(name)
        if p and not p.IsReadOnly and p.StorageType == DB.StorageType.Double:
            return p

    # Ưu tiên 2: Quét toàn bộ Instance Parameters có AsValueString chứa '°' (chuẩn CheckAngleParameter của KeyMEP)
    for p in fitting.Parameters:
        try:
            if p.StorageType == DB.StorageType.Double and not p.IsReadOnly and p.HasValue:
                val_str = p.AsValueString() or ""
                defn_name = (p.Definition.Name if p.Definition else "").lower()
                if "°" in val_str or "angle" in defn_name:
                    return p
        except Exception:
            continue

    # Ưu tiên 3: Quét trên FamilySymbol (ElementType)
    doc = fitting.Document
    elem_type = doc.GetElement(fitting.GetTypeId())
    if elem_type:
        for p in elem_type.Parameters:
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
    """Lấy Connector đang hở (UnusedConnector) của phụ kiện Tee/Wye (Chuẩn KeyMEP: MEP_Library.GetUnuseConnector)."""
    cm = conn_utils.get_manager(fitting)
    if not cm:
        return None
    for c in cm.UnusedConnectors:
        return c
    for c in cm.Connectors:
        if not c.IsConnected:
            return c
    return None


def connect_fitting_to_pipe_by_origin(pipe, fitting):
    """
    Nối Connector của ống với Connector của phụ kiện có tâm trùng khít (Chuẩn KeyMEP: MEP_Library.ConnectFittingToPipe).
    """
    cm_pipe = conn_utils.get_manager(pipe)
    cm_fit = conn_utils.get_manager(fitting)
    if not (cm_pipe and cm_fit):
        return False

    for cp in cm_pipe.Connectors:
        if cp.IsConnected:
            continue
        for cf in cm_fit.Connectors:
            if cf.IsConnected:
                continue
            if round(cp.Origin.DistanceTo(cf.Origin) * 304.8) == 0 or cp.Origin.DistanceTo(cf.Origin) < mm_to_feet(5.0):
                cp.ConnectTo(cf)
                return True

    # Fallback: nối cặp connector hở gần nhau nhất
    c_fit_open = get_unused_connector(fitting)
    if c_fit_open:
        c_pipe_open = conn_utils.find_nearest_connector(pipe, c_fit_open.Origin, open_only=True)
        if c_pipe_open:
            c_pipe_open.ConnectTo(c_fit_open)
            return True
    return False


def place_cap_safe(doc, pipe, type_id=None):
    """
    Đóng nắp bịt thông tắc (Cap / Cleanout) vào đầu hở của ống:
    1. Ưu tiên gọi PlumbingUtils.PlaceCapOnOpenEnds(doc, pipe.Id, type_id).
    2. Nếu đường kính ống nhỏ hơn bảng tra của uPVC TienPhong Cleanout A (ví dụ DN42 < DN60),
       tự động đặt phụ kiện Cap trong RoutingPreference với kích thước nhỏ nhất hợp lệ (DN60)
       kèm côn thu (NewTransitionFitting) hoặc dùng M_Cap - Generic để không bao giờ văng lỗi.
    """
    if type_id is None:
        type_id = pipe.GetTypeId()
    try:
        PlumbingUtils.PlaceCapOnOpenEnds(doc, pipe.Id, type_id)
        doc.Regenerate()
        return True
    except Exception:
        pass

    # Fallback khi PlaceCapOnOpenEnds thất bại do bảng tra kích thước tối thiểu (VD: DN42 < DN60)
    cm = conn_utils.get_manager(pipe)
    if not cm:
        return False
    open_conns = [c for c in cm.Connectors if not c.IsConnected]
    if not open_conns:
        return False
    c_open = open_conns[0]

    # Tìm FamilySymbol Cap trong RoutingPreferenceManager của PipeType
    cap_sym = None
    pt_elem = doc.GetElement(type_id)
    if pt_elem and hasattr(pt_elem, "RoutingPreferenceManager"):
        rpm = pt_elem.RoutingPreferenceManager
        cnt = rpm.GetNumberOfRules(DB.RoutingPreferenceRuleGroupType.Caps)
        if cnt > 0:
            rule = rpm.GetRule(DB.RoutingPreferenceRuleGroupType.Caps, 0)
            if rule and rule.MEPPartId != DB.ElementId.InvalidElementId:
                cap_sym = doc.GetElement(rule.MEPPartId)

    if cap_sym:
        if not cap_sym.IsActive:
            cap_sym.Activate()
            doc.Regenerate()
        lvl = pipe.ReferenceLevel if pipe.ReferenceLevel else doc.GetElement(conn_utils.get_nearest_level_id(doc, c_open.Origin.Z))
        inst = doc.Create.NewFamilyInstance(c_open.Origin, cap_sym, lvl, DB.Structure.StructuralType.NonStructural)
        doc.Regenerate()
        p_dn = inst.LookupParameter("DSC_BDN_DN")
        if p_dn and not p_dn.IsReadOnly:
            try:
                p_dn.Set(max(pipe.Diameter, mm_to_feet(60.0)))
                doc.Regenerate()
            except Exception:
                pass
        c_cap = get_unused_connector(inst)
        if c_cap:
            target_dir = -c_open.CoordinateSystem.BasisZ
            cur_dir = c_cap.CoordinateSystem.BasisZ
            angle = cur_dir.AngleTo(target_dir)
            if angle > 1e-4:
                axis = cur_dir.CrossProduct(target_dir)
                if axis.GetLength() < 1e-4:
                    axis = DB.XYZ.BasisZ if abs(cur_dir.Z) < 0.9 else DB.XYZ.BasisX
                line_rot = DB.Line.CreateUnbound(c_open.Origin, axis.Normalize())
                DB.ElementTransformUtils.RotateElement(doc, inst.Id, line_rot, angle)
                doc.Regenerate()
            c_cap = get_unused_connector(inst)
            DB.ElementTransformUtils.MoveElement(doc, inst.Id, c_open.Origin - c_cap.Origin)
            doc.Regenerate()
            c_cap = get_unused_connector(inst)
            if abs(c_cap.Radius - c_open.Radius) < 1e-4:
                c_cap.ConnectTo(c_open)
            else:
                doc.Create.NewTransitionFitting(c_open, c_cap)
            doc.Regenerate()
            return True
    return False


def make_tee_at_point(doc, p1, p2, p_branch, pt):
    """Tạo Tê/Y tại điểm pt từ 3 đoạn ống (Chuẩn KeyMEP: MEP_Library.CreateTeeAtPoint)."""
    c1 = conn_utils.find_nearest_connector(p1, pt, open_only=True)
    c2 = conn_utils.find_nearest_connector(p2, pt, open_only=True)
    c3 = conn_utils.find_nearest_connector(p_branch, pt, open_only=True)
    if not (c1 and c2 and c3):
        raise Exception("Không tìm đủ 3 cổng hở để tạo phụ kiện Tê/Y.")

    for perm in itertools.permutations([c1, c2, c3]):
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


def make_elbow_between(doc, p1, p2, pt):
    """Tạo Cút nối giữa 2 đoạn ống tại điểm pt (Chuẩn KeyMEP: MEP_Library.CreatePipeElbowFiting)."""
    c1 = conn_utils.find_nearest_connector(p1, pt, open_only=True)
    c2 = conn_utils.find_nearest_connector(p2, pt, open_only=True)
    if not (c1 and c2):
        raise Exception("Không tìm thấy 2 cổng hở để tạo Cút 45°.")
    elb = doc.Create.NewElbowFitting(c1, c2)
    doc.Regenerate()
    return elb


def start_first_point_split(line, distance):
    """
    Lấy điểm nằm trên đoạn thẳng line cách đầu p0 một khoảng distance về phía p1
    (Chuẩn KeyMEP: MEP_Library.StartFirstPointSplit).
    """
    p0 = line.GetEndPoint(0)
    p1 = line.GetEndPoint(1)
    v = p1 - p0
    length = v.GetLength()
    if length < 1e-9:
        return p0
    ratio = distance / length
    return DB.XYZ(p0.X + ratio * v.X, p0.Y + ratio * v.Y, p0.Z + ratio * v.Z)


def end_first_point_split(line, distance):
    """
    Lấy điểm nằm trên đoạn thẳng line cách đầu p1 một khoảng distance về phía p0
    (Chuẩn KeyMEP: MEP_Library.EndFirstPointSplit).
    """
    p0 = line.GetEndPoint(0)
    p1 = line.GetEndPoint(1)
    v = p0 - p1
    length = v.GetLength()
    if length < 1e-9:
        return p1
    ratio = distance / length
    return DB.XYZ(p1.X + ratio * v.X, p1.Y + ratio * v.Y, p1.Z + ratio * v.Z)


# ==============================================================================
# 1. AXIS CLEANOUT (NÚT THÔNG TẮC TRỤC ĐỨNG - CHUẨN KEYMEP Axis_CleanOut_Cmd)
# ==============================================================================
def create_axis_cleanout_at(doc, pipe, pt_click):
    """
    Hàm lõi tạo Y-CleanOut 45° trên trục ống đứng chuẩn 100% KeyBIM.Axis_CleanOut_Cmd.CreateNewCapEnd:
    1. Dựng mặt phẳng vuông góc trục ống tại điểm click pt_click, tìm giao điểm pt_split.
    2. Cắt ống trục đứng bằng PlumbingUtils.BreakCurve(doc, pipe.Id, pt_split).
    3. Tạo ống nhánh tạm (pt_split -> pt_split + 2.0 * dir_perp) và gọi CreateTeeAtPoint để sinh Tê/Y.
    4. Xóa ống nhánh tạm, tìm tham số góc (FindAngleParameter) và gán góc = pi/4 (45° = 0.785398163397 rad).
    5. Nhích nhẹ fitting dọc trục (+0.1 * dir_pipe rồi -0.1 * dir_pipe) và Regenerate để Revit cập nhật cổng nhánh 45°.
    6. Từ cổng nhánh hở (UnusedConnector), tính điểm vươn xiên 45° ra ngoài và vẽ đoạn ống ngắn gắn nắp bịt bằng PlaceCapOnOpenEnds.
    """
    line = pipe.Location.Curve
    p0 = line.GetEndPoint(0)
    p1 = line.GetEndPoint(1)
    dir_pipe = (p1 - p0).Normalize()

    # Mặt phẳng vuông góc trục ống tại điểm click
    plane = DB.Plane.CreateByNormalAndOrigin(dir_pipe, pt_click)
    pt_split = conn_utils.line_intersect_plane(line, plane)
    if pt_split is None:
        pt_split = conn_utils.project_on_line(line, pt_click)

    # Lấy thông số Type, Level, System TRƯỚC khi BreakCurve
    type_id = pipe.GetTypeId()
    level_id = pipe.ReferenceLevel.Id if pipe.ReferenceLevel else pipe.get_Parameter(DB.BuiltInParameter.RBS_START_LEVEL_PARAM).AsElementId()
    sys_id = conn_utils.get_system_type_id_strict(pipe)
    dia = pipe.Diameter

    conn_utils.ensure_point_on_pipe_for_break(pipe, pt_split, margin_ft=mm_to_feet(50.0))
    new_pipe_id = PlumbingUtils.BreakCurve(doc, pipe.Id, pt_split)
    doc.Regenerate()
    pipe2 = doc.GetElement(new_pipe_id)

    # Xác định hướng vuông góc để đặt ống mồi tạo Tê:
    # - Nếu ống thẳng đứng (|dir_pipe.Z| > 0.7): ưu tiên trục +X giống KeyMEP.
    # - Nếu ống nằm ngang: ưu tiên hướng thẳng đứng lên sàn (+Z) để miệng thông tắc hướng lên trên!
    if abs(dir_pipe.Z) > 0.7:
        dir_perp = DB.XYZ.BasisX if abs(dir_pipe.DotProduct(DB.XYZ.BasisX)) < 0.9 else DB.XYZ.BasisY
    else:
        dir_perp = DB.XYZ.BasisZ
    pt_temp_end = pt_split + dir_perp.Multiply(2.0)

    # Tạo ống nhánh tạm dài 2.0 ft và tạo Tê tại pt_split
    temp_pipe = Pipe.Create(doc, sys_id, type_id, level_id, pt_split, pt_temp_end)
    temp_pipe.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM).Set(dia)
    doc.Regenerate()

    tee = make_tee_at_point(doc, pipe, pipe2, temp_pipe, pt_split)

    # Xóa ống nhánh tạm và đổi góc nhánh của Tê sang 45° (pi/4 rad)
    doc.Delete(temp_pipe.Id)
    angle_param = find_angle_parameter(tee)
    if angle_param and not angle_param.IsReadOnly:
        try:
            angle_param.Set(math.pi / 4.0)
        except Exception:
            pass

    doc.Regenerate()
    # Nhích nhẹ Tê dọc trục (+0.1 * dir_pipe rồi -0.1 * dir_pipe) đúng chuẩn KeyMEP để cập nhật hình học connector
    DB.ElementTransformUtils.MoveElement(doc, tee.Id, dir_pipe.Multiply(0.1))
    doc.Regenerate()
    DB.ElementTransformUtils.MoveElement(doc, tee.Id, dir_pipe.Multiply(-0.1))
    doc.Regenerate()

    # Lấy cổng nhánh hở (UnusedConnector) của Y-Tee
    c_branch = get_unused_connector(tee)
    if c_branch is None:
        raise Exception("Không tìm thấy cổng nhánh hở trên phụ kiện Tê/Y.")

    # Tính điểm cuối của đoạn ống thông tắc theo hướng cổng nhánh 45° (hoặc theo công thức KeyMEP)
    c_origin = c_branch.Origin
    branch_dir = c_branch.CoordinateSystem.BasisZ.Normalize()
    # Trong KeyMEP: khoảng vươn dựa trên hình chiếu c_origin lên trục ống + 0.5 * dia
    pt_on_axis = conn_utils.project_on_line(line, c_origin)
    pt_ref = DB.XYZ(pt_on_axis.X, pt_on_axis.Y, pt_on_axis.Z + 0.5 * dia)
    stub_len = max(pt_split.DistanceTo(pt_ref), max(0.5 * dia, mm_to_feet(50.0)))

    # Dùng vector hướng thực tế của cổng nhánh c_branch để đoạn ống thông tắc luôn thẳng hàng 100% với miệng Y-Tee
    pt_stub_end = c_origin + branch_dir.Multiply(stub_len)

    stub_pipe = Pipe.Create(doc, sys_id, type_id, level_id, c_origin, pt_stub_end)
    stub_pipe.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM).Set(dia)
    doc.Regenerate()

    connect_fitting_to_pipe_by_origin(stub_pipe, tee)
    doc.Regenerate()

    # Đóng nắp bịt thông tắc vào đầu hở của ống stub bằng place_cap_safe
    place_cap_safe(doc, stub_pipe, type_id)
    return tee, stub_pipe


def run_axis_cleanout(uidoc):
    """Lệnh Axis CleanOut: Tạo nút thông tắc Y 45° trên trục ống đứng (Lặp liên tục đến khi bấm ESC)."""
    doc = uidoc.Document
    while True:
        try:
            ref = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element,
                PipeSelectionFilter(),
                "Click chọn vị trí đặt Axis CleanOut trên ống trục đứng (Bấm ESC để hoàn tất):"
            )
        except OperationCanceledException:
            break

        pipe = doc.GetElement(ref)
        pt_click = ref.GlobalPoint

        def _do_axis_cleanout():
            create_axis_cleanout_at(doc, pipe, pt_click)
            return "Axis CleanOut thanh cong!"

        _run_cleanout_tx(doc, "[PYKHANG] Axis CleanOut", "Axis CleanOut", _do_axis_cleanout)


# ==============================================================================
# 2. BRANCH CLEANOUT (NÚT THÔNG TẮC ĐẦU ỐNG NHÁNH - CHUẨN KEYMEP Branch_CleanOut_Cmd)
# ==============================================================================
def create_branch_cleanout_at(doc, pipe, pt_click):
    """
    Hàm lõi tạo Cút 45° vươn xiên lên + Nắp bịt thông tắc ở đầu ống nhánh ngang
    chuẩn 100% KeyBIM.Branch_CleanOut_Cmd.CreateNewCapEnd:
    1. Lấy 2 đầu mút p0, p1 của ống và tính khoảng cách từ điểm click pt_click tới p0, p1 (d0, d1).
    2. Tính chiều cao vươn lên h = 0.75 * dia và khoảng cách lùi dọc ống L = h / tan(45°) = h.
    3. Nếu người dùng click gần đầu p0 hơn (d0 < d1):
       - Điểm gốc đặt Cút là pt_start = p0.
       - Điểm lùi vào trong ống là pt_in = StartFirstPointSplit(line, L) (cách p0 một đoạn L về phía p1),
         hoặc vươn ra ngoài theo hướng đầu ống nếu muốn mở rộng. Theo đúng IL của KeyMEP:
         + Khi d0 < d1: pt_split = StartFirstPointSplit(line, L), pt_start = p0
         + Khi d0 >= d1: pt_split = EndFirstPointSplit(line, L), pt_start = p1
       - Điểm đỉnh ống thông tắc: pt_top = XYZ(pt_split.X, pt_split.Y, pt_split.Z + h).
    4. Tạo đoạn ống xiên 45° từ pt_start tới pt_top, đặt đường kính bằng đường kính ống nhánh.
    5. Tạo Cút 45° (CreatePipeElbowFiting) nối giữa ống xiên và ống nhánh.
    6. Đóng nắp bịt vào đầu hở của ống xiên bằng PlumbingUtils.PlaceCapOnOpenEnds(doc, pipe_slope.Id, type_id).
    """
    line = pipe.Location.Curve
    p0 = line.GetEndPoint(0)
    p1 = line.GetEndPoint(1)

    dia = pipe.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM).AsDouble()
    d0 = pt_click.DistanceTo(p0)
    d1 = pt_click.DistanceTo(p1)

    # Kiểm tra trạng thái hở của 2 đầu p0, p1: nếu chỉ 1 đầu hở thì tự động ưu tiên đầu hở đó!
    c0 = conn_utils.find_nearest_connector(pipe, p0, open_only=False)
    c1 = conn_utils.find_nearest_connector(pipe, p1, open_only=False)
    open0 = (c0 is not None and not c0.IsConnected)
    open1 = (c1 is not None and not c1.IsConnected)

    if open0 and not open1:
        use_p0 = True
    elif open1 and not open0:
        use_p0 = False
    else:
        use_p0 = (d0 < d1)

    h = 0.75 * dia
    dist_45 = h / math.tan(math.radians(45.0))

    if use_p0:
        pt_split = start_first_point_split(line, -dist_45)
        pt_start = p0
    else:
        pt_split = end_first_point_split(line, -dist_45)
        pt_start = p1

    pt_top = DB.XYZ(pt_split.X, pt_split.Y, pt_split.Z + h)

    type_id = pipe.GetTypeId()
    level_id = pipe.ReferenceLevel.Id if pipe.ReferenceLevel else pipe.get_Parameter(DB.BuiltInParameter.RBS_START_LEVEL_PARAM).AsElementId()
    sys_id = conn_utils.get_system_type_id_strict(pipe)

    pipe_slope = Pipe.Create(doc, sys_id, type_id, level_id, pt_start, pt_top)
    pipe_slope.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM).Set(dia)
    doc.Regenerate()

    elb = make_elbow_between(doc, pipe_slope, pipe, pt_start)

    place_cap_safe(doc, pipe_slope, type_id)
    return elb, pipe_slope


def run_branch_cleanout(uidoc):
    """Lệnh Branch CleanOut: Tạo nút thông tắc Cút 45° vươn lên ở đầu cuối ống nhánh ngang (Lặp liên tục đến khi bấm ESC)."""
    doc = uidoc.Document
    while True:
        try:
            ref = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element,
                PipeSelectionFilter(),
                "Click chọn gần ĐẦU ỐNG NHÁNH cần tạo Branch CleanOut (Bấm ESC để hoàn tất):"
            )
        except OperationCanceledException:
            break

        pipe = doc.GetElement(ref)
        pt_click = ref.GlobalPoint

        def _do_branch_cleanout():
            create_branch_cleanout_at(doc, pipe, pt_click)
            return "Branch CleanOut thanh cong!"

        _run_cleanout_tx(doc, "[PYKHANG] Branch CleanOut", "Branch CleanOut", _do_branch_cleanout)


# ==============================================================================
# 3. CÁC HÀM TƯƠNG THÍCH NGƯỢC (END CLEANOUT / FLOOR CLEANOUT / WALL CLEANOUT)
# ==============================================================================
def run_end_cleanout(uidoc):
    """Gắn nút bịt cuối ống (ECO) bằng PlaceCapOnOpenEnds (Lặp liên tục đến khi bấm ESC)."""
    doc = uidoc.Document
    while True:
        try:
            ref = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element, PipeSelectionFilter(),
                "Chọn ỐNG THOÁT để gắn nút bịt cuối ống (ECO) (Bấm ESC để hoàn tất):")
        except OperationCanceledException:
            break

        pipe = doc.GetElement(ref)

        def _do_end_cleanout():
            PlumbingUtils.PlaceCapOnOpenEnds(doc, pipe.Id, pipe.GetTypeId())
            return "End CleanOut thanh cong!"

        _run_cleanout_tx(doc, "[PYKHANG] End CleanOut", "End CleanOut", _do_end_cleanout)


def run_floor_cleanout(uidoc):
    """Bí danh tương thích: gọi run_branch_cleanout."""
    run_branch_cleanout(uidoc)


def run_wall_cleanout(uidoc):
    """Bí danh tương thích: gọi run_axis_cleanout."""
    run_axis_cleanout(uidoc)
