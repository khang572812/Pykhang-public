# -*- coding: utf-8 -*-
"""
Module Động cơ Kết nối Nhánh Độc Lập (Native Branch Runner) cho Pykhang.extension:
Hỗ trợ đầy đủ Pre-Selection (chọn trước 2 ống) lẫn Interactive Pick (chọn tuần tự).
Không phụ thuộc addin thứ 3, hoàn toàn tự chủ hình học 3D Revit API.
- 1Y 45°: Nối trực tiếp ống nhánh xiên 45° vào ống chính trên cùng mặt bằng.
- 1 Tee 90°: Nối trực tiếp ống nhánh vuông góc 90° vào ống chính trên cùng mặt bằng.
- 1Y + 1E Type 1: Nối ống nhánh song song vào ống chính (1 Wye 45° + 1 Co 45° cùng cao độ).
- 1Y + 1E Type 2: Nối ống nhánh vuông góc vào ống chính (1 Wye 45° + 1 Co 45° cùng cao độ).
- 1Y + 2E Type 1: Nối ống nhánh vuông góc cao hơn (1 Wye phẳng + 2 Co 45° không gian 3D).
- 1Y + 2E Type 2: Nối ống nhánh vuông góc cao hơn (1 Wye xoay ngửa 45° + 2 Co 45°).
- 1Y + 3E Type 1: Nối ống nhánh vuông góc cao hơn (1 Wye ngửa đứng 90° + 1 Co đứng 45° + 2 Co ngang 45°).
- 1Y + 3E Type 2: Nối ống nhánh vuông góc cao hơn (1 Wye phẳng + Co 45° bẻ đáy + S-curve đứng).
"""

import math
import itertools
from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.DB.Plumbing import Pipe, PlumbingUtils
from Autodesk.Revit.DB.Structure import StructuralType
from System.Collections.Generic import List
import conn_utils
import failure_log
from unit_converter import mm_to_feet, feet_to_mm

logger = script.get_logger()


class PipeSelectionFilter(UI.Selection.ISelectionFilter):
    def AllowElement(self, elem):
        return isinstance(elem, Pipe)

    def AllowReference(self, ref, pos):
        return True


# Shared recorder: deletes warnings, keeps error text + ids, rolls back on errors.
WarningSwallower = failure_log.FailureRecorder


def _run_branch_tx(doc, group_name, tx_name, action_fn, alert_title=None):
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


def _create_tee_with_subtx(doc, c1, c2, c3, err_msg=None):
    for p_conns in itertools.permutations([c1, c2, c3]):
        st = DB.SubTransaction(doc)
        try:
            start_status = st.Start()
            if (
                hasattr(DB, "TransactionStatus")
                and start_status is not None
                and start_status != DB.TransactionStatus.Started
            ):
                continue
            tee = doc.Create.NewTeeFitting(p_conns[0], p_conns[1], p_conns[2])
            if tee:
                if hasattr(doc, "Regenerate"):
                    doc.Regenerate()
                conn_utils.verify_fitting_and_connectors(tee, p_conns, label="Tê/Wye nhánh")
                commit_status = st.Commit()
                if (
                    not hasattr(DB, "TransactionStatus")
                    or commit_status is None
                    or commit_status == DB.TransactionStatus.Committed
                ):
                    conn_utils.verify_fitting_and_connectors(tee, (c1, c2, c3), label="Tê/Wye nhánh")
                    return tee
        except Exception:
            pass
        if conn_utils.is_tx_started(st, db_mod=DB):
            try:
                st.RollBack()
            except Exception:
                pass
    raise RuntimeError(err_msg or "Không thể tạo và kết nối kín Tê với các cổng hiện tại.")


def _create_verified_elbow(doc, c1, c2, label="Co 45° nhánh"):
    """Tạo Elbow Fitting và hậu kiểm đối tượng hợp lệ + 2 cổng đã kết nối kín."""
    if c1 is None or c2 is None:
        raise RuntimeError("{}: không tìm đủ 2 cổng kết nối để tạo Co.".format(label))
    el = doc.Create.NewElbowFitting(c1, c2)
    if hasattr(doc, "Regenerate"):
        doc.Regenerate()
    return conn_utils.verify_fitting_and_connectors(el, (c1, c2), label=label)


def _connect_and_verify(doc, c_from, c_to, label="Kết nối ống vào Tê Y"):
    """Nối trực tiếp 2 connector và hậu kiểm cả hai đều đã kết nối với nhau."""
    if c_from is None or c_to is None:
        raise RuntimeError("{}: thiếu đầu nối hợp lệ.".format(label))
    already_pair = hasattr(c_from, "IsConnectedTo") and c_from.IsConnectedTo(c_to)
    if not already_pair:
        if not getattr(c_from, "IsConnected", False):
            c_from.ConnectTo(c_to)
            if hasattr(doc, "Regenerate"):
                doc.Regenerate()
    conn_utils.verify_elements_connected(connectors=(c_from, c_to), label=label)
    if hasattr(c_from, "IsConnectedTo") and not c_from.IsConnectedTo(c_to):
        raise RuntimeError("{}: hai đầu nối chưa gắn kết với nhau.".format(label))
    return True


def get_pipe_line(pipe):
    curve = pipe.Location.Curve
    if isinstance(curve, DB.Line):
        return curve
    return DB.Line.CreateBound(curve.GetEndPoint(0), curve.GetEndPoint(1))


def get_open_c_nearest(elem, pt):
    """Tìm connector chưa kết nối (open) của đối tượng gần điểm pt nhất."""
    if not hasattr(elem, "ConnectorManager") or not elem.ConnectorManager:
        if hasattr(elem, "MEPModel") and elem.MEPModel and elem.MEPModel.ConnectorManager:
            cm = elem.MEPModel.ConnectorManager
        else:
            return None
    else:
        cm = elem.ConnectorManager

    open_conns = [c for c in cm.Connectors if not c.IsConnected]
    if open_conns:
        return min(open_conns, key=lambda c: c.Origin.DistanceTo(pt))
    all_conns = list(cm.Connectors)
    return min(all_conns, key=lambda c: c.Origin.DistanceTo(pt)) if all_conns else None


def get_conn(p, pt, tol=0.1):
    return get_open_c_nearest(p, pt)


def get_two_pipes(uidoc, branch_prompt="Bước 1: Chọn ỐNG NHÁNH:", main_prompt="Bước 2: Chọn ỐNG CHÍNH:"):
    """
    Lấy cặp ống để xử lý bằng Interactive Pick (PickObject tuần tự):
    - Bước 1: Click chọn ỐNG NHÁNH.
    - Bước 2: Click chọn ỐNG CHÍNH.
    (Đã loại bỏ Pre-selection để đảm bảo xác định đúng ống chính/ống nhánh khi 2 ống cùng kích thước hoặc cùng cao độ).
    """
    doc = uidoc.Document
    try:
        ref_branch = uidoc.Selection.PickObject(UI.Selection.ObjectType.Element, PipeSelectionFilter(), branch_prompt)
        ref_main = uidoc.Selection.PickObject(UI.Selection.ObjectType.Element, PipeSelectionFilter(), main_prompt)
    except OperationCanceledException:
        return None, None

    pipe_branch = doc.GetElement(ref_branch)
    pipe_main = doc.GetElement(ref_main)
    return pipe_branch, pipe_main


def get_wye_symbol(doc, pipe=None):
    """Tìm FamilySymbol Wye 45° chuẩn từ Routing Preferences hoặc Document."""
    # Ưu tiên 1: Lấy từ RoutingPreferenceManager của chính loại ống đang vẽ
    if pipe:
        try:
            pref = pipe.PipeType.RoutingPreferenceManager
            rule_count = pref.GetNumberOfRules(DB.RoutingPreferenceRuleGroupType.Junctions)
            for i in range(rule_count):
                rule = pref.GetRule(DB.RoutingPreferenceRuleGroupType.Junctions, i)
                part = doc.GetElement(rule.MEPPartId)
                if part and isinstance(part, DB.FamilySymbol):
                    fname = (part.FamilyName or "").lower()
                    if "wye" in fname or "tee" in fname or "y" in fname:
                        if not part.IsActive:
                            part.Activate()
                        return part
        except Exception as ex:
            logger.debug("RPM Junction lookup: {}".format(ex))

    # Ưu tiên 2: Quét các FamilySymbol PipeFitting trong dự án
    for sym in DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_PipeFitting).OfClass(DB.FamilySymbol):
        fname = sym.FamilyName.lower()
        if "tienphong tee" in fname or "wye" in fname:
            if not sym.IsActive:
                sym.Activate()
            return sym

    # Ưu tiên 3: Bất kỳ Tee/Wye symbol nào
    for sym in DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_PipeFitting).OfClass(DB.FamilySymbol):
        fname = sym.FamilyName.lower()
        if "tee" in fname:
            if not sym.IsActive:
                sym.Activate()
            return sym

    return None


