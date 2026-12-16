# -*- coding: utf-8 -*-
"""
hvac_connection_ui - Shared UI and Command Dispatch for Retained HVAC Connections
=================================================================================
Provides configuration windows and execution dispatch for:
  1. Air Terminal – Flex – VCD (run_flex_vcd_command)
  2. Canvas FCU / Fan (run_canvas_command)
  3. Two rectangular Canvas joints on an FCU (run_fcu_dual_canvas_command)

Removes modes 1 (Duct Tee) and 4 (Condensate Route) from user-facing entry.
Preserves accepted 100 mm usable-stub behavior, Round VCD preference, and
Transaction/Commit/Rollback verification.
"""

import os
import traceback
from pyrevit import revit, DB, UI, forms
from Autodesk.Revit.Exceptions import OperationCanceledException
import pick_loop
import settings_manager
import hvac_connection_rules
import hvac_connection_rules as rules
import hvac_connection_revit as revit_utils
from hvac_connection_revit import ConnectionError
import hvac_terminal_runner
import hvac_equipment_runner

logger = forms.get_logger(__name__)

TOOL_NAME = "HVACConnections"
MODE_FLEX_VCD = "FLEX_VCD"
MODE_CANVAS = "CANVAS"
XAML_FILE = os.path.join(os.path.dirname(__file__), "HVACConnections.xaml")
DEFAULT_CONFIG = {
    "flex_dia_mm": 200.0,
    "include_vcd": True,
    "flex_type_label": None,
    "vcd_type_label": None,
}


def _combo_item_label(item):
    return getattr(item, "label", None) or str(item)


def _selected_combo_label(combo, items):
    if combo is None:
        return None
    try:
        index = combo.SelectedIndex
        if index < 0 or index >= len(items):
            return None
        return _combo_item_label(items[index])
    except Exception:
        return None


def _restore_combo_selection(combo, items, saved_label):
    if combo is None or not saved_label:
        return
    for index, item in enumerate(items or []):
        if _combo_item_label(item) == saved_label:
            combo.SelectedIndex = index
            return


def get_symbol_display_name(sym):
    if sym is None:
        return "<None>"
    fname = getattr(sym, "FamilyName", "") or (sym.Family.Name if getattr(sym, "Family", None) else "")
    p = sym.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM) if hasattr(DB, "BuiltInParameter") else None
    tname = p.AsString() if (p and p.HasValue) else getattr(sym, "Name", "")
    if fname and tname:
        return "{} : {}".format(fname, tname)
    return tname or fname or "ID {}".format(revit_utils.get_id_val(sym))


class SymItem(object):
    def __init__(self, elem, label=None):
        self.elem = elem
        self.id = elem.Id if elem is not None else None
        self.label = label or get_symbol_display_name(elem)

    def __str__(self):
        return self.label


