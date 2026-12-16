# -*- coding: utf-8 -*-
"""
HVAC Terminal Runner - Air Terminal -> Flex Duct -> VCD -> Main Duct
====================================================================
Provides native execution for connecting an Air Terminal to a Main Duct
with an explicit FlexDuctType, diameter (mm), and optional Volume Control Damper
(VCD FamilySymbol).
Validates terminal port shape/size, horizontal main duct and stub frame,
VCD connector sizing and actual port-to-port span, usable remaining FlexDuct length,
and verifies every link (`main_duct <-> takeoff <-> stub <-> [vcd <->] flex <-> terminal`)
via `AllRefs` and `IsConnectedTo` after Commit.
"""

import math
from pyrevit import DB
import conn_utils
from conn_utils import get_all_connectors
import hvac_connection_rules as rules
import hvac_connection_revit as revit_utils
from hvac_connection_revit import ConnectionError, get_closest_connector
from tap_runner import get_mep_curve_half_size


def is_vcd_symbol_candidate(sym):
    """
    Return True if FamilySymbol sym is a valid Volume Control Damper (VCD) candidate.
    Explicitly rejects Fire Dampers, Smoke Dampers, Motor Fire Dampers (MFD/FD/MD/NRD),
    Non-Return Dampers, Canvas joints, and Access Doors.
    """
    if sym is None:
        return False
    fname = ""
    tname = ""
    try:
        fname = getattr(sym, "FamilyName", "") or (sym.Family.Name if getattr(sym, "Family", None) else "")
    except Exception:
        fname = ""
    try:
        p = sym.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
        tname = p.AsString() if (p and p.HasValue) else getattr(sym, "Name", "")
    except Exception:
        tname = getattr(sym, "Name", "") or ""
    full = (str(fname) + " " + str(tname)).upper()
    import re
    tokens = set(re.findall(r"[A-Z0-9]+", full))

    # Reject fire, smoke, motor fire, non-return/backdraft dampers, canvas, and openings
    bad_substrings = (
        "FIRE",
        "SMOKE",
        "MOTOR",
        "NON RETURN",
        "NON-RETURN",
        "BACKDRAFT",
        "RELIEF",
        "CHAY",
        "KHOI",
        "1 CHIEU",
        "MOT CHIEU",
        "CANVAS",
        "OPENING",
        "ACCESS",
    )
    if any(b in full for b in bad_substrings):
        return False
    if tokens.intersection({"FD", "MFD", "FSD", "SD", "MD", "NRD", "BDD"}):
        return False

    # Require explicit VCD or Volume Control / Balancing Damper indicator
    if "VCD" in tokens or "OBD" in tokens:
        return True
    if any(k in full for k in ("VOLUME CONTROL", "VOLUME DAMPER", "BALANCING DAMPER", "VAN DIEU CHINH", "VAN GIO VCD", "LƯU LƯỢNG", "LUU LUONG")):
        return True
    return False


def find_vcd_symbols(doc):
    """Return list of DuctAccessory FamilySymbols matching VCD / Damper naming."""
    col = (
        DB.FilteredElementCollector(doc)
        .OfCategory(DB.BuiltInCategory.OST_DuctAccessory)
        .OfClass(DB.FamilySymbol)
        .ToElements()
    )
    vcd_list = [sym for sym in col if is_vcd_symbol_candidate(sym)]
    return vcd_list


def find_flex_duct_types(doc):
    """Return list of FlexDuctType elements in doc."""
    return list(DB.FilteredElementCollector(doc).OfClass(DB.Mechanical.FlexDuctType).ToElements())


def _select_terminal_open_connector(terminal_inst, reference_pt, chosen_term_conn_id=None):
    """Select an open HVAC connector on terminal_inst explicitly or disambiguated by reference_pt."""
    open_term_conns = revit_utils.get_open_connectors(terminal_inst, domain=DB.Domain.DomainHvac)
    if not open_term_conns:
        raise ConnectionError("Miệng gió đã được kết nối hoặc không có cổng HVAC mở.")
    if chosen_term_conn_id is not None:
        for c in open_term_conns:
            if getattr(c, "Id", None) == chosen_term_conn_id:
                return c
        raise ConnectionError("Không tìm thấy cổng mở Id={} trên miệng gió.".format(chosen_term_conn_id))
    if len(open_term_conns) > 1:
        open_term_conns.sort(key=lambda c: c.Origin.DistanceTo(reference_pt))
        d0 = open_term_conns[0].Origin.DistanceTo(reference_pt)
        d1 = open_term_conns[1].Origin.DistanceTo(reference_pt)
        if abs(d0 - d1) < 1e-4:
            raise ConnectionError("Miệng gió có nhiều cổng HVAC đang mở cách đều ống chính; vui lòng kiểm tra Family miệng gió.")
    return open_term_conns[0]


def _set_vcd_diameter(vcd_inst, dia_ft):
    """Automatically size this VCD, isolating type-driven dimensions."""
    from hvac_vcd_sizing import set_vcd_diameter
    set_vcd_diameter(vcd_inst, dia_ft)


def _align_vcd_3d_to_stub(doc, vcd_inst, c_vcd_in, c_vcd_out, target_origin, target_dir):
    """
    Align VCD instance in 3D so its flow vector (from c_vcd_in to c_vcd_out, or -c_vcd_in.BasisZ)
    aligns with target_dir, and translate so c_vcd_in.Origin coincides with target_origin.
    """
    flow_vec = c_vcd_out.Origin - c_vcd_in.Origin
    if flow_vec.GetLength() > 1e-4:
        v_cur = flow_vec.Normalize()
    else:
        v_cur = (-c_vcd_in.CoordinateSystem.BasisZ).Normalize()

    v_tgt = target_dir.Normalize()
    dot = max(-1.0, min(1.0, v_cur.DotProduct(v_tgt)))
    if dot < 0.9999:
        if dot <= -0.9999:
            # 180-degree rotation around vertical Z axis (or an orthogonal axis if vertical)
            rot_axis_vec = DB.XYZ.BasisZ if abs(v_cur.Z) < 0.9 else DB.XYZ.BasisX
            angle = math.pi
        else:
            rot_axis_vec = v_cur.CrossProduct(v_tgt).Normalize()
            angle = math.acos(dot)
        p_pivot = c_vcd_in.Origin
        axis_line = DB.Line.CreateBound(p_pivot, p_pivot + rot_axis_vec * 5.0)
        DB.ElementTransformUtils.RotateElement(doc, vcd_inst.Id, axis_line, angle)
        doc.Regenerate()

    # Re-read c_vcd_in after rotation and translate to target_origin
    vcd_conns = revit_utils.get_physical_connectors(vcd_inst, domain=DB.Domain.DomainHvac)
    c_in_Id = getattr(c_vcd_in, "Id", None)
    c_in_post = None
    for c in vcd_conns:
        if c_in_Id is not None and getattr(c, "Id", None) == c_in_Id:
            c_in_post = c
            break
    if c_in_post is None:
        c_in_post = vcd_conns[0]

    delta = target_origin - c_in_post.Origin
    if delta.GetLength() > 1e-6:
        DB.ElementTransformUtils.MoveElement(doc, vcd_inst.Id, delta)
        doc.Regenerate()


