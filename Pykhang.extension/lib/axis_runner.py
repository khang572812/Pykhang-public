# -*- coding: utf-8 -*-
"""
Module Động cơ Kết nối Trục Đứng (Axis Runner) cho Pykhang.extension:
- Axis Wye (Type 1): Nối ống nhánh ngang vào trục đứng qua Cút 45° + đoạn xiên 45° + Tê Y (KeyBIM: Axis_Branch_Type1_Cmd).
- Axis 90 (Type 2): Nối ống nhánh ngang trực tiếp vuông góc vào trục đứng qua Tê 90° / Sanitary Tee (KeyBIM: Axis_Branch_Type2_Cmd).
- Axis Main 45: Gom trục đứng vào ống chính nằm ngang/dốc bằng Y-45° + nhánh 45° + 2 Cút 45° (KeyBIM: Axis_Main45_Cmd).
- Axis Main 90: Gom trục đứng vào ống chính nằm ngang/dốc bằng Y-45° + Cút 45° + nhánh 90° + 2 Cút 45° (KeyBIM: Axis_Main90_Cmd).
- Axis Main 180: Gom trục đứng vào ống chính nằm ngang/dốc bằng Y-45° + Cút 45° hồi song song + 2 Cút 45° (KeyBIM: Axis_Main180_Cmd).
"""

import math
import itertools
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


def get_pipe_line(pipe):
    curve = pipe.Location.Curve
    if isinstance(curve, DB.Line):
        return curve
    return DB.Line.CreateBound(curve.GetEndPoint(0), curve.GetEndPoint(1))


def make_tee_safe(doc, p1, p2, p_branch, pt):
    c1 = conn_utils.find_nearest_connector(p1, pt, open_only=True)
    c2 = conn_utils.find_nearest_connector(p2, pt, open_only=True)
    c3 = conn_utils.find_nearest_connector(p_branch, pt, open_only=True)
    if not (c1 and c2 and c3):
        raise RuntimeError("Không tìm đủ 3 cổng hở để tạo Tê trên trục đứng.")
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
                if hasattr(doc, "Regenerate"):
                    doc.Regenerate()
                conn_utils.verify_fitting_and_connectors(tee, (c1, c2, c3), label="Tê trục đứng")
                commit_status = st.Commit()
                if (
                    not hasattr(DB, "TransactionStatus")
                    or commit_status is None
                    or commit_status == DB.TransactionStatus.Committed
                ):
                    conn_utils.verify_fitting_and_connectors(tee, (c1, c2, c3), label="Tê trục đứng")
                    return tee
        except Exception:
            pass
        if conn_utils.is_tx_started(st, db_mod=DB):
            try:
                st.RollBack()
            except Exception:
                pass
    raise RuntimeError("Không thể tạo và kết nối kín Tê trên trục đứng.")


def _run_axis_tx(doc, group_name, tx_name, action_fn):
    """Chạy một thao tác Connect Axis qua conn_utils.run_guarded_tx an toàn."""
    return conn_utils.run_guarded_tx(
        doc,
        group_name,
        tx_name,
        action_fn,
        warning_preprocessor=WarningSwallower(),
        alert_title="Connect Axis",
        logger=logger,
        revit_mod=revit,
        db_mod=DB,
        forms_mod=forms,
    )


def _make_elbow_at(doc, pipe_a, pipe_b, corner_pt):
    c1 = conn_utils.find_nearest_connector(pipe_a, corner_pt, open_only=True)
    c2 = conn_utils.find_nearest_connector(pipe_b, corner_pt, open_only=True)
    if not (c1 and c2):
        raise RuntimeError("Không tìm đủ 2 cổng hở để tạo Cút 45°.")
    elbow = doc.Create.NewElbowFitting(c1, c2)
    if hasattr(doc, "Regenerate"):
        doc.Regenerate()
    return conn_utils.verify_fitting_and_connectors(elbow, (c1, c2), label="Cút 45°")


