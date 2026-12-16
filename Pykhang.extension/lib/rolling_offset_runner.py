# -*- coding: utf-8 -*-
"""
rolling_offset_runner.py
Engine ket noi 2 ong Pipe bang Rolling Offset (45 do, 90 do) hoac Offset vuong goc,
tu dong chen Reducer (NewTransitionFitting) neu 2 ong khac duong kinh.
Tham chieu: PLB (PipeRollingOffset*).
"""
import math
from pyrevit import revit, DB, forms
from Autodesk.Revit.Exceptions import OperationCanceledException
import conn_utils
import mep_graph
import elbow_probe
import branch_runner
from branch_runner import (
    WarningSwallower,
    get_open_c_nearest,
    get_pipe_line,
    get_two_pipes,
)
from unit_converter import mm_to_feet


def _set_pipe_diameter(pipe, diam_ft):
    param = pipe.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM)
    if param and not param.IsReadOnly:
        param.Set(diam_ft)


def _xy_vec(p_from, p_to):
    return DB.XYZ(p_to.X - p_from.X, p_to.Y - p_from.Y, 0.0)


def _intersect_2d_lines(p1, p2, p3, p4):
    """Tim giao diem (X, Y, 0) cua 2 duong thang vo han tren mat phang XY."""
    x1, y1 = p1.X, p1.Y
    x2, y2 = p2.X, p2.Y
    x3, y3 = p3.X, p3.Y
    x4, y4 = p4.X, p4.Y

    denom = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
    if abs(denom) < 1e-9:
        return None

    px = ((x1 * y2 - y1 * x2) * (x3 - x4) - (x1 - x2) * (x3 * y4 - y3 * x4)) / denom
    py = ((x1 * y2 - y1 * x2) * (y3 - y4) - (y1 - y2) * (x3 * y4 - y3 * x4)) / denom
    return DB.XYZ(px, py, 0.0)


def _eval_z_at_xy(p_a, p_b, pt_xy):
    """Noi suy Z tren duong thang 3D (p_a -> p_b) tai vi tri chieu bang pt_xy."""
    dx = p_b.X - p_a.X
    dy = p_b.Y - p_a.Y
    len_sq = dx * dx + dy * dy
    if len_sq < 1e-12:
        return 0.5 * (p_a.Z + p_b.Z)
    t = ((pt_xy.X - p_a.X) * dx + (pt_xy.Y - p_a.Y) * dy) / len_sq
    return p_a.Z + t * (p_b.Z - p_a.Z)


def _pick_near_far(line, ref_pt):
    p0 = line.GetEndPoint(0)
    p1 = line.GetEndPoint(1)
    d0 = math.hypot(p0.X - ref_pt.X, p0.Y - ref_pt.Y)
    d1 = math.hypot(p1.X - ref_pt.X, p1.Y - ref_pt.Y)
    if d0 <= d1:
        return p0, p1
    return p1, p0


def _project_point_on_infinite_line(pt, l_start, l_end):
    v = l_end - l_start
    len_sq = v.DotProduct(v)
    if len_sq < 1e-12:
        return l_start
    t = (pt - l_start).DotProduct(v) / len_sq
    return l_start + v.Multiply(t)


def solve_parallel_offset_90(p1_near, p1_far, p2_near, p2_far):
    """Tinh 2 diem uon (turn1, turn2) cho 2 ong song song noi vuong goc 90 do."""
    q1 = _project_point_on_infinite_line(p1_near, p2_far, p2_near)
    w = q1 - p1_near
    if w.GetLength() < mm_to_feet(35.0):
        return None
    u2 = (p2_near - p2_far).Normalize()
    if (q1 - p2_far).DotProduct(u2) < mm_to_feet(50.0):
        q2 = _project_point_on_infinite_line(p2_near, p1_far, p1_near)
        u1 = (p1_near - p1_far).Normalize()
        if (q2 - p1_far).DotProduct(u1) < mm_to_feet(50.0):
            return None
        return q2, p2_near
    return p1_near, q1