def get_elbow_symbol(doc, pipe=None):
    """Tìm FamilySymbol Co 45°/90° chuẩn từ Routing Preferences hoặc Document."""
    if pipe:
        try:
            pref = pipe.PipeType.RoutingPreferenceManager
            rule_count = pref.GetNumberOfRules(DB.RoutingPreferenceRuleGroupType.Elbows)
            if rule_count > 0:
                rule = pref.GetRule(DB.RoutingPreferenceRuleGroupType.Elbows, 0)
                part = doc.GetElement(rule.MEPPartId)
                if part and isinstance(part, DB.FamilySymbol):
                    if not part.IsActive:
                        part.Activate()
                    return part
        except Exception:
            pass

    for sym in DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_PipeFitting).OfClass(DB.FamilySymbol):
        fname = sym.FamilyName.lower()
        if "elbow" in fname or "co" in fname:
            if not sym.IsActive:
                sym.Activate()
            return sym

    return None


def set_wye_dimensions(wye, d_main, d_branch):
    """Gán kích thước cho Family Tê Y đảm bảo đúng 100% đường kính ống chính và ống nhánh."""
    # 1. Hỗ trợ Family Tien Phong (uPVC TienPhong Tee, etc.)
    p1 = wye.LookupParameter("DSC_NominalDiameter1")
    p2 = wye.LookupParameter("DSC_NominalDiameter2")
    if p1 and not p1.IsReadOnly:
        p1.Set(d_main)
    if p2 and not p2.IsReadOnly:
        p2.Set(d_branch)

    # 2. Hỗ trợ Family uPVC Wye Reducing (Nominal Radius 1, 2, 3)
    for r_main in ["Nominal Radius 1", "Nominal Radius 2", "Main Radius"]:
        p = wye.LookupParameter(r_main)
        if p and not p.IsReadOnly:
            p.Set(d_main * 0.5)
    for r_br in ["Nominal Radius 3", "Branch Radius"]:
        p = wye.LookupParameter(r_br)
        if p and not p.IsReadOnly:
            p.Set(d_branch * 0.5)

    # 3. Hỗ trợ các Family có Nominal Diameter
    for d_m in ["Nominal Diameter 1", "Nominal Diameter 2", "Main Diameter"]:
        p = wye.LookupParameter(d_m)
        if p and not p.IsReadOnly:
            p.Set(d_main)
    for d_b in ["Nominal Diameter 3", "Branch Diameter"]:
        p = wye.LookupParameter(d_b)
        if p and not p.IsReadOnly:
            p.Set(d_branch)


def get_wye_connectors(wye):
    """
    Phân loại các connector của Tê Y:
    - c_branch: cổng nhánh (góc 45°)
    - c_run1, c_run2: hai cổng trên đường ống chính (thẳng hàng ngược hướng nhau)
    """
    conns = list(wye.MEPModel.ConnectorManager.Connectors)
    best_pair = None
    min_dot = 0.0
    for i in range(len(conns)):
        for j in range(i + 1, len(conns)):
            d1 = conns[i].CoordinateSystem.BasisZ.Normalize()
            d2 = conns[j].CoordinateSystem.BasisZ.Normalize()
            dot = d1.DotProduct(d2)
            if dot < min_dot:
                min_dot = dot
                best_pair = (conns[i], conns[j])

    if best_pair and min_dot < -0.8:
        c_run1, c_run2 = best_pair
        c_branch = [c for c in conns if c.Id != c_run1.Id and c.Id != c_run2.Id][0]
        return c_branch, c_run1, c_run2
    return conns[0], conns[1], conns[2]


def place_and_orient_wye(doc, p_ref, u_m, v_side, wye_sym, d_main, d_branch, roll_up=False, roll_angle=None):
    """
    Đặt và xoay Family Wye 45°:
    - Trục chính xuôi theo u_m.
    - Miệng nhánh 45° quay về hướng v_side (nếu phẳng), ngửa đứng 90° (nếu roll_up=True), hoặc cuốn góc roll_angle (nếu truyền roll_angle).
    - Tự động gán kích thước d_main và d_branch.
    Trả về (wye, c_branch, c_run_start, c_run_end).
    """
    if not wye_sym.IsActive:
        wye_sym.Activate()
        doc.Regenerate()

    wye = doc.Create.NewFamilyInstance(p_ref, wye_sym, StructuralType.NonStructural)
    set_wye_dimensions(wye, d_main, d_branch)
    doc.Regenerate()

    # 1. Xoay theo trục Z để trục chính trùng u_m
    c_branch, c_run1, c_run2 = get_wye_connectors(wye)
    run_dir = c_run1.CoordinateSystem.BasisZ.Normalize()
    if run_dir.DotProduct(DB.XYZ(1, 0, 0)) < 0:
        run_dir = c_run2.CoordinateSystem.BasisZ.Normalize()
    angle_m = math.atan2(u_m.Y, u_m.X) - math.atan2(run_dir.Y, run_dir.X)
    if abs(angle_m) > 1e-4:
        axis_z = DB.Line.CreateBound(p_ref, p_ref + DB.XYZ(0, 0, 1))
        DB.ElementTransformUtils.RotateElement(doc, wye.Id, axis_z, angle_m)
        doc.Regenerate()

    # 2. Xử lý hướng cổng nhánh
    c_branch, c_run1, c_run2 = get_wye_connectors(wye)
    axis_m = DB.Line.CreateBound(p_ref, p_ref + u_m)

    if roll_angle is not None:
        # Đảm bảo cổng nhánh hướng về phía v_side trên mặt phẳng trước khi cuốn
        dir_br = c_branch.CoordinateSystem.BasisZ.Normalize()
        if dir_br.DotProduct(v_side) < 0:
            norm_plane = u_m.CrossProduct(DB.XYZ(0, 0, 1)).Normalize()
            plane = DB.Plane.CreateByNormalAndOrigin(norm_plane, p_ref)
            ids = List[DB.ElementId]()
            ids.Add(wye.Id)
            DB.ElementTransformUtils.MirrorElements(doc, ids, plane, False)
            doc.Regenerate()
            c_branch, c_run1, c_run2 = get_wye_connectors(wye)

        # Cuốn quanh trục ống chính u_m một góc roll_angle (ví dụ pi/4 cho 45 độ)
        DB.ElementTransformUtils.RotateElement(doc, wye.Id, axis_m, roll_angle)
        doc.Regenerate()
        c_branch, c_run1, c_run2 = get_wye_connectors(wye)
        if c_branch.CoordinateSystem.BasisZ.Z < 0:
            DB.ElementTransformUtils.RotateElement(doc, wye.Id, axis_m, -2.0 * roll_angle)
            doc.Regenerate()
            c_branch, c_run1, c_run2 = get_wye_connectors(wye)
    elif roll_up:
        # Ngửa đứng 90 độ lên trong mặt phẳng XZ dọc theo u_m
        DB.ElementTransformUtils.RotateElement(doc, wye.Id, axis_m, math.pi / 2.0)
        doc.Regenerate()
        c_branch, c_run1, c_run2 = get_wye_connectors(wye)
        if c_branch.CoordinateSystem.BasisZ.Z < 0:
            DB.ElementTransformUtils.RotateElement(doc, wye.Id, axis_m, math.pi)
            doc.Regenerate()
            c_branch, c_run1, c_run2 = get_wye_connectors(wye)
    else:
        # Nằm ngang, kiểm tra có hướng về v_side không
        dir_br = c_branch.CoordinateSystem.BasisZ.Normalize()
        if dir_br.DotProduct(v_side) < 0:
            norm_plane = u_m.CrossProduct(DB.XYZ(0, 0, 1)).Normalize()
            plane = DB.Plane.CreateByNormalAndOrigin(norm_plane, p_ref)
            ids = List[DB.ElementId]()
            ids.Add(wye.Id)
            DB.ElementTransformUtils.MirrorElements(doc, ids, plane, False)
            doc.Regenerate()
            c_branch, c_run1, c_run2 = get_wye_connectors(wye)

    d1 = c_run1.CoordinateSystem.BasisZ.Normalize()
    if d1.DotProduct(u_m) < 0:
        c_run_start, c_run_end = c_run1, c_run2
    else:
        c_run_start, c_run_end = c_run2, c_run1

    return wye, c_branch, c_run_start, c_run_end