class HVACConnectionsWindow(forms.WPFWindow):
    def __init__(self, mode="FLEX_VCD", xaml_file=None):
        if isinstance(mode, (str, bytes)) and (mode.endswith(".xaml") or "\\" in mode or "/" in mode):
            xaml_file = mode
            mode = "FLEX_VCD"

        target_xaml = xaml_file or XAML_FILE
        forms.WPFWindow.__init__(self, target_xaml)

        self.confirmed = False
        self.is_confirmed = False
        self.selected_mode = mode if mode in ("FLEX_VCD", "CANVAS") else "FLEX_VCD"

        # Selected config values
        self.flex_type_id = None
        self.flex_dia_mm = 200.0
        self.include_vcd = True
        self.vcd_sym_id = None
        self.canvas_sym = None

        # Bind XAML controls
        self.header_bar = self.FindName("HeaderBar")
        self.btn_close = self.FindName("btnClose")
        self.txtTitle = self.FindName("txtTitle")
        self.pnlFlexVcd = self.FindName("pnlFlexVcd")
        self.pnlCanvas = self.FindName("pnlCanvas")
        self.txtPromptHelp = self.FindName("txtPromptHelp")
        self.cbFlexType = self.FindName("cbFlexType")
        self.txtFlexDia = self.FindName("txtFlexDia")
        self.chkVcd = self.FindName("chkVcd")
        self.cbVcdType = self.FindName("cbVcdType")
        self.cbCanvasType = self.FindName("cbCanvasType")
        self.btnOk = self.FindName("btnOk")
        self.btnCancel = self.FindName("btnCancel")

        # Event subscriptions
        if self.header_bar is not None:
            self.header_bar.MouseLeftButtonDown += self.drag_window
        if self.btn_close is not None:
            self.btn_close.Click += self.on_cancel
        if self.chkVcd is not None:
            self.chkVcd.Checked += self.on_vcd_toggled
            self.chkVcd.Unchecked += self.on_vcd_toggled
        if self.btnOk is not None:
            self.btnOk.Click += self.on_ok
        if self.btnCancel is not None:
            self.btnCancel.Click += self.on_cancel
        self.KeyDown += self.on_key_down

        self._populate_combos()
        self._load_config()
        self._apply_mode_view()

    def drag_window(self, sender, e):
        try:
            self.DragMove()
        except Exception:
            pass

    def on_key_down(self, sender, e):
        try:
            key_str = str(e.Key)
            if key_str == "Escape":
                e.Handled = True
                self.on_cancel(sender, e)
            elif key_str in ("Return", "Enter"):
                e.Handled = True
                self.on_ok(sender, e)
        except Exception:
            pass

    def on_vcd_toggled(self, sender, e):
        if self.cbVcdType is not None and self.chkVcd is not None:
            self.cbVcdType.IsEnabled = bool(self.chkVcd.IsChecked)

    def _apply_mode_view(self):
        import System.Windows as SW
        if self.selected_mode == "CANVAS":
            if self.pnlFlexVcd is not None:
                self.pnlFlexVcd.Visibility = SW.Visibility.Collapsed
            if self.pnlCanvas is not None:
                self.pnlCanvas.Visibility = SW.Visibility.Visible
            if self.txtTitle is not None:
                self.txtTitle.Text = "Gắn Cổ bạt mềm FCU / Quạt"
            if self.txtPromptHelp is not None:
                self.txtPromptHelp.Text = "Sau khi bấm Bắt đầu chọn: Chọn Thiết bị HVAC (FCU / Quạt / AHU) để gắn Cổ bạt."
        else:
            self.selected_mode = "FLEX_VCD"
            if self.pnlFlexVcd is not None:
                self.pnlFlexVcd.Visibility = SW.Visibility.Visible
            if self.pnlCanvas is not None:
                self.pnlCanvas.Visibility = SW.Visibility.Collapsed
            if self.txtTitle is not None:
                self.txtTitle.Text = "Kết nối Miệng gió – Ống mềm – VCD"
            if self.txtPromptHelp is not None:
                self.txtPromptHelp.Text = "Sau khi bấm Bắt đầu chọn: Chọn Miệng gió -> Chọn Ống gió chính (Nhấn ESC để thoát)."

    def _populate_combos(self):
        doc = getattr(revit, "doc", None)
        if doc is None:
            return

        # 1. Flex Duct Types
        self.flex_items = [SymItem(ft) for ft in hvac_terminal_runner.find_flex_duct_types(doc)]
        self.flex_types = [x.elem for x in self.flex_items]
        if self.cbFlexType is not None:
            if self.flex_items:
                self.cbFlexType.ItemsSource = [str(x) for x in self.flex_items]
                self.cbFlexType.SelectedIndex = 0
            else:
                self.cbFlexType.ItemsSource = ["(Chưa có Flex Duct Type trong dự án)"]
                self.cbFlexType.SelectedIndex = -1

        # 2. VCD Symbols (strictly VCD candidates; prefer explicitly Round-named VCDs)
        vcd_candidates = hvac_terminal_runner.find_vcd_symbols(doc)
        vcd_candidates.sort(key=lambda s: 0 if "ROUND" in get_symbol_display_name(s).upper() else 1)
        self.vcd_items = [SymItem(s) for s in vcd_candidates]
        self.vcd_symbols = [x.elem for x in self.vcd_items]
        if self.cbVcdType is not None:
            if self.vcd_items:
                self.cbVcdType.ItemsSource = [str(x) for x in self.vcd_items]
                self.cbVcdType.SelectedIndex = 0
            else:
                self.cbVcdType.ItemsSource = ["(Chưa nạp Family VCD vào dự án)"]
                self.cbVcdType.SelectedIndex = -1

        # 3. Canvas Symbols
        primary_canvas, secondary_canvas = hvac_equipment_runner.find_canvas_symbols(doc)
        canvas_all = primary_canvas + secondary_canvas
        self.canvas_items = [SymItem(s) for s in canvas_all]
        self.canvas_symbols = [x.elem for x in self.canvas_items]
        if self.cbCanvasType is not None:
            if self.canvas_items:
                self.cbCanvasType.ItemsSource = [str(x) for x in self.canvas_items]
                self.cbCanvasType.SelectedIndex = 0
            else:
                self.cbCanvasType.ItemsSource = ["(Chưa nạp Family Cổ bạt vào dự án)"]
                self.cbCanvasType.SelectedIndex = -1

    def _load_config(self):
        cfg = settings_manager.load_settings(TOOL_NAME, DEFAULT_CONFIG)
        # Never override self.selected_mode with legacy mode_index
        if self.txtFlexDia is not None:
            self.txtFlexDia.Text = str(cfg.get("flex_dia_mm", 200.0))
        _restore_combo_selection(
            self.cbFlexType, getattr(self, "flex_items", []), cfg.get("flex_type_label")
        )
        _restore_combo_selection(
            self.cbVcdType, getattr(self, "vcd_items", []), cfg.get("vcd_type_label")
        )
        if self.chkVcd is not None:
            self.chkVcd.IsChecked = bool(cfg.get("include_vcd", True))
            if self.cbVcdType is not None:
                self.cbVcdType.IsEnabled = bool(self.chkVcd.IsChecked)

    def on_ok(self, sender, e):
        _rules = globals().get("hvac_connection_rules") or globals().get("rules")

        if self.selected_mode == "FLEX_VCD":
            try:
                dia_val = float(str(self.txtFlexDia.Text).replace(",", "."))
                if (_rules and not _rules.is_finite_number(dia_val)) or dia_val < 50.0 or dia_val > 2000.0:
                    raise ValueError()
                self.flex_dia_mm = dia_val
            except Exception:
                forms.alert("Đường kính ống mềm phải là số hữu hạn từ 50 đến 2000 mm.", title="Lỗi nhập liệu")
                return
            flex_list = getattr(self, "flex_items", None) or getattr(self, "flex_types", None) or []
            if not flex_list or self.cbFlexType is None or self.cbFlexType.SelectedIndex < 0 or self.cbFlexType.SelectedIndex >= len(flex_list):
                forms.alert("Dự án chưa có hoặc chưa chọn Flex Duct Type hợp lệ.", title="Thiếu dữ liệu")
                return
            sel_flex = flex_list[self.cbFlexType.SelectedIndex]
            self.flex_type_id = getattr(sel_flex, "id", getattr(sel_flex, "Id", sel_flex))
            flex_type_label = _combo_item_label(sel_flex)

            self.include_vcd = bool(self.chkVcd.IsChecked) if self.chkVcd is not None else False
            vcd_list = getattr(self, "vcd_items", None) or getattr(self, "vcd_symbols", None) or []
            vcd_type_label = _selected_combo_label(self.cbVcdType, vcd_list)
            self.vcd_sym_id = None
            if self.include_vcd:
                if not vcd_list or self.cbVcdType is None or self.cbVcdType.SelectedIndex < 0 or self.cbVcdType.SelectedIndex >= len(vcd_list):
                    forms.alert("Dự án chưa tải hoặc chưa chọn Family VCD (Duct Accessory). Vui lòng tải Family VCD hoặc bỏ chọn ô gắn VCD.", title="Thiếu Family VCD")
                    return
                sel_vcd = vcd_list[self.cbVcdType.SelectedIndex]
                self.vcd_sym_id = getattr(sel_vcd, "id", getattr(sel_vcd, "Id", sel_vcd))
                vcd_type_label = _combo_item_label(sel_vcd)

            settings_manager.save_settings(
                TOOL_NAME,
                {
                    "flex_dia_mm": self.flex_dia_mm,
                    "include_vcd": self.include_vcd,
                    "flex_type_label": flex_type_label,
                    "vcd_type_label": vcd_type_label,
                },
            )

        elif self.selected_mode == "CANVAS":
            canvas_list = getattr(self, "canvas_items", None) or getattr(self, "canvas_symbols", None) or []
            if not canvas_list or self.cbCanvasType is None or self.cbCanvasType.SelectedIndex < 0 or self.cbCanvasType.SelectedIndex >= len(canvas_list):
                forms.alert("Dự án chưa có hoặc chưa chọn Family cổ bạt (Duct Fitting / Accessory).", title="Thiếu Family")
                return
            sel_canvas = canvas_list[self.cbCanvasType.SelectedIndex]
            self.canvas_sym = getattr(sel_canvas, "elem", sel_canvas)

        self.confirmed = True
        self.is_confirmed = True
        self.Close()

    def on_cancel(self, sender, e):
        self.confirmed = False
        self.is_confirmed = False
        self.Close()


