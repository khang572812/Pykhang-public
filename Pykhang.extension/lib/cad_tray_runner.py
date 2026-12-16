# -*- coding: utf-8 -*-
"""Runner & WPF UI for 'Máng cáp từ CAD' (IronPython 2.7, Revit 2025).

Reads a CAD Link like 'Vẽ ống gió từ CAD' (two edge lines / rectangles / one
centre line + size text), creates Cable Trays at a bottom elevation above the
chosen Level, then joins them: elbows, straight joints, reducers, tees and
crosses. A branch that stops on a main tray's body splits the main and gets a
tee (cable trays have no takeoff). Each joint runs in its own SubTransaction,
so one Revit refusal leaves only that joint open. Learnt from OneTools 1.3.9
'Tuyến máng cáp từ CAD'.
"""
import os

from pyrevit import DB, UI, forms
from Autodesk.Revit.DB.Electrical import CableTray, CableTrayType
from Autodesk.Revit.Exceptions import OperationCanceledException

import cad_auto_route_core as core
import cad_scanner_revit as scanner
import cad_tray_core as tcore
import conn_utils
import failure_log
import pk_styles
import settings_manager
from unit_converter import feet_to_mm, mm_to_feet

TITLE = u"Máng cáp từ CAD"
SETTINGS_KEY = "cable_tray_from_cad"
DETECT_MODES = (
    u"1. Hai nét biên song song / hình chữ nhật (bề rộng = khoảng cách 2 nét)",
    u"2. Một nét tâm tuyến (cỡ theo chữ ghi cạnh nét, không có chữ: theo ô Rộng/Cao)",
    u"3. Kết hợp (ưu tiên 2 nét, không có thì lấy 1 nét)",
)
MIN_PIECE_FT = 30.0 / 304.8


def _name(elem):
    try:
        return DB.Element.Name.__get__(elem)
    except Exception:
        return u"?"


def collect_tray_types(doc):
    types = [(_name(t), t) for t in DB.FilteredElementCollector(doc).OfClass(CableTrayType)]
    types.sort(key=lambda p: p[0].lower())
    return types


def collect_levels(doc):
    levels = list(DB.FilteredElementCollector(doc).OfClass(DB.Level))
    levels.sort(key=lambda lv: lv.Elevation)
    return [(_name(lv), lv) for lv in levels]


def _set(elem, bip, value):
    p = elem.get_Parameter(bip)
    if p is not None and not p.IsReadOnly:
        p.Set(value)
        return True
    return False


def _width_mm(tray):
    try:
        return feet_to_mm(tray.Width)
    except Exception:
        return 0.0


def _axis_point(tray, pt):
    crv = tray.Location.Curve
    p0 = crv.GetEndPoint(0)
    u = (crv.GetEndPoint(1) - p0).Normalize()
    return p0 + u.Multiply((pt - p0).DotProduct(u))


def _open_at(tray, pt):
    return conn_utils.find_nearest_connector(tray, pt, open_only=True)


def _same_size(c1, c2):
    try:
        return abs(c1.Width - c2.Width) < mm_to_feet(2.0) and abs(c1.Height - c2.Height) < mm_to_feet(2.0)
    except Exception:
        return False


