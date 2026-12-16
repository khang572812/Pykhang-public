# -*- coding: utf-8 -*-
from __future__ import unicode_literals
__title__ = "MEP Config"
__doc__ = "Trung tâm cấu hình Pykhang chuẩn BIM: Thiết lập quy chuẩn Ống gió, Chiller, Cấp thoát nước và Chữa cháy."
__author__ = "Pykhang"

import os
import json
import copy
import System
from pyrevit import revit, DB, forms, script
import settings_manager
import mep_quantity_setup
import support_family_library
import duct_joint_project
import water_material_rules
import mep_setup_checks
import mep_setup_inventory
import mep_setting_excel
import xlsx_tables
from water_config_editor import WaterConfigEditor

# Never turn WPF text into an IronPython byte-string before JSON persistence.
ui_text = mep_quantity_setup._clean_str

logger = script.get_logger()
doc = revit.doc

XAML_FILE = os.path.join(os.path.dirname(__file__), "MepConfig.xaml")
STATUS_MARKS = {
    mep_setup_checks.OK: (u"✓", "#4ADE80"),
    mep_setup_checks.WARN: (u"⚠", "#FACC15"),
    mep_setup_checks.ERROR: (u"✗", "#F87171"),
}
WATER_STEP_GROUPS = (
    ("chiller", u"CHILLER"),
    ("water_supply", u"CẤP NƯỚC"),
    ("drainage", u"THOÁT NƯỚC"),
    ("fire_protection", u"CHỮA CHÁY"),
)
# Machine-level keys of the support tools whose UI was removed: kept from the
# loaded settings, or filled with these defaults when absent.
HIDDEN_TOOL_DEFAULTS = (
    ("duct_hanger", ""),
    ("round_duct_hanger", ""),
    ("duct_spacing_mm", 2000.0),
    ("duct_spacing_small_mm", 2000.0),
    ("duct_spacing_med_mm", 1500.0),
    ("duct_spacing_large_mm", 1200.0),
    ("duct_rod_small", "M8"),
    ("duct_rod_med", "M10"),
    ("duct_rod_large", "M12"),
    ("duct_fitting_offset_mm", 300.0),
    ("duct_clearance_width_mm", 60.0),
    ("duct_fit_insulation", True),
    ("tray_hanger", ""),
    ("tray_spacing_mm", 1500.0),
    ("tray_fitting_offset_mm", 300.0),
    ("clearance_width_mm", 100.0),
    ("tray_rod", "M10"),
)


def get_element_name(elem):
    """Lấy tên FamilySymbol hoặc ElementType an toàn trên mọi phiên bản Revit (kể cả 2024/2025)."""
    try:
        if hasattr(elem, "Family") and elem.Family:
            fam_name = elem.Family.Name
            type_name = DB.Element.Name.__get__(elem)
            return "{} : {}".format(fam_name, type_name)
    except Exception:
        pass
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
    return "ID: {}".format(elem.Id.Value if hasattr(elem.Id, "Value") else elem.Id.IntegerValue)


def collect_support_symbols(target_doc=None, role=None):
    d = target_doc or doc
    if not d:
        return []
    try:
        return [(get_element_name(s), s.Id) for s in support_family_library.collect_symbols(d, role)]
    except Exception:
        return []


def collect_pipe_insulation_types(target_doc=None):
    """Lấy danh sách PipeInsulationType trong dự án."""
    d = target_doc or doc
    if not d:
        return []
    try:
        col = (DB.FilteredElementCollector(d)
               .OfClass(DB.Plumbing.PipeInsulationType)
               .WhereElementIsElementType())
        types = [(get_element_name(t), t.Id) for t in col]
        types.sort(key=lambda x: x[0])
        return types
    except Exception:
        return []


def collect_duct_insulation_types(target_doc=None):
    """Lấy danh sách DuctInsulationType trong dự án."""
    d = target_doc or doc
    if not d:
        return []
    try:
        col = (DB.FilteredElementCollector(d)
               .OfClass(DB.Mechanical.DuctInsulationType)
               .WhereElementIsElementType())
        types = [(get_element_name(t), t.Id) for t in col]
        types.sort(key=lambda x: x[0])
        return types
    except Exception:
        return []


def collect_piping_system_types(target_doc=None):
    """Lấy danh sách PipingSystemType trong dự án (name, id)."""
    d = target_doc or doc
    if not d:
        return []
    try:
        from Autodesk.Revit.DB.Plumbing import PipingSystemType
        col = (DB.FilteredElementCollector(d)
               .OfClass(PipingSystemType)
               .WhereElementIsElementType())
        types = []
        for st in col:
            p = st.get_Parameter(DB.BuiltInParameter.ALL_MODEL_TYPE_NAME)
            name = p.AsString() if p else ""
            if not name:
                p2 = st.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
                name = p2.AsString() if p2 else str(st.Id.Value if hasattr(st.Id, "Value") else st.Id.IntegerValue)
            types.append((name, st.Id))
        types.sort(key=lambda x: x[0])
        return types
    except Exception:
        return []


def collect_pipe_types(target_doc=None):
    """Lấy danh sách PipeType trong dự án."""
    d = target_doc or doc
    if not d:
        return []
    try:
        col = (DB.FilteredElementCollector(d)
               .OfClass(DB.Plumbing.PipeType)
               .WhereElementIsElementType())
        types = [(get_element_name(t), t.Id) for t in col]
        types.sort(key=lambda x: x[0])
        return types
    except Exception:
        return []