def solve_parallel_offset_45(p1_near, p1_far, p2_near, p2_far):
    """Tinh 2 diem uon (turn1, turn2) cho 2 ong song song noi Rolling Offset 45 do trong 3D."""
    u1 = (p1_near - p1_far).Normalize()
    q1 = _project_point_on_infinite_line(p1_near, p2_far, p2_near)
    w = q1 - p1_near
    d_perp = w.GetLength()
    if d_perp < mm_to_feet(35.0):
        return None

    u2 = (p2_near - p2_far).Normalize()
    cand_plus = q1 + u1.Multiply(d_perp)
    cand_minus = q1 - u1.Multiply(d_perp)

    valid_plus = (cand_plus - p2_far).DotProduct(u2) >= mm_to_feet(50.0)
    valid_minus = (cand_minus - p2_far).DotProduct(u2) >= mm_to_feet(50.0)

    if u1.DotProduct(u2) < 0:
        if valid_plus:
            return p1_near, cand_plus
        if valid_minus:
            return p1_near, cand_minus
    else:
        if valid_plus and valid_minus:
            if cand_plus.DistanceTo(p2_near) <= cand_minus.DistanceTo(p2_near):
                return p1_near, cand_plus
            return p1_near, cand_minus
        if valid_plus:
            return p1_near, cand_plus
        if valid_minus:
            return p1_near, cand_minus

    return None


def solve_intersecting_offset(line1, line2, use_45=False):
    """Tinh (near1, far1, turn1, near2, far2, turn2) cho 2 ong cat nhau tren mat bang."""
    p1a, p1b = line1.GetEndPoint(0), line1.GetEndPoint(1)
    p2a, p2b = line2.GetEndPoint(0), line2.GetEndPoint(1)
    pc = _intersect_2d_lines(p1a, p1b, p2a, p2b)
    if pc is None:
        return None

    near1, far1 = _pick_near_far(line1, pc)
    near2, far2 = _pick_near_far(line2, pc)

    z1 = _eval_z_at_xy(far1, near1, pc)
    z2 = _eval_z_at_xy(far2, near2, pc)
    dz = z2 - z1

    if abs(dz) < mm_to_feet(10.0):
        mid_z = 0.5 * (z1 + z2)
        turn = DB.XYZ(pc.X, pc.Y, mid_z)
        return near1, far1, turn, near2, far2, turn

    turn1 = DB.XYZ(pc.X, pc.Y, z1)
    if not use_45:
        turn2 = DB.XYZ(pc.X, pc.Y, z2)
        return near1, far1, turn1, near2, far2, turn2

    v2_xy = _xy_vec(pc, far2)
    if v2_xy.GetLength() < 1e-9:
        return None
    u2_xy = v2_xy.Normalize()
    offset_xy = u2_xy.Multiply(abs(dz))
    turn2 = DB.XYZ(pc.X + offset_xy.X, pc.Y + offset_xy.Y, z2)
    return near1, far1, turn1, near2, far2, turn2


def compute_reducer_points(turn2, far2, d1_ft, d2_ft):
    """Tinh (stub_end, p2_trim_pt) doc theo ong 2 khi d1 != d2."""
    v2 = far2 - turn2
    if v2.GetLength() < 1e-9:
        return None
    u2 = v2.Normalize()
    stub_len = mm_to_feet(60.0)
    trans_gap = max(mm_to_feet(25.0), abs(d1_ft - d2_ft) * 1.5)
    if v2.GetLength() <= stub_len + trans_gap + mm_to_feet(30.0):
        return None
    stub_end = turn2 + u2.Multiply(stub_len)
    p2_trim = stub_end + u2.Multiply(trans_gap)
    return stub_end, p2_trim


def _get_pipe_specs(pipe):
    sys_param = pipe.get_Parameter(DB.BuiltInParameter.RBS_PIPING_SYSTEM_TYPE_PARAM)
    sys_id = sys_param.AsElementId() if sys_param else DB.ElementId.InvalidElementId
    type_id = pipe.GetTypeId()
    lvl_id = pipe.ReferenceLevel.Id if pipe.ReferenceLevel else pipe.LevelId
    diam_param = pipe.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM)
    diam = diam_param.AsDouble() if diam_param else mm_to_feet(50.0)
    return sys_id, type_id, lvl_id, diam