def _validate_flex_endpoint_spacing(doc, start, end):
    """Flex can bend back toward the box; only reject unresolved endpoint spacing."""
    distance_ft = start.DistanceTo(end)
    if distance_ft <= doc.Application.ShortCurveTolerance:
        raise ConnectionError(
            "Hai cổng nối ống mềm trùng nhau hoặc quá sát nhau ({:.1f} mm); hãy điều chỉnh vị trí kết nối.".format(
                distance_ft * 304.8
            )
        )
    return distance_ft * 304.8


def _flex_bend_geometry(start, end, start_tangent, end_tangent, diameter_ft, radius_factor=1.0):
    """Three vertices (x, y, z feet tuples) on the bend a real flex takes, plus its tightest radius in feet.

    Boot/L bend (the outlet axis and the box axis meet ahead of the VCD and behind the box; skew axes use
    their closest points): straight heel along the VCD axis, a round fillet, straight heel into the box. The
    vertices are the two fillet tangent points and the fillet apex, so heel lengths follow the space available
    instead of a fixed figure. Fillet tangent length is 85% of the shorter leg, capped at 2 x diameter x
    `radius_factor` so long runs stay straight and bend near the corner.

    When there is no such corner (box straight ahead, behind, parallel offset) or the fillet would be tighter
    than `radius_factor` x diameter (box almost on the outlet axis), a cubic Bezier leaving and entering along
    the connector axes is used instead; its handles grow, overshooting like a hand-pulled flex, until the
    bend is no tighter than that radius. Revit only sweeps a flex body along a centerline it can bend.
    """
    def xyz(p):
        return (p.X, p.Y, p.Z)

    def unit(v):
        n = math.sqrt(sum(x * x for x in v))
        return tuple(x / n for x in v)

    def add(p, v, k):
        return tuple(x + y * k for x, y in zip(p, v))

    p0, p1 = xyz(start), xyz(end)
    d1, d2 = unit(xyz(start_tangent)), unit(xyz(end_tangent))
    chord = math.sqrt(sum((y - x) ** 2 for x, y in zip(p0, p1)))
    dot = max(-1.0, min(1.0, sum(x * y for x, y in zip(d1, d2))))
    target = radius_factor * diameter_ft
    denom = 1.0 - dot * dot
    if denom > 1e-4:
        w = tuple(x - y for x, y in zip(p0, p1))
        e1, e2 = sum(x * y for x, y in zip(d1, w)), sum(x * y for x, y in zip(d2, w))
        s = (dot * e2 - e1) / denom   # corner distance ahead of the VCD outlet
        u = (dot * e1 - e2) / denom   # corner distance behind the box connector
        if 0.0 < s < 3.0 * chord and 0.0 < u < 3.0 * chord:
            tangent_len = min(0.85 * min(s, u), 2.0 * target)
            half = math.acos(-dot) / 2.0          # half of the angle between the two legs at the corner
            radius = tangent_len * math.tan(half)
            if radius >= target:
                c1, c2 = add(p0, d1, s), add(p1, d2, -u)
                t1, t2 = add(c1, d1, -tangent_len), add(c2, d2, tangent_len)
                corner = tuple((x + y) / 2.0 for x, y in zip(c1, c2))
                bisector = unit(tuple(y - x for x, y in zip(d1, d2)))
                apex = add(corner, bisector, radius / math.sin(half) - radius)
                return [t1, apex, t2], radius

    # No usable single corner: route out along the VCD axis by `a` (K1), across, and in along the box axis
    # from `b` behind it (K2), rounding both corners with one radius; keep the shortest such route that meets
    # the radius, else the gentlest one.
    lengths = [0.25 * diameter_ft]
    while lengths[-1] < 2.0 * max(chord, 2.0 * diameter_ft):
        lengths.append(lengths[-1] * 1.3)
    best = fallback = None
    for a in lengths:
        for b in lengths:
            route = _double_fillet(p0, d1, add(p0, d1, a), add(p1, d2, -b), d2, a, b, 2.0 * target)
            if route is None:
                continue
            length, radius = a + b + route[2], route[1]
            if radius >= target and (best is None or length < best[0]):
                best = (length, route)
            if fallback is None or radius > fallback[1][1]:
                fallback = (length, route)
    vertices, radius, _ = (best or fallback)[1]
    return vertices, radius


def _double_fillet(p0, d1, k1, k2, d2, a, b, radius_cap):
    """Round corners K1 and K2 of the polyline p0-K1-K2-p1 with one radius.

    Returns ([apex at K1, middle of the K1-K2 straight, apex at K2], radius, |K1K2|) or None. The radius is the
    largest that fits: each tangent run must fit in its leg and the two runs together in the middle leg.
    """
    def unit(v):
        n = math.sqrt(sum(x * x for x in v))
        return tuple(x / n for x in v)

    def add(p, v, k):
        return tuple(x + y * k for x, y in zip(p, v))

    span = tuple(y - x for x, y in zip(k1, k2))
    m = math.sqrt(sum(x * x for x in span))
    if m < 1e-6:
        return None
    md = unit(span)
    corners = []
    for incoming, outgoing in ((d1, md), (md, d2)):
        turn = math.acos(max(-1.0, min(1.0, sum(x * y for x, y in zip(incoming, outgoing)))))
        if turn > math.pi - 1e-3:
            return None                       # Hairpin: cannot be rounded.
        corners.append((turn, math.tan(turn / 2.0), incoming, outgoing))
    limits = [radius_cap]
    if corners[0][1] > 1e-9:
        limits.append(a / corners[0][1])
    if corners[1][1] > 1e-9:
        limits.append(b / corners[1][1])
    if corners[0][1] + corners[1][1] > 1e-9:
        limits.append(m / (corners[0][1] + corners[1][1]))
    radius = min(limits)
    apexes = []
    for (turn, tan_half, incoming, outgoing), corner in zip(corners, (k1, k2)):
        if turn < 1e-6:
            apexes.append(corner)
            continue
        bisector = unit(tuple(y - x for x, y in zip(incoming, outgoing)))
        apexes.append(add(corner, bisector, radius / math.cos(turn / 2.0) - radius))
    run1, run2 = radius * corners[0][1], radius * corners[1][1]
    middle = add(k1, md, run1 + (m - run1 - run2) / 2.0)
    return [apexes[0], middle, apexes[1]], radius, m


def _flex_route_vertices(start, end, start_tangent, end_tangent, diameter_ft, radius_factor=1.0, apex_only=False):
    """Endpoints plus the three actual bend vertices of `_flex_bend_geometry` (or only its apex)."""
    vertices, _radius = _flex_bend_geometry(start, end, start_tangent, end_tangent, diameter_ft, radius_factor)
    if apex_only:
        vertices = vertices[1:2]
    return [start] + [DB.XYZ(*v) for v in vertices] + [end]


