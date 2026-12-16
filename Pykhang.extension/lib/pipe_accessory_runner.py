# -*- coding: utf-8 -*-
"""Runner & WPF UI for Van & phụ kiện (Flange - Valve/Accessory - Flange).

Compatible with IronPython 2.7 inside pyRevit.
"""
import math
import os

import System
from pyrevit import revit, DB, UI, forms
from Autodesk.Revit.DB.Plumbing import Pipe, PlumbingUtils
from Autodesk.Revit.DB.Structure import StructuralType
from Autodesk.Revit.Exceptions import OperationCanceledException

import branch_runner
import conn_utils
import mep_tools_core
import pk_styles
import settings_manager
from pick_loop import run_until_cancel
from unit_converter import feet_to_mm, mm_to_feet


SETTINGS_KEY = "pipe_accessory"
NO_FLANGE_LABEL = u"<Không dùng bích (chỉ chèn thiết bị)>"
PRESET_NONE_LABEL = u"<Chọn cụm mẫu>"
DEV_GUESS_KEYS = ("van", "valve", "y loc", "strainer")
FLANGE_GUESS_KEYS = ("mat bich", "bich", "flange")
MIN_END_STUB_MM = 10.0
END_SNAP_MM = 50.0
SIZE_TOL_MM = 0.5
JOIN_TOL_MM = 1.0


def _family_part_type_name(fam):
    param = fam.get_Parameter(DB.BuiltInParameter.FAMILY_CONTENT_PART_TYPE)
    if param is None or not param.HasValue:
        return ""
    try:
        return System.Enum.ToObject(DB.PartType, param.AsInteger()).ToString()
    except Exception:
        return ""


def collect_pipe_accessory_families(doc):
    """Return sorted (display_name, Family) for Pipe Accessory and inline Pipe Fitting families.

    Elbows, tees, caps, transitions... are left out: they cannot sit inline on a straight pipe.
    """
    acc_cat = int(DB.BuiltInCategory.OST_PipeAccessory)
    fit_cat = int(DB.BuiltInCategory.OST_PipeFitting)
    items = []
    for fam in DB.FilteredElementCollector(doc).OfClass(DB.Family):
        cat = getattr(fam, "FamilyCategory", None)
        if cat is None:
            continue
        cid = conn_utils.get_id_val(cat.Id)
        if cid == acc_cat:
            tag = u"  ·  phụ kiện"
        elif cid == fit_cat:
            if not mep_tools_core.is_inline_part_type(_family_part_type_name(fam)):
                continue
            tag = u"  ·  nối ống"
        else:
            continue
        sym_ids = fam.GetFamilySymbolIds()
        if not sym_ids or sym_ids.Count == 0:
            continue
        items.append((u"{}{}".format(fam.Name, tag), fam))

    items.sort(key=lambda pair: mep_tools_core.strip_vi_accents(pair[0]))
    return items


def _find_best_symbol(doc, fam, dia_mm):
    symbols = []
    for sid in fam.GetFamilySymbolIds():
        sym = doc.GetElement(sid)
        if not isinstance(sym, DB.FamilySymbol):
            continue
        dbl_params = []
        for param in sym.Parameters:
            if param is None or param.StorageType != DB.StorageType.Double:
                continue
            defn = param.Definition
            if defn is not None:
                dbl_params.append((defn.Name, param.AsDouble()))
        # sym.Name raises AttributeError in pyRevit IronPython; read via Element.Name.
        size_mm = mep_tools_core.parse_symbol_size_mm(DB.Element.Name.GetValue(sym), dbl_params)
        symbols.append((sym, size_mm))
    return mep_tools_core.pick_best_symbol(symbols, dia_mm)


def _port_dias_mm(fi):
    dias = []
    for conn in conn_utils.get_all_connectors(fi, ends_only=True, open_only=False):
        try:
            dias.append(feet_to_mm(conn_utils.get_connector_diameter(conn)))
        except ValueError:
            pass
    return dias