def _verify_fittings_and_ports(doc, fittings, connectors):
    if hasattr(doc, "Regenerate"):
        doc.Regenerate()
    try:
        for fit in fittings:
            conn_utils.verify_fitting_and_connectors(fit, label="Phụ kiện Rolling Offset")
        conn_utils.verify_elements_connected(connectors=connectors, label="Rolling Offset")
        return True
    except RuntimeError:
        return False


def _connect_with_optional_reducer(doc, p1, p2, turn1, turn2):
    """Cat/keo 2 ong toi turn1, turn2, tao doan noi giua va chen Elbow + Transition neu khac size."""
    sys1, type1, lvl1, d1 = _get_pipe_specs(p1)
    _, _, _, d2 = _get_pipe_specs(p2)
    diff_diam = abs(d1 - d2) > mm_to_feet(0.5)

    line1 = get_pipe_line(p1)
    line2 = get_pipe_line(p2)
    near1, _ = _pick_near_far(line1, turn1)
    near2, far2 = _pick_near_far(line2, turn2)

    # Coplanar single-elbow case
    if turn1.DistanceTo(turn2) < mm_to_feet(10.0):
        if not diff_diam:
            branch_runner.trim_branch_pipe(p1, near1, turn1)
            branch_runner.trim_branch_pipe(p2, near2, turn2)
            doc.Regenerate()
            c1 = get_open_c_nearest(p1, turn1)
            c2 = get_open_c_nearest(p2, turn2)
            if not c1 or not c2:
                return False
            el = doc.Create.NewElbowFitting(c1, c2)
            return _verify_fittings_and_ports(doc, (el,), (c1, c2))
        else:
            red_pts = compute_reducer_points(turn2, far2, d1, d2)
            if not red_pts:
                return False
            stub_end, p2_trim = red_pts
            branch_runner.trim_branch_pipe(p1, near1, turn1)
            branch_runner.trim_branch_pipe(p2, near2, p2_trim)
            stub = DB.Plumbing.Pipe.Create(doc, sys1, type1, lvl1, turn2, stub_end)
            _set_pipe_diameter(stub, d1)
            doc.Regenerate()
            c1 = get_open_c_nearest(p1, turn1)
            cs_a = get_open_c_nearest(stub, turn2)
            cs_b = get_open_c_nearest(stub, stub_end)
            c2 = get_open_c_nearest(p2, p2_trim)
            if not c1 or not cs_a or not cs_b or not c2:
                return False
            el = doc.Create.NewElbowFitting(c1, cs_a)
            tr = doc.Create.NewTransitionFitting(cs_b, c2)
            return _verify_fittings_and_ports(doc, (el, tr), (c1, cs_a, cs_b, c2))

    # Two-elbow offset case (turn1 != turn2)
    branch_runner.trim_branch_pipe(p1, near1, turn1)
    mid_pipe = DB.Plumbing.Pipe.Create(doc, sys1, type1, lvl1, turn1, turn2)
    _set_pipe_diameter(mid_pipe, d1)

    if not diff_diam:
        branch_runner.trim_branch_pipe(p2, near2, turn2)
        doc.Regenerate()
        c1 = get_open_c_nearest(p1, turn1)
        cm1 = get_open_c_nearest(mid_pipe, turn1)
        cm2 = get_open_c_nearest(mid_pipe, turn2)
        c2 = get_open_c_nearest(p2, turn2)
        if not c1 or not cm1 or not cm2 or not c2:
            return False
        el1 = doc.Create.NewElbowFitting(c1, cm1)
        el2 = doc.Create.NewElbowFitting(cm2, c2)
        return _verify_fittings_and_ports(doc, (el1, el2), (c1, cm1, cm2, c2))
    else:
        red_pts = compute_reducer_points(turn2, far2, d1, d2)
        if not red_pts:
            return False
        stub_end, p2_trim = red_pts
        branch_runner.trim_branch_pipe(p2, near2, p2_trim)
        stub = DB.Plumbing.Pipe.Create(doc, sys1, type1, lvl1, turn2, stub_end)
        _set_pipe_diameter(stub, d1)
        doc.Regenerate()
        c1 = get_open_c_nearest(p1, turn1)
        cm1 = get_open_c_nearest(mid_pipe, turn1)
        cm2 = get_open_c_nearest(mid_pipe, turn2)
        cs_a = get_open_c_nearest(stub, turn2)
        cs_b = get_open_c_nearest(stub, stub_end)
        c2 = get_open_c_nearest(p2, p2_trim)
        if not c1 or not cm1 or not cm2 or not cs_a or not cs_b or not c2:
            return False
        el1 = doc.Create.NewElbowFitting(c1, cm1)
        el2 = doc.Create.NewElbowFitting(cm2, cs_a)
        tr = doc.Create.NewTransitionFitting(cs_b, c2)
        return _verify_fittings_and_ports(doc, (el1, el2, tr), (c1, cm1, cm2, cs_a, cs_b, c2))


