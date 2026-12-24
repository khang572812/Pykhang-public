# -*- coding: utf-8 -*-
"""Runner & WPF UI for 'Vẽ ống gió từ CAD' (DuctFromCad).

Scans CAD Link/ImportInstance geometry (and optional DWG texts/MLINEs via ACadSharp),
detects rectangular/round duct runs from parallel line pairs, closed rectangular polylines,
or centerline chains, creates Revit Ducts, and auto-connects Transitions, Elbows, Tees,
Crosses, and Takeoffs (with automatic takeoff orientation check via flip_takeoff_core).
"""
from __future__ import division

import math
import os

from pyrevit import revit, DB, UI, forms
from Autodesk.Revit.DB.Mechanical import Duct, DuctType, MechanicalSystemType
from Autodesk.Revit.Exceptions import OperationCanceledException

import branch_runner
import conn_utils
import flip_takeoff_core
import mep_setting_access
import mep_tools_core
import pk_styles
import settings_manager
from unit_converter import feet_to_mm, mm_to_feet
import cad_auto_route_core as core
import cad_scanner_revit as scanner


SETTINGS_KEY = "duct_from_cad"
SYS_DEFAULT = u"(Mặc định)"
ELEV_REFS = (("center", u"Tâm ống"), ("bottom", u"Đáy ống (ống lớn nhất của lớp)"))
GUESS_CLASSIFICATION = {"supply": "SupplyAir", "return": "ReturnAir", "exhaust": "ExhaustAir"}
DETECT_MODES = (
    u"1. Ghép cặp nét song song & hình chữ nhật (Chuẩn bản vẽ 2 nét)",
    u"2. Vẽ theo nét đơn tâm tuyến (1 nét = 1 ống gió)",
    u"3. Kết hợp (Ưu tiên nét đôi, nếu không có lấy nét đơn)",
)


class DuctLayerRow(object):
    """DataGrid row view-model for a CAD layer in DuctFromCadWindow."""
    def __init__(self, layer_name, pair_count, seg_count, total_mm, is_selected=False, custom_h="", custom_elev="",
                 system_name=SYS_DEFAULT):
        self.IsSelected = bool(is_selected)
        self.LayerName = layer_name
        self.DetectedRunCount = int(pair_count)
        self.SegmentCount = int(seg_count)
        self.TotalLengthM = "{:.2f}".format(total_mm / 1000.0)
        kind = core.guess_duct_system_kind(layer_name)
        self.SystemGuess = u"Cấp (SA)" if kind == "supply" else (u"Hồi (RA)" if kind == "return" else u"Thải (EA)")
        self.CustomHMm = str(custom_h or "")
        self.CustomElevMm = str(custom_elev or "")
        self.SystemName = system_name or SYS_DEFAULT


def _elem_name(elem):
    try:
        return DB.Element.Name.__get__(elem)
    except Exception:
        pass
    try:
        p = elem.get_Parameter(DB.BuiltInParameter.ALL_MODEL_TYPE_NAME)
        if p and p.AsString():
            return p.AsString()
    except Exception:
        pass
    return "ID {}".format(conn_utils.get_id_val(elem.Id))


def _family_name(sym):
    try:
        return sym.FamilyName or sym.Family.Name
    except Exception:
        return u""


def _parse_float(raw, fallback):
    try:
        txt = str(raw or "").replace(",", ".").strip()
        return float(txt) if txt else float(fallback)
    except Exception:
        return float(fallback)


def collect_duct_types_by_shape(doc):
    """Return (rect_types, round_types) as lists of (name, DuctType)."""
    rect_items = []
    round_items = []
    for dt in DB.FilteredElementCollector(doc).OfClass(DuctType):
        name = _elem_name(dt)
        shape = getattr(dt, "Shape", None)
        if shape == DB.ConnectorProfileType.Round:
            round_items.append((name, dt))
        elif shape == DB.ConnectorProfileType.Oval:
            continue  # an oval type would draw the CAD rectangles as oval ducts
        else:
            rect_items.append((name, dt))  # Rectangular, or shape unreadable
    rect_items.sort(key=lambda pair: mep_tools_core.strip_vi_accents(pair[0]))
    round_items.sort(key=lambda pair: mep_tools_core.strip_vi_accents(pair[0]))
    return rect_items, round_items


def collect_mechanical_system_types(doc):
    items = [(_elem_name(st), st) for st in DB.FilteredElementCollector(doc).OfClass(MechanicalSystemType)]
    items.sort(key=lambda pair: mep_tools_core.strip_vi_accents(pair[0]))
    return items


def collect_levels(doc):
    levels = list(DB.FilteredElementCollector(doc).OfClass(DB.Level))
    levels.sort(key=lambda lv: lv.Elevation)
    return [(_elem_name(lv), lv) for lv in levels]


def _duct_area_sq_ft(duct):
    for c in conn_utils.get_all_connectors(duct, ends_only=True, open_only=False):
        try:
            if c.Shape == DB.ConnectorProfileType.Round:
                r = c.Radius
                return math.pi * r * r
            return c.Width * c.Height
        except Exception:
            pass
    return 0.0


def _try_orient_takeoff(doc, tap_fi):
    """Ensure takeoff heel faces upstream/main flow using flip_takeoff_core."""
    if tap_fi is None or not isinstance(tap_fi, DB.FamilyInstance):
        return
    try:
        cat = getattr(tap_fi, "Category", None)
        cid = conn_utils.get_id_val(cat.Id) if cat else -1
        pt_name = flip_takeoff_core.part_type_name(getattr(getattr(tap_fi, "MEPModel", None), "PartType", None))
        if not flip_takeoff_core.is_supported_tap(True, cid, int(DB.BuiltInCategory.OST_DuctFitting), pt_name):
            return
        mode = flip_takeoff_core.choose_flip_mode(
            bool( getattr(tap_fi, "CanFlipFacing", False) ),
            bool( getattr(tap_fi, "CanFlipHand", False) ),
            False,
        )
        # Only flip if FacingFlipped is False and HandFlipped is True in asymmetric tap
        if mode == "facing" and getattr(tap_fi, "HandFlipped", False) and not getattr(tap_fi, "FacingFlipped", False):
            tap_fi.flipFacing()
    except Exception:
        pass


def _axis_point(duct, pt):
    """`pt` projected onto the duct's own axis, so extending never tilts the duct."""
    crv = duct.Location.Curve
    p0 = crv.GetEndPoint(0)
    u = (crv.GetEndPoint(1) - p0).Normalize()
    return p0 + u.Multiply((pt - p0).DotProduct(u))


def _same_size(c1, c2):
    try:
        if c1.Shape != c2.Shape:
            return False
        if c1.Shape == DB.ConnectorProfileType.Round:
            return abs(c1.Radius - c2.Radius) < mm_to_feet(2.0)
        return abs(c1.Width - c2.Width) < mm_to_feet(2.0) and abs(c1.Height - c2.Height) < mm_to_feet(2.0)
    except Exception:
        return False


