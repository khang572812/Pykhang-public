# -*- coding: utf-8 -*-
"""Core pure-Python geometry and graph helpers for Pykhang MEP tools.

Compatible with IronPython 2.7 (pyRevit) and CPython 3.12+ (pytest).
No Revit API imports at module level.
"""
from __future__ import division

import math
import re
import unicodedata

from unit_converter import feet_to_mm, mm_to_feet


# ---------------------------------------------------------------------------
# 3D Vector Math Helpers (tuples of 3 floats)
# ---------------------------------------------------------------------------
def vec_add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def vec_sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def vec_scale(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def vec_dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def vec_cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def vec_len(a):
    return math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])


def vec_dist(a, b):
    return vec_len(vec_sub(a, b))


def vec_norm(a):
    length = vec_len(a)
    if length < 1e-12:
        raise ValueError("Zero-length vector cannot be normalized.")
    return (a[0] / length, a[1] / length, a[2] / length)


def _clamp(val, lo=-1.0, hi=1.0):
    if val < lo:
        return lo
    if val > hi:
        return hi
    return val


def perp_intersection(p0, p1, px):
    """Orthogonal projection of point px onto infinite line through p0 -> p1."""
    dx = p1[0] - p0[0]
    dy = p1[1] - p0[1]
    dz = p1[2] - p0[2]
    denom = dx * dx + dy * dy + dz * dz
    if denom < 1e-18:
        return (p0[0], p0[1], p0[2])
    t = ((px[0] - p0[0]) * dx + (px[1] - p0[1]) * dy + (px[2] - p0[2]) * dz) / denom
    return (p0[0] + t * dx, p0[1] + t * dy, p0[2] + t * dz)


def rodrigues_rotate(v, axis_dir, angle_rad):
    """Rotate vector v around unit axis_dir by angle_rad (right-hand rule)."""
    if abs(angle_rad) < 1e-12:
        return v
    k = vec_norm(axis_dir)
    cos_a = math.cos(angle_rad)
    sin_a = math.sin(angle_rad)
    k_dot_v = vec_dot(k, v)
    k_cross_v = vec_cross(k, v)
    return (
        v[0] * cos_a + k_cross_v[0] * sin_a + k[0] * k_dot_v * (1.0 - cos_a),
        v[1] * cos_a + k_cross_v[1] * sin_a + k[1] * k_dot_v * (1.0 - cos_a),
        v[2] * cos_a + k_cross_v[2] * sin_a + k[2] * k_dot_v * (1.0 - cos_a),
    )


def _any_perpendicular(v):
    d = vec_norm(v)
    ref = (0.0, 0.0, 1.0) if abs(d[2]) < 0.9 else (1.0, 0.0, 0.0)
    return vec_norm(vec_cross(d, ref))


# ---------------------------------------------------------------------------
# 1. Delete System LT (Microdesk)
# ---------------------------------------------------------------------------
def collect_unique_system_ids(system_id_values):
    """Return deduplicated positive ElementId integer values preserving order."""
    seen = set()
    result = []
    for val in system_id_values or []:
        if val is None or val <= 0 or val in seen:
            continue
        seen.add(val)
        result.append(val)
    return result


# ---------------------------------------------------------------------------
# 2. Align in 3D LT & Align Branch LT (Microdesk)
# ---------------------------------------------------------------------------
def solve_align_colinear(p0, d1, p2, d2, d1_basis_y=None):
    """Compute move + rotation to make moving connector collinear & facing stationary connector.

    Mirrors MicrodeskHelpers.AlignColinearMEPElements.
    """
    d1_n = vec_norm(d1)
    d2_n = vec_norm(d2)
    proj = perp_intersection(p0, vec_add(p0, d1_n), p2)
    translation = vec_sub(proj, p2)

    dot_val = _clamp(vec_dot(d1_n, d2_n))
    if round(dot_val, 10) == -1.0:
        return {
            "translation": translation,
            "pivot": proj,
            "axis_dir": None,
            "angle_rad": 0.0,
        }

    if round(dot_val, 10) == 1.0:
        axis_dir = vec_norm(d1_basis_y) if d1_basis_y and vec_len(d1_basis_y) > 1e-9 else _any_perpendicular(d1_n)
        angle_rad = math.pi
    else:
        cross = vec_cross(d1_n, d2_n)
        axis_dir = vec_norm(cross) if vec_len(cross) > 1e-12 else _any_perpendicular(d1_n)
        angle_rad = math.pi - math.acos(dot_val)

    return {
        "translation": translation,
        "pivot": proj,
        "axis_dir": axis_dir,
        "angle_rad": angle_rad,
    }