def _flex_route_candidates(start, end, start_tangent, end_tangent, diameter_ft):
    """Routes to try in order: the bend, a gentler bend, its apex alone, then Revit's own tangent bend.

    The first one on which Revit builds a flex body wins, which replaces hand-tuning the vertices.
    """
    routes = [
        _flex_route_vertices(start, end, start_tangent, end_tangent, diameter_ft),
        _flex_route_vertices(start, end, start_tangent, end_tangent, diameter_ft, 1.5),
        _flex_route_vertices(start, end, start_tangent, end_tangent, diameter_ft, 1.0, True),
        [start, end],
    ]
    unique = []
    for pts in routes:
        if not any(len(pts) == len(old) and all(a.DistanceTo(b) < 1e-6 for a, b in zip(pts, old)) for old in unique):
            unique.append(pts)
    return unique


def _build_flex_with_body(doc, sys_type_id, flex_type_id, level_id, t_start, t_end, routes, dia_ft):
    """Create the first route on which Revit produces a real flex body; else keep the first route.

    The last-resort route is checked after Commit by `verify_terminal_to_duct_connection`, which rejects it
    with the clear "centerline only" message instead of failing here on an in-transaction geometry quirk.
    """
    def create(pts):
        flex = DB.Mechanical.FlexDuct.Create(doc, sys_type_id, flex_type_id, level_id, t_start, t_end, pts)
        if flex is None:
            raise ConnectionError("Revit không thể tạo ống mềm (FlexDuct.Create trả về None).")
        p_dia = flex.get_Parameter(DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM)
        if p_dia and not p_dia.IsReadOnly:
            p_dia.Set(dia_ft)
        doc.Regenerate()
        return flex

    for pts in routes:
        try:
            flex = create(pts)
        except Exception:
            continue
        try:
            _verify_flex_body(flex)
            return flex
        except ConnectionError:
            doc.Delete(flex.Id)
    return create(routes[0])


def _port_size_text(conn):
    if getattr(conn, "Shape", None) == DB.ConnectorProfileType.Round:
        return "Ø{:.0f}".format(conn.Radius * 2.0 * 304.8)
    return "{:.0f}x{:.0f}".format(conn.Width * 304.8, conn.Height * 304.8)


def _round_flex_port(doc, conn, sys_type_id, round_duct_type_id, level_id, dia_ft, label):
    """Return (round connector of the flex size at `conn`, transition fitting or None).

    Round port of the flex size: the port itself. Otherwise (other diameter, or rectangular) a temporary
    round duct of the flex size makes Revit build the transition (Transitions in the duct type's Routing
    Preferences); the duct is then removed.
    """
    if (getattr(conn, "Shape", None) == DB.ConnectorProfileType.Round
            and abs(conn.Radius * 2.0 - dia_ft) <= 1.0 / 304.8):
        return conn, None
    port_text = _port_size_text(conn)
    origin = conn.Origin
    # Long enough for the transition body (a 400x250 -> Ø250 transition can exceed 300 mm).
    temp = DB.Mechanical.Duct.Create(
        doc, sys_type_id, round_duct_type_id, level_id,
        origin, origin + conn.CoordinateSystem.BasisZ * (1000.0 / 304.8))
    p_dia = temp.get_Parameter(DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM)
    if p_dia and not p_dia.IsReadOnly:
        p_dia.Set(dia_ft)
    doc.Regenerate()
    c_temp = get_closest_connector(temp, origin)
    # Revit takes the transition from the first connector's duct type: the existing port's type first
    # (a rectangular duct type holds the rectangular-to-round transition), then the round duct type.
    fitting, errors = None, []
    for first, second in ((conn, c_temp), (c_temp, conn)):
        try:
            fitting = doc.Create.NewTransitionFitting(first, second)
        except Exception as exc:
            errors.append(str(exc))
            fitting = None
        if fitting is not None:
            break
    if fitting is None:
        raise ConnectionError(
            "Không tạo được côn từ ống mềm Ø{:.0f} sang {} {}. Kiểm tra Routing Preferences > Transitions "
            "của Duct Type đầu ống và Duct Type tròn (cần côn {}). Chi tiết: {}".format(
                dia_ft * 304.8, label, port_text,
                "vuông-tròn" if getattr(conn, "Shape", None) != DB.ConnectorProfileType.Round else "tròn-tròn",
                "; ".join(errors) or "Revit trả về None"))
    fitting_id = fitting.Id
    doc.Regenerate()
    doc.Delete(temp.Id)
    doc.Regenerate()
    fitting = doc.GetElement(fitting_id)
    free = revit_utils.get_open_connectors(fitting, domain=DB.Domain.DomainHvac) if fitting is not None else []
    if (fitting is None or not conn.IsConnected or len(free) != 1
            or free[0].Shape != DB.ConnectorProfileType.Round
            or abs(free[0].Radius * 2.0 - dia_ft) > 1.0 / 304.8):
        raise ConnectionError("Côn thu không có đầu ra tròn đúng cỡ ống mềm hoặc chưa nối vào {}.".format(label))
    return free[0], fitting


def _terminal_flex_target(doc, c_term, sys_type_id, round_duct_type_id, level_id, dia_ft):
    """Return (connector the flex ends on, reducer or None) at the box neck."""
    return _round_flex_port(doc, c_term, sys_type_id, round_duct_type_id, level_id, dia_ft, "cổ miệng gió")


OPEN_END_PICK_MM = 150.0  # Only a click at the end face; Takeoff needs >= 100 mm from an end anyway.


def find_open_end_connector(duct, pick_point, max_mm=OPEN_END_PICK_MM):
    """Open end connector of `duct` within `max_mm` of the picked point (measured on the duct axis), or None.

    Picking a duct near its free end means "connect the box to this open end" instead of a new Takeoff.
    """
    if duct is None or pick_point is None:
        return None
    loc = getattr(duct, "Location", None)
    curve = getattr(loc, "Curve", None)
    if curve is None:
        return None
    proj = curve.Project(pick_point)
    p_axis = proj.XYZPoint if proj is not None else pick_point
    best, best_d = None, max_mm / 304.8
    for conn in revit_utils.get_open_connectors(duct, domain=DB.Domain.DomainHvac):
        if getattr(conn, "ConnectorType", None) != DB.ConnectorType.End:
            continue
        d = conn.Origin.DistanceTo(p_axis)
        if d <= best_d:
            best, best_d = conn, d
    return best


def _resolve_flex_and_vcd(doc, flex_type_id, include_vcd, vcd_sym_id):
    flex_type = doc.GetElement(flex_type_id) if flex_type_id is not None else None
    if flex_type is None:
        raise ConnectionError("Không tìm thấy FlexDuctType được chọn.")
    vcd_sym = None
    if include_vcd:
        if vcd_sym_id is None:
            raise ConnectionError("Đã bật tùy chọn VCD nhưng chưa chọn Family/Type VCD.")
        vcd_sym = doc.GetElement(vcd_sym_id)
        if vcd_sym is None or not is_vcd_symbol_candidate(vcd_sym):
            raise ConnectionError("FamilySymbol được chọn không phải là van điều chỉnh lưu lượng (VCD/Damper) hợp lệ.")
        if not vcd_sym.IsActive:
            vcd_sym.Activate()
            doc.Regenerate()
    return vcd_sym


