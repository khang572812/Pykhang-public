# -*- coding: utf-8 -*-
"""
HVAC Connection Rules - Pure Math and Geometry Validation
=========================================================
Pure Python module (no Revit API dependencies) for validating HVAC parameters,
split station clearances, transition alignments, and condensate slopes.
Compatible with IronPython 2.7 and CPython 3.
"""

import math


def is_finite_number(val):
    """Return True if val is a finite int or float (not bool, None, NaN, Inf)."""
    if isinstance(val, bool) or val is None:
        return False
    try:
        f = float(val)
        return not (math.isnan(f) or math.isinf(f))
    except (ValueError, TypeError):
        return False


def validate_finite_positive(val, name="value", min_val=None, max_val=None):
    """Validate that val is a finite positive number (> 0) and within optional [min_val, max_val]."""
    if not is_finite_number(val):
        raise ValueError("{} must be a finite number.".format(name))
    f = float(val)
    if f <= 0.0:
        raise ValueError("{} must be strictly positive (> 0), got {}.".format(name, f))
    if min_val is not None and f < float(min_val):
        raise ValueError("{} ({}) is below minimum allowed ({}).".format(name, f, min_val))
    if max_val is not None and f > float(max_val):
        raise ValueError("{} ({}) exceeds maximum allowed ({}).".format(name, f, max_val))
    return f


def validate_angle_deg(angle_deg, allowed_angles=(30.0, 45.0, 60.0, 90.0), tol=1e-3):
    """Validate bypass/offset angle in degrees."""
    a = validate_finite_positive(angle_deg, "angle_deg")
    if a > 90.0 + tol or a < 5.0:
        raise ValueError("angle_deg must be between 5 and 90 degrees, got {}.".format(a))
    if allowed_angles:
        for allowed in allowed_angles:
            if abs(a - allowed) <= tol:
                return float(allowed)
        raise ValueError("angle_deg {} is not in allowed angles {}.".format(a, allowed_angles))
    return a


def validate_bypass_clearance(curve_length_mm, station1_mm, station2_mm, offset_mm, angle_deg, end_clearance_mm=50.0):
    """
    Validate that two split stations along a curve of length curve_length_mm have
    sufficient end clearance from both curve endpoints and sufficient intermediate
    span for the requested offset and angle.
    Returns dict with ordered (s_min, s_max, horizontal_run_mm, middle_span_mm).
    """
    length = validate_finite_positive(curve_length_mm, "curve_length_mm")
    if not is_finite_number(station1_mm) or not is_finite_number(station2_mm):
        raise ValueError("Split stations must be finite numbers.")
    if not is_finite_number(offset_mm) or abs(float(offset_mm)) <= 1e-6:
        raise ValueError("offset_mm must be a non-zero finite number.")
    angle = validate_finite_positive(angle_deg, "angle_deg")
    if angle > 90.0:
        raise ValueError("angle_deg cannot exceed 90 degrees.")
    end_clear = validate_finite_positive(end_clearance_mm, "end_clearance_mm")

    s_min = min(float(station1_mm), float(station2_mm))
    s_max = max(float(station1_mm), float(station2_mm))

    if s_min < end_clear:
        raise ValueError(
            "Start split station ({:.1f} mm) is too close to curve start (min clearance {:.1f} mm).".format(
                s_min, end_clear
            )
        )
    if (length - s_max) < end_clear:
        raise ValueError(
            "End split station ({:.1f} mm) is too close to curve end ({:.1f} mm, min clearance {:.1f} mm).".format(
                s_max, length, end_clear
            )
        )

    span = s_max - s_min
    rad = math.radians(angle)
    abs_offset = abs(float(offset_mm))
    if abs(angle - 90.0) <= 1e-3:
        horiz_run = 0.0
    else:
        horiz_run = abs_offset / math.tan(rad)

    required_span = 2.0 * horiz_run + end_clear
    if span < required_span:
        raise ValueError(
            "Selected span ({:.1f} mm) is smaller than required bypass span ({:.1f} mm) for offset {:.1f} mm at {:.0f} deg.".format(
                span, required_span, abs_offset, angle
            )
        )

    return {
        "s_min_mm": s_min,
        "s_max_mm": s_max,
        "span_mm": span,
        "horizontal_run_mm": horiz_run,
        "riser_length_mm": abs_offset / math.sin(rad),
        "middle_span_mm": span - 2.0 * horiz_run,
    }