def intersection_two_vectors(upstream_branch, downstream_branch, downstream_main, upstream_main):
    """Midpoint of closest approach between two 3D lines (MicrodeskHelpers.IntersectionTwoVectors)."""
    v_main = vec_sub(upstream_main, downstream_main)
    v_branch = vec_sub(upstream_branch, downstream_branch)
    source = vec_sub(downstream_main, downstream_branch)
    num = vec_dot(v_main, v_main)
    num2 = vec_dot(v_main, v_branch)
    num3 = vec_dot(v_branch, v_branch)
    num4 = vec_dot(v_main, source)
    num5 = vec_dot(v_branch, source)
    num6 = num * num3 - num2 * num2
    if num6 < 1e-8:
        num7 = 0.0
        if num2 > num3 and abs(num2) > 1e-12:
            num8 = num4 / num2
        elif abs(num3) > 1e-12:
            num8 = num5 / num3
        else:
            num8 = 0.0
    else:
        num7 = (num2 * num5 - num3 * num4) / num6
        num8 = (num * num5 - num2 * num4) / num6
    pt_main = vec_add(downstream_main, vec_scale(v_main, num7))
    pt_branch = vec_add(downstream_branch, vec_scale(v_branch, num8))
    return (
        (pt_branch[0] - pt_main[0]) * 0.5 + pt_main[0],
        (pt_branch[1] - pt_main[1]) * 0.5 + pt_main[1],
        (pt_branch[2] - pt_main[2]) * 0.5 + pt_main[2],
    )


def solve_align_branch(
    main_origin,
    main_dir,
    branch_origin,
    branch_dir,
    main_far_origin=None,
    branch_far_origin=None,
):
    """Mirror Microdesk Align Branch LT (ThreeDeeBranchAlignLiteCommand / AlignIntersectingMEPElements).

    - Non-parallel 3D lines (branch + main, including sloped pipes and vertical risers):
      exact Microdesk IntersectionTwoVectors + PerpIntersection translation so the branch
      centerline intersects the main centerline without rotating or changing slope.
      (For horizontal branches, this is a pure Z elevation shift.)
    - Parallel 3D lines: pure Z elevation shift so parallel pipes never overlap in XY plan.
    """
    d1 = vec_norm(main_dir)
    d2 = vec_norm(branch_dir)
    m_far = main_far_origin if main_far_origin is not None else vec_sub(main_origin, d1)
    if vec_dist(m_far, main_origin) < 1e-9:
        m_far = vec_sub(main_origin, d1)

    b_far = branch_far_origin if branch_far_origin is not None else vec_sub(branch_origin, d2)
    if vec_dist(b_far, branch_origin) < 1e-9:
        b_far = vec_sub(branch_origin, d2)

    # Check if main and branch are parallel in 3D (num6 < 1e-8 in IntersectionTwoVectors)
    cross_len_sq = vec_dot(vec_cross(d1, d2), vec_cross(d1, d2))
    if cross_len_sq < 1e-8:
        on_main = perp_intersection(main_origin, m_far, branch_origin)
        dz = on_main[2] - branch_origin[2]
        translation = (0.0, 0.0, dz)
        target_pt = vec_add(branch_origin, translation)
        return {
            "translation": translation,
            "intersection_on_main": on_main,
            "target_pt": target_pt,
            "pivot": target_pt,
            "axis_dir": None,
            "angle_rad": 0.0,
        }

    p_int = intersection_two_vectors(b_far, branch_origin, m_far, main_origin)
    obj = perp_intersection(main_origin, vec_add(main_origin, d1), p_int)
    target_pt = perp_intersection(obj, vec_add(obj, d2), branch_origin)
    translation = vec_sub(target_pt, branch_origin)

    return {
        "translation": translation,
        "intersection_on_main": obj,
        "target_pt": target_pt,
        "pivot": target_pt,
        "axis_dir": None,
        "angle_rad": 0.0,
    }