def _resolve_main_basis(pt_proj, pt_inter, low_end, slope):
    """Tính các vector đơn vị mặt bằng từ ống chính hướng về ống đứng và về đầu thấp."""
    dx_m = low_end.X - pt_proj.X
    dy_m = low_end.Y - pt_proj.Y
    len_m_xy = math.hypot(dx_m, dy_m)
    if len_m_xy <= 1e-6:
        raise ValueError("Không xác định được hướng xuôi dòng của ống chính.")
    ux = dx_m / len_m_xy
    uy = dy_m / len_m_xy
    actual_slope_drop = (low_end.Z - pt_proj.Z) / len_m_xy
    slope_up = max(0.0, float(slope) if slope is not None else abs(actual_slope_drop))

    dx_p = pt_inter.X - pt_proj.X
    dy_p = pt_inter.Y - pt_proj.Y
    dist_perp = math.hypot(dx_p, dy_p)
    if dist_perp <= 1e-6:
        raise ValueError("Trục đứng đang nằm trùng tim ống chính; hãy dùng lệnh cắt Tê trực tiếp.")
    px = dx_p / dist_perp
    py = dy_p / dist_perp
    return ux, uy, actual_slope_drop, slope_up, px, py, dist_perp


def build_axis_main_45_points(pt_proj, pt_inter, low_end, kc1, slope, xyz_cls=None, min_seg_ft=None):
    """Tính tọa độ điểm cắt & các co 45° cho KeyBIM Axis_Main45_Cmd."""
    make_pt = xyz_cls or DB.XYZ
    min_len = min_seg_ft if min_seg_ft is not None else mm_to_feet(20.0)
    ux, uy, drop, slope_up, _, _, dist_perp = _resolve_main_basis(pt_proj, pt_inter, low_end, slope)

    pt_split = make_pt(
        pt_proj.X + ux * dist_perp,
        pt_proj.Y + uy * dist_perp,
        pt_proj.Z + dist_perp * drop,
    )
    dx_45 = pt_inter.X - pt_split.X
    dy_45 = pt_inter.Y - pt_split.Y
    len_45 = math.hypot(dx_45, dy_45)
    if len_45 <= kc1 + min_len:
        raise ValueError("Khoảng cách từ ống chính tới trục đứng quá nhỏ cho Axis Main 45.")
    vx = dx_45 / len_45
    vy = dy_45 / len_45
    len_turn = len_45 - kc1
    pt_turn = make_pt(
        pt_split.X + vx * len_turn,
        pt_split.Y + vy * len_turn,
        pt_split.Z + len_turn * slope_up,
    )
    pt_stack_top = make_pt(
        pt_inter.X,
        pt_inter.Y,
        pt_turn.Z + kc1 * slope_up + kc1,
    )
    return {
        "pt_split": pt_split,
        "pt_elbow_mid": None,
        "pt_turn": pt_turn,
        "pt_stack_top": pt_stack_top,
    }


def build_axis_main_90_points(pt_proj, pt_inter, low_end, kc1, kc2, slope, xyz_cls=None, min_seg_ft=None):
    """Tính tọa độ điểm cắt & các co 45° cho KeyBIM Axis_Main90_Cmd."""
    make_pt = xyz_cls or DB.XYZ
    min_len = min_seg_ft if min_seg_ft is not None else mm_to_feet(20.0)
    ux, uy, drop, slope_up, px, py, dist_perp = _resolve_main_basis(pt_proj, pt_inter, low_end, slope)
    if dist_perp <= kc2 + kc1 + min_len:
        raise ValueError("Khoảng cách từ ống chính tới trục đứng quá nhỏ cho Axis Main 90.")

    pt_split = make_pt(
        pt_proj.X + ux * kc2,
        pt_proj.Y + uy * kc2,
        pt_proj.Z + kc2 * drop,
    )
    pt_elbow_mid = make_pt(
        pt_proj.X + px * kc2,
        pt_proj.Y + py * kc2,
        pt_split.Z + (kc2 * math.sqrt(2.0)) * slope_up,
    )
    len_90 = (dist_perp - kc1) - kc2
    pt_turn = make_pt(
        pt_proj.X + px * (dist_perp - kc1),
        pt_proj.Y + py * (dist_perp - kc1),
        pt_elbow_mid.Z + len_90 * slope_up,
    )
    pt_stack_top = make_pt(
        pt_inter.X,
        pt_inter.Y,
        pt_turn.Z + kc1 * slope_up + kc1,
    )
    return {
        "pt_split": pt_split,
        "pt_elbow_mid": pt_elbow_mid,
        "pt_turn": pt_turn,
        "pt_stack_top": pt_stack_top,
    }