def get_main_flow_direction(doc, pipe_main):
    """
    Xác định hướng vector dòng chảy u_m chuẩn dọc theo trục ống chính:
    1. Ưu tiên kiểm tra độ dốc (dòng chảy tự chảy luôn dốc xuống: downhill).
    2. Ưu tiên kiểm tra các Tê Y/phụ kiện hiện hữu trên cùng tuyến ống (đồng bộ hướng với các Tê Y đã có).
    3. Mặc định theo trục tọa độ dương (+X hoặc +Y).
    """
    c_m = pipe_main.Location.Curve
    p0, p1 = c_m.GetEndPoint(0), c_m.GetEndPoint(1)
    dir_axis = (p1 - p0).Normalize()

    # 1. Kiểm tra độ dốc nếu ống có dốc (chênh cao độ > 0.5mm trên cả đoạn)
    dz = p1.Z - p0.Z
    if abs(dz) > (0.5 / 304.8):
        return dir_axis if dz < 0 else dir_axis.Negate()

    # 2. Kiểm tra các phụ kiện Wye hiện hữu kết nối vào pipe_main hoặc lân cận
    for c in pipe_main.ConnectorManager.Connectors:
        if c.IsConnected:
            for r in c.AllRefs:
                owner = r.Owner
                if owner and owner.Id != pipe_main.Id:
                    if hasattr(owner, "MEPModel") and owner.MEPModel:
                        c_conns = list(owner.MEPModel.ConnectorManager.Connectors)
                        for conn in c_conns:
                            conn_dir = conn.CoordinateSystem.BasisZ.Normalize()
                            dot = conn_dir.DotProduct(dir_axis)
                            if 0.3 < abs(dot) < 0.9:
                                return dir_axis if dot > 0 else dir_axis.Negate()

    # 3. Quét các Tê Y lân cận nằm trên cùng trục đường ống
    line_axis = DB.Line.CreateUnbound(p0, dir_axis)
    for f in DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_PipeFitting).WhereElementIsNotElementType():
        if hasattr(f.Location, "Point"):
            pt = f.Location.Point
            if line_axis.Distance(pt) < mm_to_feet(50):
                if hasattr(f, "MEPModel") and f.MEPModel:
                    for conn in f.MEPModel.ConnectorManager.Connectors:
                        conn_dir = conn.CoordinateSystem.BasisZ.Normalize()
                        dot = conn_dir.DotProduct(dir_axis)
                        if 0.3 < abs(dot) < 0.9:
                            return dir_axis if dot > 0 else dir_axis.Negate()

    # 4. Mặc định theo chiều tọa độ dương (+X hoặc +Y)
    if abs(dir_axis.X) > 0.5:
        return dir_axis if dir_axis.X > 0 else dir_axis.Negate()
    elif abs(dir_axis.Y) > 0.5:
        return dir_axis if dir_axis.Y > 0 else dir_axis.Negate()

    return dir_axis


def trim_branch_pipe(pipe_branch, bp_near, P_target):
    """
    Rút ngắn pipe_branch tới điểm P_target.
    Bảo toàn 100% hướng vector ban đầu của pipe_branch, không bao giờ bị đảo chiều (flip 180°).
    """
    c_b = pipe_branch.Location.Curve
    bp0 = c_b.GetEndPoint(0)
    bp1 = c_b.GetEndPoint(1)
    orig_dir = (bp1 - bp0).Normalize()

    if bp0.DistanceTo(bp_near) < bp1.DistanceTo(bp_near):
        new_dir = (bp1 - P_target).Normalize()
        if new_dir.DotProduct(orig_dir) < 0.5:
            raise Exception("Ống nhánh quá ngắn so với cụm Co nối (vị trí Co vượt quá đầu xa của ống nhánh).")
        pipe_branch.Location.Curve = DB.Line.CreateBound(P_target, bp1)
    else:
        new_dir = (P_target - bp0).Normalize()
        if new_dir.DotProduct(orig_dir) < 0.5:
            raise Exception("Ống nhánh quá ngắn so với cụm Co nối (vị trí Co vượt quá đầu xa của ống nhánh).")
        pipe_branch.Location.Curve = DB.Line.CreateBound(bp0, P_target)
    pipe_branch.Document.Regenerate()


def find_pipe_at_point(doc, pipe_main, pt_target):
    """Tìm đoạn ống chính chứa điểm pt_target (ngay cả khi pt_target nằm ở đoạn nối tiếp)."""
    c_m = pipe_main.Location.Curve
    pt_proj = c_m.Project(pt_target)
    if pt_proj and pt_proj.XYZPoint.DistanceTo(pt_target) < mm_to_feet(20):
        p0, p1 = c_m.GetEndPoint(0), c_m.GetEndPoint(1)
        L = c_m.Length
        d_p0 = (pt_proj.XYZPoint - p0).DotProduct((p1 - p0).Normalize())
        if mm_to_feet(30) <= d_p0 <= (L - mm_to_feet(30)):
            return pipe_main, pt_proj.XYZPoint

    # Quét các ống nối tiếp với pipe_main trên cùng tuyến
    line_axis = DB.Line.CreateUnbound(c_m.GetEndPoint(0), (c_m.GetEndPoint(1) - c_m.GetEndPoint(0)).Normalize())
    for p in DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_PipeCurves).WhereElementIsNotElementType():
        if isinstance(p, Pipe):
            c_p = p.Location.Curve
            if line_axis.Distance(c_p.GetEndPoint(0)) < mm_to_feet(20) and line_axis.Distance(c_p.GetEndPoint(1)) < mm_to_feet(20):
                proj = c_p.Project(pt_target)
                if proj and proj.XYZPoint.DistanceTo(pt_target) < mm_to_feet(20):
                    ep0, ep1 = c_p.GetEndPoint(0), c_p.GetEndPoint(1)
                    L_p = c_p.Length
                    d_ep0 = (proj.XYZPoint - ep0).DotProduct((ep1 - ep0).Normalize())
                    if mm_to_feet(30) <= d_ep0 <= (L_p - mm_to_feet(30)):
                        return p, proj.XYZPoint

    return pipe_main, (c_m.Project(pt_target).XYZPoint if c_m.Project(pt_target) else pt_target)


def split_and_connect_main_pipe(doc, pipe_main, c_rs, c_re, u_m=None, *args, **kwargs):
    """
    Chia pipe_main qua 2 cổng Run của Tê Y (c_rs, c_re) bằng Revit API PlumbingUtils.BreakCurve:
    - 100% bảo toàn các mối nối fittings hiện hữu ở cả 2 đầu xa của ống chính.
    - 100% bảo toàn vector chiều dòng chảy ban đầu, tuyệt đối không bao giờ bị đảo chiều (flip 180°).
    - Tự động co ngắn cổng trong về đúng vị trí cổng Run của Tê Y và khóa chặt kết nối.
    - An toàn tuyệt đối, triệt tiêu hoàn toàn lỗi 'The duct/pipe has been modified to be in the opposite direction'.
    """
    if not isinstance(u_m, DB.XYZ):
        u_m = get_main_flow_direction(doc, pipe_main)

    pt_break = (c_rs.Origin + c_re.Origin) * 0.5
    pipe_target, pt_proj = find_pipe_at_point(doc, pipe_main, pt_break)

    # Xác định cổng nào là c_run_start (ngược hướng u_m) và c_run_end (xuôi hướng u_m)
    if c_rs.CoordinateSystem.BasisZ.DotProduct(u_m) < 0:
        c_run_start, c_run_end = c_rs, c_re
    else:
        c_run_start, c_run_end = c_re, c_rs

    # BreakCurve tại pt_proj
    new_pipe_id = PlumbingUtils.BreakCurve(doc, pipe_target.Id, pt_proj)
    if new_pipe_id == DB.ElementId.InvalidElementId:
        raise Exception("Không thể cắt ống chính tại vị trí Tê Y. Vui lòng chọn đoạn ống chính dài hơn.")

    doc.Regenerate()
    p_orig = pipe_target
    p_new = doc.GetElement(new_pipe_id)
    if p_new is None:
        raise RuntimeError("Không tìm thấy đoạn ống chính sau khi cắt.")

    p_downstream = None
    for p_seg in [p_orig, p_new]:
        c_curve = p_seg.Location.Curve
        ep0 = c_curve.GetEndPoint(0)
        ep1 = c_curve.GetEndPoint(1)
        d0 = ep0.DistanceTo(pt_proj)
        d1 = ep1.DistanceTo(pt_proj)

        if d0 < d1:
            ep_inner, ep_outer = ep0, ep1
            is_upstream = (ep_outer - pt_proj).DotProduct(u_m) < 0
            target_conn = c_run_start if is_upstream else c_run_end
            p_seg.Location.Curve = DB.Line.CreateBound(target_conn.Origin, ep_outer)
            if not is_upstream:
                p_downstream = p_seg
        else:
            ep_inner, ep_outer = ep1, ep0
            is_upstream = (ep_outer - pt_proj).DotProduct(u_m) < 0
            target_conn = c_run_start if is_upstream else c_run_end
            p_seg.Location.Curve = DB.Line.CreateBound(ep_outer, target_conn.Origin)
            if not is_upstream:
                p_downstream = p_seg

        doc.Regenerate()
        open_conns = [c for c in p_seg.ConnectorManager.Connectors if not c.IsConnected]
        if not open_conns:
            raise RuntimeError("Không tìm thấy cổng hở trên đoạn ống chính sau khi cắt để nối vào Tê Y.")
        nearest_c = min(open_conns, key=lambda c: c.Origin.DistanceTo(target_conn.Origin))
        _connect_and_verify(doc, nearest_c, target_conn, label="Kết nối ống chính vào Tê Y")

    doc.Regenerate()
    conn_utils.verify_elements_connected(
        elements=(p_orig, p_new),
        connectors=(c_run_start, c_run_end),
        label="Kết nối ống chính qua Tê Y",
    )
    return p_downstream if p_downstream else p_new