# ---------------------------------------------------------------- build
def build_trays(doc, runs, cfg):
    """Create the trays of ``runs`` and (optionally) join them. Needs an open Transaction."""
    level = cfg["level"]
    type_id = cfg["type_id"]
    service = (cfg.get("service_type") or u"").strip()
    runs, contained = core.drop_contained_duct_runs(list(runs or ()))

    existing = []
    for t in DB.FilteredElementCollector(doc).OfClass(CableTray):
        crv = getattr(t.Location, "Curve", None)
        if crv is not None:
            existing.append(tuple((p.X, p.Y, p.Z) for p in (crv.GetEndPoint(0), crv.GetEndPoint(1))))
    boxes = []
    for f in DB.FilteredElementCollector(doc).OfCategory(
            DB.BuiltInCategory.OST_CableTrayFitting).WhereElementIsNotElementType():
        bb = f.get_BoundingBox(None)
        if bb is not None:
            boxes.append(((bb.Min.X, bb.Min.Y, bb.Min.Z), (bb.Max.X, bb.Max.Y, bb.Max.Z)))

    trays, layers = [], []
    stats = {"trays": 0, "total_m": 0.0, "duplicates": contained, "skipped_short": 0}
    for r in runs:
        a, b = r["a"], r["b"]
        seg_mm = feet_to_mm(core.dist_2d(a, b))
        if seg_mm < 50.0:
            stats["skipped_short"] += 1
            continue
        bottom = r.get("elev_mm") if r.get("elev_mm") is not None else cfg["bottom_mm"]
        z = level.Elevation + mm_to_feet(tcore.center_z_mm(bottom, r["h_mm"]))
        p1, p2 = DB.XYZ(a[0], a[1], z), DB.XYZ(b[0], b[1], z)
        t1, t2 = (p1.X, p1.Y, p1.Z), (p2.X, p2.Y, p2.Z)
        if core.is_duplicate_segment(t1, t2, existing, boxes=boxes):
            stats["duplicates"] += 1
            continue
        tray = CableTray.Create(doc, type_id, p1, p2, level.Id)
        _set(tray, DB.BuiltInParameter.RBS_CABLETRAY_WIDTH_PARAM, mm_to_feet(r["w_mm"]))
        _set(tray, DB.BuiltInParameter.RBS_CABLETRAY_HEIGHT_PARAM, mm_to_feet(r["h_mm"]))
        if service:
            _set(tray, DB.BuiltInParameter.RBS_CTC_SERVICE_TYPE, service)
        trays.append(tray)
        layers.append(r.get("layer") or "0")
        existing.append((t1, t2))
        stats["trays"] += 1
        stats["total_m"] += seg_mm / 1000.0
    doc.Regenerate()

    fit = {"elbows": 0, "transitions": 0, "tees": 0, "crosses": 0, "straight": 0, "join_failed": 0}
    if cfg.get("auto_connect", True) and len(trays) >= 2:
        fit = connect_trays(doc, trays, layers)
    stats.update(fit)
    stats["tray_ids"] = [t.Id for t in trays if t.IsValidObject]
    return stats


# ---------------------------------------------------------------- joints
def _ends(trays, layers):
    ends = []
    for idx, t in enumerate(trays):
        if t is None or not t.IsValidObject:
            continue
        crv = t.Location.Curve
        p0, p1 = crv.GetEndPoint(0), crv.GetEndPoint(1)
        length = p0.DistanceTo(p1)
        if length < 1e-4:
            continue
        u = (p1 - p0) / length
        for p, out in ((p0, -u), (p1, u)):
            c = _open_at(t, p)
            if c is None or c.Origin.DistanceTo(p) > mm_to_feet(5.0):
                continue
            ends.append({"run": idx, "tray": t, "pt3": p, "pt": (p.X, p.Y), "out": (out.X, out.Y),
                         "w_mm": _width_mm(t), "layer": layers[idx]})
    return ends


def _join(doc, link, ends):
    es = [ends[i] for i in link["ends"]]
    joint = DB.XYZ(link["pt"][0], link["pt"][1], es[0]["pt3"].Z)
    kind = link["kind"]
    if kind == "straight":
        e1, e2 = es
        c1, c2 = _open_at(e1["tray"], e1["pt3"]), _open_at(e2["tray"], e2["pt3"])
        if c1 is None or c2 is None:
            raise Exception("no open connector")
        if _same_size(c1, c2):
            for e in es:
                conn_utils.extend_pipe(e["tray"], _axis_point(e["tray"], joint))
            _open_at(e1["tray"], joint).ConnectTo(_open_at(e2["tray"], joint))
            return "straight"
        if doc.Create.NewTransitionFitting(c1, c2) is None:
            raise Exception("reducer failed")
        return "transitions"
    for e in es:
        conn_utils.extend_pipe(e["tray"], _axis_point(e["tray"], joint))
    cs = [_open_at(e["tray"], joint) for e in es]
    if any(c is None for c in cs):
        raise Exception("no open connector")
    if kind == "elbow":
        made = doc.Create.NewElbowFitting(cs[0], cs[1])
    elif kind == "tee":
        made = doc.Create.NewTeeFitting(cs[0], cs[1], cs[2])
    else:
        made = doc.Create.NewCrossFitting(cs[0], cs[1], cs[2], cs[3])
    if made is None:
        raise Exception(kind + " failed")
    return {"elbow": "elbows", "tee": "tees", "cross": "crosses"}[kind]


