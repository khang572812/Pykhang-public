# -*- coding: utf-8 -*-
"""Air Terminal on Duct: đặt miệng gió cạnh hoặc dưới bụng ống gió, nối Tap + đoạn ống ngắn.

Chuỗi giống mẫu Khang chọn: ống chính -> Tap (Routing Preferences) -> đoạn ống cỡ cổ
miệng gió -> cổ miệng gió nối thẳng. Mỗi miệng gió là một TransactionGroup (một Undo).
"""
from __future__ import unicode_literals

import math
import os

from pyrevit import DB, UI, forms, revit
from Autodesk.Revit.DB.Mechanical import Duct, DuctType
from Autodesk.Revit.Exceptions import OperationCanceledException

import conn_utils
import pk_styles
import settings_manager
from hvac_terminal_runner import _pick_round_duct_type_id
from pick_loop import run_until_cancel
from tap_runner import get_mep_curve_half_size, get_owner_level_id

TITLE = "Miệng gió trên ống"
KEY = "terminal_on_duct"
DEFAULTS = {"type_label": "", "mode": "side", "seg_mm": 100.0, "dist_mm": "",
            "sample_type": "", "sample_params": {}, "sample_text": ""}
FT = 304.8
MIN_SEG_MM = 10.0


def _mm(ft):
    return ft * FT


def _label(sym):
    return "{} : {}".format(sym.FamilyName, DB.Element.Name.GetValue(sym))


def _terminal_types(doc):
    syms = DB.FilteredElementCollector(doc).OfCategory(
        DB.BuiltInCategory.OST_DuctTerminal).WhereElementIsElementType()
    return sorted([(_label(s), s.Id) for s in syms], key=lambda p: p[0])


def _hvac_connector(elem):
    conns = conn_utils.get_connectors(elem, domain=DB.Domain.DomainHvac)
    if not conns:
        raise ValueError("Miệng gió không có connector ống gió.")
    return conns[0]


class _Filter(UI.Selection.ISelectionFilter):
    def __init__(self, category):
        self.category = int(category)

    def AllowElement(self, elem):
        cat = elem.Category
        return cat is not None and conn_utils.get_id_val(cat.Id) == self.category

    def AllowReference(self, reference, position):
        return False


class OptionsWindow(forms.WPFWindow):
    def __init__(self, types, values):
        forms.WPFWindow.__init__(self, os.path.join(os.path.dirname(__file__), "TerminalOnDuctWindow.xaml"))
        pk_styles.apply(self)
        self.action = None
        self.values = dict(values)
        self.types = types
        names = [p[0] for p in types]
        for name in names:
            self.cb_type.Items.Add(name)
        saved = values.get("type_label")
        self.cb_type.SelectedIndex = names.index(saved) if saved in names else (0 if names else -1)
        self.rb_bottom.IsChecked = values.get("mode") == "bottom"
        self.rb_side.IsChecked = values.get("mode") != "bottom"
        self.tb_seg.Text = str(values.get("seg_mm") or 100.0)
        self.tb_dist.Text = str(values.get("dist_mm") or "")
        params = values.get("sample_params") or {}
        if params and values.get("sample_type") in names:
            self.txt_sample.Text = "Cùng type này sẽ lấy theo mẫu: " + (values.get("sample_text") or "")

    def _read(self):
        if self.cb_type.SelectedIndex < 0:
            raise ValueError("Chọn loại miệng gió (model chưa có family Air Terminal?).")
        data = dict(self.values)
        data["type_label"] = self.types[self.cb_type.SelectedIndex][0]
        data["mode"] = "bottom" if self.rb_bottom.IsChecked else "side"
        data["seg_mm"] = float(self.tb_seg.Text.strip() or 100.0)
        dist = self.tb_dist.Text.strip()
        data["dist_mm"] = float(dist) if dist else ""
        if data["seg_mm"] < MIN_SEG_MM:
            raise ValueError("Đoạn ống nối phải từ {:.0f} mm.".format(MIN_SEG_MM))
        if dist and data["dist_mm"] <= 0:
            raise ValueError("Khoảng cách phải lớn hơn 0.")
        return data

    def drag_header(self, sender, event):
        self.DragMove()

    def cancel_click(self, sender, event):
        self.Close()

    def sample_click(self, sender, event):
        try:
            self.values = self._read()
        except ValueError:
            pass
        self.action = "sample"
        self.Close()

    def run_click(self, sender, event):
        try:
            self.values = self._read()
        except ValueError as exc:
            forms.alert(str(exc), title=TITLE)
            return
        self.action = "run"
        self.Close()