def compute_single_side_offset_stations(curve_length_mm, pick_station_mm, offset_mm, angle_deg, direction_sign=1, min_stub_mm=100.0, end_clearance_mm=50.0):
    """
    Compute split stations for a single-end step offset (or validate single-point split
    clearance from both ends).
    direction_sign: +1 towards curve end, -1 towards curve start.
    """
    length = validate_finite_positive(curve_length_mm, "curve_length_mm")
    if not is_finite_number(pick_station_mm):
        raise ValueError("pick_station_mm must be finite.")
    s_pick = float(pick_station_mm)
    if not is_finite_number(offset_mm) or abs(float(offset_mm)) <= 1e-6:
        raise ValueError("offset_mm must be a non-zero finite number.")
    angle = validate_finite_positive(angle_deg, "angle_deg")
    if angle > 90.0:
        raise ValueError("angle_deg cannot exceed 90 degrees.")
    min_stub = validate_finite_positive(min_stub_mm, "min_stub_mm")
    end_clear = validate_finite_positive(end_clearance_mm, "end_clearance_mm")

    if s_pick < end_clear or (length - s_pick) < end_clear:
        raise ValueError("Pick station ({:.1f} mm) violates end clearance ({:.1f} mm) on curve of {:.1f} mm.".format(
            s_pick, end_clear, length
        ))

    rad = math.radians(angle)
    abs_offset = abs(float(offset_mm))
    horiz_run = 0.0 if abs(angle - 90.0) <= 1e-3 else (abs_offset / math.tan(rad))

    sign = 1 if direction_sign >= 0 else -1
    s_second = s_pick + sign * horiz_run
    if s_second < min_stub or (length - s_second) < min_stub:
        raise ValueError(
            "Second offset station ({:.1f} mm) leaves insufficient stub (< {:.1f} mm) on curve of {:.1f} mm.".format(
                s_second, min_stub, length
            )
        )
    return {
        "pick_station_mm": s_pick,
        "second_station_mm": s_second,
        "horizontal_run_mm": horiz_run,
        "riser_length_mm": abs_offset / math.sin(rad),
    }


def compute_transition_z_Target(z_fixed_center_ft, h_fixed_ft, h_movable_ft, alignment_mode):
    """
    Compute the target centerline Z (in feet) for the movable rectangular duct
    so that its top face, bottom face, or centerline aligns with the fixed reference duct.
    alignment_mode: 'CENTER', 'TOP', or 'BOTTOM'.
    """
    if not is_finite_number(z_fixed_center_ft):
        raise ValueError("z_fixed_center_ft must be finite.")
    h_ref = validate_finite_positive(h_fixed_ft, "h_fixed_ft")
    h_mov = validate_finite_positive(h_movable_ft, "h_movable_ft")

    mode = str(alignment_mode or "").strip().upper()
    z_ref = float(z_fixed_center_ft)
    if mode == "CENTER":
        z_target = z_ref
    elif mode == "TOP":
        # Top face of ref = z_ref + h_ref / 2.0 == z_target + h_mov / 2.0
        z_target = z_ref + (h_ref - h_mov) / 2.0
    elif mode == "BOTTOM":
        # Bottom face of ref = z_ref - h_ref / 2.0 == z_target - h_mov / 2.0
        z_target = z_ref - (h_ref - h_mov) / 2.0
    else:
        raise ValueError("Unsupported alignment_mode '{}'. Expected CENTER, TOP, or BOTTOM.".format(alignment_mode))

    return {
        "z_target_center_ft": z_target,
        "delta_z_ft": z_target - z_ref,
        "top_face_ft": z_target + h_mov / 2.0,
        "bottom_face_ft": z_target - h_mov / 2.0,
        "ref_top_face_ft": z_ref + h_ref / 2.0,
        "ref_bottom_face_ft": z_ref - h_mov / 2.0 if False else z_ref - h_ref / 2.0,
    }


def calculate_transition_alignment(z_fixed_center_ft, h_fixed_ft, z_movable_center_ft, h_movable_ft, alignment_mode):
    """
    Calculate target centerline Z and vertical delta for movable duct (at current z_movable_center_ft)
    to align with fixed reference duct (at z_fixed_center_ft).
    """
    if not is_finite_number(z_movable_center_ft):
        raise ValueError("z_movable_center_ft must be finite.")
    res = compute_transition_z_Target(z_fixed_center_ft, h_fixed_ft, h_movable_ft, alignment_mode)
    z_mov = float(z_movable_center_ft)
    res["z_movable_initial_ft"] = z_mov
    res["move_delta_z_ft"] = res["z_target_center_ft"] - z_mov
    return res