def _guarded(doc, fn, watch):
    """Run ``fn`` in a SubTransaction; undo it when it fails or eats a tray."""
    st = DB.SubTransaction(doc)
    st.Start()
    try:
        result = fn()
        doc.Regenerate()
        for t in watch:
            if not t.IsValidObject or t.Location.Curve.Length < MIN_PIECE_FT:
                raise Exception("joint swallows a tray")
        st.Commit()
        return result
    except Exception:
        st.RollBack()
        return None


def _split(doc, tray, pt):
    """Cut ``tray`` at ``pt`` (on its axis) into two trays; keeps the far end's joint."""
    crv = tray.Location.Curve
    p0, p1 = crv.GetEndPoint(0), crv.GetEndPoint(1)
    far = conn_utils.find_nearest_connector(tray, p1, open_only=False)
    peers = []
    if far is not None and far.IsConnected:
        for ref in list(far.AllRefs):
            if ref.Owner.Id != tray.Id and int(ref.ConnectorType) & (int(DB.ConnectorType.Physical) | int(DB.ConnectorType.End)):
                peers.append(ref)
        for ref in peers:
            far.DisconnectFrom(ref)
    new = doc.GetElement(DB.ElementTransformUtils.CopyElement(doc, tray.Id, DB.XYZ.Zero)[0])
    tray.Location.Curve = DB.Line.CreateBound(p0, pt)
    new.Location.Curve = DB.Line.CreateBound(pt, p1)
    doc.Regenerate()
    end = conn_utils.find_nearest_connector(new, p1, open_only=True)
    for ref in peers:
        end.ConnectTo(ref)
    return new


def _tee_on_body(doc, end, main, foot):
    joint = DB.XYZ(foot[0], foot[1], main.Location.Curve.GetEndPoint(0).Z)
    joint = _axis_point(main, joint)
    conn_utils.extend_pipe(end["tray"], _axis_point(end["tray"], joint))
    other = _split(doc, main, joint)
    cs = [_open_at(main, joint), _open_at(other, joint), _open_at(end["tray"], joint)]
    if any(c is None for c in cs) or doc.Create.NewTeeFitting(cs[0], cs[1], cs[2]) is None:
        raise Exception("tee on body failed")
    return other


def connect_trays(doc, trays, layers):
    stats = {"elbows": 0, "transitions": 0, "tees": 0, "crosses": 0, "straight": 0, "join_failed": 0}
    ends = _ends(trays, layers)
    for link in core.plan_duct_end_links(ends):
        es = [ends[i] for i in link["ends"]]
        if any(_open_at(e["tray"], e["pt3"]) is None for e in es):
            continue
        stat = _guarded(doc, lambda: _join(doc, link, ends), [e["tray"] for e in es])
        if stat is None and link["kind"] in ("tee", "cross"):
            main = {"kind": "straight", "ends": link["ends"][:2], "pt": link["pt"]}
            stat = _guarded(doc, lambda: _join(doc, main, ends), [e["tray"] for e in es[:2]])
        if stat is None:
            stats["join_failed"] += 1
        else:
            stats[stat] += 1

    # Pass 2: open ends that stop on a main tray's body -> split the main, place a tee.
    live = [t for t in trays if t.IsValidObject]
    tray_layer = dict((t.Id.Value, layers[i]) for i, t in enumerate(trays) if t.IsValidObject)
    ends = _ends(live, [tray_layer[t.Id.Value] for t in live])
    for end in ends:
        c = _open_at(end["tray"], end["pt3"]) if end["tray"].IsValidObject else None
        if c is None or c.Origin.DistanceTo(end["pt3"]) > mm_to_feet(5.0):
            continue
        mains = []
        for i, t in enumerate(live):
            crv = t.Location.Curve
            if abs(crv.GetEndPoint(0).Z - end["pt3"].Z) > mm_to_feet(5.0):
                continue
            a, b = crv.GetEndPoint(0), crv.GetEndPoint(1)
            mains.append({"a": (a.X, a.Y), "b": (b.X, b.Y), "layer": tray_layer[t.Id.Value],
                          "run": i, "tray": t})
        probe = dict(end, run=live.index(end["tray"]))
        hits = tcore.body_hits([probe], mains)
        if not hits:
            continue
        main = mains[hits[0][1]]["tray"]
        new = _guarded(doc, lambda: _tee_on_body(doc, end, main, hits[0][2]), [main, end["tray"]])
        if new is None:
            stats["join_failed"] += 1
            continue
        live.append(new)
        tray_layer[new.Id.Value] = tray_layer[main.Id.Value]
        stats["tees"] += 1
    stats["trays_after_split"] = len(live)
    return stats