# ==============================================================================
# 1. 1Y 45° (CÙNG CAO ĐỘ)
# ==============================================================================
def run_connect_1y45(uidoc):
    """Nối ống nhánh xiên 45° vào ống chính bằng 1 Tê Y 45° trên cùng mặt bằng (Lặp liên tục đến khi bấm ESC)."""
    doc = uidoc.Document
    while True:
        pipe_branch, pipe_main = get_two_pipes(
            uidoc,
            "Bước 1: Chọn ỐNG NHÁNH XIÊN 45° (Bấm ESC để hoàn tất):",
            "Bước 2: Chọn ỐNG CHÍNH (Bấm ESC để hoàn tất):"
        )
        if not (pipe_branch and pipe_main):
            break

        if pipe_branch.Id == pipe_main.Id:
            forms.alert("Vui lòng chọn 2 ống khác nhau.", title="Connect 1Y 45°")
            continue

        line_b = get_pipe_line(pipe_branch)
        line_m = get_pipe_line(pipe_main)

        p1 = line_m.GetEndPoint(0)
        v1 = (line_m.GetEndPoint(1) - p1).Normalize()
        p2 = line_b.GetEndPoint(0)
        v2 = (line_b.GetEndPoint(1) - p2).Normalize()

        cross = v1.X * v2.Y - v1.Y * v2.X
        if abs(cross) < 1e-4:
            forms.alert("Hai ống song song, không thể tạo Tê Y.", title="Connect 1Y 45°")
            continue

        t1 = ((p2.X - p1.X) * v2.Y - (p2.Y - p1.Y) * v2.X) / cross
        pt_xy = DB.XYZ(p1.X + t1 * v1.X, p1.Y + t1 * v1.Y, 0)

        ratio = (pt_xy - DB.XYZ(p1.X, p1.Y, 0)).DotProduct(DB.XYZ(v1.X, v1.Y, 0)) / DB.XYZ(line_m.GetEndPoint(1).X - p1.X, line_m.GetEndPoint(1).Y - p1.Y, 0).GetLength()
        z_main = p1.Z + ratio * (line_m.GetEndPoint(1).Z - p1.Z)
        pt_tee = DB.XYZ(pt_xy.X, pt_xy.Y, z_main)

        def _do_1y45():
            conn_utils.extend_pipe(pipe_branch, pt_tee)
            conn_utils.ensure_point_on_pipe_for_break(pipe_main, pt_tee, margin_ft=mm_to_feet(50.0))

            m_new_id = PlumbingUtils.BreakCurve(doc, pipe_main.Id, pt_tee)
            if m_new_id is None or m_new_id == DB.ElementId.InvalidElementId:
                raise RuntimeError("Không thể cắt ống chính để đặt Tê Y 45°.")
            doc.Regenerate()
            pipe_m2 = doc.GetElement(m_new_id)
            if pipe_m2 is None:
                raise RuntimeError("Không tìm thấy đoạn ống chính sau khi cắt.")

            c1 = get_open_c_nearest(pipe_main, pt_tee)
            c2 = get_open_c_nearest(pipe_m2, pt_tee)
            c3 = get_open_c_nearest(pipe_branch, pt_tee)
            if not (c1 and c2 and c3):
                raise Exception("Không tìm đủ cổng kết nối để đặt Tê.")

            tee = _create_tee_with_subtx(
                doc, c1, c2, c3, err_msg="Không thể tạo Tê/Wye nối với các cổng hiện tại."
            )
            return "Connect 1Y 45 thanh cong! Tee Id={}".format(tee.Id.Value)

        _run_branch_tx(doc, "[PYKHANG] Connect 1Y 45°", "Connect 1Y 45°", _do_1y45)


# ==============================================================================
# 2. 1 TEE 90° (CÙNG CAO ĐỘ)
# ==============================================================================
def run_connect_1tee90(uidoc):
    """Nối ống nhánh vuông góc 90° vào ống chính bằng 1 Tê 90° trên cùng mặt bằng (Lặp liên tục đến khi bấm ESC)."""
    doc = uidoc.Document
    while True:
        pipe_branch, pipe_main = get_two_pipes(
            uidoc,
            "Bước 1: Chọn ỐNG NHÁNH VUÔNG GÓC 90° (Bấm ESC để hoàn tất):",
            "Bước 2: Chọn ỐNG CHÍNH (Bấm ESC để hoàn tất):"
        )
        if not (pipe_branch and pipe_main):
            break

        if pipe_branch.Id == pipe_main.Id:
            forms.alert("Vui lòng chọn 2 ống khác nhau.", title="Connect 1 Tee 90°")
            continue

        line_b = get_pipe_line(pipe_branch)
        line_m = get_pipe_line(pipe_main)

        p0_b = line_b.GetEndPoint(0)
        p1_b = line_b.GetEndPoint(1)
        near_pt = p0_b if line_m.Distance(p0_b) < line_m.Distance(p1_b) else p1_b
        pt_proj = conn_utils.project_on_line(line_m, near_pt)

        def _do_1tee90():
            conn_utils.extend_pipe(pipe_branch, pt_proj)
            conn_utils.ensure_point_on_pipe_for_break(pipe_main, pt_proj, margin_ft=mm_to_feet(50.0))

            m_new_id = PlumbingUtils.BreakCurve(doc, pipe_main.Id, pt_proj)
            if m_new_id is None or m_new_id == DB.ElementId.InvalidElementId:
                raise RuntimeError("Không thể cắt ống chính để đặt Tê 90°.")
            doc.Regenerate()
            pipe_m2 = doc.GetElement(m_new_id)
            if pipe_m2 is None:
                raise RuntimeError("Không tìm thấy đoạn ống chính sau khi cắt.")

            c1 = get_open_c_nearest(pipe_main, pt_proj)
            c2 = get_open_c_nearest(pipe_m2, pt_proj)
            c3 = get_open_c_nearest(pipe_branch, pt_proj)
            if not (c1 and c2 and c3):
                raise Exception("Không tìm đủ cổng kết nối để đặt Tê.")

            tee = _create_tee_with_subtx(
                doc, c1, c2, c3, err_msg="Không thể tạo Tê nối với các cổng hiện tại."
            )
            return "Connect 1 Tee 90 thanh cong! Tee Id={}".format(tee.Id.Value)

        _run_branch_tx(doc, "[PYKHANG] Connect 1 Tee 90°", "Connect 1 Tee 90°", _do_1tee90)