try:
    _UISelectionFilter = UI.Selection.ISelectionFilter
except Exception:
    class _UISelectionFilter(object):
        pass


class DuctSelectionFilter(_UISelectionFilter):
    """
    ISelectionFilter that accepts actual DB.Mechanical.Duct only.
    Rejects DB.Mechanical.DuctInsulation, fittings, terminals, accessories, links, and unrelated objects.
    """
    def AllowElement(self, elem):
        if elem is None:
            return False
        # Reject DuctInsulation explicitly
        insul_cls = getattr(getattr(DB, "Mechanical", None), "DuctInsulation", None)
        if insul_cls is not None and isinstance(elem, insul_cls):
            return False
        type_name = ""
        try:
            type_name = elem.GetType().FullName
        except Exception:
            pass
        if "DuctInsulation" in type_name or "Insulation" in type_name:
            return False

        duct_cls = getattr(getattr(DB, "Mechanical", None), "Duct", None)
        if duct_cls is not None and isinstance(elem, duct_cls):
            return True
        if type_name == "Autodesk.Revit.DB.Mechanical.Duct":
            return True
        return False

    def AllowReference(self, ref, pos):
        if ref is None:
            return False
        doc = getattr(revit, "doc", None)
        if doc is not None and hasattr(ref, "ElementId"):
            try:
                el = doc.GetElement(ref.ElementId)
                return self.AllowElement(el)
            except Exception:
                pass
        return True