def build_axis_main_180_points(pt_proj, pt_inter, low_end, kc1, slope, xyz_cls=None, min_seg_ft=None):
    """Tính tọa độ điểm cắt & các co 45° hồi song song cho KeyBIM Axis_Main180_Cmd."""
    make_pt = xyz_cls or DB.XYZ
    min_len = min_seg_ft if min_seg_ft is not None else mm_to_feet(20.0)
    ux, uy, drop, slope_up, _, _, dist_perp = _resolve_main_basis(pt_proj, pt_inter, low_end, slope)
    if dist_perp <= min_len:
        raise ValueError("Khoảng cách từ ống chính tới trục đứng quá nhỏ cho Axis Main 180.")

    offset_180 = (1.0 + math.sqrt(2.0)) * kc1
    d_split = offset_180 + dist_perp
    pt_split = make_pt(
        pt_proj.X + ux * d_split,
        pt_proj.Y + uy * d_split,
        pt_proj.Z + d_split * drop,
    )
    pt_elbow_mid = make_pt(
        pt_inter.X + ux * offset_180,
        pt_inter.Y + uy * offset_180,
        pt_split.Z + (dist_perp * math.sqrt(2.0)) * slope_up,
    )
    len_par = offset_180 - kc1
    pt_turn = make_pt(
        pt_inter.X + ux * kc1,
        pt_inter.Y + uy * kc1,
        pt_elbow_mid.Z + len_par * slope_up,
    )
    pt_stack_top = make_pt(
        pt_inter.X,
        pt_inter.Y,
        pt_turn.Z + kc1 * slope_up + kc1,
    )
    return {
        "pt_split": pt_split,
        "pt_elbow_mid": pt_elbow_mid,
        "pt_turn": pt_turn,
        "pt_stack_top": pt_stack_top,
    }


