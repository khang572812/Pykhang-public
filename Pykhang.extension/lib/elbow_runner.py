# -*- coding: utf-8 -*-
"""
Module Động cơ Cút Chuyển hướng (Elbow Runner) cho Pykhang.extension:
Chuẩn 100% giải thuật hình học 3D của KeyMEP (KEYBIM2025.dll):
- 90 To 45 (run_elbow_90_to_45): Chuyển đổi 1 Cút 90° thành cặp 2 Cút 45° + đoạn ống xiên 45° (KeyBIM.Elbow90To45_Cmd).
- 45 To 90 (run_elbow_45_to_90): Chuyển đổi cặp 2 Cút 45° thành 1 Cút 90° (KeyBIM.Elbow45To90_Cmd).
- 2 Pipes To Elbow 45 (run_elbow_2pipes_to_45): Nối 2 ống vuông góc hoặc lệch góc bằng cặp 2 Cút 45° / 1 Cút 45° (KeyBIM.Elbow2PipeTo45_Cmd).
"""

import math
from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.DB.Plumbing import Pipe, PlumbingUtils
import conn_utils
import failure_log
import mep_graph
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


# Shared recorder: deletes warnings, keeps error text + ids, rolls back on errors.
WarningSwallower = failure_log.FailureRecorder


def _run_elbow_tx(doc, group_name, tx_name, action_fn, alert_title=None):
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


def get_pipe_line(pipe):
    curve = pipe.Location.Curve
    if isinstance(curve, DB.Line):
        return curve
    return DB.Line.CreateBound(curve.GetEndPoint(0), curve.GetEndPoint(1))


def make_elbow(doc, pipe1, pipe2, pt_hint):
    """Tạo Cút nối giữa 2 đoạn ống gần điểm pt_hint (Chuẩn KeyMEP: MEP_Library.CreatePipeElbowFiting)."""
    c1 = conn_utils.find_nearest_connector(pipe1, pt_hint, open_only=True)
    c2 = conn_utils.find_nearest_connector(pipe2, pt_hint, open_only=True)
    if not (c1 and c2):
        c1 = conn_utils.find_nearest_connector(pipe1, pt_hint, open_only=False)
        c2 = conn_utils.find_nearest_connector(pipe2, pt_hint, open_only=False)
    elb = doc.Create.NewElbowFitting(c1, c2)
    doc.Regenerate()
    return elb