class MechanicalEquipmentSelectionFilter(_UISelectionFilter):
    """Allow placed Mechanical Equipment instances such as FCU/AHU only."""
    def AllowElement(self, elem):
        category = getattr(elem, "Category", None)
        if category is None:
            return False
        try:
            return revit_utils.get_id_val(category.Id) == int(DB.BuiltInCategory.OST_MechanicalEquipment)
        except Exception:
            return False

    def AllowReference(self, ref, pos):
        if ref is None:
            return False
        doc = getattr(revit, "doc", None)
        try:
            return doc is not None and self.AllowElement(doc.GetElement(ref.ElementId))
        except Exception:
            return False


def pick_element(prompt_msg, selection_filter=None):
    uidoc = getattr(revit, "uidoc", None)
    doc = getattr(revit, "doc", None)
    if not uidoc or not doc:
        return None, None
    try:
        if selection_filter is not None:
            ref = uidoc.Selection.PickObject(UI.Selection.ObjectType.Element, selection_filter, prompt_msg)
        else:
            ref = uidoc.Selection.PickObject(UI.Selection.ObjectType.Element, prompt_msg)
        return doc.GetElement(ref.ElementId), ref.GlobalPoint
    except Exception:
        return None, None


class _StopFlexVcdLoop(Exception):
    pass


def _pick_flex_vcd_pair():
    uidoc = getattr(revit, "uidoc", None)
    doc = getattr(revit, "doc", None)
    if uidoc is None or doc is None:
        return None

    try:
        term_ref = uidoc.Selection.PickObject(
            UI.Selection.ObjectType.Element,
            "Bước 1 [Miệng gió - Ống mềm - VCD]: Chọn Miệng gió (Air Terminal) - ESC để hủy"
        )
        if term_ref is None:
            return None
        term_elem = doc.GetElement(term_ref.ElementId)
        if term_elem is None:
            return None

        duct_ref = uidoc.Selection.PickObject(
            UI.Selection.ObjectType.Element,
            DuctSelectionFilter(),
            "Bước 2 [Miệng gió - Ống mềm - VCD]: Chọn Ống gió chính, hoặc chọn gần đầu hở của nhánh - ESC để hủy"
        )
        if duct_ref is None:
            return None
        duct_elem = doc.GetElement(duct_ref.ElementId)
        if duct_elem is None:
            return None
        return term_elem, term_ref.GlobalPoint, duct_elem, duct_ref.GlobalPoint
    except OperationCanceledException:
        raise
    except Exception as ex:
        logger.error("Terminal-Flex-VCD pick error: {}".format(ex))
        forms.alert("Lỗi khi chọn đối tượng:\n{}".format(ex), title="Lỗi chọn đối tượng")
        return None


