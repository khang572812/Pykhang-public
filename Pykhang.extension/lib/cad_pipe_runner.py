# -*- coding: utf-8 -*-
"""Runner & WPF UI for 'Vẽ ống nước từ CAD' (PipeFromCad).

Scans CAD Link/ImportInstance geometry, welds collinear chains per layer,
creates Revit Pipes, and auto-connects Elbows, Tees, Crosses, and Unions.
"""
from __future__ import division

import os

from pyrevit import revit, DB, UI, forms
from Autodesk.Revit.DB.Plumbing import Pipe, PipeType, PipingSystemType
from Autodesk.Revit.Exceptions import OperationCanceledException

import branch_runner
import conn_utils
import mep_tools_core
import pk_styles
import settings_manager
from unit_converter import feet_to_mm, mm_to_feet
import cad_auto_route_core as core
import cad_scanner_revit as scanner


SETTINGS_KEY = "pipe_from_cad"


class CadLayerRow(object):
    """DataGrid row view-model for a CAD layer in PipeFromCadWindow."""
    def __init__(self, layer_name, count, total_mm, is_selected=False, custom_dia="", custom_elev=""):
        self.IsSelected = bool(is_selected)
        self.LayerName = layer_name
        self.SegmentCount = int(count)
        self.TotalLengthM = "{:.2f}".format(total_mm / 1000.0)
        # Auto-suggest diameter if layer name has DN/Ø
        guessed_dia = core.parse_pipe_size_text(layer_name)
        self.CustomDiaMm = str(int(guessed_dia)) if (not custom_dia and guessed_dia) else str(custom_dia or "")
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


def collect_pipe_types(doc):
    items = [(_elem_name(pt), pt) for pt in DB.FilteredElementCollector(doc).OfClass(PipeType)]
    items.sort(key=lambda pair: mep_tools_core.strip_vi_accents(pair[0]))
    return items


def collect_piping_system_types(doc):
    items = [(_elem_name(st), st) for st in DB.FilteredElementCollector(doc).OfClass(PipingSystemType)]
    items.sort(key=lambda pair: mep_tools_core.strip_vi_accents(pair[0]))
    return items


def collect_levels(doc):
    levels = list(DB.FilteredElementCollector(doc).OfClass(DB.Level))
    levels.sort(key=lambda lv: lv.Elevation)
    return [(_elem_name(lv), lv) for lv in levels]


def get_nominal_sizes_for_pipe_type(doc, pipe_type):
    """Extract nominal pipe diameters (mm) from RoutingPreferenceManager Segments rules, with standard fallback."""
    sizes = set()
    if pipe_type is not None:
        try:
            rpm = pipe_type.RoutingPreferenceManager
            if rpm is not None:
                cnt = rpm.GetNumberOfRules(DB.RoutingPreferenceRuleGroupType.Segments)
                for i in range(cnt):
                    rule = rpm.GetRule(DB.RoutingPreferenceRuleGroupType.Segments, i)
                    seg = doc.GetElement(rule.MEPPartId) if rule else None
                    if isinstance(seg, DB.Segment):
                        for sz in seg.GetSizes():
                            d_mm = round(feet_to_mm(sz.NominalDiameter), 1)
                            if d_mm > 0.0:
                                sizes.add(d_mm)
        except Exception:
            pass
    if not sizes:
        sizes.update(core.DEFAULT_PIPE_SIZES_MM)
    return sorted(sizes)


def _parse_float(raw, fallback):
    try:
        txt = str(raw or "").replace(",", ".").strip()
        return float(txt) if txt else float(fallback)
    except Exception:
        return float(fallback)