# ==============================================================================
# 1. ELBOW 90 TO 45 (CHUYỂN CÚT 90° THÀNH 2 CÚT 45° - CHUẨN KEYMEP Elbow90To45_Cmd)
# ==============================================================================
def convert_elbow_90_to_45(doc, old_elbow):
    """
    Hàm lõi chuyển đổi 1 Cút 90° thành 2 Cút 45° + đoạn ống xiên 45°
    chuẩn 100% KeyBIM.Elbow90To45_Cmd.CreateNewElbows:
    1. Lấy 2 ống đang nối vào old_elbow bằng get_pipes_from_elbow(old_elbow).
    2. Tìm giao điểm 3D pt_corner của 2 trục ống bằng line_intersect_line(pipe1, pipe2).
    3. Tính khoảng cách lùi kc1 = conn_utils.get_kc1(pipe1) từ bảng tra Catalogue uPVC.
    4. Trên mỗi ống, xác định điểm cắt pt_split cách đầu nối với Cút một khoảng lùi sao cho cách pt_corner đúng bằng kc1:
       - Nếu p0 gần pt_corner hơn p1: pt_split = start_first_point_split(line, kc1 - p0.DistanceTo(pt_corner))
       - Ngược lại: pt_split = end_first_point_split(line, kc1 - p1.DistanceTo(pt_corner))
    5. Cắt cả 2 ống tại pt_split1, pt_split2 bằng PlumbingUtils.BreakCurve, xóa 2 mẩu ống thừa phía góc và xóa old_elbow.
    6. Vẽ đoạn ống xiên 45° nối giữa pt_split1 và pt_split2, rồi tạo 2 Cút 45° tại 2 đầu.
    """
    pipes = conn_utils.get_pipes_from_elbow(old_elbow)
    if len(pipes) < 2:
        raise Exception("Phụ kiện Cút được chọn phải kết nối đủ 2 đoạn ống.")

    pipe1, pipe2 = pipes[0], pipes[1]
    pt_corner = conn_utils.line_intersect_line(pipe1, pipe2)
    if pt_corner is None:
        pt_corner = old_elbow.Location.Point

    kc1 = conn_utils.get_kc1(pipe1)
    type_id = pipe1.GetTypeId()
    level_id = pipe1.ReferenceLevel.Id if pipe1.ReferenceLevel else pipe1.get_Parameter(DB.BuiltInParameter.RBS_START_LEVEL_PARAM).AsElementId()
    sys_id = conn_utils.get_system_type_id_strict(pipe1)
    dia = conn_utils.get_diameter(pipe1)

    split_points = []
    kept_pipes = []
    short_ids_to_delete = []

    for p in (pipe1, pipe2):
        line = get_pipe_line(p)
        p0 = line.GetEndPoint(0)
        p1 = line.GetEndPoint(1)
        d0 = p0.DistanceTo(pt_corner)
        d1 = p1.DistanceTo(pt_corner)
        if d0 < d1:
            dist_cut = max(kc1 - d0, mm_to_feet(15.0))
            pt_split = conn_utils.start_first_point_split(line, dist_cut)
        else:
            dist_cut = max(kc1 - d1, mm_to_feet(15.0))
            pt_split = conn_utils.end_first_point_split(line, dist_cut)

        split_points.append(pt_split)
        new_id = PlumbingUtils.BreakCurve(doc, p.Id, pt_split)
        p_new = doc.GetElement(new_id)

        # Kiểm tra mảnh nào nằm phía góc pt_corner thì xóa, mảnh kia giữ lại
        c_p = p.Location.Curve
        mid_p = (c_p.GetEndPoint(0) + c_p.GetEndPoint(1)) * 0.5
        c_new = p_new.Location.Curve
        mid_new = (c_new.GetEndPoint(0) + c_new.GetEndPoint(1)) * 0.5

        if mid_p.DistanceTo(pt_corner) < mid_new.DistanceTo(pt_corner):
            short_ids_to_delete.append(p.Id)
            kept_pipes.append(p_new)
        else:
            short_ids_to_delete.append(p_new.Id)
            kept_pipes.append(p)

    doc.Delete(old_elbow.Id)
    for sid in short_ids_to_delete:
        if doc.GetElement(sid):
            doc.Delete(sid)
    doc.Regenerate()

    pt1, pt2 = split_points[0], split_points[1]
    pipe_diag = Pipe.Create(doc, sys_id, type_id, level_id, pt1, pt2)
    conn_utils.set_diameter(pipe_diag, dia)
    doc.Regenerate()

    elb1 = make_elbow(doc, kept_pipes[0], pipe_diag, pt1)
    elb2 = make_elbow(doc, kept_pipes[1], pipe_diag, pt2)
    return elb1, elb2, pipe_diag


def run_elbow_90_to_45(uidoc):
    """Lệnh 90 To 45: Click chọn 1 Cút 90° để chuyển thành cặp 2 Cút 45° (Lặp liên tục đến khi bấm ESC)."""
    doc = uidoc.Document
    while True:
        try:
            ref = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element,
                PipeFittingSelectionFilter(),
                "Click chọn phụ kiện Cút 90° cần chuyển thành 2 Cút 45° (Bấm ESC để hoàn tất):"
            )
        except OperationCanceledException:
            break

        old_elbow = doc.GetElement(ref)
        def _do_elbow_90_to_45():
            convert_elbow_90_to_45(doc, old_elbow)
            return "Elbow 90 To 45 thanh cong!"

        _run_elbow_tx(doc, "[PYKHANG] Elbow 90 To 45", "Elbow 90 To 45", _do_elbow_90_to_45)