def _run_flex_vcd_pair(win, picked):
    doc = getattr(revit, "doc", None)
    term_elem, term_pt, duct_elem, duct_pt = picked

    # Kiểm tra tính hợp lệ và vị trí trạm của điểm chọn TRƯỚC KHI mở giao dịch.
    _rules = globals().get("hvac_connection_rules") or globals().get("rules")
    if duct_pt is None or not (
        _rules.is_finite_number(duct_pt.X) and
        _rules.is_finite_number(duct_pt.Y) and
        _rules.is_finite_number(duct_pt.Z)
    ):
        forms.alert("Điểm chọn trên ống gió chính không hợp lệ (không phải tọa độ hữu hạn).", title="Lỗi chọn điểm")
        return

    # Near an open end the box connects to that end, so the Takeoff end clearance does not apply.
    open_end = hvac_terminal_runner.find_open_end_connector(duct_elem, duct_pt)
    loc_duct = getattr(duct_elem, "Location", None)
    if open_end is None and loc_duct and hasattr(loc_duct, "Curve") and loc_duct.Curve:
        crv = loc_duct.Curve
        proj = crv.Project(duct_pt)
        if proj is None:
            forms.alert("Điểm chọn không thể chiếu lên trục ống gió chính.", title="Lỗi chọn điểm")
            return
        d0 = crv.GetEndPoint(0).DistanceTo(proj.XYZPoint) * 304.8
        d1 = crv.GetEndPoint(1).DistanceTo(proj.XYZPoint) * 304.8
        if d0 < 100.0 or d1 < 100.0:
            forms.alert(
                "Điểm chọn quá gần đầu mút ống gió chính (< 100 mm). Vui lòng chọn điểm cách đầu mút ít nhất 100 mm.",
                title="Vị trí không hợp lệ"
            )
            return

    tg = None
    tx = None
    is_native_tx = hasattr(DB, "TransactionGroup") and hasattr(DB, "Transaction")
    try:
        if is_native_tx:
            TS = getattr(DB, "TransactionStatus", None)
            tg = DB.TransactionGroup(doc, "PyKhang: Kết nối Miệng gió - Ống mềm - VCD")
            tg_status = tg.Start()
            if TS is not None and tg_status != TS.Started:
                raise ConnectionError("TransactionGroup không thể Start (trạng thái: {}).".format(tg_status))
            tx = DB.Transaction(doc, "Connect Air Terminal Flex VCD")
            tx_status = tx.Start()
            if TS is not None and tx_status != TS.Started:
                raise ConnectionError("Transaction không thể Start (trạng thái: {}).".format(tx_status))
            if hasattr(tx, "GetFailureHandlingOptions"):
                _apply_canvas_failure_options(tx)
            res = hvac_terminal_runner.execute_terminal_to_duct_connection(
                doc,
                term_elem,
                duct_elem,
                flex_type_id=win.flex_type_id,
                flex_dia_mm=win.flex_dia_mm,
                include_vcd=win.include_vcd,
                vcd_sym_id=win.vcd_sym_id,
                main_duct_pick_point=duct_pt,
            )
            commit_status = tx.Commit()
            committed_val = getattr(TS, "Committed", "Committed")
            if commit_status != committed_val and str(commit_status) not in ("Committed", "TransactionStatus.Committed"):
                raise ConnectionError("Transaction không thể Commit (trạng thái: {}).".format(commit_status))
            if isinstance(res, dict):
                hvac_terminal_runner.verify_terminal_to_duct_connection(doc, res)
            assim_status = tg.Assimilate()
            if assim_status != committed_val and str(assim_status) not in ("Committed", "TransactionStatus.Committed"):
                raise ConnectionError("TransactionGroup không thể Assimilate (trạng thái: {}).".format(assim_status))
        else:
            tg = revit.TransactionGroup("PyKhang: Kết nối Miệng gió - Ống mềm - VCD")
            tg.__enter__()
            tx_ctx = revit.Transaction("Connect Air Terminal Flex VCD")
            tx = getattr(tx_ctx, "_rvtxn", tx_ctx)
            if hasattr(tx, "Start"):
                tx.Start()
            else:
                tx_ctx.__enter__()
            res = hvac_terminal_runner.execute_terminal_to_duct_connection(
                doc,
                term_elem,
                duct_elem,
                flex_type_id=win.flex_type_id,
                flex_dia_mm=win.flex_dia_mm,
                include_vcd=win.include_vcd,
                vcd_sym_id=win.vcd_sym_id,
                main_duct_pick_point=duct_pt,
            )
            if hasattr(tx, "Commit"):
                commit_status = tx.Commit()
                if str(commit_status) not in ("Committed", "TransactionStatus.Committed"):
                    raise ConnectionError("Transaction không thể Commit (trạng thái: {}).".format(commit_status))
            else:
                tx_ctx.__exit__(None, None, None)
            if isinstance(res, dict):
                hvac_terminal_runner.verify_terminal_to_duct_connection(doc, res)
            if hasattr(tg, "Assimilate"):
                tg.Assimilate()
            else:
                tg.__exit__(None, None, None)

    except ConnectionError as ce:
        if is_native_tx and hasattr(DB, "TransactionStatus") and hasattr(tx, "GetStatus") and hasattr(tg, "GetStatus"):
            notes = []
            outcome = _finish_native_canvas(tg, tx, notes)
            tx = None
            tg = None
            if outcome == "unresolved":
                raise RuntimeError("Không thể hoàn tác giao dịch Flex-VCD ({}).".format("; ".join(notes)))
        else:
            TS = getattr(DB, "TransactionStatus", None)
            try:
                if tx is not None and hasattr(tx, "RollBack"):
                    if not (TS is not None and hasattr(tx, "GetStatus")) or tx.GetStatus() == TS.Started:
                        tx.RollBack()
            except Exception:
                pass
            try:
                if tg is not None and hasattr(tg, "RollBack"):
                    if not (TS is not None and hasattr(tg, "GetStatus")) or tg.GetStatus() == TS.Started:
                        tg.RollBack()
                elif tg is not None and hasattr(tg, "__exit__"):
                    tg.__exit__(ConnectionError, ce, None)
            except Exception:
                pass
        forms.alert("Không thể kết nối Miệng gió - Ống mềm - VCD:\n{}".format(ce), title="Cảnh báo")
        raise _StopFlexVcdLoop()
    except Exception as ex:
        if is_native_tx and hasattr(DB, "TransactionStatus") and hasattr(tx, "GetStatus") and hasattr(tg, "GetStatus"):
            notes = []
            outcome = _finish_native_canvas(tg, tx, notes)
            tx = None
            tg = None
            if outcome == "unresolved":
                raise RuntimeError("Không thể hoàn tác giao dịch Flex-VCD ({}).".format("; ".join(notes)))
        else:
            TS = getattr(DB, "TransactionStatus", None)
            try:
                if tx is not None and hasattr(tx, "RollBack"):
                    if not (TS is not None and hasattr(tx, "GetStatus")) or tx.GetStatus() == TS.Started:
                        tx.RollBack()
            except Exception:
                pass
            try:
                if tg is not None and hasattr(tg, "RollBack"):
                    if not (TS is not None and hasattr(tg, "GetStatus")) or tg.GetStatus() == TS.Started:
                        tg.RollBack()
                elif tg is not None and hasattr(tg, "__exit__"):
                    tg.__exit__(Exception, ex, None)
            except Exception:
                pass
        logger.error("Terminal-Flex-VCD error: {}\n{}".format(ex, traceback.format_exc()))
        forms.alert("Lỗi hệ thống:\n{}".format(ex), title="Lỗi")
        raise _StopFlexVcdLoop()
    finally:
        try:
            if tx is not None and hasattr(tx, "Dispose"):
                tx.Dispose()
        except Exception:
            pass
        try:
            if tg is not None and hasattr(tg, "Dispose"):
                tg.Dispose()
        except Exception:
            pass