class MepConfigWindow(forms.WPFWindow):
    def __init__(self, support_symbols, pipe_insul_types, duct_insul_types, pipe_types=None, piping_system_types=None, doc=None):
        forms.WPFWindow.__init__(self, XAML_FILE)
        self.doc = doc if doc is not None else revit.doc
        if isinstance(support_symbols, dict):
            self.support_symbols_by_role = support_symbols
            self.support_symbols = support_symbols.get('duct', [])
        else:
            self.support_symbols = support_symbols
            self.support_symbols_by_role = {'duct': support_symbols, 'round_duct': support_symbols}
        self.pipe_insul_types = pipe_insul_types
        self.duct_insul_types = duct_insul_types
        self.pipe_types = pipe_types if pipe_types is not None else collect_pipe_types(self.doc)
        self.piping_system_types = piping_system_types if piping_system_types is not None else collect_piping_system_types(self.doc)
        self.alert_fn = None
        self.confirm_fn = None
        try:
            self.inventory = mep_setup_inventory.collect(self.doc)
        except Exception as ex:
            logger.warning("Không đọc được Type/Family của dự án để kiểm tra: {}".format(ex))
            self.inventory = {}

        # Header & Footer Controls
        self.header_bar = self.FindName("HeaderBar")
        self.btn_close = self.FindName("btnClose")
        self.btn_ok = self.FindName("btnOk")
        self.btn_cancel = self.FindName("btnCancel")
        self.btn_import = self.FindName("btnImportSpec")
        self.btn_export = self.FindName("btnExportSpec")
        self.btn_export_excel = self.FindName("btnExportExcel")
        self.btn_import_excel = self.FindName("btnImportExcel")

        # Step list (left) and step content host (right)
        self.lst_steps = self.FindName("lstSteps")
        self.step_host = self.FindName("stepHost")
        self.steps = []
        # P5: basis note + approval per step, stored with the project fabrication rules.
        self.txt_step_basis = self.FindName("txtStepBasis")
        self.chk_step_approved = self.FindName("chkStepApproved")
        self.setup_basis = {}
        self._current_step_id = None
        self._loading_basis = False

        # ==================== ỐNG GIÓ: bảng support_bands (bước Giá đỡ) ====================
        # sheet_bands / stiffening_bands / ei_rules no longer have UI: their data is
        # loaded into duct_tables and written back unchanged.
        self.dg_supports = self.FindName("dgDuctSupports")

        # Table data containers
        self.duct_tables = {}
        self.duct_dicts = {}
        self.cb_support_band_family = self.FindName("cbSupportBandFamily")
        self._loading_support_family = False
        self._loading_duct_ui = False
        self._support_family_choices = {}
        self._init_support_family_choices()
        if self.cb_support_band_family is not None:
            self.cb_support_band_family.SelectionChanged += self._on_support_family_changed
        self.selected_table_row = {
            "sheet_bands": 0,
            "stiffening_bands": 0,
            "support_bands": 0,
            "ei_rules": 0
        }
        self._raw_duct_malformed = {}

        self.dg_supports.SelectionChanged += lambda s, a: self._on_grid_selection_changed("support_bands", self.dg_supports)

        # ==================== HỆ THỐNG NƯỚC (CHILLER, CẤP THOÁT NƯỚC, CHỮA CHÁY) ====================
        self.water_editors = {}
        for sys_key, _label in WATER_STEP_GROUPS:
            self.water_editors[sys_key] = WaterConfigEditor(self, sys_key)

        # Khởi tạo dữ liệu cho các Combobox của Ống gió
        self._populate_combos()

        # Load cấu hình đã lưu
        self._load_saved_settings()

        from duct_config_editor import DuctConfigEditor
        from system_config_editor import SystemConfigEditor
        self.duct_config_editor = DuctConfigEditor(self)
        self.system_editor = SystemConfigEditor(self, self.duct_config_editor)
        self._build_steps()

        # Gắn sự kiện UI
        if self.header_bar:
            self.header_bar.MouseLeftButtonDown += self.on_drag_window
        if self.btn_close:
            self.btn_close.Click += self.on_cancel
        if self.btn_import:
            self.btn_import.Click += self.on_import_spec
        if self.btn_export:
            self.btn_export.Click += self.on_export_spec
        if self.btn_export_excel:
            self.btn_export_excel.Click += self.on_export_excel
        if self.btn_import_excel:
            self.btn_import_excel.Click += self.on_import_excel

        self.btn_ok.Click += self.on_ok
        self.btn_cancel.Click += self.on_cancel
        self.KeyDown += self.on_key_down

    def _build_steps(self):
        """Fill the step list: duct steps, then each water system's steps."""
        from System.Windows import Visibility, Thickness, FontWeights
        from System.Windows.Controls import ListBoxItem
        from System.Windows.Media import BrushConverter
        accent = BrushConverter().ConvertFromString("#38BDF8")

        duct_panels = [(title, panel) for _name, title, panel in self.duct_config_editor.panels]
        duct_panels.insert(3, (u"Giá đỡ", self.FindName("stepDuctSupport")))
        groups = [(u"PHÂN LOẠI HỆ", [(mep_setup_checks.SYSTEMS_STEP, self.system_editor.panels[0])]),
                  (u"ỐNG GIÓ", list(zip(mep_setup_checks.DUCT_STEPS, duct_panels)))]
        for sys_key, label in WATER_STEP_GROUPS:
            ids = [mep_setup_checks.water_step(sys_key, part) for part in mep_setup_checks.WATER_PARTS]
            groups.append((label, list(zip(ids, self.water_editors[sys_key].panels))))

        for group_index, (label, entries) in enumerate(groups):
            header = ListBoxItem(Content=label, IsEnabled=False, Focusable=False)
            header.Foreground = accent
            header.FontWeight = FontWeights.Bold
            header.FontSize = 11
            header.Margin = Thickness(0, 10 if group_index else 4, 0, 2)
            self.lst_steps.Items.Add(header)
            for number, (step_id, (title, panel)) in enumerate(entries, 1):
                if panel.Parent is None:
                    self.step_host.Children.Add(panel)
                panel.Visibility = Visibility.Collapsed
                item = ListBoxItem(Content=u"{}. {}".format(number, title))
                item.Tag = len(self.steps)
                self.steps.append(dict(group=label, title=title, number=number, panel=panel,
                                       step_id=step_id, item=item))
                self.lst_steps.Items.Add(item)

        self._refresh_status()
        self.lst_steps.SelectionChanged += self._on_step_changed
        self.chk_step_approved.Checked += self._on_basis_changed
        self.chk_step_approved.Unchecked += self._on_basis_changed
        self.txt_step_basis.LostFocus += self._on_basis_changed
        self.lst_steps.SelectedIndex = 1  # first step under the first header

    def _selected_step(self):
        item = self.lst_steps.SelectedItem
        if item is None or item.Tag is None:
            return None
        return self.steps[int(item.Tag)]

    def _on_step_changed(self, sender, args):
        from System.Windows import Visibility
        current = self._selected_step()
        if current is None:
            return
        self._store_basis()
        self._current_step_id = current["step_id"]
        self._load_basis()
        # Joint codes added in "Ma trận nối" become choices of the spec rows.
        self.duct_config_editor.refresh_joint_choices()
        self._refresh_status()
        for step in self.steps:
            step["panel"].Visibility = Visibility.Visible if step is current else Visibility.Collapsed
        self._show_step_status(current)

    def _store_basis(self):
        """Keep what the leader typed for the step being left."""
        if self._loading_basis or not self._current_step_id or self.txt_step_basis is None:
            return
        self.setup_basis[self._current_step_id] = {
            "note": ui_text(self.txt_step_basis.Text or u"").strip(),
            "approved": bool(self.chk_step_approved.IsChecked),
        }

    def _load_basis(self):
        if self.txt_step_basis is None:
            return
        entry = self.setup_basis.get(self._current_step_id) or {}
        self._loading_basis = True
        try:
            self.txt_step_basis.Text = ui_text(entry.get("note") or u"")
            self.chk_step_approved.IsChecked = bool(entry.get("approved"))
        finally:
            self._loading_basis = False

    def _on_basis_changed(self, sender, args):
        if self._loading_basis:
            return
        self._store_basis()
        self._refresh_status()

    def _step_titles(self):
        return [(s["step_id"], u"{} · {}. {}".format(s["group"], s["number"], s["title"])) for s in self.steps]

    def _refresh_status(self, cfg=None):
        """Re-evaluate every step from the current UI and update the step list marks."""
        from System.Windows.Media import BrushConverter
        try:
            if cfg is None:
                cfg = self._collect_ui_to_dict()
            self.step_results = mep_setup_checks.evaluate(cfg, self.inventory)
            self.status_error = None
        except Exception as ex:
            # Half-typed input (e.g. an invalid W condition): keep the last marks.
            self.status_error = ui_text(ex)
        converter = BrushConverter()
        for step in self.steps:
            status = getattr(self, "step_results", {}).get(step["step_id"], {}).get("status")
            mark, color = STATUS_MARKS.get(status, (u"·", "#CBD5E1"))
            step["item"].Content = u"{} {}. {}".format(mark, step["number"], step["title"])
            step["item"].Foreground = converter.ConvertFromString(color)
        current = self._selected_step()
        if current is not None:
            self._show_step_status(current)

    def _show_step_status(self, step):
        box = self.FindName("txtStepStatus")
        if box is None:
            return
        lines = []
        if getattr(self, "status_error", None):
            lines.append(u"✗ Chưa kiểm tra được: " + self.status_error)
        result = getattr(self, "step_results", {}).get(step["step_id"])
        if result is not None:
            if result["status"] == mep_setup_checks.OK:
                lines.append(u"✓ Bước này đã đủ thông tin.")
            for level, text in result["messages"]:
                lines.append((u"✗ " if level == mep_setup_checks.ERROR else u"⚠ ") + text)
        box.Text = u"\n".join(lines)

    def _populate_combos(self):
        # Status & operator combo choices for duct tables and dicts
        all_status_combos = [
            "cbDct_sheet_bands_status", "cbDct_stiffening_bands_status",
            "cbDct_support_bands_status", "cbDct_ei_rules_status",
            "cbDct_stiffening_layout_status", "cbDct_support_setup_status",
            "cbDct_ei_setup_status"
        ]
        for sc_name in all_status_combos:
            sc = getattr(self, sc_name, None) or (self.FindName(sc_name) if hasattr(self, "FindName") else None)
            if sc and hasattr(sc, "Items"):
                for st in mep_quantity_setup.VALID_STATUSES:
                    sc.Items.Add(st)
                sc.SelectedIndex = 0

        all_min_op_combos = [
            "cbDct_sheet_bands_min_op", "cbDct_stiffening_bands_min_op",
            "cbDct_support_bands_min_op", "cbDct_ei_rules_w_min_op"
        ]
        for op_name in all_min_op_combos:
            op_c = getattr(self, op_name, None) or (self.FindName(op_name) if hasattr(self, "FindName") else None)
            if op_c and hasattr(op_c, "Items"):
                for o in ["", ">=", ">", "≥"]:
                    op_c.Items.Add(o)
                op_c.SelectedIndex = 0

        all_max_op_combos = [
            "cbDct_sheet_bands_max_op", "cbDct_stiffening_bands_max_op",
            "cbDct_support_bands_max_op", "cbDct_ei_rules_w_max_op"
        ]
        for op_name in all_max_op_combos:
            op_c = getattr(self, op_name, None) or (self.FindName(op_name) if hasattr(self, "FindName") else None)
            if op_c and hasattr(op_c, "Items"):
                for o in ["", "<=", "<", "≤"]:
                    op_c.Items.Add(o)
                op_c.SelectedIndex = 0

    def _select_combo_item(self, combo, text):
        if not combo or text is None or text == "":
            return
        text_str = ui_text(text)
        if text_str.endswith(".0"):
            text_str = text_str[:-2]
        for i, item in enumerate(combo.Items):
            if ui_text(item) == text_str or ui_text(item) == ui_text(text):
                combo.SelectedIndex = i
                return
        combo.Text = text_str

    def _populate_datagrid(self, grid, table_key):
        if not grid:
            return
        rows = self.duct_tables.get(table_key, [])
        ei_setup = self.duct_dicts.get("ei_setup", {})
        cols, display_rows = mep_quantity_setup.duct_table_display(table_key, rows, ei_setup)
        if table_key == "support_bands":
            cols = list(cols) + ["Khoảng cách giá đỡ (mm)"]
            display_rows = [list(values) + [row.get("spacing_h_mm", "") if isinstance(row, dict) else ""]
                            for values, row in zip(display_rows, rows)]
        try:
            import clr
            clr.AddReference('System.Data')
            from System.Data import DataTable
            from System import String, Int32
            dt = DataTable(table_key)
            dt.Columns.Add("SourceIndex", Int32)
            for i in range(len(cols)):
                dt.Columns.Add("C{}".format(i), String)
            for source_index, r_vals in enumerate(display_rows):
                r = dt.NewRow()
                r["SourceIndex"] = source_index
                for i, val in enumerate(r_vals):
                    if i < len(cols):
                        r["C{}".format(i)] = ui_text(val) if val is not None else ""
                dt.Rows.Add(r)
            grid.ItemsSource = dt.DefaultView
            if len(rows) > 0 and getattr(grid, "SelectedIndex", -1) < 0:
                grid.SelectedIndex = 0
        except Exception:
            class RowItem(object):
                def __init__(self, idx, cells):
                    self.Index = idx
                    self.SourceIndex = idx
                    for i, v in enumerate(cells):
                        setattr(self, "C{}".format(i), ui_text(v) if v is not None else "")
            items = [RowItem(idx, r_vals) for idx, r_vals in enumerate(display_rows)]
            grid.ItemsSource = items
            if len(items) > 0 and getattr(grid, "SelectedIndex", -1) < 0:
                grid.SelectedIndex = 0

    def _on_grid_selection_changed(self, table_key, grid):
        if not grid:
            return
        if getattr(self, "_loading_duct_ui", False):
            return
        try:
            sel_idx = getattr(grid, "SelectedIndex", -1)
            item = getattr(grid, "SelectedItem", None)
            if item is not None:
                if hasattr(item, "Row"):
                    sel_idx = int(item.Row["SourceIndex"])
                elif hasattr(item, "SourceIndex"):
                    sel_idx = item.SourceIndex
            if sel_idx >= 0 and sel_idx != self.selected_table_row.get(table_key, 0):
                self._save_editor_to_selected_row(table_key)
                self.selected_table_row[table_key] = sel_idx
                self._load_selected_row_to_editor(table_key)
        except Exception:
            pass

    def _init_support_family_choices(self):
        """Chỉ cache lựa chọn đã nạp trong model, không tự chọn theo tên."""
        choices = {}
        target_doc = getattr(self, "doc", doc)
        if not target_doc:
            self._support_family_choices = {}
            return
        for label, element_id in self.support_symbols:
            try:
                symbol = target_doc.GetElement(element_id)
                if symbol is None:
                    continue
                display = mep_quantity_setup._clean_str(label)
                if display in choices:
                    display += " [{}]".format(symbol.UniqueId[-8:])
                choices[display] = {
                    "symbol_unique_id": symbol.UniqueId,
                    "family_name": mep_quantity_setup._clean_str(symbol.FamilyName),
                    "display_name": mep_quantity_setup._clean_str(label),
                }
            except Exception:
                pass
        self._support_family_choices = choices

    def _load_support_family(self, row):
        combo = getattr(self, "cb_support_band_family", None)
        if combo is None:
            return
        self._loading_support_family = True
        try:
            combo.Items.Clear()
            empty = "Chưa chọn Family"
            combo.Items.Add(empty)
            labels = sorted(self._support_family_choices.keys())
            for label in labels:
                combo.Items.Add(label)
            reference = row.get("support_family") if isinstance(row, dict) else None
            selected = empty
            if isinstance(reference, dict) and reference.get("symbol_unique_id"):
                uid = reference["symbol_unique_id"]
                selected = next((label for label in labels if self._support_family_choices[label]["symbol_unique_id"] == uid), None)
            elif reference:
                selected = None
            if selected is None:
                selected = "Không tìm thấy trong bộ lọc REE · " + mep_quantity_setup.support_family_label(row)
                combo.Items.Add(selected)
            self._support_family_loaded_label = selected
            self._support_family_loaded_reference = copy.deepcopy(reference)
            combo.SelectedItem = selected
            caption = self.FindName("txtSupportFamilyBand")
            if caption is not None:
                caption.Text = "Family/Type cho dải {}:".format(row.get("source_label", "đang chọn"))
        finally:
            self._loading_support_family = False

    def _save_support_family(self, row):
        combo = getattr(self, "cb_support_band_family", None)
        if combo is None or getattr(self, "_loading_support_family", False):
            return
        selected = combo.SelectedItem
        if selected is None or selected == getattr(self, "_support_family_loaded_label", None):
            return
        if selected == "Chưa chọn Family":
            row.pop("support_family", None)
        elif selected in self._support_family_choices:
            row["support_family"] = copy.deepcopy(self._support_family_choices[selected])
        else:
            return
        self._support_family_loaded_label = selected
        if not hasattr(self, "_table_user_modified"):
            self._table_user_modified = {}
        self._table_user_modified["support_bands"] = True
        grid = getattr(self, "dg_supports", None)
        view = getattr(grid, "ItemsSource", None) if grid is not None else None
        idx = self.selected_table_row.get("support_bands", 0)
        if view is not None and hasattr(view, "Table"):
            view.Table.Rows[idx]["C8"] = mep_quantity_setup.support_family_label(row)

    def _on_support_family_changed(self, sender, args):
        if getattr(self, "_loading_support_family", False) or getattr(self, "_loading_duct_ui", False):
            return
        idx = self.selected_table_row.get("support_bands", 0)
        rows = self.duct_tables.get("support_bands", [])
        if 0 <= idx < len(rows) and isinstance(rows[idx], dict):
            self._save_support_family(rows[idx])

    def _find_duct_control(self, key, field):
        candidates = mep_quantity_setup.duct_control_candidates(key, field) if hasattr(mep_quantity_setup, "duct_control_candidates") else [mep_quantity_setup.duct_control_name(key, field)]
        for name in candidates:
            ctrl = getattr(self, name, None)
            if ctrl is None and hasattr(self, "FindName"):
                try:
                    ctrl = self.FindName(name)
                except Exception:
                    ctrl = None
            if ctrl is not None:
                return ctrl
        return None

    def _load_selected_row_to_editor(self, table_key):
        idx = self.selected_table_row.get(table_key, 0)
        rows = self.duct_tables.get(table_key, [])
        if not (0 <= idx < len(rows)):
            return
        row = rows[idx]
        if not isinstance(row, dict):
            return
        spec = mep_quantity_setup.DUCT_TABLE_SPECS.get(table_key)
        if not spec:
            return
        if table_key == "support_bands" and callable(getattr(self, "_load_support_family", None)):
            self._load_support_family(row)
        for name, caption, kind in spec["fields"]:
            ctrl = self._find_duct_control(table_key, name)
            if ctrl is not None:
                val = row.get(name)
                is_na = mep_quantity_setup._is_na(row, name)
                txt = mep_quantity_setup.format_field_text(kind, val, na=is_na)
                if hasattr(ctrl, "SelectedIndex") and hasattr(ctrl, "Items"):
                    if txt == "":
                        ctrl.SelectedIndex = -1
                        ctrl.Text = ""
                    else:
                        self._select_combo_item(ctrl, txt)
                elif hasattr(ctrl, "Text"):
                    ctrl.Text = txt
                elif hasattr(ctrl, "SelectedItem"):
                    self._select_combo_item(ctrl, txt)

    def _save_editor_to_selected_row(self, table_key):
        idx = self.selected_table_row.get(table_key, 0)
        rows = self.duct_tables.get(table_key, [])
        if not (0 <= idx < len(rows)):
            return
        row = rows[idx]
        if not isinstance(row, dict):
            return
        spec = mep_quantity_setup.DUCT_TABLE_SPECS.get(table_key)
        if not spec:
            return
        if table_key == "support_bands" and callable(getattr(self, "_save_support_family", None)):
            self._save_support_family(row)
        for name, caption, kind in spec["fields"]:
            if table_key == "support_bands" and name in ("spacing_h_mm", "spacing_v_mm", "status", "confirm_note", "note"):
                continue
            ctrl = self._find_duct_control(table_key, name)
            if ctrl is not None:
                if hasattr(ctrl, "Text") and not hasattr(ctrl, "SelectedIndex"):
                    raw_txt = ctrl.Text
                else:
                    raw_txt = ctrl.Text if (hasattr(ctrl, "Text") and ctrl.Text) else (getattr(ctrl, "SelectedItem", "") or "")
                txt = ui_text(raw_txt or "").strip()
                old_val = row.get(name)
                mep_quantity_setup.set_row_field(row, name, kind, txt)
                if row.get(name) != old_val:
                    if not hasattr(self, "_table_user_modified"):
                        self._table_user_modified = {}
                    self._table_user_modified[table_key] = True

    def _load_duct_dicts_to_ui(self):
        if not hasattr(self, "_dict_initial_snapshots"):
            self._dict_initial_snapshots = {}
        for key in mep_quantity_setup.DUCT_DICT_KEYS:
            d = self.duct_dicts.get(key, {})
            spec = mep_quantity_setup.DUCT_DICT_SPECS.get(key)
            if not spec:
                continue
            snap = {}
            for name, caption, kind in spec["fields"]:
                ctrl = self._find_duct_control(key, name)
                if ctrl is not None:
                    val = d.get(name) if isinstance(d, dict) else None
                    txt = mep_quantity_setup.format_field_text(kind, val)
                    if hasattr(ctrl, "SelectedIndex") and hasattr(ctrl, "Items"):
                        self._select_combo_item(ctrl, txt)
                    elif hasattr(ctrl, "Text"):
                        ctrl.Text = txt
                    elif hasattr(ctrl, "SelectedItem"):
                        self._select_combo_item(ctrl, txt)
                    if hasattr(ctrl, "Text") and not hasattr(ctrl, "SelectedIndex"):
                        cur = ctrl.Text
                    else:
                        cur = ctrl.Text if (hasattr(ctrl, "Text") and ctrl.Text) else (getattr(ctrl, "SelectedItem", "") or "")
                    snap[name] = ui_text(cur or "").strip()
            self._dict_initial_snapshots[key] = snap

    def _collect_duct_dicts_from_ui(self):
        for key in mep_quantity_setup.DUCT_DICT_KEYS:
            d = self.duct_dicts.get(key, {})
            if not isinstance(d, dict):
                d = {}
            spec = mep_quantity_setup.DUCT_DICT_SPECS.get(key)
            if not spec:
                continue
            snap = getattr(self, "_dict_initial_snapshots", {}).get(key, {})
            any_changed = False
            for name, caption, kind in spec["fields"]:
                ctrl = self._find_duct_control(key, name)
                if ctrl is not None:
                    if hasattr(ctrl, "Text") and not hasattr(ctrl, "SelectedIndex"):
                        raw_txt = ctrl.Text
                    else:
                        raw_txt = ctrl.Text if (hasattr(ctrl, "Text") and ctrl.Text) else (getattr(ctrl, "SelectedItem", "") or "")
                    txt = ui_text(raw_txt or "").strip()
                    if name in snap and txt != snap[name]:
                        any_changed = True
                    val, na = mep_quantity_setup.parse_field_text(kind, txt)
                    d[name] = val
            if any_changed:
                if not hasattr(self, "_dict_user_modified"):
                    self._dict_user_modified = {}
                self._dict_user_modified[key] = True
            self.duct_dicts[key] = d

    def _get_default_dict(self):
        defaults = {
            # Duct & Tray Support
            "duct_hanger": "",
            "round_duct_hanger": "",
            "duct_spacing_mm": 2000.0,
            "duct_spacing_small_mm": 2000.0,
            "duct_spacing_med_mm": 1500.0,
            "duct_spacing_large_mm": 1200.0,
            "duct_rod_small": "M8",
            "duct_rod_med": "M10",
            "duct_rod_large": "M12",
            "duct_fitting_offset_mm": 300.0,
            "duct_clearance_width_mm": 60.0,
            "duct_fit_insulation": True,

            "tray_hanger": "",
            "tray_spacing_mm": 1500.0,
            "tray_fitting_offset_mm": 300.0,
            "clearance_width_mm": 100.0,
            "tray_rod": "M10",

            # Water systems default
            "water_systems": water_material_rules.default_water_config(),
        }
        # Populate legacy flat keys for backward compatibility
        defaults = water_material_rules.populate_legacy_keys_from_water(defaults)
        return defaults

    def _apply_dict_to_ui(self, cfg):
        previous_loading = getattr(self, "_loading_duct_ui", False)
        self._loading_duct_ui = True
        self._table_user_modified = {}
        self._dict_user_modified = {}
        self._dict_initial_snapshots = {}
        self.selected_table_row = dict((k, 0) for k in mep_quantity_setup.DUCT_TABLE_KEYS)
        try:
            if isinstance(cfg, dict):
                self.loaded_raw_cfg = copy.deepcopy(cfg)
            elif not hasattr(self, "loaded_raw_cfg") or self.loaded_raw_cfg is None:
                self.loaded_raw_cfg = {}

            q_setup = cfg.get("quantity_setup") if isinstance(cfg, dict) else None
            q_dict = q_setup if isinstance(q_setup, dict) else {}
            d = q_dict.get("duct") if isinstance(q_dict.get("duct"), dict) else {}
            self.setup_basis = copy.deepcopy(mep_setup_checks.setup_basis(cfg if isinstance(cfg, dict) else {}))
            if hasattr(self, "txt_step_basis"):
                self._load_basis()

            # Duct tables and dicts (quantity_setup.duct)
            raw_duct_root = q_dict.get("duct")
            if raw_duct_root is not None and not isinstance(raw_duct_root, dict):
                self.duct_tables = {}
                self.duct_dicts = {}
                self._raw_duct_malformed = {}
            else:
                source_defaults = mep_quantity_setup.source_duct_tables()
                self.duct_tables = {}
                self._raw_duct_malformed = {}
                for key in mep_quantity_setup.DUCT_TABLE_KEYS:
                    if key in d:
                        raw_val = d[key]
                        if raw_val is not None and not isinstance(raw_val, list):
                            self._raw_duct_malformed[key] = copy.deepcopy(raw_val)
                            self.duct_tables[key] = []
                        elif isinstance(raw_val, list):
                            self.duct_tables[key] = copy.deepcopy(raw_val)
                        else:
                            self.duct_tables[key] = copy.deepcopy(source_defaults.get(key, []))
                    else:
                        self.duct_tables[key] = copy.deepcopy(source_defaults.get(key, []))

                self.duct_dicts = {}
                for key in mep_quantity_setup.DUCT_DICT_KEYS:
                    if key in d:
                        raw_val = d[key]
                        if raw_val is not None and not isinstance(raw_val, dict):
                            self._raw_duct_malformed[key] = copy.deepcopy(raw_val)
                            self.duct_dicts[key] = {}
                        elif isinstance(raw_val, dict):
                            self.duct_dicts[key] = copy.deepcopy(raw_val)
                        else:
                            self.duct_dicts[key] = copy.deepcopy(source_defaults.get(key, {}))
                    else:
                        self.duct_dicts[key] = copy.deepcopy(source_defaults.get(key, {}))

            # Only support_bands has a grid; other duct tables keep their data without UI.
            self._populate_datagrid(self.dg_supports, "support_bands")
            for key in mep_quantity_setup.DUCT_TABLE_KEYS:
                self._load_selected_row_to_editor(key)
            self._load_duct_dicts_to_ui()

            if hasattr(self, "duct_config_editor"):
                self.duct_config_editor.load(cfg)

            # 2. Áp dụng Tabs Hệ thống nước (Chiller, Cấp nước, Thoát nước, Chữa cháy)
            if hasattr(self, "water_editors") and self.water_editors:
                for sys_key, ed in self.water_editors.items():
                    ed.load(cfg)
            if hasattr(self, "system_editor"):
                self.system_editor.load(cfg)
        finally:
            self._loading_duct_ui = previous_loading

    def _collect_ui_to_dict(self):
        """Build the config to save.

        Start from the loaded config so keys without UI (legacy duct bands and
        scalars, tray, hidden support-tool keys, unknown keys) are kept as is,
        then overlay what the visible steps edit.
        """
        raw = getattr(self, "loaded_raw_cfg", None)
        raw = raw if isinstance(raw, dict) else {}
        res = copy.deepcopy(raw)
        for key, default in HIDDEN_TOOL_DEFAULTS:
            res.setdefault(key, default)

        raw_qs = raw.get("quantity_setup")
        loaded_qs = copy.deepcopy(raw_qs) if isinstance(raw_qs, dict) else {}

        # Visible duct tables (support_bands) and dicts: commit the row editor first.
        for key in mep_quantity_setup.DUCT_TABLE_KEYS:
            self._save_editor_to_selected_row(key)
        self._collect_duct_dicts_from_ui()

        raw_duct = raw_qs.get("duct") if isinstance(raw_qs, dict) else None
        if raw_duct is not None and not isinstance(raw_duct, dict):
            # Malformed legacy section: keep it; DuctConfigEditor.collect reports it.
            loaded_qs["duct"] = copy.deepcopy(raw_duct)
        else:
            d_sec = copy.deepcopy(raw_duct) if isinstance(raw_duct, dict) else {}
            malformed = getattr(self, "_raw_duct_malformed", {})
            for key in mep_quantity_setup.DUCT_TABLE_KEYS:
                if malformed.get(key) is not None and not self._table_user_modified.get(key, False):
                    d_sec[key] = copy.deepcopy(malformed[key])
                elif key in self.duct_tables:
                    d_sec[key] = copy.deepcopy(self.duct_tables[key])
            for key in mep_quantity_setup.DUCT_DICT_KEYS:
                if malformed.get(key) is not None and not self._dict_user_modified.get(key, False):
                    d_sec[key] = copy.deepcopy(malformed[key])
                elif key in self.duct_dicts:
                    d_sec[key] = copy.deepcopy(self.duct_dicts[key])
            if isinstance(d_sec.get("support_setup"), dict):
                d_sec["support_setup"]["size_basis"] = "width"
            for key in mep_quantity_setup.LEGACY_DUCT_KEYS:
                d_sec.pop(key, None)
            loaded_qs["duct"] = d_sec

        res["quantity_setup"] = loaded_qs
        res = self.duct_config_editor.collect(res)
        for sys_key, ed in self.water_editors.items():
            res = ed.collect(res)
        # Classification last: it writes into the fabrication rules and water systems built above.
        res = self.system_editor.collect(res)
        self._store_basis()
        duct = res.get("quantity_setup", {}).get("duct")
        if isinstance(duct, dict):
            duct.setdefault("fabrication_rules", {})[mep_setup_checks.BASIS_KEY] = copy.deepcopy(self.setup_basis)

        # Cung cấp giá trị cho các khóa phẳng kế thừa (legacy keys) cho downstream tools
        res = water_material_rules.populate_legacy_keys_from_water(res)
        return res

    def _load_saved_settings(self):
        defaults = self._get_default_dict()
        cfg = settings_manager.load_settings("MepConfig", defaults)
        cfg = water_material_rules.migrate_legacy_settings(cfg)
        target_doc = getattr(self, "doc", doc)
        cfg = duct_joint_project.overlay(target_doc, cfg)
        cfg = water_material_rules.overlay(target_doc, cfg)
        self.loaded_raw_cfg = copy.deepcopy(cfg)
        self._apply_dict_to_ui(cfg)

    def on_import_spec(self, sender, args):
        old_raw_cfg = copy.deepcopy(getattr(self, "loaded_raw_cfg", {}))
        try:
            file_path = forms.pick_file(file_ext="json", title="Chọn file cấu hình BIM Spec (.json)")
            if not file_path:
                return
            if not os.path.exists(file_path):
                forms.alert("File không tồn tại: {}".format(file_path), title="Pykhang MEP Config")
                return
            data = settings_manager._read_json_file(file_path)
            if not isinstance(data, dict):
                forms.alert("Nội dung file JSON không hợp lệ (phải là JSON Object).", title="Pykhang MEP Config")
                return

            data = water_material_rules.migrate_legacy_settings(data)
            self._apply_dict_to_ui(data)
            self._refresh_status()

            if "quantity_setup" in data:
                qs = data.get("quantity_setup")
                if isinstance(qs, dict):
                    is_valid, errs = mep_quantity_setup.validate_quantity_setup(qs)
                    if not is_valid:
                        forms.alert("Cảnh báo: Cấu hình quy cách gia công nạp vào có lỗi:\n- " + "\n- ".join(errs[:5]), title="Pykhang MEP Config")
            forms.alert("Đã nạp cấu hình dự án từ file JSON thành công!", title="Pykhang MEP Config")
        except Exception as ex:
            self.loaded_raw_cfg = old_raw_cfg
            forms.alert("Lỗi khi nạp file JSON: {}".format(ex), title="Pykhang MEP Config")

    def on_export_spec(self, sender, args):
        try:
            file_path = forms.save_file(file_ext="json", default_name="Pykhang_MEP_BIM_Spec.json", title="Lưu cấu hình BIM Spec ra file (.json)")
            if file_path:
                cfg = self._collect_ui_to_dict()
                q_setup = cfg.get("quantity_setup", {})
                cfg["quantity_setup"] = mep_quantity_setup.normalize_quantity_setup(q_setup)
                to_save = mep_quantity_setup.sanitize_for_persistence(cfg)
                settings_manager._write_json_file(file_path, to_save)
                forms.alert("Đã xuất file quy chuẩn BIM (.json) thành công!", title="Pykhang MEP Config")
        except Exception as ex:
            forms.alert("Lỗi khi xuất file JSON: {}".format(ex), title="Pykhang MEP Config")

    # ------------------------------------------------------------------ P6: Excel
    def _support_label_for(self, row):
        """Label of the Family chosen for a duct support band, as listed in the step combo."""
        uid = (row.get("support_family") or {}).get("symbol_unique_id")
        for label, choice in self._support_family_choices.items():
            if uid and choice.get("symbol_unique_id") == uid:
                return label
        return mep_quantity_setup.support_family_label(row)

    def _excel_context(self):
        editor = self.duct_config_editor
        return {
            "duct_types": dict((label, entry) for label, entry in editor.type_choices.items()
                               if isinstance(entry, dict) and entry.get("duct_type_unique_id")),
            "duct_type_label": editor._type_label,
            "support_families": self._support_family_choices,
            "support_label": self._support_label_for,
            "mechanical_system_types": self.inventory.get("mechanical_system_types") or [],
            "piping_system_types": self.inventory.get("piping_system_types") or [],
            "step_titles": self._step_titles(),
        }

    def on_export_excel(self, sender, args):
        try:
            cfg = self._collect_ui_to_dict()
            path = forms.save_file(file_ext="xlsx", default_name="Pykhang_MEP_Setting.xlsx",
                                   title="Xuất thiết lập MEP Setting ra Excel")
            if not path:
                return
            tables = mep_setting_excel.to_tables(cfg, self._excel_context())
            xlsx_tables.write(path, tables)
            self._alert(u"Đã xuất {} sheet ra:\n{}\n\nSửa trong Excel rồi bấm 'Nhập Excel' để nạp lại.".format(
                len(tables), path))
        except Exception as ex:
            self._alert(u"Không xuất được Excel (file có đang mở không?):\n{}".format(ex))

    def on_import_excel(self, sender, args):
        try:
            path = forms.pick_file(file_ext="xlsx", title="Chọn file Excel thiết lập MEP Setting")
            if not path:
                return
            tables = xlsx_tables.read(path)
            known = [name for name, _h, _r, _w in mep_setting_excel.to_tables({}, self._excel_context())]
            present = [name for name in known if name in tables]
            if not present:
                self._alert(u"File không có sheet nào của MEP Setting (cần xuất bằng nút 'Xuất Excel').")
                return
            cfg, errors = mep_setting_excel.from_tables(self._collect_ui_to_dict(), tables, self._excel_context())
            msg = u"Sẽ thay {} bảng theo file:\n  {}".format(len(present), u"\n  ".join(present))
            if errors:
                msg += u"\n\n{} dòng lỗi bị bỏ qua:\n".format(len(errors)) + u"\n".join(errors[:15])
                if len(errors) > 15:
                    msg += u"\n..."
            msg += u"\n\nÁp dụng lên cửa sổ? (chưa ghi vào dự án cho tới khi bấm Lưu)"
            if not self._confirm(msg, title="Nhập Excel"):
                return
            self._apply_dict_to_ui(cfg)
            self._refresh_status()
        except Exception as ex:
            self._alert(u"Không nhập được file Excel:\n{}".format(ex))

    def on_drag_window(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass

    def on_key_down(self, sender, args):
        try:
            from System.Windows.Input import Key
            # Enter is left to the focused control (TextBox/DataGrid); saving
            # needs an explicit click on Lưu so a stray Enter cannot close the dialog.
            if args.Key == Key.Escape:
                self.on_cancel(sender, args)
        except Exception:
            pass

    def on_cancel(self, sender, args):
        self.Close()

    def _alert(self, msg, title="Pykhang MEP Config"):
        if getattr(self, "alert_fn", None) is not None:
            self.alert_fn(msg, title=title)
        else:
            forms.alert(msg, title=title)

    def _confirm(self, msg, title="Pykhang MEP Config"):
        if getattr(self, "confirm_fn", None) is not None:
            return self.confirm_fn(msg, title=title)
        return bool(forms.alert(msg, title=title, yes=True, no=True))

    def _confirm_incomplete(self, cfg):
        """Saving an unfinished setup is allowed; show what is still missing first."""
        self._refresh_status(cfg)
        lines = mep_setup_checks.summary_lines(getattr(self, "step_results", {}), self._step_titles())
        if not lines:
            return True
        return self._confirm(u"Thiết lập chưa đủ ở các bước:\n" + u"\n".join(lines)
                             + u"\n\nCác lệnh dùng MEP Setting sẽ cảnh báo khi gặp phần còn thiếu.\nVẫn lưu?")

    def on_ok(self, sender, args):
        try:
            cfg = self._collect_ui_to_dict()
            q_setup = cfg.get("quantity_setup", {})
            is_valid, errors = mep_quantity_setup.validate_quantity_setup(q_setup)
            if not is_valid:
                self._alert("Cấu hình quy cách ống gió chưa hợp lệ:\n• " + "\n• ".join(errors), title="Pykhang MEP Config")
                return

            is_water_valid, water_errors = water_material_rules.validate_water_config(cfg)
            if not is_water_valid:
                self._alert("Cấu hình quy cách hệ nước chưa hợp lệ:\n• " + "\n• ".join(water_errors), title="Pykhang MEP Config")
                return
            if not self._confirm_incomplete(copy.deepcopy(cfg)):
                return

            # Chuẩn hóa dữ liệu quy cách
            cfg["quantity_setup"] = mep_quantity_setup.normalize_quantity_setup(q_setup)
            to_save = mep_quantity_setup.sanitize_for_persistence(cfg)
            project_specs = copy.deepcopy(to_save['quantity_setup']['duct']['fabrication_rules'])
            to_save['quantity_setup']['duct']['fabrication_rules'].pop('connection_matrix', None)
            to_save['quantity_setup']['duct']['fabrication_rules'].pop('order_rules', None)
            to_save['quantity_setup']['duct']['fabrication_rules'].pop('system_types', None)
            to_save['quantity_setup']['duct']['fabrication_rules'].pop('setup_basis', None)
            from duct_type_rules import strip_project_types
            strip_project_types(to_save)

            # Payload dự án đầy đủ lưu vào Revit ExtensibleStorage (bao gồm catalog và requisitions riêng của dự án)
            water_project_payload = copy.deepcopy(to_save.get('water_systems', {}))

            # Loại bỏ requisitions và định danh dự án khỏi cấu hình máy để chống rò rỉ dữ liệu giữa các dự án
            to_save = water_material_rules.sanitize_water_for_machine_settings(to_save)

            # Lưu lại cấu hình máy trước khi thay đổi để khôi phục nếu thất bại
            prior_settings = settings_manager.load_settings("MepConfig", {})

            target_doc = getattr(self, "doc", doc)

            # Mở TransactionGroup đồng bộ và duy trì mở trong suốt quá trình ghi và xác minh
            tg = None
            if target_doc:
                tg = DB.TransactionGroup(target_doc, "[PYKHANG] Cấu hình MEP & Quy cách dự án")
                tg.Start()

            try:
                # 1. Lưu vào ExtensibleStorage của dự án trong TransactionGroup
                if target_doc:
                    duct_joint_project.save_project(target_doc, project_specs)
                    water_material_rules.save_project(target_doc, water_project_payload)

                # 2. Ghi cấu hình máy ra đĩa
                settings_manager.save_settings("MepConfig", to_save)

                # Xác minh persistence thực tế thành công trên toàn bộ payload
                persisted = settings_manager.load_settings("MepConfig", {})
                if not isinstance(persisted, dict):
                    raise ValueError("Không thể đọc lại cấu hình từ đĩa sau khi lưu.")

                save_failed = False
                mismatches = []
                for k, expected_v in to_save.items():
                    actual_v = persisted.get(k)
                    if k == "quantity_setup":
                        norm_actual = mep_quantity_setup.normalize_quantity_setup(actual_v)
                        norm_exp = mep_quantity_setup.normalize_quantity_setup(expected_v)
                        if norm_actual != norm_exp:
                            save_failed = True
                            mismatches.append(k)
                    elif k == "water_systems":
                        from duct_joint_json import dumps_ascii
                        if dumps_ascii(actual_v, sort_keys=True) != dumps_ascii(expected_v, sort_keys=True):
                            save_failed = True
                            mismatches.append(k)
                    else:
                        if actual_v != expected_v:
                            save_failed = True
                            mismatches.append(k)

                if save_failed:
                    raise ValueError("Lỗi: Không thể lưu cấu hình vào đĩa (các trường không khớp: {}). Vui lòng kiểm tra quyền ghi tệp tin cấu hình.".format(", ".join(mismatches)))

                # 3. Chỉ commit TransactionGroup sau khi mọi bước lưu và xác minh đĩa đều thành công
                if tg is not None:
                    status = tg.Assimilate()
                    is_committed = (status == DB.TransactionStatus.Committed)
                    if hasattr(DB.TransactionStatus, "Assimilated") and status == getattr(DB.TransactionStatus, "Assimilated"):
                        is_committed = True
                    if not is_committed:
                        raise ValueError("Revit TransactionGroup commit không thành công (Status: {}).".format(status))

            except Exception:
                # Rollback Revit changes nếu có bất kỳ bước nào thất bại
                if tg is not None and tg.HasStarted():
                    try:
                        tg.RollBack()
                    except Exception:
                        pass
                # Khôi phục lại cài đặt đĩa ban đầu (kể cả khi prior_settings là rỗng)
                try:
                    if prior_settings is not None:
                        settings_manager.save_settings("MepConfig", prior_settings)
                except Exception as restore_ex:
                    logger.error("Không thể khôi phục cài đặt đĩa ban đầu: {}".format(restore_ex))
                raise

            cfg_overlay = duct_joint_project.overlay(target_doc, persisted)
            cfg_overlay = water_material_rules.overlay(target_doc, cfg_overlay)
            self.loaded_raw_cfg = cfg_overlay
            self._alert("Đã lưu cấu hình MEP Config chuẩn BIM thành công!", title="Pykhang MEP Config")
            self.Close()
        except Exception as ex:
            import traceback
            tb_str = traceback.format_exc()
            logger.error(tb_str)
            self._alert("Lỗi khi lưu cấu hình: {}\n{}".format(ex, tb_str), title="Pykhang MEP Config")


def main():
    if not doc:
        forms.alert("Vui lòng mở một dự án Revit trước khi chạy lệnh.", title="Pykhang MEP Config")
        return

    library_result = support_family_library.ensure_loaded(doc)
    if library_result and library_result.get('errors'):
        forms.alert('Một số Family REE chưa nạp được:\n' + '\n'.join('{}: {}'.format(*e) for e in library_result['errors']), title='Pykhang — Thư viện REE')
    support_symbols = {
        role: collect_support_symbols(role=role)
        for role in ('duct', 'round_duct', 'pipe')
    }
    pipe_insul_types = collect_pipe_insulation_types()
    duct_insul_types = collect_duct_insulation_types()
    pipe_types = collect_pipe_types()
    piping_system_types = collect_piping_system_types()

    win = MepConfigWindow(support_symbols, pipe_insul_types, duct_insul_types, pipe_types, piping_system_types)
    win.ShowDialog()


if __name__ == "__main__":
    main()