def _size_ok(fi, dia_mm):
    dias = _port_dias_mm(fi)
    return bool(dias) and all(abs(d - dia_mm) <= SIZE_TOL_MM for d in dias)


def _fit_instance_size(doc, fi, dia_ft):
    """Try writable size parameters (best name first) until the ports match dia_ft.

    A parameter that does not bring the ports to size is restored, so an unrelated
    length is never left changed.
    """
    if fi is None or dia_ft <= 0.0:
        return
    dia_mm = feet_to_mm(dia_ft)
    if _size_ok(fi, dia_mm):
        return
    params = [
        p for p in fi.Parameters
        if p is not None and not p.IsReadOnly and p.StorageType == DB.StorageType.Double
        and p.Definition is not None
    ]
    for idx, factor in mep_tools_core.rank_size_param_names([p.Definition.Name for p in params]):
        param = params[idx]
        old_val = param.AsDouble()
        try:
            param.Set(dia_ft * factor)
            doc.Regenerate()
        except Exception:
            continue
        if _size_ok(fi, dia_mm):
            return
        try:
            param.Set(old_val)
            doc.Regenerate()
        except Exception:
            pass


def _read_two_end_geometry(fi):
    conns = conn_utils.get_all_connectors(fi, ends_only=True, open_only=False)
    if len(conns) != 2:
        raise ValueError(
            u"Family '{}' có {} đầu nối (cần đúng 2 đầu nối thẳng hàng để chèn vào tuyến ống).".format(
                fi.Symbol.Family.Name, len(conns)
            )
        )
    p0 = conns[0].Origin
    p1 = conns[1].Origin
    length = p0.DistanceTo(p1)
    if length < 1e-6:
        raise ValueError(u"Khoảng cách giữa 2 đầu nối của '{}' gần bằng 0.".format(fi.Symbol.Family.Name))
    return {
        "fi": fi,
        "len": length,
        "mid": (p0 + p1) * 0.5,
        "dir": (p1 - p0).Normalize(),
    }


def _drop_piece(doc, sym, pos_xyz, dia_ft, level_id=None):
    if not sym.IsActive:
        sym.Activate()
        doc.Regenerate()
    # Level-based accessories get Level only at creation (the parameter is read-only afterwards).
    # The Level overload may offset Z (LESSONS.md); _aim_piece re-centres every piece on its
    # connectors, so the final position does not depend on where it was dropped.
    level = doc.GetElement(level_id) if level_id is not None else None
    if isinstance(level, DB.Level):
        fi = doc.Create.NewFamilyInstance(pos_xyz, sym, level, StructuralType.NonStructural)
    else:
        fi = doc.Create.NewFamilyInstance(pos_xyz, sym, StructuralType.NonStructural)
    _fit_instance_size(doc, fi, dia_ft)
    doc.Regenerate()
    return _read_two_end_geometry(fi)


def _require_inline(piece):
    """Reject families whose two ports are not coaxial and facing away (elbow, offset...)."""
    fi = piece["fi"]
    conns = conn_utils.get_all_connectors(fi, ends_only=True, open_only=False)
    if any(c.Shape != DB.ConnectorProfileType.Round for c in conns) or not conn_utils.is_collinear_connectors(conns[0], conns[1]):
        raise ValueError(
            u"Family '{}' có 2 đầu nối không thẳng hàng hoặc không phải ống tròn (co, offset...), "
            u"không chèn thẳng vào ống được.".format(fi.Symbol.Family.Name)
        )
    return piece