def solve_align_branch_perpendicular(main_origin, main_dir, branch_origin, branch_dir, branch_far_origin=None):
    """Compute move + rotation to align branch perpendicular onto main with matching slope.

    Mirrors Microdesk ThreeDeeBranchAlignCommand ('Align Branch+ LT').
    """
    d1 = vec_norm(main_dir)
    d2 = vec_norm(branch_dir)
    on_main = perp_intersection(main_origin, vec_add(main_origin, d1), branch_origin)

    is_vertical_main = abs(d1[0]) < 1e-9 and abs(d1[1]) < 1e-9
    side_pt = branch_origin if vec_dist(branch_origin, on_main) > 1e-7 else (branch_far_origin or vec_sub(branch_origin, d2))
    side_xy = (side_pt[0] - on_main[0], side_pt[1] - on_main[1], 0.0)

    if is_vertical_main:
        perp_xy = vec_norm(side_xy) if vec_len(side_xy) > 1e-9 else (1.0, 0.0, 0.0)
        target_out = perp_xy
    else:
        perp_xy = vec_norm(vec_cross(d1, (d1[0], d1[1], d1[2] + 1.0)))
        if vec_dot(side_xy, perp_xy) < 0.0:
            perp_xy = (-perp_xy[0], -perp_xy[1], 0.0)
        target_out = (perp_xy[0], perp_xy[1], d1[2])

    target_pt = perp_intersection(on_main, vec_add(on_main, target_out), branch_origin)
    translation = vec_sub(target_pt, branch_origin)

    t_out_norm = vec_norm(target_out)
    dot_tb = vec_dot(target_out, d2)
    if abs(dot_tb) <= 1e-9:
        return {
            "translation": translation,
            "pivot": target_pt,
            "axis_dir": None,
            "angle_rad": 0.0,
        }

    cross = vec_cross(target_out, d2)
    if dot_tb < 0.0:
        ang = math.acos(_clamp(vec_dot(t_out_norm, d2)))
        angle_rad = math.pi - ang
        axis_dir = vec_norm(cross) if vec_len(cross) > 1e-9 else _any_perpendicular(t_out_norm)
    else:
        alt_target = vec_norm((target_out[0], target_out[1], -target_out[2]))
        ang = math.acos(_clamp(vec_dot(alt_target, d2)))
        angle_rad = -ang
        axis_dir = vec_norm(cross) if vec_len(cross) > 1e-9 else None

    if abs(angle_rad) < 1e-9 or axis_dir is None:
        axis_dir = None
        angle_rad = 0.0

    return {
        "translation": translation,
        "pivot": target_pt,
        "axis_dir": axis_dir,
        "angle_rad": angle_rad,
    }


# ---------------------------------------------------------------------------
# 3. Rotate Clockwise / Anticlockwise (CHC MEP)
# ---------------------------------------------------------------------------
def parse_rotate_angle(text):
    """Đọc góc xoay (độ) người dùng nhập: "22,5", "22.5°"... Chỉ nhận góc lớn hơn 0 và nhỏ hơn 360."""
    raw = u"{}".format(text).replace(u"°", u"").replace(u",", u".").strip()
    try:
        angle = float(raw)
    except ValueError:
        raise ValueError(u"Góc xoay phải là một số, ví dụ 22.5")
    if not 0.0 < angle < 360.0:
        raise ValueError(u"Góc xoay phải lớn hơn 0 và nhỏ hơn 360 độ.")
    return angle


def traverse_external_ports(selected_ids, adjacency_fn):
    """Traverse connected subgraph inside selected_ids; collect boundary neighbor ports.

    Mirrors CHC GetExternalConnectors / GetMepSystemInfo.
    adjacency_fn(elem_id) returns iterable of dicts:
        {"neighbor_id": int, "port_id": int, "origin": (x,y,z), "basis_z": (x,y,z), "is_round": bool}
    Returns (visited_ids, external_ports).
    """
    if not selected_ids:
        return [], []
    selected_set = set(selected_ids)
    visited = []
    visited_set = set()
    external_ports = []
    seen_port_keys = set()
    stack = [selected_ids[0]]

    while stack:
        curr = stack.pop()
        if curr in visited_set:
            continue
        visited_set.add(curr)
        visited.append(curr)

        for link in adjacency_fn(curr) or []:
            nb_id = link["neighbor_id"]
            if nb_id == curr:
                continue
            if nb_id in selected_set:
                if nb_id not in visited_set:
                    stack.append(nb_id)
            else:
                port_key = (nb_id, link["port_id"], tuple(round(c, 5) for c in link["origin"]))
                if port_key not in seen_port_keys:
                    seen_port_keys.add(port_key)
                    external_ports.append(link)

    return visited, external_ports