def _place_vcd(doc, vcd_sym, level_id, c_from, direction, dia_ft, dia_mm):
    """Place a VCD on `c_from`, aligned along `direction`; return (vcd, outlet connector, span mm)."""
    vcd_inst = doc.Create.NewFamilyInstance(
        c_from.Origin, vcd_sym, doc.GetElement(level_id), DB.Structure.StructuralType.NonStructural
    )
    if vcd_inst is None:
        raise ConnectionError("Không thể đặt Family VCD.")
    _set_vcd_diameter(vcd_inst, dia_ft)
    doc.Regenerate()

    vcd_conns = revit_utils.get_physical_connectors(vcd_inst, domain=DB.Domain.DomainHvac)
    if len(vcd_conns) < 2:
        raise ConnectionError("Family VCD không có đủ 2 cổng kết nối ống gió (DomainHvac).")

    c_vcd_0, c_vcd_1 = vcd_conns[0], vcd_conns[1]
    for vc in (c_vcd_0, c_vcd_1):
        if getattr(vc, "Shape", None) != DB.ConnectorProfileType.Round:
            raise ConnectionError("Family VCD không phải tiết diện tròn (Round); không tương thích với ống mềm tròn.")
        vc_dia_mm = vc.Radius * 2.0 * 304.8
        if abs(vc_dia_mm - dia_mm) > 5.0:
            raise ConnectionError(
                "Đường kính cổng VCD sau khi gán tham số ({:.1f} mm) không khớp với đường kính yêu cầu ({:.1f} mm).".format(
                    vc_dia_mm, dia_mm
                )
            )

    # Align VCD in 3D along direction and move c_vcd_0 to c_from.Origin
    _align_vcd_3d_to_stub(doc, vcd_inst, c_vcd_0, c_vcd_1, c_from.Origin, direction)

    c_vcd_in = get_closest_connector(vcd_inst, c_from.Origin)
    vcd_conns_after = revit_utils.get_physical_connectors(vcd_inst, domain=DB.Domain.DomainHvac)
    c_vcd_out = [c for c in vcd_conns_after if getattr(c, "Id", None) != getattr(c_vcd_in, "Id", None)][0]

    span_mm = c_vcd_in.Origin.DistanceTo(c_vcd_out.Origin) * 304.8
    c_from.ConnectTo(c_vcd_in)
    doc.Regenerate()
    return vcd_inst, c_vcd_out, span_mm


def _flex_to_terminal(doc, c_from, t_start, c_term, sys_type_id, round_duct_type_id, flex_type_id, level_id, dia_ft):
    """Reducer at the box neck if needed, then the flex from `c_from`; return (flex, reducer, remaining mm)."""
    c_flex_end_target, reducer = _terminal_flex_target(
        doc, c_term, sys_type_id, round_duct_type_id, level_id, dia_ft)
    p_flex_start = c_from.Origin
    p_flex_end = c_flex_end_target.Origin

    # Endpoint chord is not the flexible route length; Revit uses connector tangents to bend it.
    remaining_flex_mm = _validate_flex_endpoint_spacing(doc, p_flex_start, p_flex_end)

    # Explicit intermediate vertices keep close/reversed routes from collapsing to a chord.
    t_end = -c_flex_end_target.CoordinateSystem.BasisZ
    if t_end.GetLength() < 1e-6:
        t_end = (p_flex_start - p_flex_end).Normalize()

    routes = _flex_route_candidates(p_flex_start, p_flex_end, t_start, t_end, dia_ft)
    flex_duct = _build_flex_with_body(doc, sys_type_id, flex_type_id, level_id, t_start, t_end, routes, dia_ft)
    c_flex_0 = get_closest_connector(flex_duct, p_flex_start)
    c_flex_1 = get_closest_connector(flex_duct, p_flex_end)
    if not c_flex_0 or not c_flex_1:
        raise ConnectionError("Không tìm thấy Connector trên ống mềm vừa tạo.")

    c_from.ConnectTo(c_flex_0)
    c_flex_end_target.ConnectTo(c_flex_1)
    doc.Regenerate()
    return flex_duct, reducer, remaining_flex_mm


def _verify_terminal_end(flex_duct, reducer, terminal_inst, after_commit=False):
    prefix = "Hậu kiểm sau Commit thất bại: " if after_commit else ""
    if reducer is not None:
        if not (revit_utils.verify_elements_connected(flex_duct, reducer)
                and revit_utils.verify_elements_connected(reducer, terminal_inst)):
            raise ConnectionError(prefix + "Ống mềm - Côn thu - Miệng gió chưa nối đủ.")
    elif not revit_utils.verify_elements_connected(flex_duct, terminal_inst):
        raise ConnectionError(prefix + "Ống mềm không kết nối với Miệng gió.")