def _aim_piece(doc, piece, want_dir, center_pt, spin_rad, pipe_dir):
    curr_dir = piece["dir"]
    dot = max(-1.0, min(1.0, curr_dir.DotProduct(want_dir)))
    if dot < 0.999999999:
        if dot <= -0.999999999:
            axis_dir = conn_utils.any_perpendicular(curr_dir)
            angle = math.pi
        else:
            axis_dir = curr_dir.CrossProduct(want_dir).Normalize()
            angle = math.acos(dot)
        rot_line = DB.Line.CreateUnbound(piece["mid"], axis_dir)
        DB.ElementTransformUtils.RotateElement(doc, piece["fi"].Id, rot_line, angle)
        doc.Regenerate()
        piece = _read_two_end_geometry(piece["fi"])

    if abs(spin_rad) > 1e-6:
        spin_line = DB.Line.CreateUnbound(piece["mid"], pipe_dir)
        DB.ElementTransformUtils.RotateElement(doc, piece["fi"].Id, spin_line, spin_rad)
        doc.Regenerate()
        piece = _read_two_end_geometry(piece["fi"])

    delta = center_pt - piece["mid"]
    if delta.GetLength() > 1e-6:
        DB.ElementTransformUtils.MoveElement(doc, piece["fi"].Id, delta)
        doc.Regenerate()
        piece = _read_two_end_geometry(piece["fi"])
    return piece


def _has_endpoint(pipe, pt_xyz, tol_ft):
    curve = pipe.Location.Curve
    return curve.GetEndPoint(0).DistanceTo(pt_xyz) < tol_ft or curve.GetEndPoint(1).DistanceTo(pt_xyz) < tol_ft


def _is_point_on_pipe_interior(pipe, pt_xyz, tol_ft):
    curve = pipe.Location.Curve
    p0 = curve.GetEndPoint(0)
    p1 = curve.GetEndPoint(1)
    seg_len = p0.DistanceTo(p1)
    if seg_len < 1e-9:
        return False
    u = (p1 - p0) / seg_len
    proj_dist = (pt_xyz - p0).DotProduct(u)
    if proj_dist < 1e-5 or proj_dist > seg_len - 1e-5:
        return False
    return (pt_xyz - (p0 + u * proj_dist)).GetLength() < tol_ft


def _split_pipe_remove_gap(doc, pipe, q1, q2):
    id1 = PlumbingUtils.BreakCurve(doc, pipe.Id, q1)
    doc.Regenerate()
    segments = [pipe]
    p_split1 = doc.GetElement(id1)
    if isinstance(p_split1, Pipe):
        segments.append(p_split1)

    target_seg = None
    pt_tol = mm_to_feet(0.5)
    for seg in segments:
        if _is_point_on_pipe_interior(seg, q2, pt_tol):
            target_seg = seg
            break
    if target_seg is None:
        raise ValueError(u"Không tìm thấy đoạn ống tại vết cắt thứ hai.")

    id2 = PlumbingUtils.BreakCurve(doc, target_seg.Id, q2)
    doc.Regenerate()
    p_split2 = doc.GetElement(id2)
    if isinstance(p_split2, Pipe) and conn_utils.get_id_val(p_split2.Id) not in [conn_utils.get_id_val(s.Id) for s in segments]:
        segments.append(p_split2)

    left_pipe = None
    mid_pipe = None
    right_pipe = None
    for seg in segments:
        has_q1 = _has_endpoint(seg, q1, pt_tol)
        has_q2 = _has_endpoint(seg, q2, pt_tol)
        if has_q1 and has_q2:
            mid_pipe = seg
        elif has_q1:
            left_pipe = seg
        elif has_q2:
            right_pipe = seg

    if mid_pipe is None or left_pipe is None or right_pipe is None:
        raise ValueError(u"Cắt ống không tách đủ 3 đoạn; hãy bấm vào khoảng giữa thân ống thẳng.")

    doc.Delete(mid_pipe.Id)
    doc.Regenerate()
    return left_pipe, right_pipe


def _end_neighbor(pipe, end_pt, tol_ft):
    """Element physically connected to the pipe end at end_pt, or None when that end is open."""
    conn = conn_utils.find_nearest_connector(pipe, end_pt, open_only=False)
    if conn is None or conn.Origin.DistanceTo(end_pt) > tol_ft or not conn.IsConnected:
        return None
    end_mask = int(DB.ConnectorType.End) | int(DB.ConnectorType.Physical)
    for ref in conn.AllRefs:
        owner = ref.Owner
        if owner is None or owner.Id == pipe.Id or isinstance(owner, DB.InsulationLiningBase):
            continue
        if int(ref.ConnectorType) & end_mask:
            return owner
    return None