def build_pipes_and_fittings(doc, chains, cfg):
    """Create Revit Pipes for `chains` and auto-insert Elbows, Tees, Crosses.

    Runs inside caller's TransactionGroup/Transaction.
    `cfg`: {
      'pipe_type_id': ElementId,
      'system_type_id': ElementId,
      'level': Level,
      'default_dia_mm': float,
      'default_elev_mm': float,
      'knit_mm': float,
      'layer_overrides': {layer_name: {'dia_mm': float_or_None, 'elev_mm': float_or_None}},
    }
    Returns stats dict.
    """
    level = cfg["level"]
    base_z_ft = level.Elevation
    pipe_type_id = cfg["pipe_type_id"]
    sys_type_id = cfg["system_type_id"]
    def_dia_mm = cfg["default_dia_mm"]
    def_elev_mm = cfg["default_elev_mm"]
    knit_mm = cfg["knit_mm"]
    overrides = cfg.get("layer_overrides") or {}

    created_pipes = []
    endpoints = []
    total_mm = 0.0
    route_count = 0

    for ch in chains or ():
        pts = ch.get("points") or ()
        if len(pts) < 2:
            continue
        layer = ch.get("layer") or "0"
        ov = overrides.get(layer) or {}
        dia_mm = ov.get("dia_mm") if ov.get("dia_mm") else def_dia_mm
        elev_mm = ov.get("elev_mm") if ov.get("elev_mm") is not None else def_elev_mm

        dia_ft = mm_to_feet(max(dia_mm, 6.0))
        z_ft = base_z_ft + mm_to_feet(elev_mm)

        chain_made = False
        for i in range(len(pts) - 1):
            a = pts[i]
            b = pts[i + 1]
            seg_ft = core.dist_2d(a, b)
            seg_mm = feet_to_mm(seg_ft)
            if seg_mm < 5.0:
                continue
            p1 = DB.XYZ(a[0], a[1], z_ft)
            p2 = DB.XYZ(b[0], b[1], z_ft)
            try:
                pipe = Pipe.Create(doc, sys_type_id, pipe_type_id, level.Id, p1, p2)
                conn_utils.set_diameter(pipe, dia_ft)
            except Exception:
                continue

            p_idx = len(created_pipes)
            created_pipes.append(pipe)
            total_mm += seg_mm
            chain_made = True

            dx = (b[0] - a[0]) / seg_ft
            dy = (b[1] - a[1]) / seg_ft
            endpoints.append({
                "pipe_idx": p_idx,
                "pipe": pipe,
                "pt": (a[0], a[1], z_ft),
                "xyz": p1,
                "out_dir": (-dx, -dy, 0.0),
            })
            endpoints.append({
                "pipe_idx": p_idx,
                "pipe": pipe,
                "pt": (b[0], b[1], z_ft),
                "xyz": p2,
                "out_dir": (dx, dy, 0.0),
            })
        if chain_made:
            route_count += 1

    doc.Regenerate()

    elbows = 0
    tees = 0
    crosses = 0
    knots = core.cluster_pipe_knots(endpoints, knit_mm=knit_mm)

    for knot in knots:
        kind, ordered = core.classify_pipe_knot(knot)
        if not kind or not ordered:
            continue
        try:
            if kind == "union":
                c0 = conn_utils.find_nearest_connector(ordered[0]["pipe"], ordered[0]["xyz"], open_only=True)
                c1 = conn_utils.find_nearest_connector(ordered[1]["pipe"], ordered[1]["xyz"], open_only=True)
                if c0 is not None and c1 is not None:
                    c0.ConnectTo(c1)
            elif kind == "elbow":
                c0 = conn_utils.find_nearest_connector(ordered[0]["pipe"], ordered[0]["xyz"], open_only=True)
                c1 = conn_utils.find_nearest_connector(ordered[1]["pipe"], ordered[1]["xyz"], open_only=True)
                if c0 is not None and c1 is not None:
                    fit = doc.Create.NewElbowFitting(c0, c1)
                    if fit is not None:
                        elbows += 1
            elif kind == "tee":
                cm1 = conn_utils.find_nearest_connector(ordered[0]["pipe"], ordered[0]["xyz"], open_only=True)
                cm2 = conn_utils.find_nearest_connector(ordered[1]["pipe"], ordered[1]["xyz"], open_only=True)
                cbr = conn_utils.find_nearest_connector(ordered[2]["pipe"], ordered[2]["xyz"], open_only=True)
                if cm1 is not None and cm2 is not None and cbr is not None:
                    fit = doc.Create.NewTeeFitting(cm1, cm2, cbr)
                    if fit is not None:
                        tees += 1
            elif kind == "cross":
                cs = [
                    conn_utils.find_nearest_connector(ep["pipe"], ep["xyz"], open_only=True)
                    for ep in ordered
                ]
                if all(c is not None for c in cs):
                    fit = doc.Create.NewCrossFitting(cs[0], cs[1], cs[2], cs[3])
                    if fit is not None:
                        crosses += 1
        except Exception:
            continue

    return {
        "routes": route_count,
        "pipes": len(created_pipes),
        "total_m": total_mm / 1000.0,
        "elbows": elbows,
        "tees": tees,
        "crosses": crosses,
    }


