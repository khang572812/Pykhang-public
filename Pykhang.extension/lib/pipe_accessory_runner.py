# -*- coding: utf-8 -*-
"""Runner & WPF UI for VieBIM Van & phụ kiện (Flange - Valve/Accessory - Flange).

Compatible with IronPython 2.7 inside pyRevit.
"""
import math
import os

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
DEV_GUESS_KEYS = ("van", "valve", "y loc", "strainer", "dong ho")
FLANGE_GUESS_KEYS = ("mat bich", "bich", "flange")
MIN_END_STUB_MM = 10.0


def collect_pipe_accessory_families(doc):
    """Return sorted list of (display_name, Family) for Pipe Accessory & Pipe Fitting families."""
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
        size_mm = mep_tools_core.parse_symbol_size_mm(sym.Name, dbl_params)
        symbols.append((sym, size_mm))
    return mep_tools_core.pick_best_symbol(symbols, dia_mm)


def _set_instance_diameter(fi, dia_ft):
    if fi is None or dia_ft <= 0.0:
        return
    keys = ("nominal diameter", "duong kinh danh nghia", "duong kinh", "diameter")
    for key in keys:
        for param in fi.Parameters:
            if param is None or param.IsReadOnly or param.StorageType != DB.StorageType.Double:
                continue
            defn = param.Definition
            if defn is None:
                continue
            if key in mep_tools_core.strip_vi_accents(defn.Name):
                try:
                    param.Set(dia_ft)
                    return
                except Exception:
                    return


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


def _drop_piece(doc, sym, pos_xyz, dia_ft):
    if not sym.IsActive:
        sym.Activate()
        doc.Regenerate()
    # Ưu tiên overload không Level theo LESSONS.md; mọi sai khác vị trí sẽ được dịch chuẩn theo Connector
    fi = doc.Create.NewFamilyInstance(pos_xyz, sym, StructuralType.NonStructural)
    _set_instance_diameter(fi, dia_ft)
    doc.Regenerate()
    return _read_two_end_geometry(fi)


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


def _connect_nearest_ports(doc, elem_a, elem_b, at_pt):
    ca = branch_runner.get_open_c_nearest(elem_a, at_pt)
    cb = branch_runner.get_open_c_nearest(elem_b, at_pt)
    if ca is None or cb is None:
        return False
    if not ca.IsConnectedTo(cb):
        ca.ConnectTo(cb)
        doc.Regenerate()
    return True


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
    dev_sym = _find_best_symbol(doc, dev_fam, dia_mm)
    flg_sym = _find_best_symbol(doc, flg_fam, dia_mm) if flg_fam is not None else None

    proj = curve.Project(pick_pt) if pick_pt is not None else None
    snap_pt = proj.XYZPoint if proj is not None else (p0 + p1) * 0.5
    click_dist = (snap_pt - p0).DotProduct(pipe_dir)
    offset_probe = conn_utils.any_perpendicular(pipe_dir)

    pieces = []
    if flg_sym is not None:
        f1 = _drop_piece(doc, flg_sym, snap_pt, dia_ft)
        dev = _drop_piece(doc, dev_sym, snap_pt + offset_probe, dia_ft)
        f2 = _drop_piece(doc, flg_sym, snap_pt + offset_probe * 2.0, dia_ft)
        total_len = f1["len"] + dev["len"] + f2["len"]
        pieces = [("flange1", f1), ("device", dev), ("flange2", f2)]
    else:
        dev = _drop_piece(doc, dev_sym, snap_pt, dia_ft)
        total_len = dev["len"]
        pieces = [("device", dev)]

    q1_dist, q2_dist, _ = mep_tools_core.compute_assembly_cuts(
        pipe_len, click_dist, total_len, mm_to_feet(MIN_END_STUB_MM)
    )
    q1 = p0 + pipe_dir * q1_dist
    q2 = p0 + pipe_dir * q2_dist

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
    for idx in range(len(chain) - 1):
        _connect_nearest_ports(doc, chain[idx], chain[idx + 1], junction_pts[idx])

    return {
        "left_id": left_pipe.Id,
        "right_id": right_pipe.Id,
        "inserted_ids": [el.Id for el in ordered_elems],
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
        })

        self.ck_mirror_flange.IsChecked = bool(saved.get("mirror_flange2", True))
        self.ck_flip_device.IsChecked = bool(saved.get("flip_device", False))
        self.tb_spin_deg.Text = str(saved.get("spin_deg", 0.0))

        self.tb_filter_dev.TextChanged += self._on_dev_filter
        self.tb_filter_flg.TextChanged += self._on_flg_filter

        self._refill_combo(self.cb_device, self.dev_items, self.tb_filter_dev.Text, include_none=False)
        self._refill_combo(self.cb_flange, self.flg_items, self.tb_filter_flg.Text, include_none=True)

        dev_names = [n for n, _ in self.dev_items]
        dev_idx = mep_tools_core.pick_preferred_index(dev_names, saved.get("device", ""), DEV_GUESS_KEYS)
        if dev_idx >= 0:
            self.cb_device.SelectedIndex = dev_idx

        flg_names = [n for n, _ in self.flg_items]
        flg_idx = mep_tools_core.pick_preferred_index(flg_names, saved.get("flange", ""), FLANGE_GUESS_KEYS)
        if flg_idx >= 0:
            self.cb_flange.SelectedIndex = flg_idx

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
        dev_name, dev_fam = self.dev_items[self.cb_device.SelectedIndex]

        flg_name = NO_FLANGE_LABEL
        flg_fam = None
        if 0 <= self.cb_flange.SelectedIndex < len(self.flg_items):
            flg_name, flg_fam = self.flg_items[self.cb_flange.SelectedIndex]

        try:
            raw_spin = (self.tb_spin_deg.Text or "0").replace(",", ".").strip()
            spin_deg = float(raw_spin) if raw_spin else 0.0
            if spin_deg != spin_deg or spin_deg in (float("inf"), float("-inf")):
                raise ValueError()
        except Exception:
            forms.alert(u"Góc xoay quanh trục phải là số độ hợp lệ (ví dụ 0, 45, 90).", title=u"Van & phụ kiện")
            return

        self.result = {
            "device_fam": dev_fam,
            "flange_fam": flg_fam,
            "mirror_flange2": bool(self.ck_mirror_flange.IsChecked),
            "flip_device": bool(self.ck_flip_device.IsChecked),
            "spin_deg": spin_deg,
        }
        settings_manager.save_settings(SETTINGS_KEY, {
            "device": dev_name,
            "flange": flg_name,
            "mirror_flange2": self.result["mirror_flange2"],
            "flip_device": self.result["flip_device"],
            "spin_deg": spin_deg,
        })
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
            execute_pipe_accessory_insert(doc, pipe, pt, opts)
        except Exception as ex:
            forms.alert(u"{}".format(ex), title=title)

    run_until_cancel(_pick, _handle, OperationCanceledException)