def execute(doc, runs, cfg):
    """One Undo step. Returns stats; raises with Revit's own error text on failure."""
    tg = DB.TransactionGroup(doc, u"Pykhang · " + TITLE)
    t = DB.Transaction(doc, u"Pykhang · " + TITLE)
    recorder = failure_log.FailureRecorder()
    tg.Start()
    t.Start()
    opts = t.GetFailureHandlingOptions()
    opts.SetFailuresPreprocessor(recorder)
    opts.SetClearAfterRollback(True)
    t.SetFailureHandlingOptions(opts)
    try:
        stats = build_trays(doc, runs, cfg)
        if t.Commit() != DB.TransactionStatus.Committed:
            raise Exception(u"Revit từ chối dựng máng tại bước Commit." + failure_log.error_suffix(recorder))
        tg.Assimilate()
        stats["warnings"] = len(recorder.log.warnings)
        return stats
    except Exception:
        if t.GetStatus() == DB.TransactionStatus.Started:
            t.RollBack()
        if tg.GetStatus() == DB.TransactionStatus.Started:
            tg.RollBack()
        raise
    finally:
        t.Dispose()
        tg.Dispose()


# ---------------------------------------------------------------- UI
class TrayLayerRow(object):
    def __init__(self, layer, runs, segs, total_mm, selected, custom_h="", custom_bottom=""):
        self.IsSelected = bool(selected)
        self.LayerName = layer
        self.DetectedRunCount = int(runs)
        self.SegmentCount = int(segs)
        self.TotalLengthM = u"{:.2f}".format(total_mm / 1000.0)
        self.CustomHMm = u"{}".format(custom_h or u"")
        self.CustomBottomMm = u"{}".format(custom_bottom or u"")


