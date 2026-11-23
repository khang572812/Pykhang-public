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
import mep_tools_core
import pk_styles
import settings_manager
from unit_converter import feet_to_mm, mm_to_feet
import cad_auto_route_core as core
import cad_scanner_revit as scanner


SETTINGS_KEY = "duct_from_cad"
DETECT_MODES = (
    u"1. Ghép cặp nét song song & hình chữ nhật (Chuẩn bản vẽ 2 nét)",
    u"2. Vẽ theo nét đơn tâm tuyến (1 nét = 1 ống gió)",
    u"3. Kết hợp (Ưu tiên nét đôi, nếu không có lấy nét đơn)",
)


class DuctLayerRow(object):
    """DataGrid row view-model for a CAD layer in DuctFromCadWindow."""
    def __init__(self, layer_name, pair_count, seg_count, total_mm, is_selected=False, custom_h="", custom_elev=""):
        self.IsSelected = bool(is_selected)
        self.LayerName = layer_name
        self.DetectedRunCount = int(pair_count)
        self.SegmentCount = int(seg_count)
        self.TotalLengthM = "{:.2f}".format(total_mm / 1000.0)
        kind = core.guess_duct_system_kind(layer_name)
        self.SystemGuess = u"Cấp (SA)" if kind == "supply" else (u"Hồi (RA)" if kind == "return" else u"Thải (EA)")
        self.CustomHMm = str(custom_h or "")
        self.CustomElevMm = str(custom_elev or "")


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
        elif shape == DB.ConnectorProfileType.Rectangular:
            rect_items.append((name, dt))
        else:
            rect_items.append((name, dt))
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


def extract_duct_runs_from_scan(scan_data, selected_layers, detect_mode_idx, default_w_mm, default_h_mm, layer_overrides):
    """Extract duct centerline runs (with w_mm, h_mm, d_mm, elev_mm) from scan_data."""
    if not scan_data or not selected_layers:
        return []

    segs = [s for s in (scan_data.get("segments") or ()) if s.get("layer") in selected_layers]
    polys = [p for p in (scan_data.get("polylines") or ()) if p.get("layer") in selected_layers]
    texts = scan_data.get("texts") or ()

    runs = []
    if detect_mode_idx in (0, 2):
        rect_runs = core.extract_rect_runs_from_polylines(polys)
        pair_runs = core.pair_parallel_duct_runs(segs, existing_runs=rect_runs)
        runs.extend(rect_runs)
        runs.extend(pair_runs)

    if detect_mode_idx == 1 or (detect_mode_idx == 2 and not runs):
        chains = core.build_chains(segs, knit_mm=10.0, min_run_mm=200.0)
        for ch in chains:
            pts = ch.get("points") or ()
            layer = ch.get("layer") or "0"
            for i in range(len(pts) - 1):
                a, b = pts[i], pts[i + 1]
                if feet_to_mm(core.dist_2d(a, b)) < 150.0:
                    continue
                runs.append({
                    "layer": layer,
                    "a": (a[0], a[1], 0.0),
                    "b": (b[0], b[1], 0.0),
                    "w_mm": float(default_w_mm),
                    "h_mm": 0.0,
                    "d_mm": 0.0,
                    "source": "single",
                })

    if not runs:
        return []

    core.assign_duct_size_texts(runs, texts, max_dist_mm=1500.0)
    core.infer_missing_duct_sizes(runs, default_w_mm=default_w_mm, default_h_mm=default_h_mm)

    for r in runs:
        ov = (layer_overrides or {}).get(r.get("layer") or "0") or {}
        if ov.get("h_mm") and r.get("d_mm", 0.0) <= 0.0:
            r["h_mm"] = float(ov["h_mm"])
        r["elev_mm"] = ov.get("elev_mm")

    return runs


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