def are_ports_collinear(p1, p2, tol=1e-4):
    """Return True if two connectors share a single rotation line in 3D."""
    d1 = vec_norm(p1["basis_z"])
    d2 = vec_norm(p2["basis_z"])
    if vec_len(vec_cross(d1, d2)) > tol:
        return False
    diff = vec_sub(p1["origin"], p2["origin"])
    if vec_len(diff) > tol:
        if vec_len(vec_cross(diff, d1)) > tol or vec_len(vec_cross(diff, d2)) > tol:
            return False
    return True


def resolve_rotation_axis(selected_ids, adjacency_fn, is_clockwise):
    """Determine single rotation axis from external ports of selected connected group.

    Returns (axis_dict_or_None, error_code_or_None, message_or_None).
    """
    visited, external_ports = traverse_external_ports(selected_ids, adjacency_fn)
    if len(visited) != len(set(selected_ids)):
        return None, "disconnected", u"Các đối tượng được chọn phải nối liền với nhau thành một cụm."

    if not external_ports:
        return None, "no_axis", u"Không tìm thấy điểm nối bên ngoài làm trục xoay (cụm chọn phải nối với phần tử cố định)."

    if len(external_ports) > 2:
        return None, "multiple_axes", u"Có nhiều hơn 2 trục nối ra bên ngoài — không thể xoay."

    if len(external_ports) == 1:
        port = external_ports[0]
        if not port.get("is_round", False):
            return None, "non_round", u"Không xoay được tại đầu nối tiết diện chữ nhật/oval, chỉ xoay được quanh đầu nối tròn."
    else:
        p0, p1 = external_ports[0], external_ports[1]
        if not (p0.get("is_round", False) and p1.get("is_round", False)):
            return None, "non_round", u"Không xoay được tại đầu nối tiết diện chữ nhật/oval, chỉ xoay được quanh đầu nối tròn."
        if not are_ports_collinear(p0, p1):
            return None, "staggered", u"Hai trục xoay bên ngoài lệch nhau — không thể xoay."
        port = p0 if p0["port_id"] <= p1["port_id"] else p1

    bz = vec_norm(port["basis_z"])
    axis_dir = (-bz[0], -bz[1], -bz[2]) if is_clockwise else bz
    return {
        "origin": port["origin"],
        "direction": axis_dir,
        "port_id": port["port_id"],
    }, None, None


# ---------------------------------------------------------------------------
# 4. Co + Chếch 45°
# ---------------------------------------------------------------------------
def _flat_xy(v):
    length = math.hypot(v[0], v[1])
    if length < 1e-9:
        return None
    return (v[0] / length, v[1] / length, 0.0)


def _intersect_2d_xy(p1, p2, p3, p4):
    x1, y1 = p1[0], p1[1]
    x2, y2 = p2[0], p2[1]
    x3, y3 = p3[0], p3[1]
    x4, y4 = p4[0], p4[1]
    denom = (x1 - x2) * (y3 - y4) - (y1 - y2) * (x3 - x4)
    if abs(denom) < 1e-9:
        return None
    px = ((x1 * y2 - y1 * x2) * (x3 - x4) - (x1 - x2) * (x3 * y4 - y3 * x4)) / denom
    py = ((x1 * y2 - y1 * x2) * (y3 - y4) - (y1 - y2) * (x3 * y4 - y3 * x4)) / denom
    return (px, py, 0.0)


def _eval_z_at_xy(p_a, p_b, pt_xy):
    dx = p_b[0] - p_a[0]
    dy = p_b[1] - p_a[1]
    len_sq = dx * dx + dy * dy
    if len_sq < 1e-12:
        return 0.5 * (p_a[2] + p_b[2])
    t = ((pt_xy[0] - p_a[0]) * dx + (pt_xy[1] - p_a[1]) * dy) / len_sq
    return p_a[2] + t * (p_b[2] - p_a[2])