# ==============================================================================
# 3. 1Y + 1E TYPE 1 (ỐNG NHÁNH SONG SONG - CÙNG CAO ĐỘ)
# ==============================================================================
def run_connect_1y1e_type1(uidoc):
    """Nối ống nhánh SONG SONG vào ống chính (1 Wye 45° + 1 Co 45° cùng mặt bằng) (Lặp liên tục đến khi bấm ESC)."""
    doc = uidoc.Document
    while True:
        pipe_branch, pipe_main = get_two_pipes(
            uidoc,
            "Bước 1: Chọn ỐNG NHÁNH SONG SONG (Bấm ESC để hoàn tất):",
            "Bước 2: Chọn ỐNG CHÍNH (Bấm ESC để hoàn tất):"
        )
        if not (pipe_branch and pipe_main):
            break

        if pipe_branch.Id == pipe_main.Id:
            forms.alert("Vui lòng chọn 2 ống khác nhau.", title="Connect 1Y + 1E Type 1")
            continue

        c_m = pipe_main.Location.Curve
        c_b = pipe_branch.Location.Curve
        mp0, mp1 = c_m.GetEndPoint(0), c_m.GetEndPoint(1)
        bp0, bp1 = c_b.GetEndPoint(0), c_b.GetEndPoint(1)

        u_m = get_main_flow_direction(doc, pipe_main)
        bp_near = bp0 if c_m.Distance(bp0) < c_m.Distance(bp1) else bp1
        bp_far = bp1 if bp_near == bp0 else bp0

        p_proj = mp0 + u_m.Multiply((bp_near - mp0).DotProduct(u_m))
        v_side_vec = bp_near - p_proj
        D_lat = DB.XYZ(v_side_vec.X, v_side_vec.Y, 0).GetLength()
        if D_lat < mm_to_feet(150):
            forms.alert("Khoảng cách giữa hai ống song song phải >= 150mm.", title="Connect 1Y + 1E Type 1")
            continue

        v_side = DB.XYZ(v_side_vec.X, v_side_vec.Y, 0).Normalize()
        wye_sym = get_wye_symbol(doc, pipe_main)
        if not wye_sym:
            forms.alert("Không tìm thấy Family Wye 45° trong dự án.", title="Connect 1Y + 1E Type 1")
            continue

        pipe_type = pipe_main.PipeType
        sys_type_id = pipe_main.MEPSystem.GetTypeId() if pipe_main.MEPSystem else pipe_main.GetTypeId()
        lvl_id = pipe_main.LevelId if pipe_main.LevelId != DB.ElementId.InvalidElementId else DB.ElementId(311)

        d_main = pipe_main.Diameter
        d_branch = pipe_branch.Diameter

        selected_ids = []

        def _do_1y1e_type1():
            P_wye = p_proj - u_m.Multiply(D_lat)
            wye, c_br, c_rs, c_re = place_and_orient_wye(doc, P_wye, u_m, v_side, wye_sym, d_main, d_branch, roll_up=False)

            dir_c3 = c_br.CoordinateSystem.BasisZ.Normalize()
            c3_lat = (c_br.Origin - p_proj).DotProduct(v_side)
            lat_speed = dir_c3.DotProduct(v_side)
            dist_to_branch = (D_lat - c3_lat) / lat_speed
            P_turn = c_br.Origin + dir_c3.Multiply(dist_to_branch)

            trim_branch_pipe(pipe_branch, bp_near, P_turn)

            p_45 = Pipe.Create(doc, sys_type_id, pipe_type.Id, lvl_id, c_br.Origin, P_turn)
            p_45.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM).Set(d_branch)
            doc.Regenerate()

            el = _create_verified_elbow(
                doc,
                get_open_c_nearest(p_45, P_turn),
                get_open_c_nearest(pipe_branch, P_turn),
                label="Co 45° (1Y + 1E Type 1)",
            )

            c_45 = get_open_c_nearest(p_45, c_br.Origin)
            _connect_and_verify(doc, c_45, c_br, label="Kết nối ống nhánh vào Tê Y (1Y + 1E Type 1)")

            p_right = split_and_connect_main_pipe(doc, pipe_main, c_rs, c_re, u_m)
            selected_ids.extend([wye.Id, el.Id, p_45.Id, p_right.Id])
            return "Connect 1Y + 1E Type 1 thanh cong!"

        if _run_branch_tx(doc, "[PYKHANG] 1 Y + 1 Elbow Type 1", "Connect 1Y + 1E Type 1", _do_1y1e_type1):
            uidoc.Selection.SetElementIds(List[DB.ElementId](selected_ids))


# ==============================================================================
# 4. 1Y + 1E TYPE 2 (ỐNG NHÁNH VUÔNG GÓC - CÙNG CAO ĐỘ)
# ==============================================================================
def connect_1y1e_type2(doc, pipe_branch, pipe_main, wye_sym=None, offset_mm=600.0, sys_type_id=None):
    """Nối nhánh vuông góc cùng mặt bằng vào ống chính bằng 1 Wye 45° + 1 Co 45°.

    Chạy trong Transaction của nơi gọi; trả về Id các phần tử mới. Lỗi thì raise.
    """
    c_m = pipe_main.Location.Curve
    c_b = pipe_branch.Location.Curve
    mp0 = c_m.GetEndPoint(0)
    bp0, bp1 = c_b.GetEndPoint(0), c_b.GetEndPoint(1)

    u_m = get_main_flow_direction(doc, pipe_main)
    bp_near = bp0 if c_m.Distance(bp0) < c_m.Distance(bp1) else bp1

    p_int = mp0 + u_m.Multiply((bp_near - mp0).DotProduct(u_m))
    v_side = bp_near - p_int
    if v_side.GetLength() < mm_to_feet(1):
        # Nhánh chạm đúng trục ống chính (dựng từ CAD): lấy hướng theo thân nhánh.
        bp_far = bp1 if bp_near.IsAlmostEqualTo(bp0) else bp0
        v_side = bp_far - bp_near
        v_side = v_side - u_m.Multiply(v_side.DotProduct(u_m))
    v_side = v_side.Normalize()

    wye_sym = wye_sym or get_wye_symbol(doc, pipe_main)
    if not wye_sym:
        raise Exception("Không tìm thấy Family Wye 45° trong dự án.")

    pipe_type = pipe_main.PipeType
    # Pipe chưa vào hệ (MEPSystem rỗng) vẫn mang loại hệ trong tham số; không dùng Id của PipeType.
    if sys_type_id is None:
        sys_type_id = pipe_main.get_Parameter(DB.BuiltInParameter.RBS_PIPING_SYSTEM_TYPE_PARAM).AsElementId()
    if sys_type_id == DB.ElementId.InvalidElementId and pipe_main.MEPSystem:
        sys_type_id = pipe_main.MEPSystem.GetTypeId()
    lvl_id = pipe_main.LevelId if pipe_main.LevelId != DB.ElementId.InvalidElementId else DB.ElementId(311)

    d_main = pipe_main.Diameter
    d_branch = pipe_branch.Diameter

    S = mm_to_feet(offset_mm)  # Khoảng cách từ tim ống chính tới co 45° (mặc định 600 mm)
    P_wye = p_int - u_m.Multiply(S)

    wye, c_br, c_rs, c_re = place_and_orient_wye(doc, P_wye, u_m, v_side, wye_sym, d_main, d_branch, roll_up=False)

    P_turn = p_int + v_side.Multiply(S)
    trim_branch_pipe(pipe_branch, bp_near, P_turn)

    p_45 = Pipe.Create(doc, sys_type_id, pipe_type.Id, lvl_id, c_br.Origin, P_turn)
    p_45.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM).Set(d_branch)
    doc.Regenerate()

    el = _create_verified_elbow(
        doc,
        get_open_c_nearest(p_45, P_turn),
        get_open_c_nearest(pipe_branch, P_turn),
        label="Co 45° (1Y + 1E Type 2)",
    )

    c_45 = get_open_c_nearest(p_45, c_br.Origin)
    _connect_and_verify(doc, c_45, c_br, label="Kết nối ống nhánh vào Tê Y (1Y + 1E Type 2)")

    p_right = split_and_connect_main_pipe(doc, pipe_main, c_rs, c_re, u_m)
    return [wye.Id, el.Id, p_45.Id, p_right.Id]


def run_connect_1y1e_type2(uidoc):
    """Nối ống nhánh VUÔNG GÓC vào ống chính (1 Wye 45° + 1 Co 45° cùng mặt phẳng) (Lặp liên tục đến khi bấm ESC)."""
    doc = uidoc.Document
    while True:
        pipe_branch, pipe_main = get_two_pipes(
            uidoc,
            "Bước 1: Chọn ỐNG NHÁNH VUÔNG GÓC (Bấm ESC để hoàn tất):",
            "Bước 2: Chọn ỐNG CHÍNH (Bấm ESC để hoàn tất):"
        )
        if not (pipe_branch and pipe_main):
            break

        if pipe_branch.Id == pipe_main.Id:
            forms.alert("Vui lòng chọn 2 ống khác nhau.", title="Connect 1Y + 1E Type 2")
            continue

        wye_sym = get_wye_symbol(doc, pipe_main)
        if not wye_sym:
            forms.alert("Không tìm thấy Family Wye 45° trong dự án.", title="Connect 1Y + 1E Type 2")
            continue

        selected_ids = []

        def _do_1y1e_type2():
            selected_ids.extend(connect_1y1e_type2(doc, pipe_branch, pipe_main, wye_sym))
            return "Connect 1Y + 1E Type 2 thanh cong!"

        if _run_branch_tx(doc, "[PYKHANG] 1 Y + 1 Elbow Type 2", "Connect 1Y + 1E Type 2", _do_1y1e_type2):
            uidoc.Selection.SetElementIds(List[DB.ElementId](selected_ids))