def verify_transition_face_alignment(z1_ft, h1_ft, z2_ft, h2_ft, alignment_mode, tol_ft=1e-4):
    """
    Verify after transition creation that the two ducts satisfy the requested
    CENTER, TOP, or BOTTOM elevation alignment within tol_ft.
    """
    h1 = validate_finite_positive(h1_ft, "h1_ft")
    h2 = validate_finite_positive(h2_ft, "h2_ft")
    if not is_finite_number(z1_ft) or not is_finite_number(z2_ft):
        raise ValueError("Center elevations must be finite.")
    mode = str(alignment_mode or "").strip().upper()

    if mode == "CENTER":
        diff = abs(float(z1_ft) - float(z2_ft))
    elif mode == "TOP":
        top1 = float(z1_ft) + h1 / 2.0
        top2 = float(z2_ft) + h2 / 2.0
        diff = abs(top1 - top2)
    elif mode == "BOTTOM":
        bot1 = float(z1_ft) - h1 / 2.0
        bot2 = float(z2_ft) - h2 / 2.0
        diff = abs(bot1 - bot2)
    else:
        raise ValueError("Unsupported alignment_mode '{}'.".format(alignment_mode))

    return diff <= float(tol_ft), diff


def classify_tee_axes(dir_a_xyz, dir_b_xyz, parallel_tol=0.985, ortho_tol=0.25):
    """
    Classify whether two 3D direction unit vectors form a valid Tee intersection.
    Returns (is_valid, dot_product, reason).
    """
    if len(dir_a_xyz) != 3 or len(dir_b_xyz) != 3:
        raise ValueError("Direction vectors must be 3-tuples.")
    for c in list(dir_a_xyz) + list(dir_b_xyz):
        if not is_finite_number(c):
            raise ValueError("Direction components must be finite.")

    la = math.sqrt(sum(float(x) * float(x) for x in dir_a_xyz))
    lb = math.sqrt(sum(float(x) * float(x) for x in dir_b_xyz))
    if la <= 1e-9 or lb <= 1e-9:
        raise ValueError("Zero-length direction vector.")

    ua = [float(x) / la for x in dir_a_xyz]
    ub = [float(x) / lb for x in dir_b_xyz]
    dot = abs(ua[0] * ub[0] + ua[1] * ub[1] + ua[2] * ub[2])

    if dot >= parallel_tol:
        return False, dot, "Ducts are parallel; cannot form a Tee branch."
    if dot > ortho_tol:
        return False, dot, "Duct angle is outside perpendicular tolerance (|dot|={:.3f} > {:.3f}).".format(dot, ortho_tol)
    return True, dot, "OK"


def calculate_condensate_elevations(start_z_ft, segment_lengths_ft, slope_ratio=None, min_slope=0.001, max_slope=0.20):
    """
    Calculate strictly decreasing node elevations (in feet) along a condensate drain route.
    Supports both:
      - `calculate_condensate_elevations(start_z_ft, segment_lengths_ft, slope_ratio)`
      - `calculate_condensate_elevations(points_3d, slope_ratio)` (2-arg form where arg1 is a list of (x,y,z) tuples).
    slope_ratio: e.g. 0.01 for 1% downward slope. Must be within [min_slope, max_slope].
    Returns list of node Z elevations [z0, z1, ..., zn] in feet.
    """
    if slope_ratio is None and isinstance(start_z_ft, (list, tuple)):
        pts = list(start_z_ft)
        slope_ratio = segment_lengths_ft
        if len(pts) < 2:
            raise ValueError("Route points must contain at least 2 points.")
        z0 = pts[0][2]
        if not is_finite_number(z0):
            raise ValueError("start_z_ft must be finite.")
        segs = []
        for i in range(len(pts) - 1):
            x0, y0 = float(pts[i][0]), float(pts[i][1])
            x1, y1 = float(pts[i + 1][0]), float(pts[i + 1][1])
            if not (is_finite_number(x0) and is_finite_number(y0) and is_finite_number(x1) and is_finite_number(y1)):
                raise ValueError("Route point coordinates must be finite.")
            segs.append(math.hypot(x1 - x0, y1 - y0))
        start_z_ft = z0
        segment_lengths_ft = segs

    if not is_finite_number(start_z_ft):
        raise ValueError("start_z_ft must be finite.")
    slope = validate_finite_positive(slope_ratio, "slope_ratio", min_val=min_slope, max_val=max_slope)
    if not segment_lengths_ft:
        raise ValueError("segment_lengths_ft must contain at least one segment.")

    elevations = [float(start_z_ft)]
    curr_z = float(start_z_ft)
    for i, seg_len in enumerate(segment_lengths_ft):
        l_ft = validate_finite_positive(seg_len, "segment_lengths_ft[{}]".format(i))
        drop_ft = l_ft * slope
        curr_z = curr_z - drop_ft
        elevations.append(curr_z)
    return elevations