def _pick_free_end(p0, p1, free0, free1, ref_pt, use_z_dist=False):
    if not free0 and not free1:
        return None, None, None, u"Cả hai đầu ống đều đang kết nối với đối tượng khác."
    if free0 and free1:
        if use_z_dist:
            d0 = abs(p0[2] - ref_pt[2])
            d1 = abs(p1[2] - ref_pt[2])
        else:
            d0 = math.hypot(p0[0] - ref_pt[0], p0[1] - ref_pt[1])
            d1 = math.hypot(p1[0] - ref_pt[0], p1[1] - ref_pt[1])
        idx = 0 if d0 <= d1 else 1
    else:
        idx = 0 if free0 else 1
    near = p0 if idx == 0 else p1
    far = p1 if idx == 0 else p0
    return idx, near, far, None


def _reducer_targets(elbow45_pt, far2_pt, d1_ft, d2_ft):
    same_tol = mm_to_feet(0.5)
    if not (d1_ft > 0.0 and d2_ft > 0.0 and abs(d1_ft - d2_ft) > same_tol):
        return False, None, elbow45_pt
    dir_v = vec_sub(far2_pt, elbow45_pt)
    if vec_len(dir_v) < mm_to_feet(1.0):
        return True, None, None
    u2 = vec_norm(dir_v)
    stub_len = mm_to_feet(60.0)
    trans_gap = max(mm_to_feet(25.0), abs(d1_ft - d2_ft) * 1.5)
    stub_end = vec_add(elbow45_pt, vec_scale(u2, stub_len))
    pipe2_target = vec_add(stub_end, vec_scale(u2, trans_gap))
    if vec_dist(far2_pt, pipe2_target) < mm_to_feet(50.0) - 1e-6:
        return True, None, None
    return True, stub_end, pipe2_target


def solve_pipe_elbow45(p1_0, p1_1, free1_0, free1_1, p2_0, p2_1, free2_0, free2_1, d1_ft, d2_ft):
    """Solve Co 90° + Chếch 45° (+ optional Reducer) for two pipes.

    Supports both:
    - 2 perpendicular horizontal pipes at different elevations (dz != 0)
    - 1 horizontal pipe + 1 vertical riser (PipeJoinRiser)
    Returns (plan_dict, None) or (None, error_message).
    """
    a1_dir = vec_norm(vec_sub(p1_1, p1_0))
    a2_dir = vec_norm(vec_sub(p2_1, p2_0))
    az1 = abs(a1_dir[2])
    az2 = abs(a2_dir[2])
    vert_min = math.sqrt(0.9975)
    horiz1 = az1 <= 0.05
    horiz2 = az2 <= 0.05
    vert1 = az1 >= vert_min
    vert2 = az2 >= vert_min

    min_bu_ft = mm_to_feet(50.0)

    # Case A: Vertical + Horizontal
    if not (horiz1 and horiz2):
        if vert1 and vert2:
            return None, u"Hai ống đều là ống đứng (song song), không thể nối bằng Co + Chếch 45°."
        if not (horiz1 or vert1):
            return None, u"Ống thứ nhất đang nghiêng quá 3°, chỉ hỗ trợ ống nằm ngang hoặc ống đứng."
        if not (horiz2 or vert2):
            return None, u"Ống thứ hai đang nghiêng quá 3°, chỉ hỗ trợ ống nằm ngang hoặc ống đứng."
        return _solve_riser_elbow45(
            p1_0, p1_1, free1_0, free1_1,
            p2_0, p2_1, free2_0, free2_1,
            horiz1, d1_ft, d2_ft,
        )

    # Case B: Two perpendicular horizontal pipes
    pc = _intersect_2d_xy(p1_0, p1_1, p2_0, p2_1)
    if pc is None:
        return None, u"Hai ống song song trên mặt bằng."

    f1 = _flat_xy(a1_dir)
    f2 = _flat_xy(a2_dir)
    plan_cos = abs(vec_dot(f1, f2))
    if plan_cos > 0.06:
        dev_deg = abs(90.0 - math.degrees(math.acos(min(1.0, plan_cos))))
        return None, u"Hai ống lệch {:.1f}° so với góc vuông 90° trên mặt bằng.".format(dev_deg)

    z1 = _eval_z_at_xy(p1_0, p1_1, pc)
    z2 = _eval_z_at_xy(p2_0, p2_1, pc)
    dz = z2 - z1
    bu_len = abs(dz) * math.sqrt(2.0)
    if bu_len < min_bu_ft - 1e-6:
        return None, u"Chênh cao độ chỉ {:.0f} mm (đoạn bù xiên {:.0f} mm < 50 mm).".format(
            abs(feet_to_mm(dz)), feet_to_mm(bu_len)
        )

    idx1, near1, far1, err1 = _pick_free_end(p1_0, p1_1, free1_0, free1_1, pc)
    if err1:
        return None, u"Ống thứ nhất: " + err1
    idx2, near2, far2, err2 = _pick_free_end(p2_0, p2_1, free2_0, free2_1, pc)
    if err2:
        return None, u"Ống thứ hai: " + err2

    elbow90_pt = (pc[0], pc[1], z1)
    flat_1 = _flat_xy(vec_sub(near1, far1))
    flat_to_int = _flat_xy(vec_sub(elbow90_pt, far1))
    if flat_1 is None or flat_to_int is None or vec_dot(flat_to_int, flat_1) <= 0.0:
        return None, u"Giao điểm nằm phía sau ống thứ nhất — hãy kéo ống hướng về chỗ giao."
    if vec_dist(far1, elbow90_pt) < min_bu_ft:
        return None, u"Đoạn ống thứ nhất còn lại quá ngắn (< 50 mm)."

    out2_raw = _flat_xy(vec_sub(far2, pc))
    if out2_raw is None:
        return None, u"Không xác định được hướng ống thứ hai."
    elbow45_pt = (pc[0] + out2_raw[0] * abs(dz), pc[1] + out2_raw[1] * abs(dz), z2)

    has_red, stub_end, pipe2_target = _reducer_targets(elbow45_pt, far2, d1_ft, d2_ft)
    if pipe2_target is None:
        return None, u"Ống thứ hai quá ngắn để chứa đoạn bù 45°{}.".format(u" và côn thu" if has_red else "")

    return {
        "pipe1_target": elbow90_pt,
        "pipe2_target": pipe2_target,
        "elbow90_pt": elbow90_pt,
        "elbow45_pt": elbow45_pt,
        "near1": near1,
        "far1": far1,
        "near2": near2,
        "far2": far2,
        "has_reducer": has_red,
        "reducer_stub_end": stub_end,
        "offset_len_ft": bu_len,
    }, None