def execute_pipe_from_cad(doc, chains, cfg):
    """TransactionGroup + Transaction wrapper for PipeFromCad."""
    tg = DB.TransactionGroup(doc, "[PL] Ve ong nuoc tu CAD")
    tg.Start()
    t = DB.Transaction(doc, "Ve ong nuoc tu CAD")
    fail_opt = t.GetFailureHandlingOptions()
    fail_opt.SetFailuresPreprocessor(branch_runner.WarningSwallower())
    t.SetFailureHandlingOptions(fail_opt)
    t.Start()
    try:
        stats = build_pipes_and_fittings(doc, chains, cfg)
        if t.Commit() != DB.TransactionStatus.Committed:
            raise Exception(u"Revit từ chối tạo tuyến ống tại bước Commit.")
        tg.Assimilate()
        return stats
    except Exception:
        if t.HasStarted():
            t.RollBack()
        if tg.HasStarted():
            tg.RollBack()
        raise


class PipeFromCadWindow(forms.WPFWindow):
    def __init__(self, uidoc, cad_items, pipe_types, sys_types, levels):
        xaml_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "PipeFromCadWindow.xaml")
        forms.WPFWindow.__init__(self, xaml_path)
        pk_styles.apply(self)

        self.uidoc = uidoc
        self.doc = uidoc.Document
        self.cad_items = cad_items
        self.pipe_types = pipe_types
        self.sys_types = sys_types
        self.levels = levels

        self.scan_data = None
        self.layer_rows = []
        self.action = None
        self.crop_box = None

        saved = settings_manager.load_settings(SETTINGS_KEY, {
            "pipe_type": "",
            "system_type": "",
            "level": "",
            "dia_mm": 32.0,
            "elev_mm": 2800.0,
            "knit_mm": 5.0,
            "min_run_mm": 50.0,
        })

        for name, _ in self.cad_items:
            self.cb_cad.Items.Add(name)
        if self.cb_cad.Items.Count > 0:
            self.cb_cad.SelectedIndex = 0

        for name, _ in self.pipe_types:
            self.cb_pipe_type.Items.Add(name)
        pt_idx = mep_tools_core.pick_preferred_index(
            [n for n, _ in self.pipe_types], saved.get("pipe_type", ""), ("ppr", "upvc", "hdpe", "standard")
        )
        if pt_idx >= 0:
            self.cb_pipe_type.SelectedIndex = pt_idx
        self.cb_pipe_type.SelectionChanged += self._on_pipe_type_changed

        for name, _ in self.sys_types:
            self.cb_system_type.Items.Add(name)
        st_idx = mep_tools_core.pick_preferred_index(
            [n for n, _ in self.sys_types], saved.get("system_type", ""), ("cap", "supply", "water", "chws", "sanitary")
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

        self._refresh_diameters(saved.get("dia_mm", 32.0))
        self.tb_elev.Text = str(int(_parse_float(saved.get("elev_mm", 2800.0), 2800.0)))
        self.tb_knit.Text = str(int(_parse_float(saved.get("knit_mm", 5.0), 5.0)))
        self.tb_min_run.Text = str(int(_parse_float(saved.get("min_run_mm", 50.0), 50.0)))

        # Auto-scan first CAD Link on open
        self.do_scan(crop_box=None)

    def _refresh_diameters(self, preferred_mm=32.0):
        pt = None
        if 0 <= self.cb_pipe_type.SelectedIndex < len(self.pipe_types):
            pt = self.pipe_types[self.cb_pipe_type.SelectedIndex][1]
        sizes = get_nominal_sizes_for_pipe_type(self.doc, pt)
        self.cb_dia.Items.Clear()
        best_idx = 0
        best_diff = float("inf")
        target = _parse_float(preferred_mm, 32.0)
        for idx, sz in enumerate(sizes):
            label = str(int(sz)) if abs(sz - round(sz)) < 0.05 else "{:.1f}".format(sz)
            self.cb_dia.Items.Add(label)
            if abs(sz - target) < best_diff:
                best_diff = abs(sz - target)
                best_idx = idx
        if self.cb_dia.Items.Count > 0:
            self.cb_dia.SelectedIndex = best_idx

    def _on_pipe_type_changed(self, sender, args):
        cur_dia = _parse_float(self.cb_dia.Text, 32.0)
        self._refresh_diameters(cur_dia)

    def do_scan(self, crop_box=None):
        if self.cb_cad.SelectedIndex < 0 or self.cb_cad.SelectedIndex >= len(self.cad_items):
            return
        cad_name, imp = self.cad_items[self.cb_cad.SelectedIndex]
        self.scan_data = scanner.scan_import_geometry(self.doc, imp, crop_box=crop_box)
        by_layer = self.scan_data.get("by_layer") or []
        self.layer_rows = []
        for idx, info in enumerate(by_layer):
            # Auto-select top layer if not architectural
            auto_sel = (idx == 0 and not core.is_ignored_cad_layer(info["layer"]))
            self.layer_rows.append(
                CadLayerRow(info["layer"], info["count"], info["total_mm"], is_selected=auto_sel)
            )
        self.dg_layers.ItemsSource = None
        self.dg_layers.ItemsSource = self.layer_rows
        total_segs = len(self.scan_data.get("segments") or ())
        scope_txt = u"vùng chọn" if crop_box else u"toàn bản vẽ"
        self.lbl_scan_status.Text = u"Đã quét {} ({}) · {} lớp CAD · {} đoạn nét.".format(
            cad_name, scope_txt, len(self.layer_rows), total_segs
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

    def _collect_selected_chains_and_cfg(self):
        selected_layers = set()
        overrides = {}
        for r in self.layer_rows:
            if r.IsSelected:
                selected_layers.add(r.LayerName)
                d_val = _parse_float(r.CustomDiaMm, 0.0) if str(r.CustomDiaMm or "").strip() else None
                e_val = _parse_float(r.CustomElevMm, 0.0) if str(r.CustomElevMm or "").strip() else None
                if d_val is not None and d_val <= 0.0:
                    d_val = None
                overrides[r.LayerName] = {"dia_mm": d_val, "elev_mm": e_val}

        if not selected_layers:
            forms.alert(u"Vui lòng tick chọn ít nhất 1 lớp CAD trong bảng.", title=u"Vẽ ống nước từ CAD")
            return None, None

        knit_mm = max(0.5, _parse_float(self.tb_knit.Text, 5.0))
        min_run_mm = max(5.0, _parse_float(self.tb_min_run.Text, 50.0))
        def_dia_mm = max(6.0, _parse_float(self.cb_dia.Text, 32.0))
        def_elev_mm = _parse_float(self.tb_elev.Text, 2800.0)

        segs = [
            s for s in (self.scan_data.get("segments") if self.scan_data else ())
            if s.get("layer") in selected_layers
        ]
        chains = core.build_chains(segs, knit_mm=knit_mm, min_run_mm=min_run_mm)
        if not chains:
            forms.alert(
                u"Không tìm thấy chuỗi tuyến ống nào đủ chiều dài (>= {:.0f} mm) trên các lớp đã chọn.".format(min_run_mm),
                title=u"Vẽ ống nước từ CAD",
            )
            return None, None

        pt_name, pt_elem = self.pipe_types[max(0, self.cb_pipe_type.SelectedIndex)]
        st_name, st_elem = self.sys_types[max(0, self.cb_system_type.SelectedIndex)]
        lv_name, lv_elem = self.levels[max(0, self.cb_level.SelectedIndex)]

        cfg = {
            "pipe_type_id": pt_elem.Id,
            "system_type_id": st_elem.Id,
            "level": lv_elem,
            "default_dia_mm": def_dia_mm,
            "default_elev_mm": def_elev_mm,
            "knit_mm": knit_mm,
            "min_run_mm": min_run_mm,
            "layer_overrides": overrides,
            "saved": {
                "pipe_type": pt_name,
                "system_type": st_name,
                "level": lv_name,
                "dia_mm": def_dia_mm,
                "elev_mm": def_elev_mm,
                "knit_mm": knit_mm,
                "min_run_mm": min_run_mm,
            },
        }
        return chains, cfg

    def preview_click(self, sender, args):
        chains, cfg = self._collect_selected_chains_and_cfg()
        if not chains:
            return
        stats = core.preview_pipe_network(chains, knit_mm=cfg["knit_mm"])
        self.lbl_preview.Text = (
            u"Xem trước: {} tuyến · {} đoạn ống ({:.1f} m) · Dự kiến {} Co (Elbow) · {} Tê (Tee) · {} Chữ thập (Cross)."
            .format(
                stats["routes"], stats["pipes"], stats["total_m"],
                stats["elbows"], stats["tees"], stats["crosses"],
            )
        )

    def build_click(self, sender, args):
        chains, cfg = self._collect_selected_chains_and_cfg()
        if not chains:
            return
        settings_manager.save_settings(SETTINGS_KEY, cfg["saved"])
        self.build_payload = (chains, cfg)
        self.action = "build"
        self.Close()

    def cancel_click(self, sender, args):
        self.action = None
        self.Close()


def run_pipe_from_cad(uidoc):
    """Entry point for 'Vẽ ống nước từ CAD'."""
    doc = uidoc.Document
    title = u"Vẽ ống nước từ CAD"

    cad_items = scanner.collect_cad_imports(doc)
    if not cad_items:
        forms.alert(
            u"Không tìm thấy bản vẽ CAD Link / Import CAD nào trong mô hình.\nHãy Insert -> Link CAD trước khi chạy lệnh.",
            title=title,
        )
        return

    pipe_types = collect_pipe_types(doc)
    sys_types = collect_piping_system_types(doc)
    levels = collect_levels(doc)
    if not pipe_types or not sys_types or not levels:
        forms.alert(u"Mô hình thiếu PipeType, PipingSystemType hoặc Level.", title=title)
        return

    crop_box = None
    selected_cad_idx = 0

    while True:
        win = PipeFromCadWindow(uidoc, cad_items, pipe_types, sys_types, levels)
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
                    u"Quét vùng chữ nhật bao quanh khu vực CAD cần vẽ ống (ESC để hủy):",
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
            chains, cfg = win.build_payload
            try:
                stats = execute_pipe_from_cad(doc, chains, cfg)
                forms.alert(
                    u"Hoàn tất dựng ống từ CAD:\n"
                    u"- Số tuyến: {}\n"
                    u"- Số đoạn ống: {} ({:.1f} m)\n"
                    u"- Phụ kiện tự nối: {} Co (Elbow), {} Tê (Tee), {} Chữ thập (Cross)".format(
                        stats["routes"], stats["pipes"], stats["total_m"],
                        stats["elbows"], stats["tees"], stats["crosses"],
                    ),
                    title=title,
                )
            except Exception as ex:
                forms.alert(u"Lỗi khi dựng ống từ CAD:\n{}".format(ex), title=title)
        break