def _read_sample(doc, uidoc, values):
    """Pick an existing terminal: take its type, placement mode and connecting duct length."""
    ref = uidoc.Selection.PickObject(
        UI.Selection.ObjectType.Element, _Filter(DB.BuiltInCategory.OST_DuctTerminal),
        "Chọn miệng gió mẫu - ESC để quay lại")
    inst = doc.GetElement(ref.ElementId)
    values = dict(values)
    values["type_label"] = values["sample_type"] = _label(inst.Symbol)
    # Instance sizes set by hand on the sample (e.g. DUCTCONNECT W/H); built-in params skipped.
    params = [p for p in inst.Parameters if p.StorageType == DB.StorageType.Double
              and not p.IsReadOnly and conn_utils.get_id_val(p.Id) > 0]
    values["sample_params"] = dict((p.Definition.Name, p.AsDouble()) for p in params)
    values["sample_text"] = ", ".join(sorted("{} = {}".format(p.Definition.Name, p.AsValueString()) for p in params))
    conn = _hvac_connector(inst)
    values["mode"] = "bottom" if conn.CoordinateSystem.BasisZ.Z > 0.9 else "side"
    for other in conn.AllRefs:
        if isinstance(other.Owner, Duct):
            length = other.Owner.get_Parameter(DB.BuiltInParameter.CURVE_ELEM_LENGTH)
            values["seg_mm"] = round(_mm(length.AsDouble()), 1)
            values["dist_mm"] = ""
            break
    return values


def _branch_type_id(doc, main, shape):
    if doc.GetElement(main.GetTypeId()).Shape == shape:
        return main.GetTypeId()
    if shape == DB.ConnectorProfileType.Round:
        return _pick_round_duct_type_id(doc, None)
    for dt in DB.FilteredElementCollector(doc).OfClass(DuctType):
        if dt.Shape == shape:
            return dt.Id
    return None


def _set_size(duct, conn):
    if conn.Shape == DB.ConnectorProfileType.Round:
        duct.get_Parameter(DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM).Set(conn.Radius * 2.0)
        return
    duct.get_Parameter(DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM).Set(conn.Width)
    duct.get_Parameter(DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM).Set(conn.Height)


def _turn(doc, elem, origin, axis, angle):
    if abs(angle) > 1e-6:
        DB.ElementTransformUtils.RotateElement(
            doc, elem.Id, DB.Line.CreateBound(origin, origin + axis.Normalize()), angle)
        doc.Regenerate()


def _signed_angle(u, v, axis, half_turn=False):
    """Angle turning u onto v about axis; half_turn folds it into (-90°, 90°] (rectangle symmetry)."""
    angle = math.atan2(u.CrossProduct(v).DotProduct(axis), u.DotProduct(v))
    if half_turn:
        if angle > math.pi / 2:
            angle -= math.pi
        elif angle <= -math.pi / 2:
            angle += math.pi
    return angle


def _orient_terminal(doc, inst, origin, neck_dir, width_dir):
    """Turn the terminal so its neck points along neck_dir and the neck Width runs along width_dir."""
    cd = _hvac_connector(inst).CoordinateSystem.BasisZ
    if not cd.IsAlmostEqualTo(neck_dir):
        axis = cd.CrossProduct(neck_dir)
        if axis.GetLength() < 1e-6:
            axis = DB.XYZ.BasisZ if abs(cd.Z) < 0.5 else width_dir
        _turn(doc, inst, origin, axis, _signed_angle(cd, neck_dir, axis.Normalize()))
    conn = _hvac_connector(inst)
    if not conn.CoordinateSystem.BasisZ.IsAlmostEqualTo(neck_dir, 1e-3):
        raise ValueError("Family miệng gió không xoay được theo hướng cần (family luôn đứng thẳng?).")
    if conn.Shape != DB.ConnectorProfileType.Round:
        _turn(doc, inst, origin, neck_dir, _signed_angle(conn.CoordinateSystem.BasisX, width_dir, neck_dir, True))