def run_flex_vcd_command(win=None):
    if win is None:
        win = HVACConnectionsWindow(mode="FLEX_VCD")
        win.ShowDialog()
        if not win.confirmed:
            return

    try:
        return pick_loop.run_until_cancel(
            _pick_flex_vcd_pair,
            lambda picked: _run_flex_vcd_pair(win, picked),
            OperationCanceledException,
        )
    except _StopFlexVcdLoop:
        return


def run_canvas_command(win=None):
    doc = getattr(revit, "doc", None)
    if win is None:
        win = HVACConnectionsWindow(mode="CANVAS")
        win.ShowDialog()
        if not win.confirmed:
            return

    equip_elem, click_pt = pick_element("Bước 1 [Gắn Cổ Bạt]: Chọn Thiết bị HVAC (FCU / Quạt / AHU) - ESC để hủy")
    if equip_elem is None:
        return

    try:
        ports = hvac_equipment_runner.get_equipment_hvac_ports_info(equip_elem)
    except ConnectionError as ce:
        forms.alert(str(ce), title="Lỗi Thiết bị")
        return

    open_ports = [p for p in ports if not p["is_connected"]]
    if not open_ports:
        forms.alert("Thiết bị được chọn không còn cổng HVAC nào đang mở.", title="Cảnh báo")
        return

    chosen_port_id = None
    if len(open_ports) == 1:
        chosen_port_id = open_ports[0]["id"]
    else:
        labels = [p["label"] for p in open_ports]
        sel_label = forms.SelectFromList.show(
            labels,
            title="Chọn cổng HVAC trên thiết bị để gắn Cổ bạt",
            button_name="Gắn Cổ bạt",
            multiselect=False,
        )
        if not sel_label:
            return
        for p in open_ports:
            if p["label"] == sel_label:
                chosen_port_id = p["id"]
                break

    if hasattr(DB, "TransactionGroup") and hasattr(DB, "Transaction"):
        return _run_canvas_native(doc, equip_elem, win, chosen_port_id, click_pt)

    # Refuse rather than run the unverified wrapper path: pyRevit DB always exposes the native
    # TransactionGroup/Transaction, so this is unreachable in the supported runtime (Revit 2025).
    forms.alert("Không hỗ trợ: môi trường thiếu API Transaction native; không gắn cổ bạt.", title="Cảnh báo")