def _trim_pipe_end(doc, pipe, end_pt, cut_pt):
    """Remove the pipe piece between end_pt and cut_pt; return (end neighbor, kept pipe)."""
    pt_tol = mm_to_feet(0.5)
    neighbor = _end_neighbor(pipe, end_pt, pt_tol)
    new_id = PlumbingUtils.BreakCurve(doc, pipe.Id, cut_pt)
    doc.Regenerate()
    segments = [pipe]
    new_seg = doc.GetElement(new_id)
    if isinstance(new_seg, Pipe):
        segments.append(new_seg)
    drop = [s for s in segments if _has_endpoint(s, end_pt, pt_tol)]
    keep = [s for s in segments if not _has_endpoint(s, end_pt, pt_tol) and _has_endpoint(s, cut_pt, pt_tol)]
    if len(drop) != 1 or len(keep) != 1:
        raise ValueError(u"Cắt ống sát đầu không tách được đúng 2 đoạn.")
    doc.Delete(drop[0].Id)
    doc.Regenerate()
    return neighbor, keep[0]


def _join(doc, elem_a, elem_b, at_pt, allow_transition=False):
    """Connect the open ports of two elements that meet at at_pt; True only when really connected.

    With allow_transition, ports of different size get a reducer from the pipe type's routing
    preferences (Revit trims the pipe by the reducer length) instead of a direct size-mismatch join.
    """
    tol = mm_to_feet(JOIN_TOL_MM)
    ca = conn_utils.find_nearest_connector(elem_a, at_pt, open_only=True)
    cb = conn_utils.find_nearest_connector(elem_b, at_pt, open_only=True)
    if ca is None or cb is None or ca.Origin.DistanceTo(at_pt) > tol or cb.Origin.DistanceTo(at_pt) > tol:
        return False
    if allow_transition and abs(ca.Radius - cb.Radius) * 2.0 > mm_to_feet(SIZE_TOL_MM):
        if not isinstance(ca.Owner, DB.MEPCurve):
            ca, cb = cb, ca  # NewTransitionFitting needs the pipe's connector first
        try:
            fitting = doc.Create.NewTransitionFitting(ca, cb)
        except Exception:
            return False
        doc.Regenerate()
        return fitting is not None and ca.IsConnected and cb.IsConnected
    ca.ConnectTo(cb)
    doc.Regenerate()
    return ca.IsConnectedTo(cb)