def _join_link(doc, link, ends):
    """Build one planned joint. Raises on failure (caller rolls back its SubTransaction)."""
    es = [ends[i] for i in link["ends"]]
    z = es[0]["pt3"].Z
    joint = DB.XYZ(link["pt"][0], link["pt"][1], z)
    kind = link["kind"]
    if kind == "straight":
        e1, e2 = es
        c1 = conn_utils.find_nearest_connector(e1["duct"], e1["pt3"], open_only=True)
        c2 = conn_utils.find_nearest_connector(e2["duct"], e2["pt3"], open_only=True)
        if c1 is None or c2 is None:
            raise Exception("no open connector")
        if _same_size(c1, c2):
            for e in es:
                conn_utils.extend_pipe(e["duct"], _axis_point(e["duct"], joint))
            c1 = conn_utils.find_nearest_connector(e1["duct"], joint, open_only=True)
            c2 = conn_utils.find_nearest_connector(e2["duct"], joint, open_only=True)
            c1.ConnectTo(c2)
            return "straight"
        if e1["gap_ft"] < 0.0:
            # Overlapping outlines: pull both back to the joint so the transition has room.
            for e in es:
                conn_utils.extend_pipe(e["duct"], _axis_point(e["duct"], joint))
            c1 = conn_utils.find_nearest_connector(e1["duct"], joint, open_only=True)
            c2 = conn_utils.find_nearest_connector(e2["duct"], joint, open_only=True)
        if doc.Create.NewTransitionFitting(c1, c2) is None:
            raise Exception("transition failed")
        return "transitions"
    if kind in ("tee", "cross"):
        _branch_as_taps(doc, es, joint)
        return "tees" if kind == "tee" else "crosses"
    if kind == "bullhead":
        stem, brs = es[0], es[1:]
        shift = mm_to_feet(max(b["w_mm"] for b in brs) / 2.0 + 100.0)
        end_pt = joint + DB.XYZ(stem["out"][0], stem["out"][1], 0.0).Multiply(shift)
        conn_utils.extend_pipe(stem["duct"], _axis_point(stem["duct"], end_pt))
        doc.Regenerate()
        for b in brs:
            _tap_branch(doc, b, stem["duct"], joint)
        return "tees"
    for e in es:
        conn_utils.extend_pipe(e["duct"], _axis_point(e["duct"], joint))
    cs = [conn_utils.find_nearest_connector(e["duct"], joint, open_only=True) for e in es]
    if any(c is None for c in cs):
        raise Exception("no open connector")
    if doc.Create.NewElbowFitting(cs[0], cs[1]) is None:
        raise Exception("elbow failed")
    return "elbows"


def _tap_branch(doc, br, main_duct, joint):
    """Run the branch to the main's centreline and tap it onto the main's body."""
    target = _axis_point(br["duct"], joint)
    conn_utils.extend_pipe(br["duct"], target)
    c = conn_utils.find_nearest_connector(br["duct"], target, open_only=True)
    tap = doc.Create.NewTakeoffFitting(c, main_duct) if c is not None else None
    if tap is None:
        raise Exception("takeoff failed")
    _try_orient_takeoff(doc, tap)


def _branch_as_taps(doc, es, joint):
    """Tee / cross without wye fittings: the main stays one straight run, branches are taps.

    The wider main end carries the branches. Its joint with the other main end (straight connect
    or transition) moves past the branch by half the widest branch + 300 mm, so the taps sit on
    a duct body instead of on a fitting. Raises when Revit refuses; the caller rolls back.
    """
    m1, m2 = es[0], es[1]
    branches = es[2:]
    carrier, other = (m1, m2) if m1["w_mm"] >= m2["w_mm"] else (m2, m1)
    shift = mm_to_feet(max(b["w_mm"] for b in branches) / 2.0 + 300.0)
    j2 = joint + DB.XYZ(carrier["out"][0], carrier["out"][1], 0.0).Multiply(shift)
    for e in (carrier, other):
        conn_utils.extend_pipe(e["duct"], _axis_point(e["duct"], j2))
    c1 = conn_utils.find_nearest_connector(carrier["duct"], j2, open_only=True)
    c2 = conn_utils.find_nearest_connector(other["duct"], j2, open_only=True)
    if c1 is None or c2 is None:
        raise Exception("no open connector")
    if _same_size(c1, c2):
        c1.ConnectTo(c2)
    elif doc.Create.NewTransitionFitting(c1, c2) is None:
        raise Exception("transition failed")
    doc.Regenerate()
    for b in branches:
        _tap_branch(doc, b, carrier["duct"], joint)