def _riser_at_z(v0, v1, z):
    dz = v1[2] - v0[2]
    if abs(dz) < 1e-9:
        return (v0[0], v0[1], z)
    t = (z - v0[2]) / dz
    return (v0[0] + (v1[0] - v0[0]) * t, v0[1] + (v1[1] - v0[1]) * t, z)


def _solve_riser_elbow45(p1_0, p1_1, f1_0, f1_1, p2_0, p2_1, f2_0, f2_1, h_first, d1_ft, d2_ft):
    h0, h1, fh0, fh1 = (p1_0, p1_1, f1_0, f1_1) if h_first else (p2_0, p2_1, f2_0, f2_1)
    v0, v1, fv0, fv1 = (p2_0, p2_1, f2_0, f2_1) if h_first else (p1_0, p1_1, f1_0, f1_1)

    d_h = _flat_xy(vec_sub(h1, h0))
    if d_h is None:
        return None, u"Không đọc được phương ống ngang."

    z = 0.5 * (h0[2] + h1[2])
    q_riser = _riser_at_z(v0, v1, z)
    t_plan = (q_riser[0] - h0[0]) * d_h[0] + (q_riser[1] - h0[1]) * d_h[1]
    at_plan = (h0[0] + d_h[0] * t_plan, h0[1] + d_h[1] * t_plan, 0.0)
    z = _eval_z_at_xy(h0, h1, at_plan)
    q_riser = _riser_at_z(v0, v1, z)
    t_plan = (q_riser[0] - h0[0]) * d_h[0] + (q_riser[1] - h0[1]) * d_h[1]
    at_plan = (h0[0] + d_h[0] * t_plan, h0[1] + d_h[1] * t_plan, 0.0)

    offset_xy = math.hypot(q_riser[0] - at_plan[0], q_riser[1] - at_plan[1])
    min_offset = mm_to_feet(50.0) / math.sqrt(2.0)
    if offset_xy < min_offset:
        return None, u"Ống đứng lệch tim ống ngang chỉ {:.1f} mm — đoạn bù xiên < 50 mm.".format(feet_to_mm(offset_xy))

    _, near_h, far_h, err_h = _pick_free_end(h0, h1, fh0, fh1, at_plan)
    if err_h:
        return None, u"Ống ngang: " + err_h
    _, near_v, far_v, err_v = _pick_free_end(v0, v1, fv0, fv1, (0.0, 0.0, z), use_z_dist=True)
    if err_v:
        return None, u"Ống đứng: " + err_v

    step_v = 1.0 if far_v[2] > z else -1.0
    h_out_xy = _flat_xy(vec_sub(far_h, at_plan))
    if h_out_xy is None:
        return None, u"Đầu xa của ống ngang nằm ngay tại vị trí nối."

    pt_h_turn = (at_plan[0], at_plan[1], z)
    if h_first:
        elbow90_pt = pt_h_turn
        elbow45_pt = _riser_at_z(v0, v1, z + step_v * offset_xy)
        near1, far1, near2, far2 = near_h, far_h, near_v, far_v
    else:
        elbow90_pt = q_riser
        end_xy = (at_plan[0] + h_out_xy[0] * offset_xy, at_plan[1] + h_out_xy[1] * offset_xy, 0.0)
        elbow45_pt = (end_xy[0], end_xy[1], _eval_z_at_xy(h0, h1, end_xy))
        near1, far1, near2, far2 = near_v, far_v, near_h, far_h

    if vec_dot(vec_sub(elbow90_pt, far1), vec_sub(near1, far1)) <= 0.0 or vec_dist(far1, elbow90_pt) < mm_to_feet(50.0):
        return None, u"Ống thứ nhất ngược hướng hoặc quá ngắn (< 50 mm)."

    has_red, stub_end, pipe2_target = _reducer_targets(elbow45_pt, far2, d1_ft, d2_ft)
    if pipe2_target is None or vec_dot(vec_sub(pipe2_target, far2), vec_sub(near2, far2)) <= 0.0:
        return None, u"Ống thứ hai không đủ dài hoặc ngược hướng so với vị trí nối."

    return {
        "pipe1_target": elbow90_pt,
        "pipe2_target": pipe2_target,
        "elbow90_pt": elbow90_pt,
        "elbow45_pt": elbow45_pt,
        "near1": near1,
        "far1": far1,
        "near2": near2,
        "far2": far2,
        "has_reducer": has_red,
        "reducer_stub_end": stub_end,
        "offset_len_ft": offset_xy * math.sqrt(2.0),
    }, None