def _connect_duct_network(doc, ducts):
    """Connect open endpoints of created ducts with Transitions, Elbows, Tees, Crosses, and Takeoffs."""
    stats = {"elbows": 0, "transitions": 0, "tees": 0, "crosses": 0, "takeoffs": 0}
    if len(ducts) < 2:
        return stats

    # Collect open endpoints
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
        area = _duct_area_sq_ft(d)
        c0 = conn_utils.find_nearest_connector(d, p0, open_only=True)
        c1 = conn_utils.find_nearest_connector(d, p1, open_only=True)
        if c0 is not None:
            ends.append({"duct_idx": idx, "duct": d, "conn": c0, "pt": p0, "out_dir": -u, "area": area})
        if c1 is not None:
            ends.append({"duct_idx": idx, "duct": d, "conn": c1, "pt": p1, "out_dir": u, "area": area})

    # Cluster nearby open ends within 900 mm
    tol_ft = mm_to_feet(900.0)
    used = [False] * len(ends)
    clusters = []
    for i, ep in enumerate(ends):
        if used[i]:
            continue
        used[i] = True
        grp = [ep]
        for j in range(i + 1, len(ends)):
            if used[j] or ends[j]["duct_idx"] == ep["duct_idx"]:
                continue
            if abs(ep["pt"].Z - ends[j]["pt"].Z) > mm_to_feet(400.0):
                continue
            if ep["pt"].DistanceTo(ends[j]["pt"]) <= tol_ft:
                used[j] = True
                grp.append(ends[j])
        if len(grp) >= 2:
            clusters.append(grp)

    for grp in clusters:
        n = len(grp)
        try:
            if n == 2:
                e1, e2 = grp[0], grp[1]
                c1 = conn_utils.find_nearest_connector(e1["duct"], e1["pt"], open_only=True)
                c2 = conn_utils.find_nearest_connector(e2["duct"], e2["pt"], open_only=True)
                if c1 is None or c2 is None:
                    continue
                dot = e1["out_dir"].DotProduct(e2["out_dir"])
                if dot < -0.96:
                    # Collinear opposite ends -> Direct connect or Transition
                    same_sz = False
                    try:
                        if c1.Shape == c2.Shape:
                            if c1.Shape == DB.ConnectorProfileType.Round:
                                same_sz = abs(c1.Radius - c2.Radius) < mm_to_feet(2.0)
                            else:
                                same_sz = (
                                    abs(c1.Width - c2.Width) < mm_to_feet(2.0)
                                    and abs(c1.Height - c2.Height) < mm_to_feet(2.0)
                                )
                    except Exception:
                        pass
                    if same_sz:
                        mid = (c1.Origin + c2.Origin) * 0.5
                        conn_utils.extend_pipe(e1["duct"], mid)
                        conn_utils.extend_pipe(e2["duct"], mid)
                        c1 = conn_utils.find_nearest_connector(e1["duct"], mid, open_only=True)
                        c2 = conn_utils.find_nearest_connector(e2["duct"], mid, open_only=True)
                        if c1 is not None and c2 is not None:
                            c1.ConnectTo(c2)
                    else:
                        fit = doc.Create.NewTransitionFitting(c1, c2)
                        if fit is not None:
                            stats["transitions"] += 1
                elif abs(dot) < 0.85:
                    # Corner -> trim/extend both to 3D line intersection and insert Elbow
                    ix = conn_utils.line_intersect_line(e1["duct"], e2["duct"])
                    if ix is not None:
                        conn_utils.extend_pipe(e1["duct"], ix)
                        conn_utils.extend_pipe(e2["duct"], ix)
                        c1 = conn_utils.find_nearest_connector(e1["duct"], ix, open_only=True)
                        c2 = conn_utils.find_nearest_connector(e2["duct"], ix, open_only=True)
                    if c1 is not None and c2 is not None:
                        fit = doc.Create.NewElbowFitting(c1, c2)
                        if fit is not None:
                            stats["elbows"] += 1
            elif n == 3:
                # Find the 2 most collinear ends as main run
                best_pair = (0, 1)
                best_dot = 1.0
                for a in range(3):
                    for b in range(a + 1, 3):
                        d_val = grp[a]["out_dir"].DotProduct(grp[b]["out_dir"])
                        if d_val < best_dot:
                            best_dot = d_val
                            best_pair = (a, b)
                c_idx = 3 - best_pair[0] - best_pair[1]
                m1, m2, br = grp[best_pair[0]], grp[best_pair[1]], grp[c_idx]
                cm1 = conn_utils.find_nearest_connector(m1["duct"], m1["pt"], open_only=True)
                cm2 = conn_utils.find_nearest_connector(m2["duct"], m2["pt"], open_only=True)
                cbr = conn_utils.find_nearest_connector(br["duct"], br["pt"], open_only=True)
                if cm1 is not None and cm2 is not None and cbr is not None:
                    fit = doc.Create.NewTeeFitting(cm1, cm2, cbr)
                    if fit is not None:
                        stats["tees"] += 1
            elif n == 4:
                cs = [conn_utils.find_nearest_connector(e["duct"], e["pt"], open_only=True) for e in grp]
                if all(c is not None for c in cs):
                    fit = doc.Create.NewCrossFitting(cs[0], cs[1], cs[2], cs[3])
                    if fit is not None:
                        stats["crosses"] += 1
        except Exception:
            continue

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
        for c_open in conn_utils.get_all_connectors(br_duct, ends_only=True, open_only=True):
            pt = c_open.Origin
            best_main = None
            best_proj = None
            best_dist = max_tap_dist_ft
            for m_idx, m_duct in enumerate(ducts):
                if m_idx == idx or m_duct is None or not m_duct.IsValidObject:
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
                    if mm_to_feet(100.0) <= t_proj <= (m_len - mm_to_feet(100.0)):
                        best_dist = d_seg
                        best_main = m_duct
                        best_proj = proj_pt

            if best_main is not None and best_proj is not None:
                try:
                    target_pt = DB.XYZ(best_proj.X, best_proj.Y, pt.Z)
                    conn_utils.extend_pipe(br_duct, target_pt)
                    c_new = conn_utils.find_nearest_connector(br_duct, target_pt, open_only=True)
                    if c_new is not None:
                        tap = doc.Create.NewTakeoffFitting(c_new, best_main)
                        if tap is not None:
                            _try_orient_takeoff(doc, tap)
                            stats["takeoffs"] += 1
                except Exception:
                    continue

    return stats