def _connect_duct_network(doc, ducts, layers=None, elbow_hints=None):
    """Connect open ends of created ducts: plan the joints (core), then build each in a SubTransaction.

    `layers` (parallel to `ducts`) keeps ducts of different CAD layers / systems apart.
    """
    stats = {"elbows": 0, "transitions": 0, "tees": 0, "crosses": 0, "takeoffs": 0, "straight": 0,
             "join_failed": 0, "join_failed_at": []}
    if len(ducts) < 2:
        return stats

    ends = []
    for idx, d in enumerate(ducts):
        if d is None or not d.IsValidObject:
            continue
        crv = getattr(d.Location, "Curve", None)
        if not isinstance(crv, DB.Line):
            continue
        p0 = crv.GetEndPoint(0)
        p1 = crv.GetEndPoint(1)
        length = p0.DistanceTo(p1)
        if length < 1e-4:
            continue
        u = (p1 - p0) / length
        try:
            w_mm = feet_to_mm(d.Width)
        except Exception:
            w_mm = feet_to_mm(getattr(d, "Diameter", 0.0) or 0.0)
        layer = layers[idx] if layers and idx < len(layers) else "0"
        for p, out in ((p0, -u), (p1, u)):
            if conn_utils.find_nearest_connector(d, p, open_only=True) is None:
                continue
            ends.append({"run": idx, "duct": d, "pt3": p, "pt": (p.X, p.Y), "out": (out.X, out.Y),
                         "w_mm": w_mm, "layer": layer})

    min_len_ft = mm_to_feet(30.0)

    def _end_taken(e):
        c = conn_utils.find_nearest_connector(e["duct"], e["pt3"], open_only=False)
        return c is not None and c.IsConnected and c.Origin.DistanceTo(e["pt3"]) < mm_to_feet(5.0)

    def _try(link):
        # A fitting may trim a short duct to nothing (elbow plus an automatic transition on a
        # 600 mm piece); Revit then deletes it at commit and the run falls apart. Undo such joints.
        st = DB.SubTransaction(doc)
        st.Start()
        try:
            stat = _join_link(doc, link, ends)
            doc.Regenerate()
            for i in link["ends"]:
                d = ends[i]["duct"]
                if not d.IsValidObject or d.Location.Curve.Length < min_len_ft:
                    raise Exception("joint swallows a duct")
            st.Commit()
            return stat
        except Exception as ex:
            st.RollBack()
            last_err[0] = u"{}".format(ex).strip().splitlines()[-1] if u"{}".format(ex).strip() else type(ex).__name__
            return None

    last_err = [None]

    for link in core.plan_duct_end_links(ends, elbow_hints=elbow_hints):
        if any(_end_taken(ends[i]) for i in link["ends"]):
            continue  # Revit already joined it while placing a neighbouring fitting
        a, b = ends[link["ends"][0]], ends[link["ends"][1]]
        a["gap_ft"] = (b["pt"][0] - a["pt"][0]) * a["out"][0] + (b["pt"][1] - a["pt"][1]) * a["out"][1]
        stat = _try(link)
        first_err = last_err[0]
        if stat is None and link["kind"] in ("tee", "cross"):
            # Keep the main run whole; the branch stays open for the takeoff pass or a manual fix.
            stat = _try({"kind": "straight", "ends": link["ends"][:2], "pt": link["pt"]})
        if stat is None:
            stats["join_failed"] += 1
            px, py = link.get("pt") or a["pt"]
            stats["join_failed_at"].append((feet_to_mm(px), feet_to_mm(py), link["kind"], first_err or u"?"))
        else:
            stats[stat] += 1

    doc.Regenerate()

    # Pass 2: Open branch ends near a main duct body -> Takeoff (NewTakeoffFitting)
    max_tap_dist_ft = mm_to_feet(1200.0)
    for idx, br_duct in enumerate(ducts):
        if br_duct is None or not br_duct.IsValidObject:
            continue
        br_crv = getattr(br_duct.Location, "Curve", None)
        if not isinstance(br_crv, DB.Line):
            continue
        br_dir = (br_crv.GetEndPoint(1) - br_crv.GetEndPoint(0)).Normalize()
        # Snapshot end points: a takeoff at one end re-creates the duct's connectors.
        open_pts = [c.Origin for c in conn_utils.get_all_connectors(br_duct, ends_only=True, open_only=True)]
        br_layer = layers[idx] if layers and idx < len(layers) else None
        for pt in open_pts:
            if not br_duct.IsValidObject:
                break
            # Outward direction of this end: the main must lie ahead of it, never behind the duct.
            crv_now = br_duct.Location.Curve
            out_dir = br_dir if pt.DistanceTo(crv_now.GetEndPoint(1)) < pt.DistanceTo(crv_now.GetEndPoint(0)) else -br_dir
            best_main = None
            best_proj = None
            best_dist = max_tap_dist_ft
            for m_idx, m_duct in enumerate(ducts):
                if m_idx == idx or m_duct is None or not m_duct.IsValidObject:
                    continue
                if br_layer is not None and layers[m_idx] != br_layer:
                    continue
                m_crv = getattr(m_duct.Location, "Curve", None)
                if not isinstance(m_crv, DB.Line):
                    continue
                m_p0 = m_crv.GetEndPoint(0)
                m_p1 = m_crv.GetEndPoint(1)
                if abs(m_p0.Z - pt.Z) > mm_to_feet(500.0):
                    continue
                m_dir = (m_p1 - m_p0).Normalize()
                # Branch must be roughly perpendicular to main
                if abs(br_dir.DotProduct(m_dir)) > 0.45:
                    continue
                d_seg = conn_utils.dist_to_segment(m_p0, m_p1, pt)
                if d_seg < best_dist:
                    proj_pt = conn_utils.project_on_line(m_crv, pt)
                    # Check proj_pt lies strictly inside main segment
                    m_len = m_p0.DistanceTo(m_p1)
                    t_proj = (proj_pt - m_p0).DotProduct(m_dir)
                    ahead = (proj_pt - pt).DotProduct(out_dir)
                    if (mm_to_feet(100.0) <= t_proj <= (m_len - mm_to_feet(100.0))
                            and ahead >= -mm_to_feet(100.0)):
                        best_dist = d_seg
                        best_main = m_duct
                        best_proj = proj_pt

            if best_main is not None and best_proj is not None:
                st = DB.SubTransaction(doc)
                st.Start()
                try:
                    target_pt = DB.XYZ(best_proj.X, best_proj.Y, pt.Z)
                    conn_utils.extend_pipe(br_duct, target_pt)
                    c_new = conn_utils.find_nearest_connector(br_duct, target_pt, open_only=True)
                    tap = doc.Create.NewTakeoffFitting(c_new, best_main) if c_new is not None else None
                    if tap is None:
                        raise Exception("takeoff failed")
                    _try_orient_takeoff(doc, tap)
                    st.Commit()
                    stats["takeoffs"] += 1
                except Exception:
                    st.RollBack()  # undo the extension too, so a failed tap leaves the duct as drawn

    return stats


def _is_non_hvac_duct_type(name):
    """Duct types some templates use to model busway or cable trays, not air ducts."""
    low = mep_tools_core.strip_vi_accents(name)
    return any(k in low for k in ("busway", "bus way", "cable", "tray", "thang mang"))


def _fitting_boxes(doc, category):
    """Model bounding boxes of existing fittings, for the duplicate guard."""
    boxes = []
    for f in DB.FilteredElementCollector(doc).OfCategory(category).WhereElementIsNotElementType():
        bb = f.get_BoundingBox(None)
        if bb is not None:
            boxes.append(((bb.Min.X, bb.Min.Y, bb.Min.Z), (bb.Max.X, bb.Max.Y, bb.Max.Z)))
    return boxes