# ==============================================================================
# 5. 1Y + 2E TYPE 1 (ỐNG NHÁNH VUÔNG GÓC CAO HƠN - 1 WYE NGỬA ĐỨNG + 2 CO 45° CUỐN 3D)
# ==============================================================================
def run_connect_1y2e_type1(uidoc):
    """
    Nối ống nhánh vuông góc ở cao độ cao hơn bằng cụm 1 Wye 45° + 2 Co 45° (Type 1) (Lặp liên tục đến khi bấm ESC).
    """
    doc = uidoc.Document
    while True:
        pipe_branch, pipe_main = get_two_pipes(
            uidoc,
            "Bước 1: Chọn ỐNG NHÁNH (cao hơn) (Bấm ESC để hoàn tất):",
            "Bước 2: Chọn ỐNG CHÍNH (thấp hơn) (Bấm ESC để hoàn tất):"
        )
        if not (pipe_branch and pipe_main):
            break

        if pipe_branch.Id == pipe_main.Id:
            forms.alert("Vui lòng chọn 2 ống khác nhau.", title="Connect 1Y + 2E Type 1")
            continue

        c_m, c_b = pipe_main.Location.Curve, pipe_branch.Location.Curve
        mp0, mp1 = c_m.GetEndPoint(0), c_m.GetEndPoint(1)
        bp0, bp1 = c_b.GetEndPoint(0), c_b.GetEndPoint(1)

        bp_near = bp0 if c_m.Distance(bp0) < c_m.Distance(bp1) else bp1
        bp_far = bp1 if bp_near == bp0 else bp0

        u_m = get_main_flow_direction(doc, pipe_main)
        p_int = mp0 + u_m.Multiply((bp_near - mp0).DotProduct(u_m))
        v_side = DB.XYZ(bp_near.X - p_int.X, bp_near.Y - p_int.Y, 0).Normalize()

        z_main = p_int.Z
        z_branch = bp_near.Z
        delta_z = z_branch - z_main
        if delta_z < (20.0 / 304.8):
            forms.alert("Ống nhánh phải cao hơn ống chính ít nhất 20mm.", title="Connect 1Y + 2E Type 1")
            continue

        wye_sym = get_wye_symbol(doc, pipe_main)
        if not wye_sym:
            forms.alert("Không tìm thấy Family Wye 45° trong dự án.", title="Connect 1Y + 2E Type 1")
            continue

        pipe_type = pipe_main.PipeType
        sys_type_id = pipe_main.MEPSystem.GetTypeId() if pipe_main.MEPSystem else pipe_main.GetTypeId()
        lvl_id = pipe_main.LevelId if pipe_main.LevelId != DB.ElementId.InvalidElementId else DB.ElementId(311)

        d_main = pipe_main.Diameter
        d_branch = pipe_branch.Diameter

        selected_ids = []

        def _do_1y2e_type1():
            # Thông số góc cuốn không gian (Khoảng cách chuẩn đảm bảo đoạn ống đệm >= 1.5 * D):
            d12 = max(mm_to_feet(250), d_branch * 3.65)
            s_45 = d12 / math.sqrt(2.0)
            v2 = u_m.Multiply(0.5) + v_side.Multiply(math.sqrt(2.0) * 0.5) + DB.XYZ(0, 0, 0.5)

            # 1. Đặt Tê Y ngửa đứng 90 độ tạm thời tại p_int - u_m * delta_z để đo độ lệch vật lý cổng nhánh
            P_wye_temp = p_int - u_m.Multiply(delta_z)
            wye, c_br, c_rs, c_re = place_and_orient_wye(doc, P_wye_temp, u_m, v_side, wye_sym, d_main, d_branch, roll_up=True)

            ox = (c_br.Origin - P_wye_temp).DotProduct(u_m)
            oz = c_br.Origin.Z - z_main

            # 2. Tọa độ Co 2 (tại cao độ ống nhánh, lệch s_45 theo phương v_side):
            min_climb_h = mm_to_feet(60)
            if delta_z - 0.5 * d12 - oz < min_climb_h:
                d12 = max(mm_to_feet(180), (delta_z - oz - min_climb_h) * 2.0)
                s_45 = d12 / math.sqrt(2.0)

            P_elbow2 = DB.XYZ(p_int.X, p_int.Y, z_branch) + v_side.Multiply(s_45)
            P_elbow1 = P_elbow2 - v2.Multiply(d12)

            # 3. Tính toán vị trí Tê Y chuẩn xác để tia 45 độ từ c_br.Origin đâm thẳng vào P_elbow1
            h_climb = P_elbow1.Z - (z_main + oz)
            if h_climb < mm_to_feet(20):
                raise Exception("Chênh cao độ delta_z = {:.0f}mm quá thấp cho cụm Type 1 (Tê Y ngửa đứng). Vui lòng dùng Type 2 (Tê Y cuốn 45°).".format(feet_to_mm(delta_z)))

            x_target = (P_elbow1 - p_int).DotProduct(u_m) - h_climb
            x_curr = (P_wye_temp - p_int).DotProduct(u_m) + ox
            dx = x_target - x_curr

            if abs(dx) > 1e-4:
                DB.ElementTransformUtils.MoveElement(doc, wye.Id, u_m.Multiply(dx))
                doc.Regenerate()
                c_br, c_rs, c_re = get_wye_connectors(wye)

            # 4. Ống leo dốc 45 độ đứng: từ cổng nhánh Tê Y tới Co 1 (chuẩn 100% 45.0 độ)
            p_climb = Pipe.Create(doc, sys_type_id, pipe_type.Id, lvl_id, c_br.Origin, P_elbow1)
            p_climb.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM).Set(d_branch)
            doc.Regenerate()

            c_climb_bot = get_open_c_nearest(p_climb, c_br.Origin)
            _connect_and_verify(doc, c_climb_bot, c_br, label="Kết nối chân nhánh vào Tê Y (1Y + 2E Type 1)")

            # 5. Đoạn nipple ngắn nối giữa Co 1 và Co 2
            p_nip = Pipe.Create(doc, sys_type_id, pipe_type.Id, lvl_id, P_elbow1, P_elbow2)
            p_nip.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM).Set(d_branch)
            doc.Regenerate()

            el1 = _create_verified_elbow(
                doc,
                get_open_c_nearest(p_climb, P_elbow1),
                get_open_c_nearest(p_nip, P_elbow1),
                label="Co 45° #1 (1Y + 2E Type 1)",
            )

            # 6. Cắt và nối ống nhánh tới Co 2 (Bảo toàn 100% hướng vector)
            trim_branch_pipe(pipe_branch, bp_near, P_elbow2)

            el2 = _create_verified_elbow(
                doc,
                get_open_c_nearest(p_nip, P_elbow2),
                get_open_c_nearest(pipe_branch, P_elbow2),
                label="Co 45° #2 (1Y + 2E Type 1)",
            )

            # 7. Ngắt và nối ống chính an toàn qua Tê Y
            p_right = split_and_connect_main_pipe(doc, pipe_main, c_rs, c_re, u_m)
            selected_ids.extend([wye.Id, p_right.Id, p_climb.Id, p_nip.Id, el1.Id, el2.Id, pipe_main.Id, pipe_branch.Id])
            return "Connect 1Y + 2E Type 1 thanh cong!"

        if _run_branch_tx(doc, "[PYKHANG] 1 Y + 2 Elbow Type 1", "Connect 1Y + 2E Type 1", _do_1y2e_type1):
            uidoc.Selection.SetElementIds(List[DB.ElementId](selected_ids))


