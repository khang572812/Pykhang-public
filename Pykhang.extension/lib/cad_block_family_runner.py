# -*- coding: utf-8 -*-
"""CAD Block -> Family: place a Revit family at every chosen CAD block of a CAD Link.

Rewritten for Pykhang from the MLabs CadBlockToFamily idea:
- reads block instances (name, layer, transform) from the ImportInstance geometry,
- one family per block row (chosen in the row), rotated and mirrored like the block,
- by Level + elevation, on a picked host face (face-based families), or under the
  ceiling / floor found right above each block (host model and Revit Links),
- skips positions that already hold the same family type, so re-running is safe.
"""
from __future__ import division

import math
import os

from pyrevit import DB, UI, forms
from Autodesk.Revit.Exceptions import OperationCanceledException

import cad_block_core as core
import cad_scanner_revit as scanner
import overhead_probe
import pk_styles
import settings_manager
from unit_converter import mm_to_feet

TITLE = u"CAD Block → Family"
SETTINGS_KEY = "cad_block_family"
FAMILY_NONE = u"(chưa chọn)"
DUP_TOL_MM = 10.0
PROBE_START_MM = 10.0  # tia bắt đầu ngay trên cao độ Level
OVERHEAD_KINDS = [(overhead_probe.CEILING, u"Trần"), (overhead_probe.FLOOR, u"Mặt dưới sàn")]


def _elem_name(elem):
    try:
        return DB.Element.Name.__get__(elem) or u""
    except Exception:
        try:
            return elem.Name or u""
        except Exception:
            return u""


def _parse_float(raw, fallback):
    try:
        return float(str(raw).strip().replace(",", "."))
    except Exception:
        return fallback


# ---------------------------------------------------------------- CAD blocks

def _block_symbol_name(doc, gi):
    """Name of the block definition Revit made for this GeometryInstance ('<file>.dwg.<BLOCK>')."""
    elem = None
    try:
        elem = doc.GetElement(gi.GetSymbolGeometryId().SymbolId)  # Revit 2023+
    except Exception:
        elem = None
    if elem is None:
        try:
            elem = gi.Symbol  # older API
        except Exception:
            elem = None
    return _elem_name(elem) if elem is not None else u""


def _block_layer(doc, gi):
    layer = scanner.resolve_layer_name(doc, gi)
    if layer != "0":
        return layer
    try:
        for obj in gi.GetSymbolGeometry():
            child = scanner.resolve_layer_name(doc, obj)
            if child != "0":
                return child
    except Exception:
        pass
    return layer


def extract_blocks(doc, imp, crop_box=None):
    """Return core.group_blocks(...) rows; placement = (x, y, z, bx_x, bx_y, by_x, by_y) in feet."""
    opts = DB.Options()
    opts.ComputeReferences = False
    opts.IncludeNonVisibleObjects = False
    opts.DetailLevel = DB.ViewDetailLevel.Fine
    geom = imp.get_Geometry(opts)
    entries = []
    if geom is None:
        return []

    def _walk(geom_elem, tf, depth):
        if geom_elem is None or depth > 6:
            return
        for obj in geom_elem:
            if not isinstance(obj, DB.GeometryInstance):
                continue
            total = tf.Multiply(obj.Transform)
            name = core.clean_block_name(_block_symbol_name(doc, obj))
            if name != core.UNNAMED:
                o, bx, by = total.Origin, total.BasisX, total.BasisY
                if core.in_crop((o.X, o.Y), crop_box):
                    entries.append((name, _block_layer(doc, obj), (o.X, o.Y, o.Z, bx.X, bx.Y, by.X, by.Y)))
            _walk(obj.GetSymbolGeometry(), total, depth + 1)

    root_tf = imp.GetTotalTransform()
    for obj in geom:
        if isinstance(obj, DB.GeometryInstance):
            _walk(obj.GetSymbolGeometry(), root_tf, 0)
    return core.group_blocks(entries)


# ---------------------------------------------------------------- Revit data

def collect_family_symbols(doc):
    items = []
    for sym in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol):
        cat = sym.Category
        if cat is None or cat.CategoryType != DB.CategoryType.Model:
            continue
        items.append((u"{} : {}".format(sym.Family.Name, _elem_name(sym)), sym))
    items.sort(key=lambda pair: pair[0].lower())
    return items