def build_ducts_and_fittings(doc, runs, cfg):
    """Create Revit Ducts from `runs` and optionally connect fittings."""
    level = cfg["level"]
    base_z_ft = level.Elevation
    rect_type_id = cfg["rect_type_id"]
    round_type_id = cfg["round_type_id"]
    sys_type_id = cfg["system_type_id"]
    sys_by_layer = cfg.get("system_by_layer") or {}
    types_by_layer = cfg.get("types_by_layer") or {}
    def_elev_mm = cfg["default_elev_mm"]
    auto_connect = cfg.get("auto_connect", True)
    elev_ref = cfg.get("elev_ref") or "center"

    def _size_h(r):
        return r["d_mm"] if r.get("d_mm", 0.0) > 0.0 else max(r.get("h_mm") or 250.0, 50.0)

    # One CAD duct found twice (outline + line pair) would be built inside itself.
    runs, contained = core.drop_contained_duct_runs(list(runs or ()))

    # On 'bottom', the deepest duct of each layer sits on the elevation; smaller ones share its centre.
    deepest = {}
    for r in runs or ():
        ly = r.get("layer") or "0"
        deepest[ly] = max(deepest.get(ly, 0.0), _size_h(r))
    existing = []
    for d in DB.FilteredElementCollector(doc).OfClass(Duct):
        crv = getattr(d.Location, "Curve", None)
        if crv is not None:
            existing.append(tuple((p.X, p.Y, p.Z) for p in (crv.GetEndPoint(0), crv.GetEndPoint(1))))
    fitting_boxes = _fitting_boxes(doc, DB.BuiltInCategory.OST_DuctFitting)

    created_ducts = []
    created_layers = []
    fan_spots = []  # (duct, (x, y)) at the middle of each fan box the duct runs through
    rect_count = 0
    round_count = 0
    total_mm = 0.0
    duplicates = 0

    for r in runs or ():
        a = r["a"]
        b = r["b"]
        seg_ft = core.dist_2d(a, b)
        seg_mm = feet_to_mm(seg_ft)
        if seg_mm < 50.0:
            continue

        elev_mm = r.get("elev_mm") if r.get("elev_mm") is not None else def_elev_mm
        layer = r.get("layer") or "0"
        z_ft = base_z_ft + mm_to_feet(elev_mm + core.center_offset_mm(elev_ref, deepest.get(layer, 0.0)))
        p1 = DB.XYZ(a[0], a[1], z_ft)
        p2 = DB.XYZ(b[0], b[1], z_ft)
        t1, t2 = (p1.X, p1.Y, p1.Z), (p2.X, p2.Y, p2.Z)
        if core.is_duplicate_segment(t1, t2, existing, boxes=fitting_boxes):
            duplicates += 1
            continue

        # A layer assigned another System Type uses that system's Duct Types from MEP Setting.
        layer_rect, layer_round = types_by_layer.get(r.get("layer") or "0", (None, None))
        rect_id = layer_rect or rect_type_id
        round_id = layer_round or round_type_id
        is_round = r.get("d_mm", 0.0) > 0.0 and round_id is not None
        dtype_id = round_id if is_round else rect_id
        if dtype_id is None:
            continue

        try:
            duct = Duct.Create(doc, sys_by_layer.get(layer) or sys_type_id, dtype_id, level.Id, p1, p2)
            if is_round:
                p_dia = duct.get_Parameter(DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM)
                if p_dia and not p_dia.IsReadOnly:
                    p_dia.Set(mm_to_feet(r["d_mm"]))
                round_count += 1
            else:
                w_ft = mm_to_feet(max(r.get("w_mm") or 400.0, 50.0))
                h_ft = mm_to_feet(max(r.get("h_mm") or 250.0, 50.0))
                p_w = duct.get_Parameter(DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM)
                p_h = duct.get_Parameter(DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM)
                if p_w and not p_w.IsReadOnly:
                    p_w.Set(w_ft)
                if p_h and not p_h.IsReadOnly:
                    p_h.Set(h_ft)
                rect_count += 1
            created_ducts.append(duct)
            created_layers.append(layer)
            fan_spots.extend((duct, p) for p in r.get("fan_pts") or ())
            existing.append((t1, t2))
            total_mm += seg_mm
        except Exception:
            continue

    doc.Regenerate()

    fit_stats = {"elbows": 0, "transitions": 0, "tees": 0, "crosses": 0, "takeoffs": 0, "straight": 0,
                 "join_failed": 0}
    if auto_connect and len(created_ducts) >= 2:
        fit_stats = _connect_duct_network(doc, created_ducts, created_layers, cfg.get("elbow_hints"))

    return {
        "ducts": len(created_ducts),
        "rect_ducts": rect_count,
        "round_ducts": round_count,
        "total_m": total_mm / 1000.0,
        "elbows": fit_stats["elbows"],
        "transitions": fit_stats["transitions"],
        "tees": fit_stats["tees"],
        "crosses": fit_stats["crosses"],
        "takeoffs": fit_stats["takeoffs"],
        "straight": fit_stats["straight"],
        "join_failed": fit_stats["join_failed"],
        "join_failed_at": fit_stats.get("join_failed_at") or [],
        "duplicates": duplicates + contained,
        "fan_spots": fan_spots,
    }


_JOIN_KIND_VI = {"straight": u"nối thẳng / côn", "elbow": u"co", "transition": u"côn", "tee": u"tê", "cross": u"chữ thập",
                 "bullhead": u"ngã ba gom"}


def _join_failed_report(stats, limit=8):
    """Alert lines about the joints Revit refused: where (Revit X/Y mm), what, and Revit's reason."""
    n = stats.get("join_failed") or 0
    if not n:
        return u""
    text = u"\n- {} chỗ nối Revit không tạo được (để hở, kiểm tra tay):".format(n)
    at = stats.get("join_failed_at") or []
    for x, y, kind, why in at[:limit]:
        text += u"\n   · X={:.0f}, Y={:.0f} mm ({}): {}".format(x, y, _JOIN_KIND_VI.get(kind, kind), why)
    if len(at) > limit:
        text += u"\n   · … và {} chỗ khác.".format(len(at) - limit)
    return text


def _fan_report(stats):
    """Alert lines about the fan boxes the ducts ran through."""
    boxes = stats.get("fan_boxes") or 0
    if not boxes:
        return u""
    if "fans" not in stats:
        return u"\n- {} hộp quạt: ống vẽ thẳng qua, chưa đặt quạt (tick 'Đặt quạt' để đặt).".format(boxes)
    text = u"\n- Quạt: đặt {}/{} hộp quạt (quạt + 2 Canvas, đồng tâm).".format(stats["fans"], boxes)
    for x, y, shift in stats.get("fan_shifted") or ():
        text += u"\n   · Hộp quạt tại X={:.0f}, Y={:.0f} mm: dời {:.0f} mm vào giữa ống (sát đầu ống, không đủ chỗ cho côn).".format(
            x, y, shift)
    for x, y, why in stats.get("fan_failed") or ():
        text += u"\n   · Hộp quạt tại X={:.0f}, Y={:.0f} mm: {}".format(x, y, why)
    return text


def _unsure_report(unsure, limit=8):
    """Alert lines about the outlines skipped as unsure (default size, joined to nothing)."""
    if not unsure:
        return u""
    text = (u"\n- Bỏ {} hình không chắc là ống (không có chữ kích thước, không nối ống nào; "
            u"bỏ tick 'Bỏ ống không chắc' để dựng):").format(len(unsure))
    for r in unsure[:limit]:
        text += u"\n   · {} dài {:.0f} mm tại X={:.0f}, Y={:.0f} mm (toạ độ mô hình)".format(
            r.get("layer") or u"", feet_to_mm(core.dist_2d(r["a"], r["b"])),
            feet_to_mm((r["a"][0] + r["b"][0]) / 2.0), feet_to_mm((r["a"][1] + r["b"][1]) / 2.0))
    if len(unsure) > limit:
        text += u"\n   · ... và {} hình khác.".format(len(unsure) - limit)
    return text


def _place_fans(doc, spots, fan_sym, canvas_sym):
    """Put a fan + two Canvas (the 'Đặt Fan lên ống' engine) at each fan box the ducts run through.

    Each fan is its own TransactionGroup; one that fails is rolled back and counted.
    Returns {'fans': placed, 'fan_failed': [(x_mm, y_mm, reason)]}.
    """
    import fan_placement_runner as fan_runner
    placed, failed, shifted = 0, [], []
    preflight = {}  # one Fan and one Canvas type here: measure them once
    for duct, (x, y) in spots:
        where = (feet_to_mm(x), feet_to_mm(y))
        if duct is None or not duct.IsValidObject:
            failed.append(where + (u"ống không còn",))
            continue
        crv = duct.Location.Curve
        p0, p1 = crv.GetEndPoint(0), crv.GetEndPoint(1)
        hit = crv.Project(DB.XYZ(x, y, p0.Z))
        pt = hit.XYZPoint if hit is not None else DB.XYZ(x, y, p0.Z)
        # Revit adds a rect->round transition each side of the fan; when the drawn fan sits close to a
        # duct end that transition flips the leftover piece and the commit is refused. Retry nudged
        # towards the middle of the duct (each try is rolled back on its own).
        near, far = (p0, p1) if pt.DistanceTo(p0) <= pt.DistanceTo(p1) else (p1, p0)
        toward_far = (far - near).Normalize()
        shifts = core.fan_retry_shifts_mm(feet_to_mm(pt.DistanceTo(near)), feet_to_mm(pt.DistanceTo(far)))
        err = None
        for shift in shifts:
            try_pt = pt + toward_far * mm_to_feet(shift)
            outcome, err, notes = fan_runner._run_fan_transactions(
                doc, duct, try_pt, fan_sym, canvas_sym, "center", preflight=preflight)
            if outcome == "committed":
                placed += 1
                if shift:
                    shifted.append(where + (shift,))
                break
            if outcome != "reverted":
                raise RuntimeError(u"Đặt quạt không đưa được giao dịch về trạng thái an toàn ({}).".format(
                    u"; ".join(notes)))
        else:
            lines = (err or u"").strip().splitlines()
            failed.append(where + (lines[-1] if lines else u"lỗi không rõ",))
    return {"fans": placed, "fan_failed": failed, "fan_shifted": shifted}