def run_fcu_dual_canvas_command(win=None):
    """Choose one rectangular Canvas type, then attach it to both open HVAC ends of an FCU."""
    doc = getattr(revit, "doc", None)
    if win is None:
        win = HVACConnectionsWindow(mode="CANVAS")
        if win.txtTitle is not None:
            win.txtTitle.Text = "Gắn Canvas chữ nhật vào hai đầu FCU"
        if win.txtPromptHelp is not None:
            win.txtPromptHelp.Text = (
                "Chọn Family/Type Canvas, bấm Bắt đầu rồi chọn một FCU có đúng hai cổng HVAC chữ nhật đang mở."
            )
        win.ShowDialog()
        if not win.confirmed:
            return

    equip_elem, click_pt = pick_element(
        "Chọn FCU có đúng hai cổng HVAC chữ nhật đang mở (ESC để hủy):",
        selection_filter=MechanicalEquipmentSelectionFilter(),
    )
    if equip_elem is None:
        return

    try:
        ports = hvac_equipment_runner.get_equipment_hvac_ports_info(equip_elem)
    except ConnectionError as ex:
        forms.alert(str(ex), title="[PYKHANG] Canvas FCU")
        return

    if len(ports) != 2:
        forms.alert(
            "FCU phải có đúng hai cổng HVAC vật lý. Mô hình chưa bị thay đổi.",
            title="[PYKHANG] Canvas FCU",
        )
        return
    if any(port["shape"] != DB.ConnectorProfileType.Rectangular for port in ports):
        forms.alert(
            "Hai cổng HVAC của FCU phải là cổng chữ nhật để tạo Canvas vuông 2 đầu. Mô hình chưa bị thay đổi.",
            title="[PYKHANG] Canvas FCU",
        )
        return
    if any(port["is_connected"] for port in ports):
        forms.alert(
            "Cả hai cổng HVAC của FCU phải đang mở. Lệnh không gắn một đầu riêng lẻ.",
            title="[PYKHANG] Canvas FCU",
        )
        return

    if hasattr(DB, "TransactionGroup") and hasattr(DB, "Transaction"):
        return _run_canvas_native(
            doc, equip_elem, win, None, click_pt, attach_both=True
        )
    forms.alert(
        "Không hỗ trợ: môi trường thiếu API Transaction native; không gắn Canvas FCU.",
        title="[PYKHANG] Canvas FCU",
    )