def collect_levels(doc):
    lvls = list(DB.FilteredElementCollector(doc).OfClass(DB.Level))
    lvls.sort(key=lambda l: l.ProjectElevation)
    return [(_elem_name(l), l) for l in lvls]


def _existing_points(doc, sym):
    pts = []
    for inst in DB.FilteredElementCollector(doc).WherePasses(DB.FamilyInstanceFilter(doc, sym.Id)):
        loc = inst.Location
        if isinstance(loc, DB.LocationPoint):
            pts.append((loc.Point.X, loc.Point.Y))
    return pts


def _set_offset(inst, offset_ft, names):
    for name in names:
        param = inst.get_Parameter(getattr(DB.BuiltInParameter, name))
        if param is not None and not param.IsReadOnly:
            param.Set(offset_ft)
            return True
    return False


def _project_on_face(doc, face_ref, pt):
    """Drop the CAD point onto the picked planar face (non-family hosts); else leave it to Revit."""
    try:
        host = doc.GetElement(face_ref)
        if isinstance(host, DB.FamilyInstance):
            return pt
        face = host.GetGeometryObjectFromReference(face_ref)
        if isinstance(face, DB.PlanarFace):
            n = face.FaceNormal
            return pt - n.Multiply((pt - face.Origin).DotProduct(n))
        res = face.Project(pt)
        if res is not None:
            return res.XYZPoint
    except Exception:
        pass
    return pt


def _orient(doc, inst, placement, rotate):
    angle, mirrored, normal = core.plan_orientation(placement[3:5], placement[5:7])
    origin = inst.Location.Point
    if rotate and abs(angle) > 1e-6:
        axis = DB.Line.CreateBound(origin, origin + DB.XYZ.BasisZ)
        DB.ElementTransformUtils.RotateElement(doc, inst.Id, axis, angle)
    if mirrored:
        from System.Collections.Generic import List
        plane = DB.Plane.CreateByNormalAndOrigin(DB.XYZ(normal[0], normal[1], 0.0), origin)
        DB.ElementTransformUtils.MirrorElements(doc, List[DB.ElementId]([inst.Id]), plane, False)


def _is_work_plane_based(sym):
    return sym.Family.FamilyPlacementType == DB.FamilyPlacementType.WorkPlaneBased


def _place_one(doc, sym, placement, cfg, probe=None):
    x, y, z = placement[0], placement[1], placement[2]
    offset_ft = cfg["offset_ft"]
    if cfg["mode"] == "overhead":
        level = cfg["level"]
        hit = probe.hit(x, y, level.ProjectElevation + mm_to_feet(PROBE_START_MM))
        if hit is None:
            raise _NoOverhead()
        z_hit, face_ref = hit
        if not _is_work_plane_based(sym):
            # Family thường: theo Level, cao độ = mặt tìm được - khoảng hạ.
            return _place_one(doc, sym, placement, dict(
                cfg, mode="level", offset_ft=(z_hit - level.ProjectElevation) - offset_ft))
        # Face-based: gắn lên mặt tìm được; Offset from Host = khoảng hạ (mm nhập).
        cfg = dict(cfg, mode="face", face_ref=face_ref)
        z = z_hit
    if cfg["mode"] == "face":
        pt = _project_on_face(doc, cfg["face_ref"], DB.XYZ(x, y, z))
        ref_dir = DB.XYZ(placement[3], placement[4], 0.0)
        ref_dir = ref_dir.Normalize() if ref_dir.GetLength() > 1e-9 else DB.XYZ.BasisX
        inst = doc.Create.NewFamilyInstance(cfg["face_ref"], pt, ref_dir, sym)
        if abs(offset_ft) > 1e-9:
            _set_offset(inst, offset_ft, ("INSTANCE_FREE_HOST_OFFSET_PARAM",))
        doc.Regenerate()
        _orient(doc, inst, placement, rotate=False)  # reference direction already turns it
        return inst
    level = cfg["level"]
    pt = DB.XYZ(x, y, level.ProjectElevation + offset_ft)
    inst = doc.Create.NewFamilyInstance(pt, sym, level, DB.Structure.StructuralType.NonStructural)
    _set_offset(inst, offset_ft, ("INSTANCE_ELEVATION_PARAM", "INSTANCE_FREE_HOST_OFFSET_PARAM"))
    doc.Regenerate()
    _orient(doc, inst, placement, rotate=True)
    return inst