def _is_parallel_2d(line1, line2):
    v1 = _xy_vec(line1.GetEndPoint(0), line1.GetEndPoint(1))
    v2 = _xy_vec(line2.GetEndPoint(0), line2.GetEndPoint(1))
    if v1.GetLength() < 1e-9 or v2.GetLength() < 1e-9:
        return False
    u1 = v1.Normalize()
    u2 = v2.Normalize()
    cross_z = abs(u1.X * u2.Y - u1.Y * u2.X)
    return cross_z < math.sin(math.radians(3.0))


def _pick_closest_ends_3d(line1, line2):
    pts1 = [line1.GetEndPoint(0), line1.GetEndPoint(1)]
    pts2 = [line2.GetEndPoint(0), line2.GetEndPoint(1)]
    best = None
    best_d = float("inf")
    for i in (0, 1):
        for j in (0, 1):
            d = pts1[i].DistanceTo(pts2[j])
            if d < best_d:
                best_d = d
                best = (pts1[i], pts1[1 - i], pts2[j], pts2[1 - j])
    return best


def _pt3(xyz):
    return (xyz.X, xyz.Y, xyz.Z)


def _check_real_elbows(doc, p1, p2, turn1, turn2):
    """Đo cút thật cỡ ống 1 (SubTransaction, hoàn tác) và báo nếu đoạn giữa / ống 1 quá ngắn."""
    l1, l2 = get_pipe_line(p1), get_pipe_line(p2)
    far1 = max((l1.GetEndPoint(0), l1.GetEndPoint(1)), key=lambda q: q.DistanceTo(turn1))
    far2 = max((l2.GetEndPoint(0), l2.GetEndPoint(1)), key=lambda q: q.DistanceTo(turn2))
    a1 = elbow_probe.deflection_deg(_pt3(far1), _pt3(turn1), _pt3(turn2))
    a2 = elbow_probe.deflection_deg(_pt3(turn1), _pt3(turn2), _pt3(far2))
    t1 = elbow_probe.takeoff(doc, p1, a1) if a1 > 1.0 else None
    t2 = elbow_probe.takeoff(doc, p1, a2) if a2 > 1.0 else None
    msgs = []
    mid = elbow_probe.segment_problem(turn1.DistanceTo(turn2), t1, t2, u"cút")
    if mid:
        msgs.append(mid)
    if t1 and far1.DistanceTo(turn1) < t1 - elbow_probe.EPS:
        msgs.append(u"Ống thứ nhất chỉ còn {:.0f} mm tới điểm uốn, cút cần {:.0f} mm.".format(
            far1.DistanceTo(turn1) * 304.8, t1 * 304.8))
    if msgs:
        raise ValueError(u"\n".join(msgs))