def connect_branch_to_vertical_stack(uidoc, use_wye=True):
    """
    Nối ống nhánh ngang vào trục đứng chuẩn giải thuật mặt phẳng 3D KeyMEP (Lặp liên tục đến khi bấm ESC):
    """
    doc = uidoc.Document
    while True:
        try:
            ref_branch = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element, PipeSelectionFilter(), "Bước 1: Chọn ỐNG NHÁNH NGANG (Bấm ESC để hoàn tất):")
            ref_stack = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element, PipeSelectionFilter(), "Bước 2: Chọn ỐNG ĐỨNG TRỤC CHÍNH (Stack) (Bấm ESC để hoàn tất):")
        except OperationCanceledException:
            break

        pipe_branch = doc.GetElement(ref_branch)
        pipe_stack = doc.GetElement(ref_stack)

        if pipe_branch.Id == pipe_stack.Id:
            forms.alert("Vui lòng chọn 2 ống khác nhau.", title="Connect Axis")
            continue

        line_b = get_pipe_line(pipe_branch)
        line_s = get_pipe_line(pipe_stack)

        dir_b = (line_b.GetEndPoint(1) - line_b.GetEndPoint(0)).Normalize()
        dir_s = (line_s.GetEndPoint(1) - line_s.GetEndPoint(0)).Normalize()

        # Tự động đảo nếu người dùng chọn trục đứng trước rồi mới chọn ống nhánh ngang
        if abs(dir_b.Z) > 0.8 and abs(dir_s.Z) < 0.8:
            pipe_branch, pipe_stack = pipe_stack, pipe_branch
            line_b, line_s = line_s, line_b
            dir_b, dir_s = dir_s, dir_b

        # Dựng mặt phẳng vuông góc với ống nhánh đi qua trục ống đứng (Chuẩn KeyMEP Axis_Branch_Type1/Type2)
        normal_plane = dir_b.CrossProduct(dir_s).CrossProduct(dir_s)
        if normal_plane.GetLength() < 1e-6:
            forms.alert("Ống nhánh và ống trục đứng song song nhau.", title="Connect Axis")
            continue
        normal_plane = normal_plane.Normalize()
        plane_stack = DB.Plane.CreateByNormalAndOrigin(normal_plane, line_s.GetEndPoint(0))

        # Giao điểm của đường thẳng vô hạn ống nhánh với mặt phẳng chứa trục đứng (giữ nguyên độ dốc ống nhánh!)
        pt_on_branch_plane = conn_utils.line_intersect_plane(line_b, plane_stack)
        if pt_on_branch_plane is None:
            forms.alert("Không tìm được giao điểm giữa ống nhánh và trục đứng.", title="Connect Axis")
            continue

        # Giao điểm tương ứng trên trục ống đứng cùng cao độ với pt_on_branch_plane
        plane_horiz = DB.Plane.CreateByNormalAndOrigin(dir_s, pt_on_branch_plane)
        pt_axis_conn = conn_utils.line_intersect_plane(line_s, plane_horiz)
        if pt_axis_conn is None:
            p0_s = line_s.GetEndPoint(0)
            pt_axis_conn = DB.XYZ(p0_s.X, p0_s.Y, pt_on_branch_plane.Z)

        def _action():
            if use_wye:
                # Chuẩn KeyMEP Axis_Branch_Type1_Cmd: 1 Tê Y + 1 Cút 45°
                p0_b = line_b.GetEndPoint(0)
                p1_b = line_b.GetEndPoint(1)
                far_b = p0_b if p0_b.DistanceTo(pt_axis_conn) > p1_b.DistanceTo(pt_axis_conn) else p1_b
                dir_from_stack = (far_b - pt_axis_conn)
                dir_horiz = DB.XYZ(dir_from_stack.X, dir_from_stack.Y, 0.0)
                if dir_horiz.GetLength() > 1e-6:
                    dir_away = (far_b - pt_on_branch_plane).Normalize()
                else:
                    dir_away = dir_b

                dia_b = conn_utils.get_diameter(pipe_branch)
                offset_45 = max(mm_to_feet(200.0), dia_b * 2.5)

                pt_elbow45 = pt_axis_conn + dir_away.Multiply(offset_45)
                horiz_dist = DB.XYZ(pt_elbow45.X - pt_axis_conn.X, pt_elbow45.Y - pt_axis_conn.Y, 0.0).GetLength()
                pt_wye = DB.XYZ(pt_axis_conn.X, pt_axis_conn.Y, pt_elbow45.Z - horiz_dist)

                conn_utils.extend_pipe(pipe_branch, pt_elbow45)
                conn_utils.ensure_point_on_pipe_for_break(pipe_stack, pt_wye, margin_ft=mm_to_feet(50.0))

                new_s_id = PlumbingUtils.BreakCurve(doc, pipe_stack.Id, pt_wye)
                if new_s_id is None or new_s_id == DB.ElementId.InvalidElementId:
                    raise RuntimeError("Không thể chia đoạn ống đứng để đặt Tê Y.")
                doc.Regenerate()
                pipe_s2 = doc.GetElement(new_s_id)
                if pipe_s2 is None:
                    raise RuntimeError("Không tìm thấy đoạn ống đứng sau khi chia.")

                sys_id = conn_utils.get_system_type_id_strict(pipe_branch)
                type_id = pipe_branch.GetTypeId()
                level_id = pipe_branch.ReferenceLevel.Id if pipe_branch.ReferenceLevel else conn_utils.get_nearest_level_id(doc, pt_wye.Z)

                pipe_slope = Pipe.Create(doc, sys_id, type_id, level_id, pt_elbow45, pt_wye)
                conn_utils.set_diameter(pipe_slope, dia_b)
                doc.Regenerate()

                _make_elbow_at(doc, pipe_branch, pipe_slope, pt_elbow45)
                tee = make_tee_safe(doc, pipe_stack, pipe_s2, pipe_slope, pt_wye)
            else:
                # Chuẩn KeyMEP Axis_Branch_Type2_Cmd: Nối thẳng vuông góc bằng 1 Tê trên trục đứng
                conn_utils.extend_pipe(pipe_branch, pt_axis_conn)
                conn_utils.ensure_point_on_pipe_for_break(pipe_stack, pt_axis_conn, margin_ft=mm_to_feet(50.0))

                new_s_id = PlumbingUtils.BreakCurve(doc, pipe_stack.Id, pt_axis_conn)
                if new_s_id is None or new_s_id == DB.ElementId.InvalidElementId:
                    raise RuntimeError("Không thể chia đoạn ống đứng để đặt Tê 90°.")
                doc.Regenerate()
                pipe_s2 = doc.GetElement(new_s_id)
                if pipe_s2 is None:
                    raise RuntimeError("Không tìm thấy đoạn ống đứng sau khi chia.")

                tee = make_tee_safe(doc, pipe_stack, pipe_s2, pipe_branch, pt_axis_conn)
            return "Connect Axis thanh cong! Tee Id={}".format(conn_utils.get_id_val(tee.Id))

        _run_axis_tx(doc, "[PYKHANG] Connect Axis", "Connect Axis", _action)