def validate_canvas_dimensions(width_or_dia, height=None, min_mm=20.0, max_mm=5000.0):
    """Validate canvas connector width/height or diameter (in mm or ft)."""
    w = validate_finite_positive(width_or_dia, "width_or_dia", min_val=min_mm, max_val=max_mm)
    if height is not None:
        h = validate_finite_positive(height, "height", min_val=min_mm, max_val=max_mm)
        return (w, h)
    return (w, w)


def verify_continuous_downward_fall(elevations_ft, min_drop_tol_ft=1e-5):
    """Verify that every consecutive node in elevations_ft drops strictly downward."""
    if not elevations_ft or len(elevations_ft) < 2:
        return False, "Route must have at least 2 elevation nodes."
    for i in range(len(elevations_ft) - 1):
        z_cur = elevations_ft[i]
        z_nxt = elevations_ft[i + 1]
        if not is_finite_number(z_cur) or not is_finite_number(z_nxt):
            return False, "Non-finite elevation at index {}.".format(i)
        if (float(z_cur) - float(z_nxt)) < float(min_drop_tol_ft):
            return False, "Segment {} does not fall downward (z_start={:.6f}, z_end={:.6f}).".format(i, z_cur, z_nxt)
    return True, "OK"


def plan_terminal_flex_vcd_chain(total_distance_mm, include_vcd=True, vcd_length_mm=150.0, min_flex_length_mm=200.0, stub_length_mm=0.0):
    """
    Validate and plan the geometric span for Terminal -> FlexDuct -> [VCD] -> Stub -> Main Duct.
    Rejects when total_distance_mm is insufficient for the rigid stub, VCD body, and minimum flex length.
    """
    dist = validate_finite_positive(total_distance_mm, "total_distance_mm")
    min_flex = validate_finite_positive(min_flex_length_mm, "min_flex_length_mm")
    if not is_finite_number(stub_length_mm) or float(stub_length_mm) < 0.0:
        raise ValueError("stub_length_mm must be a non-negative finite number.")
    stub_len = float(stub_length_mm)
    vcd_len = 0.0
    if include_vcd:
        vcd_len = validate_finite_positive(vcd_length_mm, "vcd_length_mm")

    required_mm = stub_len + vcd_len + min_flex
    if dist < required_mm:
        raise ValueError(
            "Distance between terminal and duct ({:.1f} mm) is smaller than minimum required chain length ({:.1f} mm).".format(
                dist, required_mm
            )
        )
    return {
        "total_distance_mm": dist,
        "stub_length_mm": stub_len,
        "vcd_length_mm": vcd_len,
        "flex_length_mm": dist - stub_len - vcd_len,
        "include_vcd": bool(include_vcd),
        "order": ["MAIN_DUCT", "TAKEOFF_STUB", "VCD", "FLEX_DUCT", "AIR_TERMINAL"] if include_vcd else ["MAIN_DUCT", "TAKEOFF_STUB", "FLEX_DUCT", "AIR_TERMINAL"],
    }


def compute_connector_alignment_angle(source_vec_xy, target_vec_xy):
    """
    Compute signed planar rotation angle (radians) around +Z so that source_vec_xy
    aligns with -target_vec_xy (opposing outward connector normals).
    """
    if len(source_vec_xy) < 2 or len(target_vec_xy) < 2:
        raise ValueError("Vectors must have at least X and Y components.")
    sx, sy = float(source_vec_xy[0]), float(source_vec_xy[1])
    tx, ty = -float(target_vec_xy[0]), -float(target_vec_xy[1])
    ls = math.hypot(sx, sy)
    lt = math.hypot(tx, ty)
    if ls <= 1e-9 or lt <= 1e-9:
        raise ValueError("Zero XY projection; cannot compute planar rotation.")
    sx /= ls
    sy /= ls
    tx /= lt
    ty /= lt
    dot = max(-1.0, min(1.0, sx * tx + sy * ty))
    cross_z = sx * ty - sy * tx
    return math.atan2(cross_z, dot)


def order_transition_connectors(elem1_is_curve, elem2_is_curve, conn1, conn2):
    """Order connectors for NewTransitionFitting so MEPCurve always comes before FamilyInstance."""
    if not elem1_is_curve and elem2_is_curve:
        return conn2, conn1
    return conn1, conn2