# ---------------------------------------------------------------------------
# 5. Van & phụ kiện
# ---------------------------------------------------------------------------
def strip_vi_accents(text):
    """Lowercase ASCII normalization with Vietnamese d-stroke folded."""
    if not text:
        return ""
    try:
        uni = unicode(text)  # IronPython 2.7
    except NameError:
        uni = str(text)
    decomposed = unicodedata.normalize("NFD", uni)
    cleaned = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    cleaned = unicodedata.normalize("NFC", cleaned)
    return cleaned.replace(u"\u0111", "d").replace(u"\u0110", "D").lower().strip()


def parse_symbol_size_mm(symbol_name, double_params):
    """Infer nominal diameter in mm from Revit symbol parameters or fallback numbers in name."""
    params = list(double_params or [])
    for idx, factor in rank_size_param_names([name for name, _ in params]):
        val_ft = params[idx][1]
        if val_ft > 0.0:
            return feet_to_mm(val_ft) / factor

    nums = [float(m) for m in re.findall(r"\d+(?:\.\d+)?", symbol_name or "")]
    return max(nums) if nums else 0.0


def pick_best_symbol(symbols_with_sizes, target_dia_mm):
    """Choose symbol item whose size_mm is closest to target_dia_mm; fallback to first."""
    if not symbols_with_sizes:
        return None
    best = None
    best_diff = float("inf")
    for item, size_mm in symbols_with_sizes:
        if size_mm <= 0.0:
            continue
        diff = abs(size_mm - target_dia_mm)
        if diff < best_diff:
            best_diff = diff
            best = item
    return best if best is not None else symbols_with_sizes[0][0]