def _execute_open_end(doc, terminal_inst, duct, c_open, flex_type_id, dia_mm, include_vcd, vcd_sym_id,
                      chosen_term_conn_id):
    """Open branch end -> [adapter] -> [VCD] -> Flex -> [reducer] -> Air Terminal (no Takeoff, no stub)."""
    pre_duct_snap = revit_utils.snapshot_connector_states(duct, domain=DB.Domain.DomainHvac)
    pre_term_snap = revit_utils.snapshot_connector_states(terminal_inst, domain=DB.Domain.DomainHvac)
    open_conn_id = getattr(c_open, "Id", None)
    p_open = c_open.Origin

    c_term = _select_terminal_open_connector(terminal_inst, p_open, chosen_term_conn_id=chosen_term_conn_id)
    if getattr(c_term, "Shape", None) != DB.ConnectorProfileType.Round:
        raise ConnectionError("Cổng kết nối trên miệng gió phải có tiết diện tròn (Round) để đấu nối ống mềm.")

    vcd_sym = _resolve_flex_and_vcd(doc, flex_type_id, include_vcd, vcd_sym_id)
    sys_type_id = duct.get_Parameter(DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM).AsElementId()
    ref_lvl = getattr(duct, "ReferenceLevel", None)
    level_id = ref_lvl.Id if ref_lvl is not None else conn_utils.get_nearest_level_id(doc, p_open.Z)
    round_duct_type_id = _pick_round_duct_type_id(doc, duct.GetTypeId())
    dia_ft = dia_mm / 304.8
    dir_out = c_open.CoordinateSystem.BasisZ.Normalize()

    # Rectangular or other-size open end: transition to a round port of the flex size.
    c_start, adapter = _round_flex_port(
        doc, c_open, sys_type_id, round_duct_type_id, level_id, dia_ft, "đầu hở ống nhánh")
    upstream = adapter if adapter is not None else duct

    vcd_inst = None
    vcd_span_mm = 0.0
    if include_vcd:
        vcd_inst, c_start, vcd_span_mm = _place_vcd(doc, vcd_sym, level_id, c_start, dir_out, dia_ft, dia_mm)
        if not revit_utils.verify_elements_connected(upstream, vcd_inst):
            raise ConnectionError("Cổng vào VCD chưa kết nối vật lý với đầu hở ống nhánh.")

    flex_duct, reducer, remaining_flex_mm = _flex_to_terminal(
        doc, c_start, dir_out, c_term, sys_type_id, round_duct_type_id, flex_type_id, level_id, dia_ft)

    if adapter is not None and not revit_utils.verify_elements_connected(duct, adapter):
        raise ConnectionError("Liên kết Ống nhánh <-> Côn chuyển tiếp không hoàn chỉnh.")
    if not revit_utils.verify_elements_connected(vcd_inst if include_vcd else upstream, flex_duct):
        raise ConnectionError("Liên kết đầu hở ống nhánh <-> Ống mềm không hoàn chỉnh.")
    _verify_terminal_end(flex_duct, reducer, terminal_inst)

    return {
        "mode": "open_end",
        "branch_duct_id": revit_utils.get_id_val(duct),
        "open_conn_id": open_conn_id,
        "adapter_id": revit_utils.get_id_val(adapter) if adapter is not None else None,
        "reducer_id": revit_utils.get_id_val(reducer) if reducer is not None else None,
        "terminal_id": revit_utils.get_id_val(terminal_inst),
        "term_conn_id": getattr(c_term, "Id", None),
        "vcd": vcd_inst,
        "vcd_id": revit_utils.get_id_val(vcd_inst) if vcd_inst is not None else None,
        "flex_duct": flex_duct,
        "flex_duct_id": revit_utils.get_id_val(flex_duct),
        "include_vcd": bool(include_vcd),
        "flex_dia_mm": dia_mm,
        "vcd_span_mm": vcd_span_mm,
        "remaining_flex_mm": remaining_flex_mm,
        "pre_duct_snap": pre_duct_snap,
        "pre_term_snap": pre_term_snap,
        "order": ["BRANCH_OPEN_END", "VCD", "FLEX_DUCT", "AIR_TERMINAL"] if include_vcd
        else ["BRANCH_OPEN_END", "FLEX_DUCT", "AIR_TERMINAL"],
    }


def _verify_open_end(doc, res):
    def get(key):
        value = res.get(key)
        return doc.GetElement(DB.ElementId(int(value))) if value is not None else None

    duct, flex_duct, term_inst = get("branch_duct_id"), get("flex_duct_id"), get("terminal_id")
    if any(el is None for el in (duct, flex_duct, term_inst)):
        raise ConnectionError("Một hoặc nhiều phần tử trong chuỗi Miệng gió - Ống mềm không tồn tại sau khi Commit.")
    adapter = get("adapter_id")
    if res.get("adapter_id") is not None and (adapter is None or not revit_utils.verify_elements_connected(duct, adapter)):
        raise ConnectionError("Hậu kiểm sau Commit thất bại: Ống nhánh không kết nối với côn chuyển tiếp.")
    upstream = adapter if adapter is not None else duct
    if res.get("include_vcd"):
        vcd_el = get("vcd_id")
        if vcd_el is None:
            raise ConnectionError("Van VCD không tồn tại sau khi Commit.")
        if not (revit_utils.verify_elements_connected(upstream, vcd_el)
                and revit_utils.verify_elements_connected(vcd_el, flex_duct)):
            raise ConnectionError("Hậu kiểm sau Commit thất bại: đầu hở ống nhánh - VCD - Ống mềm chưa nối đủ.")
    elif not revit_utils.verify_elements_connected(upstream, flex_duct):
        raise ConnectionError("Hậu kiểm sau Commit thất bại: đầu hở ống nhánh không kết nối với Ống mềm.")
    reducer = get("reducer_id")
    if res.get("reducer_id") is not None and reducer is None:
        raise ConnectionError("Côn thu không tồn tại sau khi Commit.")
    _verify_terminal_end(flex_duct, reducer, term_inst, after_commit=True)
    _verify_flex_body(flex_duct)

    excl_duct = [res["open_conn_id"]] if res.get("open_conn_id") is not None else []
    revit_utils.verify_unrelated_connectors_unchanged(
        duct, res.get("pre_duct_snap"), excluded_conn_ids=excl_duct, domain=DB.Domain.DomainHvac)
    excl_term = [res["term_conn_id"]] if res.get("term_conn_id") is not None else []
    revit_utils.verify_unrelated_connectors_unchanged(
        term_inst, res.get("pre_term_snap"), excluded_conn_ids=excl_term, domain=DB.Domain.DomainHvac)
    return True


def _pick_round_duct_type_id(doc, fallback_id):
    """Prefer a Round DuctType configured for Tap junctions before any other Round type."""
    round_types = [
        dt for dt in DB.FilteredElementCollector(doc).OfClass(DB.Mechanical.DuctType).ToElements()
        if getattr(dt, "Shape", None) == DB.ConnectorProfileType.Round
    ]
    tap_pref = getattr(getattr(DB, "PreferredJunctionType", None), "Tap", None)
    junc_group = getattr(getattr(DB, "RoutingPreferenceRuleGroupType", None), "Junctions", None)
    for dt in round_types:
        rpm = getattr(dt, "RoutingPreferenceManager", None)
        if rpm is not None and tap_pref is not None and junc_group is not None:
            if rpm.PreferredJunctionType == tap_pref and rpm.GetNumberOfRules(junc_group) > 0:
                return dt.Id
    if round_types:
        return round_types[0].Id
    return fallback_id


def _create_takeoff_stub(doc, main_duct, sys_type_id, round_duct_type_id, level_id, p_anchor, dir_stub, dia_ft, stub_len_ft):
    """Create stub outside main_duct shell so large ducts (>1800 mm) never clip stub length negative."""
    half_shell_ft = get_mep_curve_half_size(main_duct, dir_stub)
    p_start = p_anchor + dir_stub * (half_shell_ft + stub_len_ft)
    p_end = p_start + dir_stub * max(stub_len_ft * 3.0, 3.0)
    stub = DB.Mechanical.Duct.Create(doc, sys_type_id, round_duct_type_id, level_id, p_start, p_end)
    if stub is None:
        raise ConnectionError("Không thể tạo đoạn ống nhánh (Stub) tại ống chính.")
    p_stub_dia = stub.get_Parameter(DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM)
    if p_stub_dia and not p_stub_dia.IsReadOnly:
        p_stub_dia.Set(dia_ft)
    else:
        p_w = stub.get_Parameter(DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM)
        p_h = stub.get_Parameter(DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM)
        if p_w and not p_w.IsReadOnly:
            p_w.Set(dia_ft)
        if p_h and not p_h.IsReadOnly:
            p_h.Set(dia_ft)
    doc.Regenerate()
    return stub, p_start