def build_ducts_and_fittings(doc, runs, cfg):
    """Create Revit Ducts from `runs` and optionally connect fittings."""
    level = cfg["level"]
    base_z_ft = level.Elevation
    rect_type_id = cfg["rect_type_id"]
    round_type_id = cfg["round_type_id"]
    sys_type_id = cfg["system_type_id"]
    def_elev_mm = cfg["default_elev_mm"]
    auto_connect = cfg.get("auto_connect", True)

    created_ducts = []
    rect_count = 0
    round_count = 0
    total_mm = 0.0

    for r in runs or ():
        a = r["a"]
        b = r["b"]
        seg_ft = core.dist_2d(a, b)
        seg_mm = feet_to_mm(seg_ft)
        if seg_mm < 50.0:
            continue

        elev_mm = r.get("elev_mm") if r.get("elev_mm") is not None else def_elev_mm
        z_ft = base_z_ft + mm_to_feet(elev_mm)
        p1 = DB.XYZ(a[0], a[1], z_ft)
        p2 = DB.XYZ(b[0], b[1], z_ft)

        is_round = r.get("d_mm", 0.0) > 0.0 and round_type_id is not None
        dtype_id = round_type_id if is_round else rect_type_id
        if dtype_id is None:
            continue

        try:
            duct = Duct.Create(doc, sys_type_id, dtype_id, level.Id, p1, p2)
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
            total_mm += seg_mm
        except Exception:
            continue

    doc.Regenerate()

    fit_stats = {"elbows": 0, "transitions": 0, "tees": 0, "crosses": 0, "takeoffs": 0}
    if auto_connect and len(created_ducts) >= 2:
        fit_stats = _connect_duct_network(doc, created_ducts)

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
    }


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
        tg.Assimilate()
        return stats
    except Exception:
        if t.HasStarted():
            t.RollBack()
        if tg.HasStarted():
            tg.RollBack()
        raise