# ==============================================================================
# 6. 1Y + 2E TYPE 2 (ỐNG NHÁNH VUÔNG GÓC CAO HƠN - WYE CUỐN 45° + 2 CO 45°)
# ==============================================================================
def run_connect_1y2e_type2(uidoc):
    """
    Nối ống nhánh vuông góc ở cao độ cao hơn bằng cụm 1 Wye 45° + 2 Co 45° (Type 2) (Lặp liên tục đến khi bấm ESC).
    """
    doc = uidoc.Document
    while True:
        pipe_branch, pipe_main = get_two_pipes(
            uidoc,
            "Bước 1: Chọn ỐNG NHÁNH (cao hơn) (Bấm ESC để hoàn tất):",
            "Bước 2: Chọn ỐNG CHÍNH (thấp hơn) (Bấm ESC để hoàn tất):"
        )
        if not (pipe_branch and pipe_main):
            break

        if pipe_branch.Id == pipe_main.Id:
            forms.alert("Vui lòng chọn 2 ống khác nhau.", title="Connect 1Y + 2E Type 2")
            continue

        c_m, c_b = pipe_main.Location.Curve, pipe_branch.Location.Curve
        d_main = pipe_main.Diameter
        d_branch = pipe_branch.Diameter
        mp0, mp1 = c_m.GetEndPoint(0), c_m.GetEndPoint(1)
        bp0, bp1 = c_b.GetEndPoint(0), c_b.GetEndPoint(1)

        bp_near = bp0 if c_m.Distance(bp0) < c_m.Distance(bp1) else bp1
        bp_far = bp1 if bp_near == bp0 else bp0

        u_m = get_main_flow_direction(doc, pipe_main)
        p_int = mp0 + u_m.Multiply((bp_near - mp0).DotProduct(u_m))
        v_side = DB.XYZ(bp_near.X - p_int.X, bp_near.Y - p_int.Y, 0).Normalize()

        z_main = p_int.Z
        z_branch = bp_near.Z
        delta_z = z_branch - z_main
        if delta_z < mm_to_feet(150):
            forms.alert("Ống nhánh phải cao hơn ống chính ít nhất 150mm.", title="Connect 1Y + 2E Type 2")
            continue

        wye_sym = get_wye_symbol(doc, pipe_main)
        if not wye_sym:
            forms.alert("Không tìm thấy Family Wye 45° trong dự án.", title="Connect 1Y + 2E Type 2")
            continue

        pipe_type = pipe_main.PipeType
        sys_type_id = pipe_main.MEPSystem.GetTypeId() if pipe_main.MEPSystem else pipe_main.GetTypeId()
        lvl_id = pipe_main.LevelId if pipe_main.LevelId != DB.ElementId.InvalidElementId else DB.ElementId(311)

        selected_ids = []

        def _do_1y2e_type2():
            # 1. Tọa độ Co 2 (tại cao độ ống nhánh, dời dọc theo v_side bằng đúng delta_z)
            P_elbow2 = p_int + v_side.Multiply(delta_z) + DB.XYZ(0, 0, delta_z)

            # 2. Khoảng cách giữa 2 Co (đảm bảo L_pipe = 1.5 x D_branch, không chồng cút)
            d12 = max(mm_to_feet(250), d_branch * 3.65)
            h_slope = d12 * math.sqrt(2.0) * 0.5
            if delta_z - h_slope < mm_to_feet(100):
                h_slope = max(mm_to_feet(80), delta_z - mm_to_feet(120))

            # 3. Tọa độ Co 1: dời lùi dọc theo phương dốc 45 độ trong mặt phẳng nhánh
            P_elbow1 = P_elbow2 - (v_side + DB.XYZ(0, 0, 1)).Multiply(h_slope)

            # 4. Tọa độ Tê Y trên trục ống chính (mặt phẳng cuốn 45 độ quanh u_m)
            R1 = (delta_z - h_slope) * math.sqrt(2.0)
            delta_x_wye = R1 + mm_to_feet(165)
            P_wye = p_int - u_m.Multiply(delta_x_wye)

            # 5. Đặt và cuốn Tê Y 45 độ quanh trục u_m
            wye, c_br, c_rs, c_re = place_and_orient_wye(doc, P_wye, u_m, v_side, wye_sym, d_main, d_branch, roll_angle=math.pi / 4.0)

            # 6. Tạo đoạn ống 1: từ cổng nhánh Tê Y tới Co 1
            p_climb1 = Pipe.Create(doc, sys_type_id, pipe_type.Id, lvl_id, c_br.Origin, P_elbow1)
            p_climb1.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM).Set(d_branch)
            doc.Regenerate()

            # 7. Tạo đoạn ống 2: leo dốc 45 độ từ Co 1 tới Co 2
            p_slope = Pipe.Create(doc, sys_type_id, pipe_type.Id, lvl_id, P_elbow1, P_elbow2)
            p_slope.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM).Set(d_branch)
            doc.Regenerate()

            # Co 1: nối p_climb1 và p_slope
            el1 = _create_verified_elbow(
                doc,
                get_open_c_nearest(p_climb1, P_elbow1),
                get_open_c_nearest(p_slope, P_elbow1),
                label="Co 45° #1 (1Y + 2E Type 2)",
            )

            # 8. Cắt và nối ống nhánh tới Co 2
            trim_branch_pipe(pipe_branch, bp_near, P_elbow2)

            # Co 2: nối p_slope và pipe_branch
            el2 = _create_verified_elbow(
                doc,
                get_open_c_nearest(p_slope, P_elbow2),
                get_open_c_nearest(pipe_branch, P_elbow2),
                label="Co 45° #2 (1Y + 2E Type 2)",
            )

            # 9. Khóa cổng chân ống 1 vào Tê Y
            c_c1 = get_open_c_nearest(p_climb1, c_br.Origin)
            _connect_and_verify(doc, c_c1, c_br, label="Kết nối chân nhánh vào Tê Y (1Y + 2E Type 2)")

            # 10. Ngắt và nối ống chính an toàn qua Tê Y
            p_right = split_and_connect_main_pipe(doc, pipe_main, c_rs, c_re, u_m)
            selected_ids.extend([wye.Id, p_right.Id, p_climb1.Id, p_slope.Id, el1.Id, el2.Id, pipe_main.Id, pipe_branch.Id])
            return "Connect 1Y + 2E Type 2 thanh cong!"

        if _run_branch_tx(doc, "[PYKHANG] 1 Y + 2 Elbow Type 2", "Connect 1Y + 2E Type 2", _do_1y2e_type2):
            uidoc.Selection.SetElementIds(List[DB.ElementId](selected_ids))


# ==============================================================================
# 7. 1Y + 3E TYPE 1 (ỐNG NHÁNH VUÔNG GÓC CAO HƠN - MẪU 3 CHUẨN: 1Y ĐỨNG + 3 CO 45°)
# ==============================================================================
def run_connect_1y3e_type1(uidoc):
    """
    Nối ống nhánh vuông góc ở cao độ cao hơn bằng cụm 1 Wye 45° + 3 Co 45° (Type 1) (Lặp liên tục đến khi bấm ESC).
    """
    doc = uidoc.Document
    while True:
        pipe_branch, pipe_main = get_two_pipes(
            uidoc,
            "Bước 1: Chọn ỐNG NHÁNH (cao hơn) (Bấm ESC để hoàn tất):",
            "Bước 2: Chọn ỐNG CHÍNH (thấp hơn) (Bấm ESC để hoàn tất):"
        )
        if not (pipe_branch and pipe_main):
            break

        if pipe_branch.Id == pipe_main.Id:
            forms.alert("Vui lòng chọn 2 ống khác nhau.", title="Connect 1Y + 3E Type 1")
            continue

        c_m, c_b = pipe_main.Location.Curve, pipe_branch.Location.Curve
        mp0, mp1 = c_m.GetEndPoint(0), c_m.GetEndPoint(1)
        bp0, bp1 = c_b.GetEndPoint(0), c_b.GetEndPoint(1)

        bp_near = bp0 if c_m.Distance(bp0) < c_m.Distance(bp1) else bp1
        bp_far = bp1 if bp_near == bp0 else bp0

        u_m = get_main_flow_direction(doc, pipe_main)
        p_int = mp0 + u_m.Multiply((bp_near - mp0).DotProduct(u_m))
        v_side = DB.XYZ(bp_near.X - p_int.X, bp_near.Y - p_int.Y, 0).Normalize()

        z_main = p_int.Z
        z_branch = bp_near.Z
        delta_z = z_branch - z_main
        if delta_z < (20.0 / 304.8):
            forms.alert("Ống nhánh phải cao hơn ống chính ít nhất 20mm.", title="Connect 1Y + 3E Type 1")
            continue

        wye_sym = get_wye_symbol(doc, pipe_main)
        if not wye_sym:
            forms.alert("Không tìm thấy Family Wye 45° trong dự án.", title="Connect 1Y + 3E Type 1")
            continue

        pipe_type = pipe_main.PipeType
        sys_type_id = pipe_main.MEPSystem.GetTypeId() if pipe_main.MEPSystem else pipe_main.GetTypeId()
        lvl_id = pipe_main.LevelId if pipe_main.LevelId != DB.ElementId.InvalidElementId else DB.ElementId(311)

        d_main = pipe_main.Diameter
        d_branch = pipe_branch.Diameter

        selected_ids = []

        def _do_1y3e_type1():
            s_45 = max(mm_to_feet(120), d_branch * 1.8)
            l_straight_center = max(mm_to_feet(250), d_branch * 4.0)

            P_wye_temp = p_int - u_m.Multiply(s_45 + l_straight_center + delta_z)
            wye, c_br, c_rs, c_re = place_and_orient_wye(doc, P_wye_temp, u_m, v_side, wye_sym, d_main, d_branch, roll_up=True)

            ox = (c_br.Origin - P_wye_temp).DotProduct(u_m)
            oz = c_br.Origin.Z - z_main

            P_int_top = DB.XYZ(p_int.X, p_int.Y, z_branch)
            p_elbow2 = P_int_top - u_m.Multiply(s_45)
            p_elbow1 = p_elbow2 - u_m.Multiply(l_straight_center)
            p_elbow3 = P_int_top + v_side.Multiply(s_45)

            h_climb = p_elbow1.Z - (z_main + oz)
            if h_climb < mm_to_feet(20):
                raise Exception("Chênh cao độ delta_z = {:.0f}mm quá thấp cho Tê Y ngửa đứng.".format(feet_to_mm(delta_z)))

            x_target = (p_elbow1 - p_int).DotProduct(u_m) - h_climb
            x_curr = (P_wye_temp - p_int).DotProduct(u_m) + ox
            dx = x_target - x_curr

            if abs(dx) > 1e-4:
                DB.ElementTransformUtils.MoveElement(doc, wye.Id, u_m.Multiply(dx))
                doc.Regenerate()
                c_br, c_rs, c_re = get_wye_connectors(wye)

            p_climb = Pipe.Create(doc, sys_type_id, pipe_type.Id, lvl_id, c_br.Origin, p_elbow1)
            p_climb.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM).Set(d_branch)
            doc.Regenerate()

            c_climb_bot = get_open_c_nearest(p_climb, c_br.Origin)
            _connect_and_verify(doc, c_climb_bot, c_br, label="Kết nối chân nhánh vào Tê Y (1Y + 3E Type 1)")

            p_straight = Pipe.Create(doc, sys_type_id, pipe_type.Id, lvl_id, p_elbow1, p_elbow2)
            p_straight.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM).Set(d_branch)
            doc.Regenerate()

            el1 = _create_verified_elbow(
                doc,
                get_open_c_nearest(p_climb, p_elbow1),
                get_open_c_nearest(p_straight, p_elbow1),
                label="Co 45° #1 (1Y + 3E Type 1)",
            )

            p_diag = Pipe.Create(doc, sys_type_id, pipe_type.Id, lvl_id, p_elbow2, p_elbow3)
            p_diag.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM).Set(d_branch)
            doc.Regenerate()

            el2 = _create_verified_elbow(
                doc,
                get_open_c_nearest(p_straight, p_elbow2),
                get_open_c_nearest(p_diag, p_elbow2),
                label="Co 45° #2 (1Y + 3E Type 1)",
            )

            trim_branch_pipe(pipe_branch, bp_near, p_elbow3)

            el3 = _create_verified_elbow(
                doc,
                get_open_c_nearest(p_diag, p_elbow3),
                get_open_c_nearest(pipe_branch, p_elbow3),
                label="Co 45° #3 (1Y + 3E Type 1)",
            )

            p_right = split_and_connect_main_pipe(doc, pipe_main, c_rs, c_re, u_m)
            selected_ids.extend([wye.Id, p_right.Id, p_climb.Id, p_straight.Id, p_diag.Id, el1.Id, el2.Id, el3.Id, pipe_main.Id, pipe_branch.Id])
            return "Connect 1Y + 3E Type 1 thanh cong!"

        if _run_branch_tx(doc, "[PYKHANG] 1 Y + 3 Elbow Type 1", "Connect 1Y + 3E Type 1", _do_1y3e_type1):
            uidoc.Selection.SetElementIds(List[DB.ElementId](selected_ids))