def _snap_micro_axis_drift(doc, duct_elem, tol_ft=1e-5):
    """Clean <0.003 mm floating-point drift on near-axis ducts that triggers Revit takeoff dead-zone."""
    crv = duct_elem.Location.Curve
    e0, e1 = crv.GetEndPoint(0), crv.GetEndPoint(1)
    dx, dy, dz = abs(e1.X - e0.X), abs(e1.Y - e0.Y), abs(e1.Z - e0.Z)
    if not any(0.0 < d < tol_ft for d in (dx, dy, dz)):
        return False

    c0 = get_closest_connector(duct_elem, e0, domain=DB.Domain.DomainHvac)
    c1 = get_closest_connector(duct_elem, e1, domain=DB.Domain.DomainHvac)
    keep_e1 = (c0 is not None and not c0.IsConnected) and (c1 is not None and c1.IsConnected)
    if keep_e1:
        new_e0 = DB.XYZ(
            e1.X if 0.0 < dx < tol_ft else e0.X,
            e1.Y if 0.0 < dy < tol_ft else e0.Y,
            e1.Z if 0.0 < dz < tol_ft else e0.Z,
        )
        duct_elem.Location.Curve = DB.Line.CreateBound(new_e0, e1)
    else:
        new_e1 = DB.XYZ(
            e0.X if 0.0 < dx < tol_ft else e1.X,
            e0.Y if 0.0 < dy < tol_ft else e1.Y,
            e0.Z if 0.0 < dz < tol_ft else e1.Z,
        )
        duct_elem.Location.Curve = DB.Line.CreateBound(e0, new_e1)
    doc.Regenerate()
    return True


def _try_takeoff_with_fallback(doc, main_duct, sys_type_id, round_duct_type_id, level_id,
                              ref_pick_pt, p_anchor, dir_stub, dia_ft, stub_len_ft):
    """Try direct takeoff outside shell; on failure snap micro axis drift or try TapAdjustable symbols."""
    stub, p_start = _create_takeoff_stub(
        doc, main_duct, sys_type_id, round_duct_type_id, level_id, p_anchor, dir_stub, dia_ft, stub_len_ft
    )
    c_stub_main = get_closest_connector(stub, p_start)
    try:
        takeoff = doc.Create.NewTakeoffFitting(c_stub_main, main_duct)
        if takeoff is not None:
            return stub, takeoff, p_anchor
    except Exception as first_err:
        last_err = first_err
        try:
            doc.Delete(stub.Id)
            doc.Regenerate()
        except Exception:
            pass

    if _snap_micro_axis_drift(doc, main_duct):
        if ref_pick_pt is not None:
            proj = main_duct.Location.Curve.Project(ref_pick_pt)
            if proj is not None:
                p_anchor = proj.XYZPoint
        stub, p_start = _create_takeoff_stub(
            doc, main_duct, sys_type_id, round_duct_type_id, level_id, p_anchor, dir_stub, dia_ft, stub_len_ft
        )
        c_stub_main = get_closest_connector(stub, p_start)
        try:
            takeoff = doc.Create.NewTakeoffFitting(c_stub_main, main_duct)
            if takeoff is not None:
                return stub, takeoff, p_anchor
        except Exception as drift_err:
            last_err = drift_err
            try:
                doc.Delete(stub.Id)
                doc.Regenerate()
            except Exception:
                pass

    # Fallback for sloped/angled main ducts where fixed 90-deg TapPerpendicular fails: try TapAdjustable symbols
    dt = doc.GetElement(round_duct_type_id)
    rpm = getattr(dt, "RoutingPreferenceManager", None)
    junc_group = getattr(getattr(DB, "RoutingPreferenceRuleGroupType", None), "Junctions", None)
    tap_adj_val = int(DB.PartType.TapAdjustable)
    if rpm is not None and junc_group is not None:
        orig_rules = [rpm.GetRule(junc_group, i) for i in range(rpm.GetNumberOfRules(junc_group))]
        orig_part_ids = set(r.MEPPartId.Value for r in orig_rules)
        adj_syms = []
        for fs in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol):
            fam = getattr(fs, "Family", None)
            if fam is None or fam.FamilyCategoryId.Value != int(DB.BuiltInCategory.OST_DuctFitting):
                continue
            ptp = fam.get_Parameter(DB.BuiltInParameter.FAMILY_CONTENT_PART_TYPE)
            if ptp is not None and ptp.HasValue and ptp.AsInteger() == tap_adj_val and fs.Id.Value not in orig_part_ids:
                adj_syms.append(fs)
        for fs in adj_syms:
            try:
                for _ in range(rpm.GetNumberOfRules(junc_group)):
                    rpm.RemoveRule(junc_group, 0)
                if not fs.IsActive:
                    fs.Activate()
                rpm.AddRule(junc_group, DB.RoutingPreferenceRule(fs.Id, "Pykhang TapFallback"), 0)
                stub, p_start = _create_takeoff_stub(
                    doc, main_duct, sys_type_id, round_duct_type_id, level_id, p_anchor, dir_stub, dia_ft, stub_len_ft
                )
                c_stub_main = get_closest_connector(stub, p_start)
                takeoff = doc.Create.NewTakeoffFitting(c_stub_main, main_duct)
                if takeoff is not None:
                    return stub, takeoff, p_anchor
            except Exception as adj_err:
                last_err = adj_err
                try:
                    doc.Delete(stub.Id)
                    doc.Regenerate()
                except Exception:
                    pass
            finally:
                for _ in range(rpm.GetNumberOfRules(junc_group)):
                    rpm.RemoveRule(junc_group, 0)
                for idx, rule in enumerate(orig_rules):
                    rpm.AddRule(junc_group, rule, idx)

    raise last_err


def _verify_flex_body(flex):
    """A connected centerline alone must not be reported as a usable flex duct."""
    options = DB.Options()
    options.DetailLevel = DB.ViewDetailLevel.Fine

    def has_body(geometry):
        for item in geometry:
            if isinstance(item, DB.Solid) and item.Volume > 0.0:
                return True
            if isinstance(item, DB.Mesh) and item.NumTriangles > 0:
                return True
            if isinstance(item, DB.GeometryInstance) and has_body(item.GetInstanceGeometry()):
                return True
        return False

    geometry = flex.get_Geometry(options)
    if geometry is None or not has_body(geometry):
        raise ConnectionError(
            "Revit chỉ tạo được đường tim, chưa dựng được thân ống mềm. "
            "Đã từ chối kết quả để hoàn tác; cần điều chỉnh vị trí nhánh hoặc đường uốn."
        )