class DuctFromCadWindow(forms.WPFWindow):
    def __init__(self, uidoc, cad_items, rect_types, round_types, sys_types, levels):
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
        self.crop_box = None

        saved = settings_manager.load_settings(SETTINGS_KEY, {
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
            self.cb_cad.SelectedIndex = 0

        for name, _ in self.rect_types:
            self.cb_rect_type.Items.Add(name)
        r_idx = mep_tools_core.pick_preferred_index(
            [n for n, _ in self.rect_types], saved.get("rect_type", ""), ("tap", "takeoff", "mitered", "rectangular")
        )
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

        self.do_scan(crop_box=None)

    def do_scan(self, crop_box=None):
        if self.cb_cad.SelectedIndex < 0 or self.cb_cad.SelectedIndex >= len(self.cad_items):
            return
        cad_name, imp = self.cad_items[self.cb_cad.SelectedIndex]
        self.scan_data = scanner.scan_import_geometry(self.doc, imp, crop_box=crop_box)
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
        for idx, info in enumerate(sorted_layers):
            ly = info["layer"]
            p_cnt = run_counts.get(ly, 0)
            auto_sel = (p_cnt > 0 and not core.is_ignored_cad_layer(ly))
            self.layer_rows.append(
                DuctLayerRow(ly, p_cnt, info["count"], info["total_mm"], is_selected=auto_sel)
            )
        if self.layer_rows and not any(r.IsSelected for r in self.layer_rows):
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
        self.action = "pick_box"
        self.Close()

    def select_all_click(self, sender, args):
        for r in self.layer_rows:
            r.IsSelected = True
        self.dg_layers.Items.Refresh()

    def clear_all_click(self, sender, args):
        for r in self.layer_rows:
            r.IsSelected = False
        self.dg_layers.Items.Refresh()

    def _collect_runs_and_cfg(self):
        selected_layers = set()
        overrides = {}
        for r in self.layer_rows:
            if r.IsSelected:
                selected_layers.add(r.LayerName)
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

        runs = extract_duct_runs_from_scan(
            self.scan_data, selected_layers, mode_idx, def_w_mm, def_h_mm, overrides
        )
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
            },
        }
        return runs, cfg

    def preview_click(self, sender, args):
        runs, _ = self._collect_runs_and_cfg()
        if not runs:
            return
        rect_cnt = sum(1 for r in runs if r.get("d_mm", 0.0) <= 0.0)
        round_cnt = sum(1 for r in runs if r.get("d_mm", 0.0) > 0.0)
        total_m = sum(feet_to_mm(core.dist_2d(r["a"], r["b"])) for r in runs) / 1000.0
        self.lbl_preview.Text = (
            u"Xem trước: Nhận diện {} đoạn ống gió ({} chữ nhật, {} tròn) · Tổng chiều dài {:.1f} m."
            .format(len(runs), rect_cnt, round_cnt, total_m)
        )

    def build_click(self, sender, args):
        runs, cfg = self._collect_runs_and_cfg()
        if not runs:
            return
        settings_manager.save_settings(SETTINGS_KEY, cfg["saved"])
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

    while True:
        win = DuctFromCadWindow(uidoc, cad_items, rect_types, round_types, sys_types, levels)
        if 0 <= selected_cad_idx < win.cb_cad.Items.Count:
            win.cb_cad.SelectedIndex = selected_cad_idx
        if crop_box is not None:
            win.crop_box = crop_box
            win.do_scan(crop_box=crop_box)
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
                forms.alert(
                    u"Hoàn tất dựng ống gió từ CAD:\n"
                    u"- Tổng số đoạn ống gió: {} ({} chữ nhật, {} tròn) · {:.1f} m\n"
                    u"- Phụ kiện tự nối: {} Co (Elbow), {} Côn thu (Transition), {} Tê (Tee), {} Chân rẽ (Takeoff)".format(
                        stats["ducts"], stats["rect_ducts"], stats["round_ducts"], stats["total_m"],
                        stats["elbows"], stats["transitions"], stats["tees"], stats["takeoffs"],
                    ),
                    title=title,
                )
            except Exception as ex:
                forms.alert(u"Lỗi khi dựng ống gió từ CAD:\n{}".format(ex), title=title)
        break