def execute_duct_from_cad(doc, runs, cfg):
    """TransactionGroup + Transaction wrapper for DuctFromCad."""
    tg = DB.TransactionGroup(doc, "[HVAC] Ve ong gio tu CAD")
    tg.Start()
    t = DB.Transaction(doc, "Ve ong gio tu CAD")
    fail_opt = t.GetFailureHandlingOptions()
    fail_opt.SetFailuresPreprocessor(branch_runner.WarningSwallower())
    t.SetFailureHandlingOptions(fail_opt)
    t.Start()
    try:
        stats = build_ducts_and_fittings(doc, runs, cfg)
        if t.Commit() != DB.TransactionStatus.Committed:
            raise Exception(u"Revit từ chối tạo tuyến ống gió tại bước Commit.")
        spots = stats.pop("fan_spots", [])
        stats["fan_boxes"] = len(spots)
        if spots and cfg.get("fan_sym") is not None and cfg.get("canvas_sym") is not None:
            stats.update(_place_fans(doc, spots, cfg["fan_sym"], cfg["canvas_sym"]))
        tg.Assimilate()
        return stats
    except Exception:
        if t.HasStarted():
            t.RollBack()
        if tg.HasStarted():
            tg.RollBack()
        raise


class DuctFromCadWindow(forms.WPFWindow):
    def __init__(self, uidoc, cad_items, rect_types, round_types, sys_types, levels,
                 cad_idx=0, crop_box=None, scans=None):
        xaml_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "DuctFromCadWindow.xaml")
        forms.WPFWindow.__init__(self, xaml_path)
        pk_styles.apply(self)

        self.uidoc = uidoc
        self.doc = uidoc.Document
        self.cad_items = cad_items
        self.rect_types = rect_types
        self.round_types = round_types
        self.sys_types = sys_types
        self.levels = levels

        self.scan_data = None
        self.layer_rows = []
        self.action = None
        self.crop_box = crop_box
        self.scans = {} if scans is None else scans  # CAD index -> whole-drawing scan, kept while picking areas
        self.layer_map = mep_setting_access.load_layer_map(self.doc, SETTINGS_KEY + "_layers")
        # MEP Setting of the project: classified System Types and their Duct Types (prefill only).
        self.mep_cfg, self.mep_error = None, None
        try:
            self.mep_cfg = mep_setting_access.load(self.doc)
        except Exception as ex:
            self.mep_error = u"{}".format(ex)
        self.setup_notes = ([] if self.mep_cfg is None else
                            mep_setting_access.setup_notes(self.doc, self.mep_cfg, ("duct_cad",)))
        classified = mep_setting_access.duct_system_names(self.mep_cfg) if self.mep_cfg else []
        if classified:
            kept = [item for item in self.sys_types if item[0] in classified]
            if kept:
                self.sys_types = kept
        self.sys_by_kind = {}
        for name, st in self.sys_types:
            cls = str(getattr(st, "SystemClassification", ""))
            for kind, want in GUESS_CLASSIFICATION.items():
                if cls == want:
                    self.sys_by_kind.setdefault(kind, name)

        saved = settings_manager.load_settings(SETTINGS_KEY, {
            "elev_ref": "center",
            "rect_type": "",
            "round_type": "",
            "system_type": "",
            "level": "",
            "default_w_mm": 400.0,
            "default_h_mm": 250.0,
            "elev_mm": 3200.0,
            "detect_mode": 0,
            "auto_connect": True,
        })

        for name, _ in self.cad_items:
            self.cb_cad.Items.Add(name)
        if self.cb_cad.Items.Count > 0:
            self.cb_cad.SelectedIndex = cad_idx if 0 <= cad_idx < self.cb_cad.Items.Count else 0

        for name, _ in self.rect_types:
            self.cb_rect_type.Items.Add(name)
        rect_names = [n for n, _ in self.rect_types]
        # No saved choice: the duct type the model already uses most, never a busway/cable-tray type.
        usage = {}
        for d in DB.FilteredElementCollector(self.doc).OfClass(Duct):
            try:
                tid = conn_utils.get_id_val(d.GetTypeId())
                usage[tid] = usage.get(tid, 0) + 1
            except Exception:
                pass
        ranked = sorted(
            (i for i, (n, t) in enumerate(self.rect_types) if not _is_non_hvac_duct_type(n)),
            key=lambda i: -usage.get(conn_utils.get_id_val(self.rect_types[i][1].Id), 0),
        )
        default_rect = rect_names[ranked[0]] if ranked and usage.get(conn_utils.get_id_val(self.rect_types[ranked[0]][1].Id)) else ""
        r_idx = mep_tools_core.pick_preferred_index(
            rect_names, saved.get("rect_type", "") or default_rect, ("tap", "takeoff", "mitered", "rectangular")
        )
        if r_idx >= 0 and _is_non_hvac_duct_type(rect_names[r_idx]) and ranked and not saved.get("rect_type"):
            r_idx = ranked[0]
        if r_idx >= 0:
            self.cb_rect_type.SelectedIndex = r_idx

        if self.round_types:
            for name, _ in self.round_types:
                self.cb_round_type.Items.Add(name)
            rd_idx = mep_tools_core.pick_preferred_index(
                [n for n, _ in self.round_types], saved.get("round_type", ""), ("round", "tap", "tron")
            )
            if rd_idx >= 0:
                self.cb_round_type.SelectedIndex = rd_idx
        else:
            self.cb_round_type.Items.Add(u"<Chưa có loại ống tròn>")
            self.cb_round_type.SelectedIndex = 0

        for name, _ in self.sys_types:
            self.cb_system_type.Items.Add(name)
        st_idx = mep_tools_core.pick_preferred_index(
            [n for n, _ in self.sys_types], saved.get("system_type", ""), ("supply", "cap", "sa", "sad")
        )
        if st_idx >= 0:
            self.cb_system_type.SelectedIndex = st_idx

        active_lvl_name = ""
        try:
            gen_lvl = self.doc.ActiveView.GenLevel
            if gen_lvl is not None:
                active_lvl_name = _elem_name(gen_lvl)
        except Exception:
            pass
        for name, _ in self.levels:
            self.cb_level.Items.Add(name)
        lv_idx = mep_tools_core.pick_preferred_index(
            [n for n, _ in self.levels], saved.get("level", "") or active_lvl_name, ()
        )
        if lv_idx >= 0:
            self.cb_level.SelectedIndex = lv_idx

        for label in DETECT_MODES:
            self.cb_detect_mode.Items.Add(label)
        self.cb_detect_mode.SelectedIndex = max(0, min(2, int(saved.get("detect_mode", 0))))

        self.tb_default_w.Text = str(int(_parse_float(saved.get("default_w_mm", 400.0), 400.0)))
        self.tb_default_h.Text = str(int(_parse_float(saved.get("default_h_mm", 250.0), 250.0)))
        self.tb_elev.Text = str(int(_parse_float(saved.get("elev_mm", 3200.0), 3200.0)))
        self.ck_auto_connect.IsChecked = bool(saved.get("auto_connect", True))
        self.ck_skip_unsure.IsChecked = bool(saved.get("skip_unsure", True))
        for _, label in ELEV_REFS:
            self.cb_elev_ref.Items.Add(label)
        keys = [k for k, _ in ELEV_REFS]
        self.cb_elev_ref.SelectedIndex = keys.index(saved.get("elev_ref")) if saved.get("elev_ref") in keys else 0
        self._fill_fan_options(saved)
        self._add_system_column()
        self._apply_mep_types()
        self.cb_system_type.SelectionChanged += self._on_system_changed
        self.cb_rect_type.SelectionChanged += self._update_mep_note
        self.cb_round_type.SelectionChanged += self._update_mep_note
        self._update_mep_note()

        self.do_scan(crop_box=self.crop_box)

    def do_scan(self, crop_box=None):
        idx = self.cb_cad.SelectedIndex
        if idx < 0 or idx >= len(self.cad_items):
            return
        cad_name, imp = self.cad_items[idx]
        if idx not in self.scans:
            self.scans[idx] = scanner.scan_import_geometry(self.doc, imp)
        self.scan_data = core.crop_scan(self.scans[idx], crop_box)
        by_layer = self.scan_data.get("by_layer") or []
        segs = self.scan_data.get("segments") or ()
        polys = self.scan_data.get("polylines") or ()

        # Pre-count parallel pairs + rectangles per layer to rank duct layers first
        rect_runs = core.extract_rect_runs_from_polylines(polys)
        pair_runs = core.pair_parallel_duct_runs(segs, existing_runs=rect_runs)
        run_counts = {}
        for r in rect_runs + pair_runs:
            ly = r.get("layer") or "0"
            run_counts[ly] = run_counts.get(ly, 0) + 1

        # Sort layers by detected duct run count descending, then total length descending
        sorted_layers = sorted(
            by_layer,
            key=lambda item: (-run_counts.get(item["layer"], 0), -item["total_mm"], item["layer"]),
        )

        self.layer_rows = []
        remembered = any(info["layer"] in self.layer_map for info in sorted_layers)
        sys_names = set(n for n, _ in self.sys_types)
        for idx, info in enumerate(sorted_layers):
            ly = info["layer"]
            p_cnt = run_counts.get(ly, 0)
            mem = self.layer_map.get(ly) or {}
            if remembered:
                auto_sel = bool(mem.get("sel"))
            else:
                auto_sel = (p_cnt > 0 and not core.is_ignored_cad_layer(ly))
            sys_name = mem.get("sys") if (mem.get("sys") in sys_names or mem.get("sys") == SYS_DEFAULT) else None
            if sys_name is None:
                sys_name = (core.guess_duct_system_name(ly, [n for n, _ in self.sys_types])
                            or self.sys_by_kind.get(core.guess_duct_system_kind(ly)) or SYS_DEFAULT)
            self.layer_rows.append(DuctLayerRow(
                ly, p_cnt, info["count"], info["total_mm"], is_selected=auto_sel,
                custom_h=mem.get("h", ""), custom_elev=mem.get("elev", ""), system_name=sys_name,
            ))
        if self.layer_rows and not remembered and not any(r.IsSelected for r in self.layer_rows):
            self.layer_rows[0].IsSelected = True

        self.dg_layers.ItemsSource = None
        self.dg_layers.ItemsSource = self.layer_rows
        txt_cnt = len(self.scan_data.get("texts") or ())
        scope_txt = u"vùng chọn" if crop_box else u"toàn bản vẽ"
        self.lbl_scan_status.Text = (
            u"Đã quét {} ({}) · {} lớp CAD · Phát hiện {} đoạn ống đôi · {} text kích thước."
            .format(cad_name, scope_txt, len(self.layer_rows), sum(run_counts.values()), txt_cnt)
        )

    def header_drag(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass

    def scan_all_click(self, sender, args):
        self.crop_box = None
        self.do_scan(crop_box=None)

    def scan_box_click(self, sender, args):
        self._save_state()
        self.action = "pick_box"
        self.Close()

    def _system_prefill(self, index=None):
        """MEP Setting Duct Types for the chosen (or given) System Type."""
        if self.mep_cfg is None:
            return None
        index = self.cb_system_type.SelectedIndex if index is None else index
        if not (0 <= index < len(self.sys_types)):
            return None
        name, element = self.sys_types[index]
        return mep_setting_access.duct_prefill(self.mep_cfg, element.UniqueId, name)

    def _apply_mep_types(self):
        prefill = self._system_prefill()
        if not prefill or not prefill["configured"]:
            return
        for combo, items, wanted in ((self.cb_rect_type, self.rect_types, prefill["rect"]),
                                     (self.cb_round_type, self.round_types, prefill["round"])):
            names = [n for n, _ in items]
            if wanted and wanted in names:
                combo.SelectedIndex = names.index(wanted)

    def _on_system_changed(self, sender, args):
        self._apply_mep_types()
        self._update_mep_note()

    def _update_mep_note(self, *args):
        """Show the Duct Types MEP Setting prescribes for this System Type; warn on differences."""
        from System.Windows.Media import BrushConverter
        box = getattr(self, "lbl_mep_setting", None)
        if box is None:
            return
        warn = True
        prefill = self._system_prefill()
        system = self.sys_types[self.cb_system_type.SelectedIndex][0] if self.cb_system_type.SelectedIndex >= 0 else u""
        if self.mep_cfg is None:
            text = u"⚠ Không đọc được MEP Setting ({}); đang chọn Duct Type theo tên.".format(self.mep_error or u"")
        elif not prefill or not prefill["configured"]:
            text = (u"⚠ MEP Setting chưa có Duct Type cho System Type '{}': đang chọn theo tên. "
                    u"Thiết lập ở GEN › MEP Setting › Phân loại hệ.").format(system)
        else:
            rect = self.rect_types[self.cb_rect_type.SelectedIndex][0] if self.cb_rect_type.SelectedIndex >= 0 else u""
            rnd = (self.round_types[self.cb_round_type.SelectedIndex][0]
                   if self.round_types and 0 <= self.cb_round_type.SelectedIndex < len(self.round_types) else u"")
            notes = mep_setting_access.difference_notes([
                (u"Duct Type chữ nhật", prefill["rect"], rect),
                (u"Duct Type tròn", prefill["round"], rnd),
            ])
            text = u"MEP Setting · {}{}: chữ nhật {}; tròn {}.".format(
                system, u" (chống cháy)" if prefill["fire"] else u"",
                prefill["rect"] or u"(không dùng)", prefill["round"] or u"(không dùng)")
            if notes:
                text += u"\n⚠ " + u"\n⚠ ".join(notes)
            warn = bool(notes)
        if self.setup_notes:
            text += u"\n⚠ " + u"\n".join(self.setup_notes)
            warn = True
        box.Text = text
        box.Foreground = BrushConverter().ConvertFromString("#FACC15" if warn else "#94A3B8")

    def _layer_types(self, sys_by_layer):
        """{layer: (rect_id, round_id)} from MEP Setting for layers assigned another System Type."""
        result = {}
        if self.mep_cfg is None:
            return result
        rect_ids = dict((n, t.Id) for n, t in self.rect_types)
        round_ids = dict((n, t.Id) for n, t in self.round_types or [])
        by_id = dict((st.Id, (n, st)) for n, st in self.sys_types)
        for layer, sys_id in sys_by_layer.items():
            name, element = by_id.get(sys_id, (None, None))
            if element is None:
                continue
            prefill = mep_setting_access.duct_prefill(self.mep_cfg, element.UniqueId, name)
            if prefill["configured"]:
                result[layer] = (rect_ids.get(prefill["rect"]), round_ids.get(prefill["round"]))
        return result

    def _add_system_column(self):
        from System import String
        from System.Collections.ObjectModel import ObservableCollection
        from System.Windows.Controls import DataGridComboBoxColumn, DataGridLength
        from System.Windows.Data import Binding, BindingMode, UpdateSourceTrigger
        col = DataGridComboBoxColumn()
        col.Header = u"Hệ thống"
        col.Width = DataGridLength(140)
        col.ItemsSource = ObservableCollection[String]([SYS_DEFAULT] + [n for n, _ in self.sys_types])
        binding = Binding("SystemName")
        binding.Mode = BindingMode.TwoWay
        binding.UpdateSourceTrigger = UpdateSourceTrigger.PropertyChanged
        col.SelectedItemBinding = binding
        self.dg_layers.Columns.Insert(6, col)

    def _fill_fan_options(self, saved):
        """Fan and Canvas Family lists of 'Đặt Fan lên ống' for the fan boxes the ducts run through."""
        self.fan_items, self.canvas_items = [], []
        try:
            import fan_placement_runner as fan_runner
            import hvac_equipment_runner
            fans = sum(fan_runner.find_fan_symbols(self.doc), [])
            canvases = sum(hvac_equipment_runner.find_canvas_symbols(self.doc), [])
        except Exception:
            fans, canvases = [], []
        for syms, items, cb, key in ((fans, self.fan_items, self.cb_fan_type, "fan_type"),
                                     (canvases, self.canvas_items, self.cb_canvas_type, "canvas_type")):
            for sym in syms:
                items.append((u"{} : {}".format(_family_name(sym), _elem_name(sym)), sym))
                cb.Items.Add(items[-1][0])
            names = [n for n, _ in items]
            cb.SelectedIndex = names.index(saved.get(key)) if saved.get(key) in names else (0 if names else -1)
        ok = bool(self.fan_items and self.canvas_items)
        self.ck_place_fan.IsEnabled = ok
        self.ck_place_fan.IsChecked = ok and bool(saved.get("place_fan", False))
        if not ok:
            self.ck_place_fan.ToolTip = u"Dự án chưa có Family quạt và Canvas: ống vẫn vẽ thẳng qua hộp quạt."

    def _chosen_fan(self):
        """(fan_sym, canvas_sym) when 'Đặt quạt' is ticked, else (None, None)."""
        if not self.ck_place_fan.IsChecked:
            return None, None
        fi, ci = self.cb_fan_type.SelectedIndex, self.cb_canvas_type.SelectedIndex
        if not (0 <= fi < len(self.fan_items) and 0 <= ci < len(self.canvas_items)):
            return None, None
        return self.fan_items[fi][1], self.canvas_items[ci][1]

    def _current_settings(self):
        round_name = ""
        if self.round_types and 0 <= self.cb_round_type.SelectedIndex < len(self.round_types):
            round_name = self.round_types[self.cb_round_type.SelectedIndex][0]
        return {
            "rect_type": self.rect_types[max(0, self.cb_rect_type.SelectedIndex)][0],
            "round_type": round_name,
            "system_type": self.sys_types[max(0, self.cb_system_type.SelectedIndex)][0],
            "level": self.levels[max(0, self.cb_level.SelectedIndex)][0],
            "default_w_mm": max(50.0, _parse_float(self.tb_default_w.Text, 400.0)),
            "default_h_mm": max(50.0, _parse_float(self.tb_default_h.Text, 250.0)),
            "elev_mm": _parse_float(self.tb_elev.Text, 3200.0),
            "detect_mode": max(0, self.cb_detect_mode.SelectedIndex),
            "auto_connect": bool(self.ck_auto_connect.IsChecked),
            "skip_unsure": bool(self.ck_skip_unsure.IsChecked),
            "elev_ref": ELEV_REFS[max(0, self.cb_elev_ref.SelectedIndex)][0],
            "place_fan": bool(self.ck_place_fan.IsChecked),
            "fan_type": self.cb_fan_type.SelectedItem or "",
            "canvas_type": self.cb_canvas_type.SelectedItem or "",
        }

    def _save_state(self):
        """Remember the dialog and the layer table for the next run."""
        try:
            self.dg_layers.CommitEdit()
        except Exception:
            pass
        for r in self.layer_rows:
            self.layer_map[r.LayerName] = {
                "sel": bool(r.IsSelected), "h": str(r.CustomHMm or ""),
                "elev": str(r.CustomElevMm or ""), "sys": str(r.SystemName or SYS_DEFAULT),
            }
        # Layer -> system table belongs to the project; the machine copy is only a fallback.
        settings_manager.save_settings(SETTINGS_KEY + "_layers", self.layer_map)
        mep_setting_access.save_layer_map(self.doc, SETTINGS_KEY + "_layers", self.layer_map)
        settings_manager.save_settings(SETTINGS_KEY, self._current_settings())

    def select_all_click(self, sender, args):
        for r in self.layer_rows:
            r.IsSelected = True
        self.dg_layers.Items.Refresh()

    def clear_all_click(self, sender, args):
        for r in self.layer_rows:
            r.IsSelected = False
        self.dg_layers.Items.Refresh()

    def _collect_runs_and_cfg(self):
        try:
            self.dg_layers.CommitEdit()
        except Exception:
            pass
        selected_layers = set()
        overrides = {}
        sys_by_layer = {}
        sys_ids = dict((n, st.Id) for n, st in self.sys_types)
        for r in self.layer_rows:
            if r.IsSelected:
                selected_layers.add(r.LayerName)
                if r.SystemName in sys_ids:
                    sys_by_layer[r.LayerName] = sys_ids[r.SystemName]
                h_val = _parse_float(r.CustomHMm, 0.0) if str(r.CustomHMm or "").strip() else None
                e_val = _parse_float(r.CustomElevMm, 0.0) if str(r.CustomElevMm or "").strip() else None
                if h_val is not None and h_val <= 0.0:
                    h_val = None
                overrides[r.LayerName] = {"h_mm": h_val, "elev_mm": e_val}

        if not selected_layers:
            forms.alert(u"Vui lòng tick chọn ít nhất 1 lớp CAD trong bảng.", title=u"Vẽ ống gió từ CAD")
            return None, None

        def_w_mm = max(50.0, _parse_float(self.tb_default_w.Text, 400.0))
        def_h_mm = max(50.0, _parse_float(self.tb_default_h.Text, 250.0))
        def_elev_mm = _parse_float(self.tb_elev.Text, 3200.0)
        mode_idx = max(0, self.cb_detect_mode.SelectedIndex)

        runs = core.extract_duct_runs(
            self.scan_data, selected_layers, mode_idx, def_w_mm, def_h_mm, overrides
        )
        skip_unsure = bool(self.ck_skip_unsure.IsChecked)
        unsure = []
        if skip_unsure:
            runs, unsure = core.split_unsure_runs(runs)
        if not runs:
            forms.alert(
                u"Không nhận diện được đoạn ống gió nào trên các lớp đã chọn.\n"
                u"Gợi ý: Nếu bản vẽ CAD vẽ ống gió bằng 1 nét tâm đơn, hãy chuyển 'Chế độ đọc' sang mục 2 hoặc 3.",
                title=u"Vẽ ống gió từ CAD",
            )
            return None, None

        rect_name, rect_elem = self.rect_types[max(0, self.cb_rect_type.SelectedIndex)]
        round_name = ""
        round_id = None
        if self.round_types and 0 <= self.cb_round_type.SelectedIndex < len(self.round_types):
            round_name, round_elem = self.round_types[self.cb_round_type.SelectedIndex]
            round_id = round_elem.Id

        st_name, st_elem = self.sys_types[max(0, self.cb_system_type.SelectedIndex)]
        lv_name, lv_elem = self.levels[max(0, self.cb_level.SelectedIndex)]
        auto_conn = bool(self.ck_auto_connect.IsChecked)

        cfg = {
            "rect_type_id": rect_elem.Id,
            "round_type_id": round_id,
            "system_type_id": st_elem.Id,
            "level": lv_elem,
            "default_w_mm": def_w_mm,
            "default_h_mm": def_h_mm,
            "default_elev_mm": def_elev_mm,
            "auto_connect": auto_conn,
            "unsure": unsure,
            "system_by_layer": sys_by_layer,
            "types_by_layer": self._layer_types(sys_by_layer),
            "elev_ref": ELEV_REFS[max(0, self.cb_elev_ref.SelectedIndex)][0],
            "fan_sym": self._chosen_fan()[0],
            "canvas_sym": self._chosen_fan()[1],
            # Radius elbows drawn as concentric arcs: the auto-connect joins the ducts at their ends.
            "elbow_hints": core.arc_elbow_hints(
                [s for s in (self.scan_data.get("segments") or ()) if s.get("layer") in selected_layers]),
            "saved": {
                "rect_type": rect_name,
                "round_type": round_name,
                "system_type": st_name,
                "level": lv_name,
                "default_w_mm": def_w_mm,
                "default_h_mm": def_h_mm,
                "elev_mm": def_elev_mm,
                "detect_mode": mode_idx,
                "auto_connect": auto_conn,
                "skip_unsure": skip_unsure,
            },
        }
        return runs, cfg

    def preview_click(self, sender, args):
        runs, cfg = self._collect_runs_and_cfg()
        if not runs:
            return
        rect_cnt = sum(1 for r in runs if r.get("d_mm", 0.0) <= 0.0)
        round_cnt = sum(1 for r in runs if r.get("d_mm", 0.0) > 0.0)
        total_m = sum(feet_to_mm(core.dist_2d(r["a"], r["b"])) for r in runs) / 1000.0
        self.lbl_preview.Text = (
            u"Xem trước: Nhận diện {} đoạn ống gió ({} chữ nhật, {} tròn) · Tổng chiều dài {:.1f} m."
            .format(len(runs), rect_cnt, round_cnt, total_m)
        )
        fans = sum(len(r.get("fan_pts") or ()) for r in runs)
        if fans:
            self.lbl_preview.Text += u" · {} hộp quạt (ống vẽ thẳng qua{}).".format(
                fans, u", đặt quạt" if self._chosen_fan()[0] is not None else u"")
        if cfg.get("unsure"):
            self.lbl_preview.Text += u" · Bỏ {} hình không chắc là ống.".format(len(cfg["unsure"]))

    def build_click(self, sender, args):
        runs, cfg = self._collect_runs_and_cfg()
        if not runs:
            return
        self._save_state()
        self.build_payload = (runs, cfg)
        self.action = "build"
        self.Close()

    def cancel_click(self, sender, args):
        self.action = None
        self.Close()


def run_duct_from_cad(uidoc):
    """Entry point for 'Vẽ ống gió từ CAD'."""
    doc = uidoc.Document
    title = u"Vẽ ống gió từ CAD"

    cad_items = scanner.collect_cad_imports(doc)
    if not cad_items:
        forms.alert(
            u"Không tìm thấy bản vẽ CAD Link / Import CAD nào trong mô hình.\nHãy Insert -> Link CAD trước khi chạy lệnh.",
            title=title,
        )
        return

    rect_types, round_types = collect_duct_types_by_shape(doc)
    sys_types = collect_mechanical_system_types(doc)
    levels = collect_levels(doc)
    if not rect_types or not sys_types or not levels:
        forms.alert(u"Mô hình thiếu DuctType (chữ nhật), MechanicalSystemType hoặc Level.", title=title)
        return

    crop_box = None
    selected_cad_idx = 0
    scans = {}

    while True:
        win = DuctFromCadWindow(uidoc, cad_items, rect_types, round_types, sys_types, levels,
                                cad_idx=selected_cad_idx, crop_box=crop_box, scans=scans)
        win.ShowDialog()

        if win.action == "pick_box":
            selected_cad_idx = win.cb_cad.SelectedIndex
            try:
                box = uidoc.Selection.PickBox(
                    UI.Selection.PickBoxStyle.Enclosing,
                    u"Quét vùng chữ nhật bao quanh khu vực CAD cần vẽ ống gió (ESC để hủy):",
                )
                min_x = min(box.Min.X, box.Max.X)
                max_x = max(box.Min.X, box.Max.X)
                min_y = min(box.Min.Y, box.Max.Y)
                max_y = max(box.Min.Y, box.Max.Y)
                crop_box = (min_x, min_y, max_x, max_y)
            except OperationCanceledException:
                pass
            continue

        if win.action == "build" and getattr(win, "build_payload", None):
            runs, cfg = win.build_payload
            try:
                stats = execute_duct_from_cad(doc, runs, cfg)
                extra = u""
                if stats.get("duplicates"):
                    extra = u"\n- Bỏ qua {} đoạn trùng ống gió đã có.".format(stats["duplicates"])
                forms.alert(
                    u"Hoàn tất dựng ống gió từ CAD:\n"
                    u"- Tổng số đoạn ống gió: {} ({} chữ nhật, {} tròn) · {:.1f} m\n"
                    u"- Phụ kiện tự nối: {} Co (Elbow), {} Côn thu (Transition), {} rẽ nhánh Tê, {} rẽ nhánh chữ thập "
                    u"(bằng tap, không dùng Wye), {} Chân rẽ (Takeoff) khác, {} chỗ nối thẳng".format(
                        stats["ducts"], stats["rect_ducts"], stats["round_ducts"], stats["total_m"],
                        stats["elbows"], stats["transitions"], stats["tees"], stats["crosses"],
                        stats["takeoffs"], stats.get("straight", 0),
                    ) + extra + _join_failed_report(stats) + _fan_report(stats) + _unsure_report(cfg.get("unsure")),
                    title=title,
                )
            except Exception as ex:
                forms.alert(u"Lỗi khi dựng ống gió từ CAD:\n{}".format(ex), title=title)
        break