def insert_valve_assembly(doc, pipe, pick_pt, dev_fam, flg_fam=None,
                          mirror_flange2=True, flip_device=False, spin_deg=0.0):
    """Insert [Flange1 - Device - Flange2] (or [Device] if flg_fam is None) into straight Pipe.

    Runs inside caller's Transaction/TransactionGroup.
    Returns dict of created ElementIds on success.
    """
    if not isinstance(pipe, Pipe):
        raise ValueError(u"Đối tượng chọn không phải ống nước (Pipe).")
    curve = getattr(pipe.Location, "Curve", None)
    if not isinstance(curve, DB.Line):
        raise ValueError(u"Chỉ hỗ trợ chèn vào ống thẳng.")

    p0 = curve.GetEndPoint(0)
    p1 = curve.GetEndPoint(1)
    pipe_len = p0.DistanceTo(p1)
    if pipe_len < 1e-6:
        raise ValueError(u"Đoạn ống có chiều dài bằng 0.")
    pipe_dir = (p1 - p0) / pipe_len

    dia_ft = conn_utils.get_diameter(pipe)
    dia_mm = feet_to_mm(dia_ft)
    level_id = getattr(getattr(pipe, "ReferenceLevel", None), "Id", None)
    dev_sym = _find_best_symbol(doc, dev_fam, dia_mm)

    proj = curve.Project(pick_pt) if pick_pt is not None else None
    snap_pt = proj.XYZPoint if proj is not None else (p0 + p1) * 0.5
    click_dist = (snap_pt - p0).DotProduct(pipe_dir)
    offset_probe = conn_utils.any_perpendicular(pipe_dir)

    # Steel-pipe practice: flanges match the valve DN; when the valve cannot match the pipe DN,
    # reducers go outside the flanges on both ends (reducer - flange - valve - flange - reducer).
    dev = _require_inline(_drop_piece(doc, dev_sym, snap_pt, dia_ft, level_id))
    dev_dias = _port_dias_mm(dev["fi"])
    dev_dia_mm = max(dev_dias) if dev_dias else dia_mm
    if flg_fam is not None:
        flg_sym = _find_best_symbol(doc, flg_fam, dev_dia_mm)
        f1 = _require_inline(_drop_piece(doc, flg_sym, snap_pt + offset_probe, mm_to_feet(dev_dia_mm), level_id))
        f2 = _require_inline(_drop_piece(doc, flg_sym, snap_pt + offset_probe * 2.0, mm_to_feet(dev_dia_mm), level_id))
        total_len = f1["len"] + dev["len"] + f2["len"]
        pieces = [("flange1", f1), ("device", dev), ("flange2", f2)]
    else:
        total_len = dev["len"]
        pieces = [("device", dev)]

    q1_dist, q2_dist, mode = mep_tools_core.plan_assembly_station(
        pipe_len, click_dist, total_len, mm_to_feet(MIN_END_STUB_MM), mm_to_feet(END_SNAP_MM)
    )
    q1 = p0 + pipe_dir * q1_dist
    q2 = p0 + pipe_dir * q2_dist

    # left/right may be the fitting/equipment at a pipe end (flush modes) or None for an open end.
    if mode == "start":
        left_pipe, right_pipe = _trim_pipe_end(doc, pipe, p0, q2)
    elif mode == "end":
        right_pipe, left_pipe = _trim_pipe_end(doc, pipe, p1, q1)
    else:
        left_pipe, right_pipe = _split_pipe_remove_gap(doc, pipe, q1, q2)

    spin_rad = math.radians(spin_deg or 0.0)
    dev_dir = (-pipe_dir) if flip_device else pipe_dir
    f2_dir = (-pipe_dir) if mirror_flange2 else pipe_dir

    cursor = q1
    ordered_elems = []
    junction_pts = [q1]
    for kind, pc in pieces:
        center = cursor + pipe_dir * (pc["len"] * 0.5)
        if kind == "flange1":
            want = pipe_dir
            ang = 0.0
        elif kind == "device":
            want = dev_dir
            ang = spin_rad
        else:
            want = f2_dir
            ang = 0.0
        aligned = _aim_piece(doc, pc, want, center, ang, pipe_dir)
        ordered_elems.append(aligned["fi"])
        cursor = cursor + pipe_dir * aligned["len"]
        junction_pts.append(cursor)

    chain = [left_pipe] + ordered_elems + [right_pipe]
    last = len(chain) - 2
    failed = 0
    for idx in range(len(chain) - 1):
        if chain[idx] is None or chain[idx + 1] is None:
            continue
        # Only the two outer joins (pipe/fitting <-> assembly) may take a reducer.
        if not _join(doc, chain[idx], chain[idx + 1], junction_pts[idx], allow_transition=idx in (0, last)):
            failed += 1
    if failed:
        raise ValueError(
            u"Không nối kín được {} mối nối của cụm, đã hủy thao tác. Kiểm tra connector của family; "
            u"nếu van khác cỡ ống thì cần đoạn ống đủ dài hai bên để Revit thêm côn thu "
            u"(theo Routing Preferences của loại ống).".format(failed)
        )

    size_warnings = []
    for el in ordered_elems:
        if not _size_ok(el, dev_dia_mm):
            dias = u", ".join(u"{:.0f}".format(d) for d in _port_dias_mm(el))
            size_warnings.append(u"{} : {} mm (van {:.0f} mm)".format(el.Symbol.Family.Name, dias, dev_dia_mm))

    return {
        "mode": mode,
        "inserted_ids": [el.Id for el in ordered_elems],
        "size_warnings": size_warnings,
        "reduced": abs(dev_dia_mm - dia_mm) > SIZE_TOL_MM,
        "dev_dia_mm": dev_dia_mm,
        "pipe_dia_mm": dia_mm,
    }