def execute_terminal_to_duct_connection(doc, terminal_inst, main_duct, flex_type_id, flex_dia_mm, include_vcd=True, vcd_sym_id=None, stub_length_mm=50.0, chosen_term_conn_id=None, main_duct_pick_point=None):
    """
    Connect an Air Terminal to a Main Duct with explicit order:
      Main Duct -> Takeoff -> Rigid Stub Duct -> [VCD] -> Flex Duct -> Air Terminal.
    Validates terminal connector shape/diameter, horizontal main duct and stub frame,
    VCD connector sizing and actual port-to-port span, usable remaining FlexDuct length,
    and post-regeneration physical connectivity across the entire chain.

    Parameter main_duct_pick_point: Optional XYZ point from user click on main duct defining
    the longitudinal station. If provided, projects onto main duct curve to anchor branch.
    If None, falls back to projecting terminal origin for backward compatibility.
    Stub is oriented strictly perpendicular to main duct axis in horizontal plane toward terminal side.
    """
    revit_utils.validate_editable_elements(terminal_inst, main_duct)
    if not isinstance(main_duct, DB.Mechanical.Duct):
        raise ConnectionError("Đối tượng ống chính phải là ống gió (Duct).")

    dia_mm = rules.validate_finite_positive(flex_dia_mm, "flex_dia_mm", min_val=50.0, max_val=2000.0)
    stub_mm = rules.validate_finite_positive(stub_length_mm, "stub_length_mm", min_val=50.0, max_val=1000.0)

    # Picked near a free end of the duct: connect the box to that open end (no Takeoff/stub).
    c_open = find_open_end_connector(main_duct, main_duct_pick_point)
    if c_open is not None:
        return _execute_open_end(doc, terminal_inst, main_duct, c_open, flex_type_id, dia_mm,
                                 include_vcd, vcd_sym_id, chosen_term_conn_id)

    loc_duct = getattr(main_duct, "Location", None)
    if not isinstance(loc_duct, DB.LocationCurve):
        raise ConnectionError("Ống gió chính không có LocationCurve.")
    crv_duct = loc_duct.Curve
    dir_main = (crv_duct.GetEndPoint(1) - crv_duct.GetEndPoint(0)).Normalize()
    if abs(dir_main.Z) > 0.05:
        raise ConnectionError("Ống gió chính phải nằm ngang để kết nối nhánh Miệng gió - Ống mềm - VCD.")

    pre_main_snap = revit_utils.snapshot_connector_states(main_duct, domain=DB.Domain.DomainHvac)
    pre_term_snap = revit_utils.snapshot_connector_states(terminal_inst, domain=DB.Domain.DomainHvac)

    c_term = _select_terminal_open_connector(terminal_inst, crv_duct.Evaluate(0.5, True), chosen_term_conn_id=chosen_term_conn_id)
    if getattr(c_term, "Shape", None) != DB.ConnectorProfileType.Round:
        raise ConnectionError("Cổng kết nối trên miệng gió phải có tiết diện tròn (Round) để đấu nối ống mềm.")

    # Flex size is the user's choice; a larger box neck (e.g. 300 vs flex 250) still connects.
    p_term = c_term.Origin

    # 1. Xác định trạm dọc (longitudinal station) trên ống chính
    if main_duct_pick_point is not None:
        if not (rules.is_finite_number(main_duct_pick_point.X) and
                rules.is_finite_number(main_duct_pick_point.Y) and
                rules.is_finite_number(main_duct_pick_point.Z)):
            raise ConnectionError("Tọa độ điểm chọn trên ống chính không hợp lệ (không phải số hữu hạn).")
        proj_res = crv_duct.Project(main_duct_pick_point)
        if proj_res is None:
            raise ConnectionError("Không thể chiếu điểm chọn lên trục ống chính.")
        p_anchor = proj_res.XYZPoint
    else:
        # Fallback cho noninteractive callers: chiếu tọa độ miệng gió lên trục ống chính
        proj_res = crv_duct.Project(p_term)
        if proj_res is None:
            raise ConnectionError("Không thể chiếu miệng gió lên trục ống chính.")
        p_anchor = proj_res.XYZPoint

    # Đảm bảo vị trí trạm anchor nằm trong thân ống chính và cách 2 đầu mút >= 100 mm
    d_start = crv_duct.GetEndPoint(0).DistanceTo(p_anchor)
    d_end = crv_duct.GetEndPoint(1).DistanceTo(p_anchor)
    min_end_clearance_ft = 100.0 / 304.8
    if d_start < min_end_clearance_ft or d_end < min_end_clearance_ft:
        raise ConnectionError("Vị trí kết nối trên ống chính quá gần đầu mút ống chính (< 100 mm).")

    # 2. Định hướng Stub: BẮT BUỘC vuông góc với trục ống chính trong mặt phẳng ngang hướng về phía miệng gió
    # Tuyệt đối không hướng chéo làm trôi vị trí trạm dọc của VCD
    dir_main_h = DB.XYZ(dir_main.X, dir_main.Y, 0.0).Normalize()
    perp_h = DB.XYZ(-dir_main_h.Y, dir_main_h.X, 0.0).Normalize()

    vec_to_term_h = DB.XYZ(p_term.X - p_anchor.X, p_term.Y - p_anchor.Y, 0.0)
    side_dot = vec_to_term_h.DotProduct(perp_h)
    if side_dot >= 0.0:
        dir_stub = perp_h
    else:
        dir_stub = -perp_h

    vcd_sym = _resolve_flex_and_vcd(doc, flex_type_id, include_vcd, vcd_sym_id)

    sys_type_id = main_duct.get_Parameter(DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM).AsElementId()
    ref_lvl = getattr(main_duct, "ReferenceLevel", None)
    level_id = ref_lvl.Id if ref_lvl is not None else conn_utils.get_nearest_level_id(doc, p_anchor.Z)

    round_duct_type_id = _pick_round_duct_type_id(doc, main_duct.GetTypeId())

    dia_ft = dia_mm / 304.8
    stub_len_ft = stub_mm / 304.8

    # 1. Tạo đoạn ống stub ngoài vỏ tại trạm p_anchor và gắn phụ kiện Takeoff vào ống chính
    ref_pick_pt = main_duct_pick_point if main_duct_pick_point is not None else p_term
    stub, takeoff, p_anchor = _try_takeoff_with_fallback(
        doc, main_duct, sys_type_id, round_duct_type_id, level_id,
        ref_pick_pt, p_anchor, dir_stub, dia_ft, stub_len_ft
    )
    if takeoff is None:
        raise ConnectionError("Không thể tạo phụ kiện Takeoff trên ống chính.")
    doc.Regenerate()

    stub_inlets = [c for c in revit_utils.get_physical_connectors(stub, domain=DB.Domain.DomainHvac)
                   if c.IsConnected and any(ref.Owner.Id == takeoff.Id and c.IsConnectedTo(ref)
                                            for ref in c.AllRefs
                                            if ref.ConnectorType != DB.ConnectorType.Logical)]
    if len(stub_inlets) != 1:
        raise ConnectionError("Không xác định được cổng Stub nối với Takeoff.")
    p_stub_start = stub_inlets[0].Origin
    p_stub_end = p_stub_start + dir_stub * stub_len_ft
    stub.Location.Curve = DB.Line.CreateBound(p_stub_start, p_stub_end)
    doc.Regenerate()

    c_stub_out = get_closest_connector(stub, p_stub_end)
    if c_stub_out is None or c_stub_out.IsConnected:
        raise ConnectionError("Đầu ra của ống nhánh Stub không hợp lệ để kết nối tiếp.")

    vcd_inst = None
    actual_vcd_len_mm = 0.0
    c_flex_start_target = c_stub_out

    # 2. Optionally place and connect VCD to stub out
    if include_vcd:
        vcd_inst, c_flex_start_target, actual_vcd_len_mm = _place_vcd(
            doc, vcd_sym, level_id, c_stub_out, dir_stub, dia_ft, dia_mm)
        if not revit_utils.verify_elements_connected(stub, vcd_inst):
            raise ConnectionError("Cổng vào VCD chưa kết nối vật lý với đoạn ống nhánh Stub.")

    # 3. Reducer at a box neck of a different size, then the flex with computed vertices.
    flex_duct, reducer, remaining_flex_mm = _flex_to_terminal(
        doc, c_flex_start_target, dir_stub, c_term, sys_type_id, round_duct_type_id, flex_type_id, level_id, dia_ft)

    # Verify in-transaction physical links
    if not (revit_utils.verify_elements_connected(main_duct, takeoff) and revit_utils.verify_elements_connected(takeoff, stub)):
        raise ConnectionError("Liên kết Ống chính <-> Takeoff <-> Stub không hoàn chỉnh.")
    if include_vcd:
        if not (revit_utils.verify_elements_connected(stub, vcd_inst) and revit_utils.verify_elements_connected(vcd_inst, flex_duct)):
            raise ConnectionError("Liên kết Stub <-> VCD <-> Ống mềm không hoàn chỉnh.")
    else:
        if not revit_utils.verify_elements_connected(stub, flex_duct):
            raise ConnectionError("Liên kết Stub <-> Ống mềm không hoàn chỉnh.")
    _verify_terminal_end(flex_duct, reducer, terminal_inst)

    return {
        "reducer_id": revit_utils.get_id_val(reducer) if reducer is not None else None,
        "main_duct_id": revit_utils.get_id_val(main_duct),
        "terminal_id": revit_utils.get_id_val(terminal_inst),
        "term_conn_id": getattr(c_term, "Id", None),
        "takeoff": takeoff,
        "takeoff_id": revit_utils.get_id_val(takeoff),
        "stub": stub,
        "stub_id": revit_utils.get_id_val(stub),
        "vcd": vcd_inst,
        "vcd_id": revit_utils.get_id_val(vcd_inst) if vcd_inst is not None else None,
        "flex_duct": flex_duct,
        "flex_duct_id": revit_utils.get_id_val(flex_duct),
        "include_vcd": bool(include_vcd),
        "flex_dia_mm": dia_mm,
        "vcd_span_mm": actual_vcd_len_mm,
        "remaining_flex_mm": remaining_flex_mm,
        "stub_length_mm": stub_mm,
        "stub_direction": (dir_stub.X, dir_stub.Y, dir_stub.Z),
        "anchor_point": (p_anchor.X, p_anchor.Y, p_anchor.Z),
        "pre_main_snap": pre_main_snap,
        "pre_term_snap": pre_term_snap,
        "order": ["MAIN_DUCT", "TAKEOFF_STUB", "VCD", "FLEX_DUCT", "AIR_TERMINAL"] if include_vcd else ["MAIN_DUCT", "TAKEOFF_STUB", "FLEX_DUCT", "AIR_TERMINAL"],
    }