# ==============================================================================
# 8. 1Y + 3E TYPE 2 (ỐNG NHÁNH VUÔNG GÓC CAO HƠN - CO ĐÁY + S-CURVE DỌC TRỤC)
# ==============================================================================
def run_connect_1y3e_type2(uidoc):
    """
    Nối ống nhánh vuông góc ở cao độ cao hơn vào ống chính bằng cụm 1 Wye 45° + 3 Co 45° (Type 2) (Lặp liên tục đến khi bấm ESC).
    """
    doc = uidoc.Document
    while True:
        pipe_branch, pipe_main = get_two_pipes(
            uidoc,
            "Bước 1: Chọn ỐNG NHÁNH (cao hơn) (Bấm ESC để hoàn tất):",
            "Bước 2: Chọn ỐNG CHÍNH (thấp hơn) (Bấm ESC để hoàn tất):"
        )
        if not (pipe_branch and pipe_main):
            break

        if pipe_branch.Id == pipe_main.Id:
            forms.alert("Vui lòng chọn 2 ống khác nhau.", title="Connect 1Y + 3E Type 2")
            continue

        c_m, c_b = pipe_main.Location.Curve, pipe_branch.Location.Curve
        mp0, mp1 = c_m.GetEndPoint(0), c_m.GetEndPoint(1)
        bp0, bp1 = c_b.GetEndPoint(0), c_b.GetEndPoint(1)

        bp_near = bp0 if c_m.Distance(bp0) < c_m.Distance(bp1) else bp1
        bp_far = bp1 if bp_near == bp0 else bp0

        u_m = get_main_flow_direction(doc, pipe_main)
        p_int = mp0 + u_m.Multiply((bp_near - mp0).DotProduct(u_m))
        v_side = DB.XYZ(bp_near.X - p_int.X, bp_near.Y - p_int.Y, 0).Normalize()

        z_main = p_int.Z
        z_branch = bp_near.Z
        delta_z = z_branch - z_main
        if delta_z < (20.0 / 304.8):
            forms.alert("Ống nhánh phải cao hơn ống chính ít nhất 20mm.", title="Connect 1Y + 3E Type 2")
            continue

        wye_sym = get_wye_symbol(doc, pipe_main)
        if not wye_sym:
            forms.alert("Không tìm thấy Family Wye 45° trong dự án.", title="Connect 1Y + 3E Type 2")
            continue

        pipe_type = pipe_main.PipeType
        sys_type_id = pipe_main.MEPSystem.GetTypeId() if pipe_main.MEPSystem else pipe_main.GetTypeId()
        lvl_id = pipe_main.LevelId if pipe_main.LevelId != DB.ElementId.InvalidElementId else DB.ElementId(311)

        d_main = pipe_main.Diameter
        d_branch = pipe_branch.Diameter

        selected_ids = []

        def _do_1y3e_type2():
            L_leg1 = max(mm_to_feet(200), d_branch * 2.0)
            L_mid = max(mm_to_feet(150), d_branch * 1.5)

            P_temp = p_int - u_m.Multiply(mm_to_feet(500))
            wye, c_br, c_rs, c_re = place_and_orient_wye(doc, P_temp, u_m, v_side, wye_sym, d_main, d_branch, roll_up=False)

            ox = (c_br.Origin - P_temp).DotProduct(u_m)

            shift_wye = ox + L_leg1 / math.sqrt(2.0)
            P_wye = p_int - u_m.Multiply(shift_wye)

            DB.ElementTransformUtils.MoveElement(doc, wye.Id, P_wye - P_temp)
            doc.Regenerate()
            c_br, c_rs, c_re = get_wye_connectors(wye)

            d_45 = (u_m + v_side).Normalize()
            P1 = c_br.Origin + d_45.Multiply(L_leg1)
            P2 = P1 + v_side.Multiply(L_mid)
            P3 = P2 + v_side.Multiply(delta_z) + DB.XYZ(0, 0, delta_z)

            p_leg1 = Pipe.Create(doc, sys_type_id, pipe_type.Id, lvl_id, c_br.Origin, P1)
            p_leg1.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM).Set(d_branch)
            doc.Regenerate()

            c_leg_bot = get_open_c_nearest(p_leg1, c_br.Origin)
            _connect_and_verify(doc, c_leg_bot, c_br, label="Kết nối chân nhánh vào Tê Y (1Y + 3E Type 2)")

            p_mid = Pipe.Create(doc, sys_type_id, pipe_type.Id, lvl_id, P1, P2)
            p_mid.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM).Set(d_branch)
            doc.Regenerate()

            el1 = _create_verified_elbow(
                doc,
                get_open_c_nearest(p_leg1, P1),
                get_open_c_nearest(p_mid, P1),
                label="Co 45° #1 (1Y + 3E Type 2)",
            )

            p_climb = Pipe.Create(doc, sys_type_id, pipe_type.Id, lvl_id, P2, P3)
            p_climb.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM).Set(d_branch)
            doc.Regenerate()

            el2 = _create_verified_elbow(
                doc,
                get_open_c_nearest(p_mid, P2),
                get_open_c_nearest(p_climb, P2),
                label="Co 45° #2 (1Y + 3E Type 2)",
            )

            trim_branch_pipe(pipe_branch, bp_near, P3)

            el3 = _create_verified_elbow(
                doc,
                get_open_c_nearest(p_climb, P3),
                get_open_c_nearest(pipe_branch, P3),
                label="Co 45° #3 (1Y + 3E Type 2)",
            )

            p_right = split_and_connect_main_pipe(doc, pipe_main, c_rs, c_re, u_m)
            selected_ids.extend([wye.Id, p_right.Id, p_leg1.Id, p_mid.Id, p_climb.Id, el1.Id, el2.Id, el3.Id, pipe_main.Id, pipe_branch.Id])
            return "Connect 1Y + 3E Type 2 thanh cong!"

        if _run_branch_tx(doc, "[PYKHANG] 1 Y + 3 Elbow Type 2", "Connect 1Y + 3E Type 2", _do_1y3e_type2):
            uidoc.Selection.SetElementIds(List[DB.ElementId](selected_ids))