def execute_pipe_accessory_insert(doc, pipe, pick_pt, opts):
    """TransactionGroup + Commit wrapper for inserting valve assembly."""
    tg = DB.TransactionGroup(doc, "[PL] Van & phu kien")
    tg.Start()
    t = DB.Transaction(doc, "Van & phu kien")
    fail_opt = t.GetFailureHandlingOptions()
    fail_opt.SetFailuresPreprocessor(branch_runner.WarningSwallower())
    t.SetFailureHandlingOptions(fail_opt)
    t.Start()
    try:
        res = insert_valve_assembly(
            doc,
            pipe,
            pick_pt,
            opts["device_fam"],
            flg_fam=opts.get("flange_fam"),
            mirror_flange2=opts.get("mirror_flange2", True),
            flip_device=opts.get("flip_device", False),
            spin_deg=opts.get("spin_deg", 0.0),
        )
        if t.Commit() != DB.TransactionStatus.Committed:
            raise Exception(u"Revit từ chối chèn cụm van/phụ kiện tại Commit.")
        tg.Assimilate()
        return res
    except Exception:
        if t.HasStarted():
            t.RollBack()
        if tg.HasStarted():
            tg.RollBack()
        raise


class PipeAccessoryWindow(forms.WPFWindow):
    def __init__(self, fam_items):
        xaml_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "PipeAccessoryWindow.xaml")
        forms.WPFWindow.__init__(self, xaml_path)
        pk_styles.apply(self)

        self.all_items = fam_items
        self.dev_items = []
        self.flg_items = []
        self.result = None

        saved = settings_manager.load_settings(SETTINGS_KEY, {
            "device": "",
            "flange": "",
            "mirror_flange2": True,
            "flip_device": False,
            "spin_deg": 0.0,
            "presets": [],
        })
        self.saved = saved
        self.presets = [p for p in (saved.get("presets") or []) if isinstance(p, dict) and p.get("name")]

        self.tb_filter_dev.TextChanged += self._on_dev_filter
        self.tb_filter_flg.TextChanged += self._on_flg_filter

        self._refill_combo(self.cb_device, self.dev_items, self.tb_filter_dev.Text, include_none=False)
        self._refill_combo(self.cb_flange, self.flg_items, self.tb_filter_flg.Text, include_none=True)
        self._apply_values(saved, guess=True)

        self._refill_presets()
        self.cb_preset.SelectionChanged += self._on_preset_selected

    def _apply_values(self, values, guess=False):
        """Fill device/flange/orientation/spin from a saved dict (settings or preset)."""
        self.ck_mirror_flange.IsChecked = bool(values.get("mirror_flange2", True))
        self.ck_flip_device.IsChecked = bool(values.get("flip_device", False))
        self.tb_spin_deg.Text = str(values.get("spin_deg", 0.0))
        for combo, store, key, keys in (
            (self.cb_device, self.dev_items, "device", DEV_GUESS_KEYS),
            (self.cb_flange, self.flg_items, "flange", FLANGE_GUESS_KEYS),
        ):
            names = [n for n, _ in store]
            idx = mep_tools_core.pick_preferred_index(names, values.get(key, ""), keys if guess else ())
            if guess or (idx >= 0 and names[idx] == values.get(key, "")):
                if idx >= 0:
                    combo.SelectedIndex = idx

    def _current_values(self):
        def _name(combo, store, fallback):
            if 0 <= combo.SelectedIndex < len(store):
                return store[combo.SelectedIndex][0]
            return fallback
        return {
            "device": _name(self.cb_device, self.dev_items, ""),
            "flange": _name(self.cb_flange, self.flg_items, NO_FLANGE_LABEL),
            "mirror_flange2": bool(self.ck_mirror_flange.IsChecked),
            "flip_device": bool(self.ck_flip_device.IsChecked),
            "spin_deg": self._read_spin(),
        }

    def _read_spin(self):
        raw_spin = (self.tb_spin_deg.Text or "0").replace(",", ".").strip()
        spin_deg = float(raw_spin) if raw_spin else 0.0
        if spin_deg != spin_deg or spin_deg in (float("inf"), float("-inf")):
            raise ValueError()
        return spin_deg

    def _persist(self, values):
        data = dict(values)
        data["presets"] = self.presets
        settings_manager.save_settings(SETTINGS_KEY, data)
        self.saved = data

    def _refill_presets(self, select_name=None):
        self.cb_preset.Items.Clear()
        self.cb_preset.Items.Add(PRESET_NONE_LABEL)
        sel = 0
        for idx, preset in enumerate(self.presets):
            self.cb_preset.Items.Add(preset["name"])
            if select_name and preset["name"] == select_name:
                sel = idx + 1
        self.cb_preset.SelectedIndex = sel

    def _on_preset_selected(self, sender, args):
        idx = self.cb_preset.SelectedIndex - 1
        if not 0 <= idx < len(self.presets):
            return
        preset = self.presets[idx]
        self.tb_filter_dev.Text = ""
        self.tb_filter_flg.Text = ""
        self._apply_values(preset)
        missing = [preset.get(k) for k, store in (("device", self.dev_items), ("flange", self.flg_items))
                   if preset.get(k) and preset.get(k) not in [n for n, _ in store]]
        if missing:
            forms.alert(u"Model chưa có family của cụm mẫu:\n{}".format(u"\n".join(missing)), title=u"Van & phụ kiện")

    def save_preset_click(self, sender, args):
        try:
            values = self._current_values()
        except Exception:
            forms.alert(u"Góc xoay quanh trục phải là số độ hợp lệ (ví dụ 0, 45, 90).", title=u"Van & phụ kiện")
            return
        if not values["device"]:
            forms.alert(u"Vui lòng chọn family thiết bị trước khi lưu cụm.", title=u"Van & phụ kiện")
            return
        idx = self.cb_preset.SelectedIndex - 1
        default = self.presets[idx]["name"] if 0 <= idx < len(self.presets) else values["device"].split(u"  ·  ")[0]
        name = forms.ask_for_string(default=default, prompt=u"Tên cụm mẫu:", title=u"Van & phụ kiện")
        name = (name or u"").strip()
        if not name:
            return
        preset = dict(values)
        preset["name"] = name
        self.presets = [p for p in self.presets if p["name"] != name] + [preset]
        self._persist(values)
        self._refill_presets(select_name=name)

    def delete_preset_click(self, sender, args):
        idx = self.cb_preset.SelectedIndex - 1
        if not 0 <= idx < len(self.presets):
            return
        del self.presets[idx]
        self._persist(dict((k, v) for k, v in self.saved.items() if k != "presets"))
        self._refill_presets()

    def _refill_combo(self, combo, store, filter_text, include_none):
        prev_fam = None
        if 0 <= combo.SelectedIndex < len(store):
            prev_fam = store[combo.SelectedIndex][1]

        del store[:]
        combo.Items.Clear()
        norm_filter = mep_tools_core.strip_vi_accents(filter_text)

        if include_none:
            store.append((NO_FLANGE_LABEL, None))
            combo.Items.Add(NO_FLANGE_LABEL)

        for name, fam in self.all_items:
            if not norm_filter or norm_filter in mep_tools_core.strip_vi_accents(name):
                store.append((name, fam))
                combo.Items.Add(name)

        if combo.Items.Count == 0:
            return
        sel = 0
        if prev_fam is not None:
            prev_id = conn_utils.get_id_val(prev_fam.Id)
            for idx, (_, fam) in enumerate(store):
                if fam is not None and conn_utils.get_id_val(fam.Id) == prev_id:
                    sel = idx
                    break
        combo.SelectedIndex = sel

    def _on_dev_filter(self, sender, args):
        self._refill_combo(self.cb_device, self.dev_items, self.tb_filter_dev.Text, include_none=False)

    def _on_flg_filter(self, sender, args):
        self._refill_combo(self.cb_flange, self.flg_items, self.tb_filter_flg.Text, include_none=True)

    def header_drag(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass

    def preset_spin_click(self, sender, args):
        raw = sender.Content if sender is not None and sender.Content is not None else u"0"
        text = raw.replace(u"°", u"").strip()
        self.tb_spin_deg.Text = text

    def cancel_click(self, sender, args):
        self.result = None
        self.Close()

    def run_click(self, sender, args):
        if self.cb_device.SelectedIndex < 0 or self.cb_device.SelectedIndex >= len(self.dev_items):
            forms.alert(u"Vui lòng chọn family thiết bị.", title=u"Van & phụ kiện")
            return
        dev_fam = self.dev_items[self.cb_device.SelectedIndex][1]
        flg_fam = None
        if 0 <= self.cb_flange.SelectedIndex < len(self.flg_items):
            flg_fam = self.flg_items[self.cb_flange.SelectedIndex][1]

        try:
            values = self._current_values()
        except Exception:
            forms.alert(u"Góc xoay quanh trục phải là số độ hợp lệ (ví dụ 0, 45, 90).", title=u"Van & phụ kiện")
            return

        self.result = {
            "device_fam": dev_fam,
            "flange_fam": flg_fam,
            "mirror_flange2": values["mirror_flange2"],
            "flip_device": values["flip_device"],
            "spin_deg": values["spin_deg"],
        }
        self._persist(values)
        self.Close()


def run_pipe_accessory(uidoc):
    """Open WPF picker then insert [Flange - Valve/Accessory - Flange] on clicked straight Pipes."""
    doc = uidoc.Document
    title = u"Van & phụ kiện"
    fam_items = collect_pipe_accessory_families(doc)
    if not fam_items:
        forms.alert(
            u"Model chưa có family Pipe Accessory hoặc Pipe Fitting nào.\nHãy Load Family trước khi chạy lệnh.",
            title=title,
        )
        return

    win = PipeAccessoryWindow(fam_items)
    win.ShowDialog()
    if win.result is None:
        return

    opts = win.result

    def _pick():
        ref = uidoc.Selection.PickObject(
            UI.Selection.ObjectType.PointOnElement,
            branch_runner.PipeSelectionFilter(),
            u"Van & phụ kiện · Click vào vị trí cần đặt trên ống thẳng (ESC để hoàn tất):"
        )
        return doc.GetElement(ref.ElementId), ref.GlobalPoint

    def _handle(picked):
        pipe, pt = picked
        try:
            res = execute_pipe_accessory_insert(doc, pipe, pt, opts)
        except Exception as ex:
            forms.alert(u"{}".format(ex), title=title)
            return
        notes = []
        if res["reduced"]:
            notes.append(
                u"Family thiết bị không có cỡ DN{:.0f} của ống, van đặt cỡ {:.0f} mm và đã thêm côn thu ở hai đầu."
                .format(res["pipe_dia_mm"], res["dev_dia_mm"])
            )
        if res["size_warnings"]:
            notes.append(u"Bích không khớp cỡ van:\n" + u"\n".join(res["size_warnings"]))
        if notes:
            forms.alert(u"\n\n".join(notes) + u"\n\nCtrl+Z để hủy nếu không đúng ý.", title=title)

    run_until_cancel(_pick, _handle, OperationCanceledException)