def _tap_candidates(doc):
    """Straight tap symbols in the model, one per family, perpendicular taps first."""
    kinds = (int(DB.PartType.TapPerpendicular), int(DB.PartType.TapAdjustable))
    found = {}
    for fs in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol).OfCategory(
            DB.BuiltInCategory.OST_DuctFitting):
        p = fs.Family.get_Parameter(DB.BuiltInParameter.FAMILY_CONTENT_PART_TYPE)
        if p is not None and p.AsInteger() in kinds:
            found.setdefault(fs.FamilyName, (kinds.index(p.AsInteger()), fs.Id))
    return [sid for _, sid in sorted(found.values(), key=lambda v: v[0])]


def _takeoff(doc, c_branch, main):
    """Tap from the duct type's Routing Preferences; if Revit refuses (shoe/45° taps cannot face
    down), try the model's other tap families one at a time, always restoring the type's rules."""
    try:
        return doc.Create.NewTakeoffFitting(c_branch, main)
    except Exception as first:
        error = first
    group = DB.RoutingPreferenceRuleGroupType.Junctions
    for sym_id in _tap_candidates(doc):
        sub = DB.SubTransaction(doc)
        sub.Start()
        try:
            rpm = doc.GetElement(main.GetTypeId()).RoutingPreferenceManager
            rules = [rpm.GetRule(group, i) for i in range(rpm.GetNumberOfRules(group))]
            if sym_id in [r.MEPPartId for r in rules]:
                sub.RollBack()
                continue
            sym = doc.GetElement(sym_id)
            if not sym.IsActive:
                sym.Activate()
            rpm.AddRule(group, DB.RoutingPreferenceRule(sym_id, "Pykhang temp"), 0)
            fitting = doc.Create.NewTakeoffFitting(c_branch, main)
            rpm.RemoveRule(group, 0)
            sub.Commit()
            return fitting
        except Exception:
            sub.RollBack()
    raise ValueError("Revit không tạo được Tap ({}). Kiểm tra Routing Preferences của Duct Type.".format(error))