def _connect_stack_to_main(uidoc, mode):
    """Nối đáy ống đứng vào ống chính ngang/dốc theo chế độ Main 45 / 90 / 180 (chuẩn KeyBIM)."""
    doc = uidoc.Document
    while True:
        try:
            ref_1 = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element,
                PipeSelectionFilter(),
                "Bước 1: Chọn ỐNG ĐỨNG (Stack) (Bấm ESC để hoàn tất):",
            )
            ref_2 = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element,
                PipeSelectionFilter(),
                "Bước 2: Chọn ỐNG CHÍNH nằm ngang/dốc (Main) (Bấm ESC để hoàn tất):",
            )
        except OperationCanceledException:
            break

        pipe_stack = doc.GetElement(ref_1)
        pipe_main = doc.GetElement(ref_2)
        if pipe_stack.Id == pipe_main.Id:
            forms.alert("Vui lòng chọn 2 ống khác nhau.", title="Connect Axis")
            continue

        line_s = get_pipe_line(pipe_stack)
        line_m = get_pipe_line(pipe_main)
        dir_s = (line_s.GetEndPoint(1) - line_s.GetEndPoint(0)).Normalize()
        dir_m = (line_m.GetEndPoint(1) - line_m.GetEndPoint(0)).Normalize()

        if abs(dir_s.Z) < 0.8 and abs(dir_m.Z) > 0.8:
            pipe_stack, pipe_main = pipe_main, pipe_stack
            line_s, line_m = line_m, line_s
            dir_s, dir_m = dir_m, dir_s

        if abs(dir_s.Z) <= 0.8 or abs(dir_m.Z) > 0.8:
            forms.alert("Vui lòng chọn 1 ống đứng và 1 ống chính nằm ngang/dốc.", title="Connect Axis")
            continue

        # Dùng mặt phẳng pháp tuyến ngang theo hướng ống chính để tìm hình chiếu chính xác ngay cả khi main có độ dốc
        horiz_norm = DB.XYZ(dir_m.X, dir_m.Y, 0.0)
        if horiz_norm.GetLength() <= 1e-6:
            forms.alert("Không xác định được phương ngang của ống chính.", title="Connect Axis")
            continue
        horiz_norm = horiz_norm.Normalize()

        mid_s = line_s.GetEndPoint(0)
        plane_perp = DB.Plane.CreateByNormalAndOrigin(horiz_norm, mid_s)
        pt_proj = conn_utils.line_intersect_plane(line_m, plane_perp)
        if pt_proj is None:
            forms.alert("Không tìm được điểm chiếu vuông góc trên ống chính.", title="Connect Axis")
            continue

        plane_z = DB.Plane.CreateByNormalAndOrigin(DB.XYZ.BasisZ, pt_proj)
        pt_inter = conn_utils.line_intersect_plane(line_s, plane_z)
        if pt_inter is None:
            pt_inter = DB.XYZ(mid_s.X, mid_s.Y, pt_proj.Z)

        p_m0, p_m1 = line_m.GetEndPoint(0), line_m.GetEndPoint(1)
        if abs(p_m0.Z - p_m1.Z) > 1e-6:
            low_end = p_m0 if p_m0.Z < p_m1.Z else p_m1
        else:
            low_end = p_m0 if p_m0.DistanceTo(pt_proj) >= p_m1.DistanceTo(pt_proj) else p_m1

        p_slope = pipe_main.get_Parameter(DB.BuiltInParameter.RBS_PIPE_SLOPE)
        if p_slope and p_slope.HasValue:
            slope = abs(p_slope.AsDouble())
        else:
            h_main = math.hypot(p_m1.X - p_m0.X, p_m1.Y - p_m0.Y)
            slope = abs(p_m1.Z - p_m0.Z) / h_main if h_main > 1e-6 else 0.0

        dia_b = conn_utils.get_diameter(pipe_stack)
        kc1 = conn_utils.get_kc1(pipe_stack) or max(mm_to_feet(50.0), dia_b * 1.1)
        kc2 = conn_utils.get_kc2(pipe_stack, pipe_main) or kc1

        try:
            if mode == "main45":
                pts = build_axis_main_45_points(pt_proj, pt_inter, low_end, kc1, slope)
            elif mode == "main90":
                pts = build_axis_main_90_points(pt_proj, pt_inter, low_end, kc1, kc2, slope)
            else:
                pts = build_axis_main_180_points(pt_proj, pt_inter, low_end, kc1, slope)
        except ValueError as vex:
            forms.alert(str(vex), title="Connect Axis")
            continue

        def _action():
            pt_split = pts["pt_split"]
            pt_mid = pts["pt_elbow_mid"]
            pt_turn = pts["pt_turn"]
            pt_stack_top = pts["pt_stack_top"]

            conn_utils.ensure_point_on_pipe_for_break(pipe_main, pt_split, margin_ft=mm_to_feet(50.0))
            new_m_id = PlumbingUtils.BreakCurve(doc, pipe_main.Id, pt_split)
            if new_m_id is None or new_m_id == DB.ElementId.InvalidElementId:
                raise RuntimeError("Không thể chia đoạn ống chính để đặt Tê Y.")
            doc.Regenerate()
            pipe_m2 = doc.GetElement(new_m_id)
            if pipe_m2 is None:
                raise RuntimeError("Không tìm thấy đoạn ống chính sau khi chia.")

            conn_utils.extend_pipe(pipe_stack, pt_stack_top)

            sys_id = conn_utils.get_system_type_id_strict(pipe_stack)
            type_id = pipe_stack.GetTypeId()
            level_id = pipe_stack.ReferenceLevel.Id if pipe_stack.ReferenceLevel else conn_utils.get_nearest_level_id(doc, pt_split.Z)

            if pt_mid is not None:
                p_first = Pipe.Create(doc, sys_id, type_id, level_id, pt_split, pt_mid)
                p_second = Pipe.Create(doc, sys_id, type_id, level_id, pt_mid, pt_turn)
                p_rise = Pipe.Create(doc, sys_id, type_id, level_id, pt_turn, pt_stack_top)
                for seg in (p_first, p_second, p_rise):
                    conn_utils.set_diameter(seg, dia_b)
                doc.Regenerate()
                _make_elbow_at(doc, p_first, p_second, pt_mid)
                _make_elbow_at(doc, p_second, p_rise, pt_turn)
            else:
                p_first = Pipe.Create(doc, sys_id, type_id, level_id, pt_split, pt_turn)
                p_rise = Pipe.Create(doc, sys_id, type_id, level_id, pt_turn, pt_stack_top)
                for seg in (p_first, p_rise):
                    conn_utils.set_diameter(seg, dia_b)
                doc.Regenerate()
                _make_elbow_at(doc, p_first, p_rise, pt_turn)

            _make_elbow_at(doc, p_rise, pipe_stack, pt_stack_top)
            tee = make_tee_safe(doc, pipe_main, pipe_m2, p_first, pt_split)
            return "Connect Axis ({}) thanh cong! Tee Id={}".format(mode, conn_utils.get_id_val(tee.Id))

        _run_axis_tx(
            doc,
            "[PYKHANG] Connect Axis " + mode.upper(),
            "Connect Axis " + mode.upper(),
            _action,
        )


def run_axis_wye(uidoc):
    connect_branch_to_vertical_stack(uidoc, use_wye=True)


def run_axis_90(uidoc):
    connect_branch_to_vertical_stack(uidoc, use_wye=False)


def run_axis_main_45(uidoc):
    _connect_stack_to_main(uidoc, "main45")


def run_axis_main_90(uidoc):
    _connect_stack_to_main(uidoc, "main90")


def run_axis_main_180(uidoc):
    _connect_stack_to_main(uidoc, "main180")