def pick_preferred_index(names, saved_name, guess_keywords):
    """Select saved exact match, else first name containing any keyword, else 0."""
    if not names:
        return -1
    if saved_name:
        saved_low = saved_name.lower()
        for idx, name in enumerate(names):
            if (name or "").lower() == saved_low:
                return idx
    for kw in guess_keywords or ():
        for idx, name in enumerate(names):
            if kw in strip_vi_accents(name):
                return idx
    return 0


def plan_assembly_station(pipe_len_ft, click_dist_ft, total_len_ft, margin_ft, snap_ft):
    """Return (q1, q2, mode) for an inline assembly on a straight pipe.

    mode "mid": centred on the click, both remaining stubs >= snap_ft.
    mode "start"/"end": the click would leave a stub shorter than snap_ft, so the
    assembly sits flush on that pipe end (no short stub); the rest of the pipe
    must stay >= margin_ft.
    """
    if pipe_len_ft < total_len_ft + margin_ft - 1e-6:
        raise ValueError(
            u"Đoạn ống dài {:.1f} mm, cần tối thiểu {:.1f} mm (cụm {:.1f} mm + {:.1f} mm ống còn lại).".format(
                feet_to_mm(pipe_len_ft),
                feet_to_mm(total_len_ft + margin_ft),
                feet_to_mm(total_len_ft),
                feet_to_mm(margin_ft),
            )
        )
    half = total_len_ft * 0.5
    start_stub = click_dist_ft - half
    end_stub = pipe_len_ft - click_dist_ft - half
    if start_stub < snap_ft - 1e-6 or end_stub < snap_ft - 1e-6:
        if start_stub <= end_stub:
            return 0.0, total_len_ft, "start"
        return pipe_len_ft - total_len_ft, pipe_len_ft, "end"
    return start_stub, start_stub + total_len_ft, "mid"


# Pipe Fitting part types that never sit inline as a straight two-port piece.
NON_INLINE_PART_TYPES = frozenset((
    "Elbow", "Tee", "Cross", "Transition", "Cap", "EndCap", "Wye", "Pants",
    "LateralTee", "LateralCross", "TapPerpendicular", "TapAdjustable",
    "SpudPerpendicular", "SpudAdjustable", "Offset", "MultiPort",
))


def is_inline_part_type(part_type_name):
    """True when a Pipe Fitting PartType name may be used as an inline accessory."""
    return (part_type_name or "") not in NON_INLINE_PART_TYPES


# Condensed keys, best first. A name containing a radius word takes half the diameter.
_SIZE_PARAM_KEYS = (
    "nominaldiameter", "duongkinhdanhnghia", "connectionsize", "nominalsize", "dn",
    "nominalradius", "connectionradius", "bankinhdanhnghia", "diameter", "duongkinh",
    "size", "kichthuoc", "radius", "bankinh",
)
_RADIUS_PARTS = ("radius", "bankinh")
_SIZE_SKIP_PARTS = (
    "outside", "outer", "inside", "inner", "ngoai", "trong", "nut", "wall", "thickness",
    "body", "stem", "handwheel", "hole", "bolt",
)
_SIZE_SKIP_TOKENS = frozenset(("od", "id", "max", "min", "maximum", "minimum", "toi", "da", "thieu"))


def rank_size_param_names(names):
    """(index, factor) of parameter names likely to drive connector size, best first.

    factor is the value to write per unit of diameter (0.5 for radius parameters).
    Outer/inner/limit parameters are skipped so a body OD/ID is never overwritten.
    Exact names rank before names that merely contain a key; "dn" must be a whole word.
    """
    ranked = []
    n_keys = len(_SIZE_PARAM_KEYS)
    for idx, name in enumerate(names or ()):
        tokens = re.findall(r"[a-z0-9]+", strip_vi_accents(name or ""))
        condensed = u"".join(tokens)
        if not tokens or set(tokens) & _SIZE_SKIP_TOKENS or any(p in condensed for p in _SIZE_SKIP_PARTS):
            continue
        factor = 0.5 if any(r in condensed for r in _RADIUS_PARTS) else 1.0
        for k_idx, key in enumerate(_SIZE_PARAM_KEYS):
            if condensed == key:
                ranked.append((k_idx, idx, factor))
                break
            if key != "dn" and key in condensed:
                ranked.append((n_keys + k_idx, idx, factor))
                break
    ranked.sort()
    return [(idx, factor) for _, idx, factor in ranked]