# ==============================================================================
# 2. ELBOW 45 TO 90 (CHUYỂN 2 CÚT 45° THÀNH 1 CÚT 90° - CHUẨN KEYMEP Elbow45To90_Cmd)
# ==============================================================================
def convert_elbow_45_to_90(doc, elbow1, elbow2):
    """
    Hàm lõi chuyển đổi cặp 2 Cút 45° thành 1 Cút 90°
    chuẩn 100% KeyBIM.Elbow45To90_Cmd.CreateNewElbows:
    1. Lấy các ống nối vào elbow1 và elbow2, tìm đoạn ống xiên chung ở giữa (common_pipe_id).
    2. Xác định 2 ống chính ngoài cùng (outer_pipe1, outer_pipe2).
    3. Xóa elbow1, elbow2 và đoạn ống xiên ở giữa.
    4. Tìm giao điểm 3D pt_corner của 2 ống chính bằng line_intersect_plane / line_intersect_line.
    5. Kéo dài cả 2 ống chính về pt_corner bằng conn_utils.extend_pipe và tạo Cút 90° bằng NewElbowFitting.
    """
    pipes1 = conn_utils.get_pipes_from_elbow(elbow1)
    pipes2 = conn_utils.get_pipes_from_elbow(elbow2)
    common_id = conn_utils.get_common_pipe_id(pipes1, pipes2)
    if common_id is None:
        raise Exception("Hai phụ kiện Cút 45° được chọn không có chung đoạn ống nối ở giữa.")

    outer1 = [p for p in pipes1 if p.Id != common_id]
    outer2 = [p for p in pipes2 if p.Id != common_id]
    if not (outer1 and outer2):
        raise Exception("Không tìm thấy 2 ống ngoài cùng của cụm Cút 45°.")

    pipe1 = outer1[0]
    pipe2 = outer2[0]

    # Lưu tâm 2 cút để xác định đúng đầu mút cần kéo dài
    pt_elb1 = elbow1.Location.Point
    pt_elb2 = elbow2.Location.Point

    doc.Delete(elbow1.Id)
    doc.Delete(elbow2.Id)
    if doc.GetElement(common_id):
        doc.Delete(common_id)
    doc.Regenerate()

    pt_corner = conn_utils.line_intersect_line(pipe1, pipe2)
    if pt_corner is None:
        # Dự phòng bằng giao tuyến mặt phẳng chuẩn KeyMEP
        l1 = get_pipe_line(pipe1)
        l2 = get_pipe_line(pipe2)
        d1 = (l1.GetEndPoint(1) - l1.GetEndPoint(0)).Normalize()
        d2 = (l2.GetEndPoint(1) - l2.GetEndPoint(0)).Normalize()
        n = d1.CrossProduct(d2)
        if n.GetLength() < 1e-6:
            n = DB.XYZ.BasisZ
        plane2 = DB.Plane.CreateByNormalAndOrigin(d2.CrossProduct(n).Normalize(), l2.GetEndPoint(0))
        pt_corner = conn_utils.line_intersect_plane(l1, plane2)

    if pt_corner is None:
        raise Exception("Không tìm được giao điểm 3D giữa 2 trục ống.")

    conn_utils.extend_pipe(pipe1, pt_corner)
    conn_utils.extend_pipe(pipe2, pt_corner)
    doc.Regenerate()

    return make_elbow(doc, pipe1, pipe2, pt_corner)


def run_elbow_45_to_90(uidoc):
    """Lệnh 45 To 90: Click chọn 2 Cút 45° để gộp thành 1 Cút 90° (Lặp liên tục đến khi bấm ESC)."""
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
            forms.alert("Vui lòng chọn 2 phụ kiện Cút 45° khác nhau.", title="Elbow 45 To 90")
            continue

        def _do_elbow_45_to_90():
            convert_elbow_45_to_90(doc, elb1, elb2)
            return "Elbow 45 To 90 thanh cong!"

        _run_elbow_tx(doc, "[PYKHANG] Elbow 45 To 90", "Elbow 45 To 90", _do_elbow_45_to_90)