class _NoOverhead(Exception):
    pass


def place_blocks(doc, jobs, cfg):
    """jobs: [(FamilySymbol, [placement, ...])]. One transaction; returns stats."""
    stats = {"placed": 0, "skipped": 0, "failed": 0, "no_overhead": 0, "error": u""}
    tol = mm_to_feet(DUP_TOL_MM)
    probe = overhead_probe.OverheadProbe(doc, cfg["overhead_kind"]) if cfg["mode"] == "overhead" else None
    t = DB.Transaction(doc, u"Pykhang · CAD Block → Family")
    t.Start()
    try:
        for sym, placements in jobs:
            if not sym.IsActive:
                sym.Activate()
                doc.Regenerate()
            existing = _existing_points(doc, sym)
            for placement in placements:
                if core.is_duplicate(placement[:2], existing, tol):
                    stats["skipped"] += 1
                    continue
                try:
                    _place_one(doc, sym, placement, cfg, probe)
                except _NoOverhead:
                    stats["no_overhead"] += 1
                    continue
                except Exception as ex:
                    stats["failed"] += 1
                    stats["error"] = stats["error"] or u"{} : {}".format(sym.Family.Name, ex)
                    continue
                stats["placed"] += 1
                existing.append(placement[:2])
        if t.Commit() != DB.TransactionStatus.Committed:
            raise Exception(u"Revit từ chối tạo family tại bước Commit.")
        return stats
    except Exception:
        if t.HasStarted() and not t.HasEnded():
            t.RollBack()
        raise
    finally:
        if probe is not None:
            probe.dispose()


# ---------------------------------------------------------------- window

class BlockRow(object):
    def __init__(self, group, is_selected=False, family_name=FAMILY_NONE):
        self.IsSelected = bool(is_selected)
        self.BlockName = group["block"]
        self.LayerName = group["layer"]
        self.Count = len(group["placements"])
        self.FamilyName = family_name or FAMILY_NONE
        self.placements = group["placements"]