def verify_terminal_to_duct_connection(doc, res):
    """
    Post-Commit verification for Terminal-Flex-VCD chain: freshly re-fetches main_duct,
    takeoff, stub, optional vcd, flex_duct, and terminal_inst from `doc`, and verifies
    every consecutive graph edge via AllRefs and IsConnectedTo, plus unchanged unrelated ports.
    """
    if not isinstance(res, dict):
        raise ConnectionError("Kết quả nối Miệng gió - Ống mềm - VCD không hợp lệ để hậu kiểm.")
    if res.get("mode") == "open_end":
        return _verify_open_end(doc, res)

    main_duct = doc.GetElement(DB.ElementId(int(res["main_duct_id"])))
    takeoff = doc.GetElement(DB.ElementId(int(res["takeoff_id"])))
    stub = doc.GetElement(DB.ElementId(int(res["stub_id"])))
    flex_duct = doc.GetElement(DB.ElementId(int(res["flex_duct_id"])))
    term_inst = doc.GetElement(DB.ElementId(int(res["terminal_id"])))

    if any(el is None for el in (main_duct, takeoff, stub, flex_duct, term_inst)):
        raise ConnectionError("Một hoặc nhiều phần tử trong chuỗi Miệng gió - Ống mềm không tồn tại sau khi Commit.")

    if res.get("stub_length_mm") is not None:
        stub_curve = stub.Location.Curve
        expected_dir = DB.XYZ(*res["stub_direction"])
        if (abs(stub_curve.Length * 304.8 - res["stub_length_mm"]) > 1.0
                or stub_curve.Direction.DotProduct(expected_dir) < 0.99):
            raise ConnectionError("Hậu kiểm Stub thất bại: chiều dài hoặc hướng không đúng sau Commit.")

    if not revit_utils.verify_elements_connected(main_duct, takeoff):
        raise ConnectionError("Hậu kiểm sau Commit thất bại: Ống chính không kết nối với Takeoff.")
    if not revit_utils.verify_elements_connected(takeoff, stub):
        raise ConnectionError("Hậu kiểm sau Commit thất bại: Takeoff không kết nối với đoạn ống nhánh Stub.")

    if res.get("include_vcd"):
        vcd_id = res.get("vcd_id")
        vcd_el = doc.GetElement(DB.ElementId(int(vcd_id))) if vcd_id is not None else None
        if vcd_el is None:
            raise ConnectionError("Van VCD không tồn tại sau khi Commit.")
        if not revit_utils.verify_elements_connected(stub, vcd_el):
            raise ConnectionError("Hậu kiểm sau Commit thất bại: Ống nhánh Stub không kết nối với VCD.")
        if not revit_utils.verify_elements_connected(vcd_el, flex_duct):
            raise ConnectionError("Hậu kiểm sau Commit thất bại: VCD không kết nối với Ống mềm.")
    else:
        if not revit_utils.verify_elements_connected(stub, flex_duct):
            raise ConnectionError("Hậu kiểm sau Commit thất bại: Ống nhánh Stub không kết nối với Ống mềm.")

    reducer_id = res.get("reducer_id")
    reducer = doc.GetElement(DB.ElementId(int(reducer_id))) if reducer_id is not None else None
    if reducer_id is not None and reducer is None:
        raise ConnectionError("Côn thu không tồn tại sau khi Commit.")
    _verify_terminal_end(flex_duct, reducer, term_inst, after_commit=True)

    _verify_flex_body(flex_duct)

    # Verify unrelated ports on main_duct and terminal_inst
    revit_utils.verify_unrelated_connectors_unchanged(
        main_duct, res.get("pre_main_snap"), excluded_conn_ids=(), domain=DB.Domain.DomainHvac
    )
    excl_term = [res["term_conn_id"]] if res.get("term_conn_id") is not None else []
    revit_utils.verify_unrelated_connectors_unchanged(
        term_inst, res.get("pre_term_snap"), excluded_conn_ids=excl_term, domain=DB.Domain.DomainHvac
    )
    return True