def _run_canvas_native(doc, equip_elem, win, chosen_port_id, click_pt, attach_both=False):
    """Native path: explicit Start checks, verified Commit/post-Commit verify, and a state-aware
    rollback. A group/child that cannot be proven terminal is reported as unresolved, never as a
    rollback guarantee."""
    TS = DB.TransactionStatus
    if attach_both:
        group_name = "PyKhang: Gắn Canvas chữ nhật 2 đầu FCU"
        transaction_name = "Attach Two Rectangular Canvas to FCU"
    else:
        group_name = "PyKhang: Gắn Cổ bạt FCU/Quạt"
        transaction_name = "Attach Canvas to Equipment"
    tg = DB.TransactionGroup(doc, group_name)
    tx = DB.Transaction(doc, transaction_name)
    notes = []
    error = None
    res = None
    committed = False
    try:
        if tg.Start() != TS.Started:
            raise ConnectionError("Không mở được nhóm giao dịch (TransactionGroup.Start).")
        if tx.Start() != TS.Started:
            raise ConnectionError("Không mở được giao dịch (Transaction.Start).")
        _apply_canvas_failure_options(tx)  # Start resets options: apply AFTER it
        if attach_both:
            res = hvac_equipment_runner.execute_attach_canvas_to_both_ends(
                doc,
                equip_elem,
                win.canvas_sym,
                required_shape=DB.ConnectorProfileType.Rectangular,
            )
        else:
            res = hvac_equipment_runner.execute_attach_canvas(
                doc, equip_elem, win.canvas_sym, chosen_port_id=chosen_port_id, click_pt=click_pt
            )
        if tx.Commit() != TS.Committed:
            raise ConnectionError("Transaction không thể Commit.")
        committed = True
        # Post-Commit verification runs while the group can still roll back.
        if attach_both:
            hvac_equipment_runner.verify_attach_canvas_to_both_ends(
                doc,
                res,
                required_shape=DB.ConnectorProfileType.Rectangular,
            )
        elif isinstance(res, dict):
            hvac_equipment_runner.verify_attach_canvas(doc, res)
        if tg.Assimilate() != TS.Committed:
            raise ConnectionError("TransactionGroup không thể Assimilate.")
    except Exception as ex:
        error = ex
        notes.append("error: {}".format(ex))
    if error is None:
        for label, h in (("transaction", tx), ("group", tg)):
            try:
                h.Dispose()
            except Exception as ex:
                notes.append("{} Dispose raised: {}".format(label, ex))
        if attach_both:
            canvas_ids = [str(item["canvas_id"]) for item in res.get("canvas_results", [])]
            forms.alert(
                "Đã gắn Canvas chữ nhật vào cả hai đầu FCU.\n- Element ID: {}\n- Undo một lần sẽ hoàn tác cả hai.".format(
                    ", ".join(canvas_ids)
                ),
                title="[PYKHANG] Canvas FCU",
                warn_icon=False,
            )
        else:
            forms.alert(
                "Đã gắn và kết nối Cổ bạt vào cổng ID={} thành công.".format(res["connected_port_id"]),
                title="Thành công",
                warn_icon=False,
            )
        return
    outcome = _finish_native_canvas(tg, tx, notes)
    try:
        logger.error("Canvas attach failed (%s): %s | %s", outcome, error, "; ".join(notes))
    except Exception:
        pass
    if outcome == "reverted":
        action_name = "Canvas 2 đầu FCU" if attach_both else "Cổ bạt"
        forms.alert(
            "Không thể gắn {} (đã hoàn tác, xác nhận hoàn tất):\n{}".format(action_name, error),
            title="Cảnh báo",
        )
        return

    # outcome == "unresolved": Bounded rollback failed to reach terminal state.
    # Command MUST NOT return normally with open handles.
    raise RuntimeError("Giao dịch gắn Cổ bạt không thể đưa về trạng thái terminal an toàn ({}). Lệnh dừng khẩn cấp.".format("; ".join(notes)))


def _apply_canvas_failure_options(tx):
    """Autodesk: Start resets FailureHandlingOptions; call after a verified Start, before Commit/RollBack.
    Reads back and fails closed if clear-after-rollback / synchronous handling are not active."""
    opts = tx.GetFailureHandlingOptions()
    opts.SetClearAfterRollback(True)
    opts.SetForcedModalHandling(True)  # synchronous Commit/RollBack; Pending only occurs for modeless handling
    tx.SetFailureHandlingOptions(opts)
    got = tx.GetFailureHandlingOptions()
    if not (got.GetClearAfterRollback() and got.GetForcedModalHandling()):
        raise ConnectionError("Không kích hoạt được FailureHandlingOptions sau Start.")


def _finish_native_canvas(tg, tx, notes):
    """Bring owned handles to a verified terminal state; child before group. Returns outcome."""
    TS = DB.TransactionStatus
    terminal = (TS.RolledBack, TS.Committed, TS.Uninitialized)

    def _status(h):
        try:
            return h.GetStatus()
        except Exception:
            return None

    def _finish(h, label):
        # Autodesk contract: RollBack requires Started; Pending/unreadable is never retried.
        st = _status(h)
        if st in terminal:
            return True
        if st == TS.Started:
            try:
                notes.append("{} RollBack returned {}".format(label, h.RollBack()))
            except Exception as ex:
                notes.append("{} RollBack raised: {}".format(label, ex))
            st = _status(h)
            if st in terminal:
                return True
        notes.append("{} unresolved, status {} (no RollBack attempted unless Started)".format(label, st))
        return False

    if not _finish(tx, "transaction"):
        return "unresolved"
    if _status(tg) == TS.Committed:
        notes.append("group already committed; model changes persist")
        return "unresolved"
    if not _finish(tg, "group"):
        return "unresolved"
    for label, h in (("transaction", tx), ("group", tg)):
        try:
            h.Dispose()
        except Exception as ex:
            notes.append("{} Dispose raised: {}".format(label, ex))
    return "reverted"