class CadBlockFamilyWindow(forms.WPFWindow):
    def __init__(self, uidoc, cad_items, symbols, levels, state):
        forms.WPFWindow.__init__(self, os.path.join(os.path.dirname(os.path.abspath(__file__)), "CadBlockFamilyWindow.xaml"))
        pk_styles.apply(self)
        self.uidoc = uidoc
        self.doc = uidoc.Document
        self.cad_items = cad_items
        self.symbols = symbols
        self.sym_by_label = dict(symbols)
        self.levels = levels
        self.state = state
        self.rows = []
        self.action = None
        self.saved = settings_manager.load_settings(SETTINGS_KEY, {
            "level": "", "offset_mm": 0.0, "mode": "level", "overhead_kind": overhead_probe.CEILING, "blocks": {},
        })

        for name, _ in cad_items:
            self.cb_cad.Items.Add(name)
        self.cb_cad.SelectedIndex = min(max(0, state.get("cad_idx", 0)), len(cad_items) - 1)

        active_lvl = u""
        try:
            if self.doc.ActiveView.GenLevel is not None:
                active_lvl = _elem_name(self.doc.ActiveView.GenLevel)
        except Exception:
            pass
        names = [n for n, _ in levels]
        for n in names:
            self.cb_level.Items.Add(n)
        want = self.saved.get("level") or active_lvl
        self.cb_level.SelectedIndex = names.index(want) if want in names else 0

        self.tb_offset.Text = "{:g}".format(_parse_float(self.saved.get("offset_mm"), 0.0))
        for _, label in OVERHEAD_KINDS:
            self.cb_overhead.Items.Add(label)
        kinds = [k for k, _ in OVERHEAD_KINDS]
        kind = self.saved.get("overhead_kind")
        self.cb_overhead.SelectedIndex = kinds.index(kind) if kind in kinds else 0
        if self.saved.get("mode") == "face":
            self.rb_face.IsChecked = True
        elif self.saved.get("mode") == "overhead":
            self.rb_overhead.IsChecked = True
        self.mode_changed(None, None)
        self.lbl_face.Text = state.get("face_label") or u"Chưa chọn mặt."
        self._add_family_column()
        self.tb_search.TextChanged += self._apply_filter
        self.do_scan()
        self.cb_cad.SelectionChanged += self._on_cad_changed

    def _on_cad_changed(self, sender, args):
        """Only the blocks of the chosen CAD file are listed (as in MLabs): rescan on change."""
        self._save_state()
        self.do_scan()

    def _add_family_column(self):
        from System import String
        from System.Collections.ObjectModel import ObservableCollection
        from System.Windows.Controls import DataGridComboBoxColumn, DataGridLength
        from System.Windows.Data import Binding, BindingMode, UpdateSourceTrigger
        col = DataGridComboBoxColumn()
        col.Header = u"Family : Type"
        col.Width = DataGridLength(230)
        col.ItemsSource = ObservableCollection[String]([FAMILY_NONE] + [n for n, _ in self.symbols])
        binding = Binding("FamilyName")
        binding.Mode = BindingMode.TwoWay
        binding.UpdateSourceTrigger = UpdateSourceTrigger.PropertyChanged
        col.SelectedItemBinding = binding
        self.dg_blocks.Columns.Add(col)

    def do_scan(self):
        cad_name, imp = self.cad_items[self.cb_cad.SelectedIndex]
        crop_box = self.state.get("crop_box")
        groups = extract_blocks(self.doc, imp, crop_box)
        memory = self.saved.get("blocks") or {}
        self.rows = []
        for g in groups:
            mem = memory.get(g["block"]) or {}
            fam = mem.get("family")
            self.rows.append(BlockRow(g, mem.get("sel", False), fam if fam in self.sym_by_label else FAMILY_NONE))
        self._apply_filter()
        self.lbl_scan_status.Text = u"{} ({}) · {} nhóm block · {} vị trí.".format(
            cad_name, u"vùng chọn" if crop_box else u"toàn bản vẽ",
            len(self.rows), sum(r.Count for r in self.rows))

    def _visible_rows(self):
        key = (self.tb_search.Text or u"").strip().lower()
        if not key:
            return list(self.rows)
        return [r for r in self.rows if key in r.BlockName.lower() or key in r.LayerName.lower()]

    def _apply_filter(self, *args):
        self.dg_blocks.ItemsSource = None
        self.dg_blocks.ItemsSource = self._visible_rows()

    def _commit_grid(self):
        try:
            self.dg_blocks.CommitEdit()
            self.dg_blocks.CommitEdit()
        except Exception:
            pass

    def _save_state(self):
        self._commit_grid()
        memory = self.saved.get("blocks") or {}
        for r in self.rows:
            memory[r.BlockName] = {"sel": bool(r.IsSelected), "family": r.FamilyName}
        lvl_idx = max(0, self.cb_level.SelectedIndex)
        settings_manager.save_settings(SETTINGS_KEY, {
            "level": self.levels[lvl_idx][0] if self.levels else u"",
            "offset_mm": _parse_float(self.tb_offset.Text, 0.0),
            "mode": self._mode(),
            "overhead_kind": self._overhead_kind(),
            "blocks": memory,
        })
        self.state["cad_idx"] = self.cb_cad.SelectedIndex

    def _mode(self):
        if self.rb_face.IsChecked:
            return "face"
        return "overhead" if self.rb_overhead.IsChecked else "level"

    def _overhead_kind(self):
        return OVERHEAD_KINDS[max(0, self.cb_overhead.SelectedIndex)][0]

    # --- events
    def header_drag(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass

    def mode_changed(self, sender, args):
        if any(getattr(self, n, None) is None for n in ("cb_level", "btn_face", "cb_overhead", "rb_overhead")):
            return
        face = bool(self.rb_face.IsChecked)
        self.cb_level.IsEnabled = not face
        self.btn_face.IsEnabled = face
        self.cb_overhead.IsEnabled = bool(self.rb_overhead.IsChecked)

    def scan_all_click(self, sender, args):
        self.state["crop_box"] = None
        self.do_scan()

    def scan_box_click(self, sender, args):
        self._save_state()
        self.action = "pick_box"
        self.Close()

    def pick_face_click(self, sender, args):
        self._save_state()
        self.action = "pick_face"
        self.Close()

    def select_all_click(self, sender, args):
        for r in self._visible_rows():
            r.IsSelected = True
        self.dg_blocks.Items.Refresh()

    def clear_all_click(self, sender, args):
        for r in self._visible_rows():
            r.IsSelected = False
        self.dg_blocks.Items.Refresh()

    def cancel_click(self, sender, args):
        self.action = None
        self.Close()

    def build_click(self, sender, args):
        self._commit_grid()
        chosen = [r for r in self.rows if r.IsSelected]
        if not chosen:
            forms.alert(u"Tick chọn ít nhất 1 block trong bảng.", title=TITLE)
            return
        jobs = {}
        for r in chosen:
            sym = self.sym_by_label.get(r.FamilyName)
            if sym is None:
                forms.alert(u"Block '{}' chưa chọn Family : Type (cột cuối của dòng).".format(r.BlockName), title=TITLE)
                return
            jobs.setdefault(sym.Id.ToString(), (sym, []))[1].extend(r.placements)
        face = bool(self.rb_face.IsChecked)
        if face and self.state.get("face_ref") is None:
            forms.alert(u"Chế độ 'Theo mặt host': bấm 'Chọn mặt...' trước.", title=TITLE)
            return
        self._save_state()
        self.build_payload = (list(jobs.values()), {
            "mode": self._mode(),
            "overhead_kind": self._overhead_kind(),
            "level": self.levels[max(0, self.cb_level.SelectedIndex)][1],
            "offset_ft": mm_to_feet(_parse_float(self.tb_offset.Text, 0.0)),
            "face_ref": self.state.get("face_ref"),
        })
        self.action = "build"
        self.Close()


def run_cad_block_to_family(uidoc):
    doc = uidoc.Document
    cad_items = scanner.collect_cad_imports(doc)
    if not cad_items:
        forms.alert(u"Không tìm thấy CAD Link / Import CAD nào.\nHãy Insert → Link CAD trước khi chạy lệnh.", title=TITLE)
        return
    symbols = collect_family_symbols(doc)
    levels = collect_levels(doc)
    if not symbols or not levels:
        forms.alert(u"Mô hình chưa có Family (model) hoặc Level.", title=TITLE)
        return

    state = {"cad_idx": 0, "crop_box": None, "face_ref": None, "face_label": u""}
    while True:
        win = CadBlockFamilyWindow(uidoc, cad_items, symbols, levels, state)
        win.ShowDialog()

        if win.action == "pick_box":
            try:
                box = uidoc.Selection.PickBox(UI.Selection.PickBoxStyle.Enclosing,
                                              u"Quét vùng chữ nhật bao các block cần đặt (ESC để hủy):")
                state["crop_box"] = (min(box.Min.X, box.Max.X), min(box.Min.Y, box.Max.Y),
                                     max(box.Min.X, box.Max.X), max(box.Min.Y, box.Max.Y))
            except OperationCanceledException:
                pass
            continue

        if win.action == "pick_face":
            try:
                ref = uidoc.Selection.PickObject(UI.Selection.ObjectType.Face, u"Chọn mặt host (trần, sàn, ...) để đặt family:")
                host = doc.GetElement(ref)
                state["face_ref"] = ref
                state["face_label"] = u"Mặt của: {} (Id {})".format(_elem_name(host), host.Id.ToString())
            except OperationCanceledException:
                pass
            except Exception as ex:
                forms.alert(u"Không chọn được mặt:\n{}".format(ex), title=TITLE)
            continue

        if win.action == "build" and getattr(win, "build_payload", None):
            jobs, cfg = win.build_payload
            try:
                stats = place_blocks(doc, jobs, cfg)
            except Exception as ex:
                forms.alert(u"Lỗi khi đặt family:\n{}".format(ex), title=TITLE)
                break
            msg = u"Đã đặt {} family.".format(stats["placed"])
            if stats["skipped"]:
                msg += u"\nBỏ qua {} vị trí đã có cùng family.".format(stats["skipped"])
            if stats["no_overhead"]:
                msg += u"\nBỏ qua {} vị trí không thấy trần/sàn phía trên (trong 10 m, theo view 3D dò).".format(
                    stats["no_overhead"])
            if stats["failed"]:
                msg += u"\nKhông đặt được {} vị trí (family cần host? sai chế độ đặt?).\nLỗi đầu tiên: {}".format(
                    stats["failed"], stats["error"])
            forms.alert(msg, title=TITLE)
        break