def _place(doc, main, pick_pt, sym, opts):
    """Build Tap + stub + terminal inside the open Transaction. Returns the terminal."""
    line = main.Location.Curve
    axis = (line.GetEndPoint(1) - line.GetEndPoint(0)).Normalize()
    if abs(axis.Z) > 0.7:
        raise ValueError("Ống gió chính đang đứng; chỉ hỗ trợ ống nằm ngang/dốc nhẹ.")
    anchor = line.Project(pick_pt).XYZPoint
    if opts["mode"] == "bottom":
        n = DB.XYZ(0, 0, -1)
    else:
        n = axis.CrossProduct(DB.XYZ.BasisZ).Normalize()
        if (pick_pt - anchor).DotProduct(n) < 0:
            n = n.Negate()
    level_id = get_owner_level_id(doc, main, anchor)

    # 1. Terminal: neck faces the duct (-n), neck Width along the duct.
    if not sym.IsActive:
        sym.Activate()
        doc.Regenerate()
    inst = doc.Create.NewFamilyInstance(anchor, sym, doc.GetElement(level_id),
                                        DB.Structure.StructuralType.NonStructural)
    if opts.get("sample_type") == opts["type_label"]:
        for name, value in (opts.get("sample_params") or {}).items():
            param = inst.LookupParameter(name)
            if param is not None and not param.IsReadOnly:
                param.Set(value)
    doc.Regenerate()
    _orient_terminal(doc, inst, anchor, n.Negate(), axis)
    c_term = _hvac_connector(inst)

    # 2. Stub of neck size turned like the neck, then the Tap on the main duct.
    type_id = _branch_type_id(doc, main, c_term.Shape)
    if type_id is None:
        raise ValueError("Model không có Duct Type cùng hình dạng cổ miệng gió.")
    face = anchor + n * get_mep_curve_half_size(main, n)
    p_start = face + n * (150.0 / FT)
    stub = Duct.Create(doc, conn_utils.get_system_type_id_strict(main), type_id, level_id,
                       p_start, p_start + n * 3.0)
    _set_size(stub, c_term)
    doc.Regenerate()
    c_start = conn_utils.find_nearest_connector(stub, p_start, open_only=True)
    if c_term.Shape != DB.ConnectorProfileType.Round:
        _turn(doc, stub, p_start, n, _signed_angle(
            c_start.CoordinateSystem.BasisX, c_term.CoordinateSystem.BasisX, n, True))
        c_start = conn_utils.find_nearest_connector(stub, p_start, open_only=True)
    _takeoff(doc, c_start, main)
    doc.Regenerate()

    # 3. Trim the stub to the chosen length and bring the terminal neck to its end.
    tap_end = next(c for c in conn_utils.get_connectors(stub) if c.IsConnected).Origin
    if opts["dist_mm"] not in ("", None):
        target = face + n * (float(opts["dist_mm"]) / FT)
        if _mm((target - tap_end).DotProduct(n)) < MIN_SEG_MM:
            raise ValueError("Khoảng cách {:.0f} mm nhỏ hơn chiều dài Tap ({:.0f} mm tính từ mặt ống).".format(
                float(opts["dist_mm"]), _mm((tap_end - face).DotProduct(n))))
    else:
        target = tap_end + n * (float(opts["seg_mm"]) / FT)
    stub.Location.Curve = DB.Line.CreateBound(tap_end, target)
    doc.Regenerate()
    DB.ElementTransformUtils.MoveElement(doc, inst.Id, target - c_term.Origin)
    doc.Regenerate()
    c_term = _hvac_connector(inst)
    c_open = conn_utils.find_nearest_connector(stub, target, open_only=True)
    if c_open is None or c_open.Origin.DistanceTo(c_term.Origin) > 1.0 / FT:
        raise ValueError("Không đưa được cổ miệng gió tới đầu đoạn ống.")
    c_open.ConnectTo(c_term)
    return inst


def _run_one(doc, sym, opts, picked):
    main, pick_pt = picked
    tg = DB.TransactionGroup(doc, "Pykhang: Miệng gió trên ống")
    tg.Start()
    t = DB.Transaction(doc, "Đặt miệng gió")
    try:
        t.Start()
        _place(doc, main, pick_pt, sym, opts)
        if t.Commit() != DB.TransactionStatus.Committed:
            raise ValueError("Revit không cho ghi (xem cảnh báo).")
        tg.Assimilate()
    except Exception as exc:
        if t.HasStarted() and not t.HasEnded():
            t.RollBack()
        if tg.HasStarted() and not tg.HasEnded():
            tg.RollBack()
        forms.alert("Không đặt được miệng gió:\n{}".format(exc), title=TITLE)


def run():
    doc, uidoc = revit.doc, revit.uidoc
    types = _terminal_types(doc)
    if not types:
        forms.alert("Model chưa có family Air Terminal nào.", title=TITLE)
        return
    values = settings_manager.load_settings(KEY, DEFAULTS)
    while True:
        win = OptionsWindow(types, values)
        win.ShowDialog()
        values = win.values
        if win.action == "sample":
            try:
                values = _read_sample(doc, uidoc, values)
            except OperationCanceledException:
                pass
            except ValueError as exc:
                forms.alert(str(exc), title=TITLE)
            continue
        if win.action != "run":
            return
        break
    settings_manager.save_settings(KEY, values)
    sym = doc.GetElement(dict(types)[values["type_label"]])

    def pick():
        ref = uidoc.Selection.PickObject(
            UI.Selection.ObjectType.Element, _Filter(DB.BuiltInCategory.OST_DuctCurves),
            "Chọn ống gió chính tại vị trí đặt miệng gió - ESC để thoát")
        return doc.GetElement(ref.ElementId), ref.GlobalPoint

    run_until_cancel(pick, lambda picked: _run_one(doc, sym, values, picked), OperationCanceledException)