# ==============================================================================
# 3. 2 PIPES TO ELBOW 45 (NỐI 2 ỐNG BẰNG CẶP CÚT 45° - CHUẨN KEYMEP Elbow2PipeTo45_Cmd)
# ==============================================================================
def connect_2pipes_to_elbow_45(doc, pipe1, pipe2):
    """
    Hàm lõi nối 2 ống bằng Cút 45° chuẩn 100% KeyBIM.Elbow2PipeTo45_Cmd.CreateNewElbows:
    - Tìm giao điểm 3D pt_corner của 2 trục ống.
    - Nếu góc giữa 2 ống là 90° (vuông góc): lùi mỗi ống một khoảng kc1 từ pt_corner,
      vẽ đoạn ống xiên 45° nối giữa 2 điểm lùi và đặt 2 Cút 45°.
    - Nếu 2 ống tạo góc 135° (45° lệch hướng): kéo dài 2 ống về pt_corner và đặt 1 Cút 45°.
    """
    pt_corner = conn_utils.line_intersect_line(pipe1, pipe2)
    if pt_corner is None:
        l1 = get_pipe_line(pipe1)
        l2 = get_pipe_line(pipe2)
        d1 = (l1.GetEndPoint(1) - l1.GetEndPoint(0)).Normalize()
        d2 = (l2.GetEndPoint(1) - l2.GetEndPoint(0)).Normalize()
        n = d1.CrossProduct(d2)
        if n.GetLength() < 1e-6:
            raise Exception("Hai ống song song hoặc không đồng phẳng.")
        plane2 = DB.Plane.CreateByNormalAndOrigin(d2.CrossProduct(n).Normalize(), l2.GetEndPoint(0))
        pt_corner = conn_utils.line_intersect_plane(l1, plane2)

    if pt_corner is None:
        raise Exception("Không tìm được giao điểm giữa 2 ống.")

    l1 = get_pipe_line(pipe1)
    l2 = get_pipe_line(pipe2)

    # Vector hướng từ pt_corner dọc theo phần thân chính của từng ống
    p1_far = l1.GetEndPoint(1) if l1.GetEndPoint(0).DistanceTo(pt_corner) < l1.GetEndPoint(1).DistanceTo(pt_corner) else l1.GetEndPoint(0)
    p2_far = l2.GetEndPoint(1) if l2.GetEndPoint(0).DistanceTo(pt_corner) < l2.GetEndPoint(1).DistanceTo(pt_corner) else l2.GetEndPoint(0)
    u1 = (p1_far - pt_corner).Normalize()
    u2 = (p2_far - pt_corner).Normalize()
    angle_deg = math.degrees(u1.AngleTo(u2))

    # Nếu 2 ống hợp góc ~90° (từ 75° đến 105°): tạo cụm 2 Cút 45° + ống xiên chuẩn KeyMEP
    if 75.0 <= angle_deg <= 105.0:
        kc1 = conn_utils.get_kc1(pipe1)
        pt1 = pt_corner + u1.Multiply(kc1)
        pt2 = pt_corner + u2.Multiply(kc1)

        conn_utils.extend_pipe(pipe1, pt1)
        conn_utils.extend_pipe(pipe2, pt2)
        doc.Regenerate()

        type_id = pipe1.GetTypeId()
        level_id = pipe1.ReferenceLevel.Id if pipe1.ReferenceLevel else pipe1.get_Parameter(DB.BuiltInParameter.RBS_START_LEVEL_PARAM).AsElementId()
        sys_id = conn_utils.get_system_type_id_strict(pipe1)
        dia = conn_utils.get_diameter(pipe1)

        pipe_diag = Pipe.Create(doc, sys_id, type_id, level_id, pt1, pt2)
        conn_utils.set_diameter(pipe_diag, dia)
        doc.Regenerate()

        elb1 = make_elbow(doc, pipe1, pipe_diag, pt1)
        elb2 = make_elbow(doc, pipe2, pipe_diag, pt2)
        return elb1, elb2, pipe_diag
    else:
        # Nối trực tiếp bằng 1 Cút tại pt_corner
        conn_utils.extend_pipe(pipe1, pt_corner)
        conn_utils.extend_pipe(pipe2, pt_corner)
        doc.Regenerate()
        return make_elbow(doc, pipe1, pipe2, pt_corner)


def run_elbow_45(uidoc):
    """Lệnh 2 Pipes To Elbow 45: Click chọn 2 ống để nối bằng cụm Cút 45° (Lặp liên tục đến khi bấm ESC)."""
    doc = uidoc.Document
    while True:
        try:
            ref1 = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element,
                PipeSelectionFilter(),
                "Bước 1: Click chọn ống thứ nhất (Bấm ESC để hoàn tất):"
            )
            ref2 = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element,
                PipeSelectionFilter(),
                "Bước 2: Click chọn ống thứ hai (Bấm ESC để hoàn tất):"
            )
        except OperationCanceledException:
            break

        pipe1 = doc.GetElement(ref1)
        pipe2 = doc.GetElement(ref2)
        if pipe1.Id == pipe2.Id:
            forms.alert("Vui lòng chọn 2 ống khác nhau.", title="2 Pipes To Elbow 45")
            continue

        def _do_2pipes_to_45():
            mep_graph.release_joint(doc, pipe1, pipe2)  # đang nối sẵn: thay kiểu nối cũ
            connect_2pipes_to_elbow_45(doc, pipe1, pipe2)
            return "2 Pipes To Elbow 45 thanh cong!"

        _run_elbow_tx(doc, "[PYKHANG] 2 Pipes To Elbow 45", "2 Pipes To Elbow 45", _do_2pipes_to_45)


# Bí danh tương thích ngược
run_elbow_90 = run_elbow_45_to_90
run_double_elbow_45 = run_elbow_90_to_45