class CableTrayFromCadWindow(forms.WPFWindow):
    def __init__(self, doc, cad_items, tray_types, levels, active_level_name=u""):
        forms.WPFWindow.__init__(self, os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                    "CableTrayFromCadWindow.xaml"))
        pk_styles.apply(self)
        self.doc = doc
        self.cad_items = cad_items
        self.tray_types = tray_types
        self.levels = levels
        self.scan_data = None
        self.crop_box = None
        self.action = None
        self.payload = None
        self.layer_rows = []
        self.saved = settings_manager.load_settings(SETTINGS_KEY, {
            "tray_type": u"", "level": u"", "default_w_mm": 300.0, "default_h_mm": 100.0,
            "bottom_mm": 3000.0, "detect_mode": 2, "auto_connect": True, "service_type": u"",
            "cad": u"", "layers": {},
        })
        self.layer_map = dict(self.saved.get("layers") or {})

        self.cb_cad.ItemsSource = [n for n, _ in cad_items]
        cad_names = [n for n, _ in cad_items]
        self.cb_cad.SelectedIndex = cad_names.index(self.saved["cad"]) if self.saved.get("cad") in cad_names else 0
        self.cb_tray_type.ItemsSource = [n for n, _ in tray_types]
        names = [n for n, _ in tray_types]
        self.cb_tray_type.SelectedIndex = names.index(self.saved["tray_type"]) if self.saved.get("tray_type") in names else 0
        self.cb_level.ItemsSource = [n for n, _ in levels]
        lv_names = [n for n, _ in levels]
        lv = self.saved.get("level") if self.saved.get("level") in lv_names else active_level_name
        self.cb_level.SelectedIndex = lv_names.index(lv) if lv in lv_names else 0
        self.cb_detect_mode.ItemsSource = list(DETECT_MODES)
        self.cb_detect_mode.SelectedIndex = max(0, min(2, int(self.saved.get("detect_mode", 2))))
        self.tb_default_w.Text = u"{:g}".format(float(self.saved.get("default_w_mm", 300.0)))
        self.tb_default_h.Text = u"{:g}".format(float(self.saved.get("default_h_mm", 100.0)))
        self.tb_bottom.Text = u"{:g}".format(float(self.saved.get("bottom_mm", 3000.0)))
        self.tb_service.Text = self.saved.get("service_type") or u""
        self.ck_auto_connect.IsChecked = bool(self.saved.get("auto_connect", True))
        self.cb_cad.SelectionChanged += lambda s, a: self.do_scan(self.crop_box)

    # ---- scan
    def do_scan(self, crop_box=None):
        idx = self.cb_cad.SelectedIndex
        if not (0 <= idx < len(self.cad_items)):
            return
        cad_name, imp = self.cad_items[idx]
        self.crop_box = crop_box
        self.scan_data = scanner.scan_import_geometry(self.doc, imp, crop_box=crop_box)
        segs = self.scan_data.get("segments") or ()
        polys = self.scan_data.get("polylines") or ()
        rect = core.extract_rect_runs_from_polylines(polys)
        pairs = core.pair_parallel_duct_runs(segs, existing_runs=rect)
        counts = {}
        for r in rect + pairs:
            counts[r.get("layer") or "0"] = counts.get(r.get("layer") or "0", 0) + 1
        infos = sorted(self.scan_data.get("by_layer") or [],
                       key=lambda i: (not tcore.looks_like_tray_layer(i["layer"]),
                                      -counts.get(i["layer"], 0), -i["total_mm"], i["layer"]))
        remembered = any(i["layer"] in self.layer_map for i in infos)
        self.layer_rows = []
        for info in infos:
            ly = info["layer"]
            mem = self.layer_map.get(ly) or {}
            sel = bool(mem.get("sel")) if remembered else tcore.looks_like_tray_layer(ly)
            self.layer_rows.append(TrayLayerRow(ly, counts.get(ly, 0), info["count"], info["total_mm"], sel,
                                                mem.get("h", u""), mem.get("bottom", u"")))
        self.dg_layers.ItemsSource = None
        self.dg_layers.ItemsSource = self.layer_rows
        self.lbl_scan_status.Text = u"Đã quét {} ({}) · {} lớp CAD · {} đoạn 2 nét · {} chữ.".format(
            cad_name, u"vùng chọn" if crop_box else u"toàn bản vẽ", len(self.layer_rows),
            sum(counts.values()), len(self.scan_data.get("texts") or ()))
        if not any(r.IsSelected for r in self.layer_rows):
            self.lbl_scan_status.Text += u" Không thấy lớp tên máng/tray: hãy tick lớp cần dựng."

    # ---- collect
    def _commit_grid(self):
        try:
            self.dg_layers.CommitEdit()
            self.dg_layers.CommitEdit()
        except Exception:
            pass

    def collect(self):
        """-> (runs, cfg) or (None, message)."""
        self._commit_grid()
        chosen = [r for r in self.layer_rows if r.IsSelected]
        if not chosen:
            return None, u"Hãy tick ít nhất 1 lớp CAD."
        if not self.tray_types:
            return None, u"Model chưa có Cable Tray Type."
        def_w = tcore.parse_mm(self.tb_default_w.Text, 300.0)
        def_h = tcore.parse_mm(self.tb_default_h.Text, 100.0)
        bottom = tcore.parse_mm(self.tb_bottom.Text, 3000.0)
        overrides = {}
        for r in chosen:
            overrides[r.LayerName] = {"h_mm": tcore.parse_mm(r.CustomHMm, None),
                                      "elev_mm": tcore.parse_mm(r.CustomBottomMm, None)}
        mode = max(0, self.cb_detect_mode.SelectedIndex)
        runs = core.extract_duct_runs(self.scan_data, set(r.LayerName for r in chosen), mode,
                                      def_w, def_h, overrides)
        # Per-layer height overrides win over size labels.
        for r in runs:
            h = overrides.get(r.get("layer"), {}).get("h_mm")
            if h:
                r["h_mm"] = h
        runs = tcore.tray_runs(runs, def_w, def_h)
        if not runs:
            return None, (u"Không nhận ra đoạn máng nào trên các lớp đã chọn. "
                          u"Nếu CAD chỉ vẽ 1 nét cho mỗi tuyến, chọn 'Chế độ đọc' số 2.")
        type_name, ttype = self.tray_types[max(0, self.cb_tray_type.SelectedIndex)]
        lv_name, level = self.levels[max(0, self.cb_level.SelectedIndex)]
        cfg = {"type_id": ttype.Id, "level": level, "bottom_mm": bottom,
               "service_type": self.tb_service.Text or u"", "auto_connect": bool(self.ck_auto_connect.IsChecked)}
        self.saved.update({"tray_type": type_name, "level": lv_name, "default_w_mm": def_w, "default_h_mm": def_h,
                           "bottom_mm": bottom, "detect_mode": mode, "auto_connect": cfg["auto_connect"],
                           "service_type": cfg["service_type"],
                           "cad": self.cad_items[self.cb_cad.SelectedIndex][0]})
        return runs, cfg

    def _remember(self):
        self._commit_grid()
        for r in self.layer_rows:
            self.layer_map[r.LayerName] = {"sel": bool(r.IsSelected), "h": r.CustomHMm, "bottom": r.CustomBottomMm}
        self.saved["layers"] = self.layer_map
        settings_manager.save_settings(SETTINGS_KEY, self.saved)

    # ---- events
    def header_drag(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass

    def scan_all_click(self, sender, args):
        self.do_scan(None)

    def scan_box_click(self, sender, args):
        self._remember()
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

    def preview_click(self, sender, args):
        runs, cfg = self.collect()
        if runs is None:
            self.lbl_preview.Text = cfg
            return
        total = sum(feet_to_mm(core.dist_2d(r["a"], r["b"])) for r in runs) / 1000.0
        sized = sum(1 for r in runs if r.get("size_src") not in ("default", None))
        self.lbl_preview.Text = u"Sẽ dựng {} đoạn máng · {:.1f} m · {} đoạn có chữ cỡ, {} đoạn theo cỡ mặc định.".format(
            len(runs), total, sized, len(runs) - sized)

    def build_click(self, sender, args):
        runs, cfg = self.collect()
        if runs is None:
            self.lbl_preview.Text = cfg
            return
        self._remember()
        self.payload = (runs, cfg)
        self.action = "build"
        self.Close()

    def cancel_click(self, sender, args):
        self.action = None
        self.Close()


def run(uidoc):
    doc = uidoc.Document
    cad_items = scanner.collect_cad_imports(doc)
    if not cad_items:
        forms.alert(u"Không có CAD Link / Import CAD nào trong model. Hãy Link CAD trước.", title=TITLE)
        return
    tray_types = collect_tray_types(doc)
    levels = collect_levels(doc)
    if not tray_types or not levels:
        forms.alert(u"Model thiếu Cable Tray Type hoặc Level.", title=TITLE)
        return
    active = getattr(uidoc.ActiveView, "GenLevel", None)
    active_name = _name(active) if active is not None else u""
    crop_box = None
    while True:
        win = CableTrayFromCadWindow(doc, cad_items, tray_types, levels, active_name)
        win.do_scan(crop_box)
        win.ShowDialog()
        if win.action == "pick_box":
            try:
                box = uidoc.Selection.PickBox(UI.Selection.PickBoxStyle.Enclosing,
                                              u"Quét vùng CAD cần dựng máng (ESC để huỷ)")
                crop_box = (min(box.Min.X, box.Max.X), min(box.Min.Y, box.Max.Y),
                            max(box.Min.X, box.Max.X), max(box.Min.Y, box.Max.Y))
            except OperationCanceledException:
                pass
            continue
        if win.action == "build" and win.payload:
            runs, cfg = win.payload
            try:
                stats = execute(doc, runs, cfg)
                forms.alert(tcore.summary_text(stats), title=TITLE)
            except Exception as ex:
                forms.alert(u"Không dựng được máng, đã hoàn tác.\n{}".format(ex), title=TITLE)
        break