def _execute_rolling_offset(uidoc, mode_title, use_45, force_perpendicular=False):
    doc = uidoc.Document
    while True:
        p1, p2 = get_two_pipes(
            uidoc,
            "{}: Chọn ống thứ nhất (ESC để thoát):".format(mode_title),
            "{}: Chọn ống thứ hai (ESC để thoát):".format(mode_title),
        )
        if not (p1 and p2):
            break

        l1 = get_pipe_line(p1)
        l2 = get_pipe_line(p2)
        if not l1 or not l2:
            forms.alert("Không lấy được đường tim của ống.", title=mode_title)
            continue

        parallel = _is_parallel_2d(l1, l2)
        turns = None

        if parallel and not force_perpendicular:
            p1_near, p1_far, p2_near, p2_far = _pick_closest_ends_3d(l1, l2)
            if use_45:
                turns = solve_parallel_offset_45(p1_near, p1_far, p2_near, p2_far)
            else:
                turns = solve_parallel_offset_90(p1_near, p1_far, p2_near, p2_far)
        else:
            solved = solve_intersecting_offset(l1, l2, use_45=use_45 and not force_perpendicular)
            if solved:
                _, _, turn1, _, _, turn2 = solved
                turns = (turn1, turn2)
            elif parallel:
                p1_near, p1_far, p2_near, p2_far = _pick_closest_ends_3d(l1, l2)
                turns = solve_parallel_offset_90(p1_near, p1_far, p2_near, p2_far)

        if not turns:
            forms.alert("Không tìm được hình học Rolling Offset hợp lệ giữa 2 ống đã chọn.", title=mode_title)
            continue

        turn1, turn2 = turns

        tg = DB.TransactionGroup(doc, mode_title)
        t = DB.Transaction(doc, mode_title)
        try:
            tg_start = tg.Start()
            if hasattr(DB, "TransactionStatus") and tg_start is not None and tg_start != DB.TransactionStatus.Started:
                raise RuntimeError("Không thể khởi tạo TransactionGroup ({}).".format(tg_start))
            t_start = t.Start()
            if hasattr(DB, "TransactionStatus") and t_start is not None and t_start != DB.TransactionStatus.Started:
                raise RuntimeError("Không thể khởi tạo Transaction ({}).".format(t_start))
            conn_utils.apply_sync_failure_options(t, warning_preprocessor=WarningSwallower())

            mep_graph.release_joint(doc, p1, p2)  # đang nối sẵn: thay kiểu nối cũ
            _check_real_elbows(doc, p1, p2, turn1, turn2)
            ok = _connect_with_optional_reducer(doc, p1, p2, turn1, turn2)
            if not ok:
                outcome, notes = conn_utils.finish_tx_handles(t, tg, db_mod=DB)
                if outcome == "unresolved":
                    msg = "Giao dịch {} không thể hoàn tác an toàn ({}).".format(mode_title, "; ".join(notes))
                    forms.alert("Lỗi nghiêm trọng:\n{}".format(msg), title=mode_title)
                    raise RuntimeError(msg)
                forms.alert("Không thể tạo phụ kiện Elbow/Transition hoặc kết nối chưa kín tại vị trí này.", title=mode_title)
                continue

            commit_status = t.Commit()
            if hasattr(DB, "TransactionStatus") and commit_status is not None and commit_status != DB.TransactionStatus.Committed:
                raise RuntimeError("Giao dịch Revit không được xác nhận ({}).".format(commit_status))
            assim_status = tg.Assimilate()
            if hasattr(DB, "TransactionStatus") and assim_status is not None and assim_status != DB.TransactionStatus.Committed:
                raise RuntimeError("TransactionGroup không thể Assimilate ({}).".format(assim_status))
            for h in (t, tg):
                if h is not None and hasattr(h, "Dispose"):
                    try:
                        h.Dispose()
                    except Exception:
                        pass
        except Exception as ex:
            outcome, notes = conn_utils.finish_tx_handles(t, tg, db_mod=DB)
            if outcome == "unresolved":
                msg = "Giao dịch {} không thể hoàn tác an toàn ({}).".format(mode_title, "; ".join(notes) or ex)
                forms.alert("Lỗi nghiêm trọng khi kết nối Rolling Offset:\n{}".format(msg), title=mode_title)
                raise RuntimeError(msg)
            forms.alert("Lỗi khi kết nối Rolling Offset:\n{}".format(ex), title=mode_title)


def run_rolling_offset_45(uidoc):
    """Rolling Offset 45 độ (hỗ trợ cả 2 ống song song và 2 ống giao nhau khác cao độ)."""
    _execute_rolling_offset(uidoc, "Rolling Offset 45", use_45=True, force_perpendicular=False)


def run_rolling_offset_90(uidoc):
    """Rolling Offset 90 độ (hỗ trợ cả 2 ống song song và 2 ống giao nhau khác cao độ)."""
    _execute_rolling_offset(uidoc, "Rolling Offset 90", use_45=False, force_perpendicular=False)


def run_offset_perpendicular(uidoc):
    """Offset vuông góc giữa 2 ống giao nhau hoặc song song."""
    _execute_rolling_offset(uidoc, "Offset Perpendicular", use_45=False, force_perpendicular=True)
