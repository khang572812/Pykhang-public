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
from water_config_editor import WaterConfigEditor

# Never turn WPF text into an IronPython byte-string before JSON persistence.
ui_text = mep_quantity_setup._clean_str

logger = script.get_logger()
doc = revit.doc

XAML_FILE = os.path.join(os.path.dirname(__file__), "MepConfig.xaml")
PRESET_THICKNESSES = ["9", "13", "19", "25", "32", "38", "50"]
PRESET_RODS = ["M8", "M10", "M12", "M16"]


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
                name = p2.AsString() if p2 else str(st.Id.IntegerValue)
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

        # Header & Footer Controls
        self.header_bar = self.FindName("HeaderBar")
        self.btn_close = self.FindName("btnClose")
        self.btn_ok = self.FindName("btnOk")
        self.btn_cancel = self.FindName("btnCancel")
        self.btn_import = self.FindName("btnImportSpec")
        self.btn_export = self.FindName("btnExportSpec")

        # ==================== DUMMY CONTROLS FOR DUCT_CONFIG_EDITOR COMPATIBILITY ====================
        # duct_config_editor.py line 126 examines `window.cb_duct_insul.Parent`
        from System.Windows.Controls import ComboBox
        self.cb_duct_insul = ComboBox()

        # ==================== TAB 1: DUCT (ỐNG GIÓ) ====================
        # Tool & Hanger controls (in collapsible expander)
        self.cb_duct_hanger = self.FindName("cbDuctHangerSymbol")
        self.cb_round_duct_hanger = self.FindName("cbRoundDuctHangerSymbol")
        self.txt_duct_fitting_offset = self.FindName("txtDuctFittingOffset")
        self.txt_duct_clearance = self.FindName("txtDuctClearanceWidth")

        self.txt_duct_sp_s = self.FindName("txtDuctSpacingSmall")
        self.txt_duct_sp_m = self.FindName("txtDuctSpacingMed")
        self.txt_duct_sp_l = self.FindName("txtDuctSpacingLarge")
        self.cb_duct_rod_s = self.FindName("cbDuctRodSmall")
        self.cb_duct_rod_m = self.FindName("cbDuctRodMed")
        self.cb_duct_rod_l = self.FindName("cbDuctRodLarge")
        self.chk_duct_fit_insul = self.FindName("chkDuctFitInsulation")

        # Tab 1: Duct Fabrication Setup
        self.txt_duct_std_len = self.FindName("txtDuctStdLength")
        self.txt_duct_min_rem = self.FindName("txtDuctMinRemainder")
        self.cb_duct_joint_type = self.FindName("cbDuctJointType")
        self.txt_duct_sheet_thick = self.FindName("txtDuctSheetThickness")
        self.txt_duct_item_code = self.FindName("txtDuctItemCode")
        self.txt_duct_unit = self.FindName("txtDuctUnit")
        self.txt_duct_basis_note = self.FindName("txtDuctBasisNote")

        # Tab 1: Duct Size Bands (legacy expander)
        self.duct_band_rows = [
            {"shape": "Chữ nhật", "min_val": 0, "max_val": 400,
             "len": self.FindName("txtDuctB1Len"), "rem": self.FindName("txtDuctB1Rem"),
             "joint": self.FindName("txtDuctB1Joint"), "thick": self.FindName("txtDuctB1Thick"),
             "mat": self.FindName("txtDuctB1Mat")},
            {"shape": "Chữ nhật", "min_val": 400, "max_val": 800,
             "len": self.FindName("txtDuctB2Len"), "rem": self.FindName("txtDuctB2Rem"),
             "joint": self.FindName("txtDuctB2Joint"), "thick": self.FindName("txtDuctB2Thick"),
             "mat": self.FindName("txtDuctB2Mat")},
            {"shape": "Chữ nhật", "min_val": 800, "max_val": None,
             "len": self.FindName("txtDuctB3Len"), "rem": self.FindName("txtDuctB3Rem"),
             "joint": self.FindName("txtDuctB3Joint"), "thick": self.FindName("txtDuctB3Thick"),
             "mat": self.FindName("txtDuctB3Mat")},
            {"shape": "Tròn", "min_val": None, "max_val": None,
             "len": self.FindName("txtDuctB4Len"), "rem": self.FindName("txtDuctB4Rem"),
             "joint": self.FindName("txtDuctB4Joint"), "thick": self.FindName("txtDuctB4Thick"),
             "mat": self.FindName("txtDuctB4Mat")},
        ]

        # Tab 1: Four Local Sections & DataGrids
        self.dg_metal = self.FindName("dgDuctMetal")
        self.dg_stiffener = self.FindName("dgDuctStiffener")
        self.dg_supports = self.FindName("dgDuctSupports")
        self.dg_fire = self.FindName("dgDuctFire")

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

        # Gắn sự kiện SelectionChanged cho 4 DataGrid
        if self.dg_metal:
            self.dg_metal.SelectionChanged += lambda s, a: self._on_grid_selection_changed("sheet_bands", self.dg_metal)
        if self.dg_stiffener:
            self.dg_stiffener.SelectionChanged += lambda s, a: self._on_grid_selection_changed("stiffening_bands", self.dg_stiffener)
        if self.dg_supports:
            self.dg_supports.SelectionChanged += lambda s, a: self._on_grid_selection_changed("support_bands", self.dg_supports)
        if self.dg_fire:
            self.dg_fire.SelectionChanged += lambda s, a: self._on_grid_selection_changed("ei_rules", self.dg_fire)

        # Cable tray controls removed from UI (assign None for backwards safety)
        self.cb_tray_hanger = None
        self.txt_tray_spacing = None
        self.txt_tray_fitting_offset = None
        self.txt_clearance_width = None
        self.cb_tray_rod = None
        self.txt_tray_std_len = None
        self.txt_tray_joint_type = None
        self.txt_tray_item_code = None
        self.txt_tray_unit = None
        self.txt_tray_basis_note = None

        # ==================== TABS 2, 3, 4: HỆ THỐNG NƯỚC (CHILLER, CẤP THOÁT NƯỚC, CHỮA CHÁY) ====================
        self.chiller_host = self.FindName("chillerHost")
        self.plumbing_host = self.FindName("plumbingHost")
        self.fire_host = self.FindName("fireHost")

        self.water_editors = {}
        if self.chiller_host:
            self.water_editors["chiller"] = WaterConfigEditor(self, "chiller", self.chiller_host)
        if self.plumbing_host:
            self.water_editors["plumbing"] = WaterConfigEditor(self, "plumbing", self.plumbing_host)
        if self.fire_host:
            self.water_editors["fire_protection"] = WaterConfigEditor(self, "fire_protection", self.fire_host)

        # Khởi tạo dữ liệu cho các Combobox của Ống gió
        self._populate_combos()

        # Load cấu hình đã lưu
        self._load_saved_settings()

        from duct_config_editor import DuctConfigEditor
        self.duct_config_editor = DuctConfigEditor(self)

        # Gắn sự kiện UI
        if self.header_bar:
            self.header_bar.MouseLeftButtonDown += self.on_drag_window
        if self.btn_close:
            self.btn_close.Click += self.on_cancel
        if self.btn_import:
            self.btn_import.Click += self.on_import_spec
        if self.btn_export:
            self.btn_export.Click += self.on_export_spec

        self.btn_ok.Click += self.on_ok
        self.btn_cancel.Click += self.on_cancel
        self.KeyDown += self.on_key_down

    def _populate_combos(self):
        # 1. Hanger Symbols
        hanger_combos = [
            ('duct', self.cb_duct_hanger),
            ('round_duct', self.cb_round_duct_hanger),
        ]
        for role, combo in hanger_combos:
            if not combo:
                continue
            combo.Items.Add("<Chưa chọn / Dùng Symbol dự án>")
            for name, _id in self.support_symbols_by_role.get(role, []):
                combo.Items.Add(name)
            combo.SelectedIndex = 0

        # 2. Preset Rod Sizes
        rod_combos = [
            self.cb_duct_rod_s, self.cb_duct_rod_m, self.cb_duct_rod_l
        ]
        for r_combo in rod_combos:
            if not r_combo:
                continue
            for r in PRESET_RODS:
                r_combo.Items.Add(r)

        # 3. Duct Joint Choices
        if self.cb_duct_joint_type:
            for j in ["Auto", "C", "V", "TDC", "TDF", "Nẹp C / Bích TDC / Bích V"]:
                self.cb_duct_joint_type.Items.Add(j)
            self.cb_duct_joint_type.SelectedIndex = 0

        # 4. Status & operator combo choices for duct tables and dicts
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
            # 1. Áp dụng Tab 1: Ống gió
            self._select_combo_item(self.cb_duct_hanger, cfg.get("duct_hanger", ""))
            self._select_combo_item(self.cb_round_duct_hanger, cfg.get("round_duct_hanger", ""))
            self.txt_duct_fitting_offset.Text = ui_text(cfg.get("duct_fitting_offset_mm", 300.0))
            self.txt_duct_clearance.Text = ui_text(cfg.get("duct_clearance_width_mm", 60.0))

            self.txt_duct_sp_s.Text = ui_text(cfg.get("duct_spacing_small_mm", cfg.get("duct_spacing_mm", 2000.0)))
            self.txt_duct_sp_m.Text = ui_text(cfg.get("duct_spacing_med_mm", 1500.0))
            self.txt_duct_sp_l.Text = ui_text(cfg.get("duct_spacing_large_mm", 1200.0))
            self._select_combo_item(self.cb_duct_rod_s, cfg.get("duct_rod_small", "M8"))
            self._select_combo_item(self.cb_duct_rod_m, cfg.get("duct_rod_med", "M10"))
            self._select_combo_item(self.cb_duct_rod_l, cfg.get("duct_rod_large", "M12"))
            self.chk_duct_fit_insul.IsChecked = bool(cfg.get("duct_fit_insulation", True))

            if isinstance(cfg, dict):
                self.loaded_raw_cfg = copy.deepcopy(cfg)
            elif not hasattr(self, "loaded_raw_cfg") or self.loaded_raw_cfg is None:
                self.loaded_raw_cfg = {}

            q_setup = cfg.get("quantity_setup") if isinstance(cfg, dict) else None
            q_dict = q_setup if isinstance(q_setup, dict) else {}

            d = q_dict.get("duct") if isinstance(q_dict.get("duct"), dict) else {}
            self.txt_duct_std_len.Text = "" if d.get("standard_length_mm") is None else ui_text(d["standard_length_mm"])
            self.txt_duct_min_rem.Text = "" if d.get("min_remainder_mm") is None else ui_text(d["min_remainder_mm"])
            self._select_combo_item(self.cb_duct_joint_type, d.get("joint_type", ""))
            self.txt_duct_sheet_thick.Text = d.get("sheet_thickness", "")
            self.txt_duct_item_code.Text = d.get("item_code", "")
            self.txt_duct_unit.Text = d.get("unit", "")
            self.txt_duct_basis_note.Text = d.get("basis_note", "")

            # Bands của Duct
            self._malformed_duct_bands = ("bands" in d and d.get("bands") is not None and not isinstance(d.get("bands"), list))
            self._raw_duct_bands = copy.deepcopy(d.get("bands")) if self._malformed_duct_bands else None
            d_bands = d.get("bands", []) if isinstance(d.get("bands"), list) else []
            used_d_indices = set()

            def _is_round_duct_shape(s):
                val = ui_text(s or "").strip().lower()
                return "tròn" in val or "tron" in val or "round" in val or "circ" in val

            def _is_rect_duct_shape(s):
                val = ui_text(s or "").strip().lower()
                return "nhật" in val or "nhat" in val or "rect" in val or val == ""

            for row_ctrl in self.duct_band_rows:
                matched_b = None
                is_row_round = (row_ctrl.get("shape") == "Tròn")
                for b_idx, b in enumerate(d_bands):
                    if b_idx in used_d_indices:
                        continue
                    if isinstance(b, dict):
                        b_shape = b.get("shape")
                        b_min = mep_quantity_setup._clean_num(b.get("min_val"))
                        b_max = mep_quantity_setup._clean_num(b.get("max_val"))
                        if is_row_round:
                            if _is_round_duct_shape(b_shape) and b_min is None and b_max is None:
                                matched_b = b
                                used_d_indices.add(b_idx)
                                break
                        else:
                            if _is_rect_duct_shape(b_shape):
                                r_min = row_ctrl["min_val"]
                                r_max = row_ctrl["max_val"]
                                min_match = (b_min == r_min) or (r_min == 0 and b_min is None)
                                max_match = (b_max == r_max) or (r_max is None and b_max in (None, 0))
                                if min_match and max_match:
                                    matched_b = b
                                    used_d_indices.add(b_idx)
                                    break
                row_ctrl["matched_band"] = copy.deepcopy(matched_b) if matched_b else None
                if matched_b:
                    if row_ctrl["len"]: row_ctrl["len"].Text = "" if matched_b.get("standard_length_mm") is None else ui_text(matched_b.get("standard_length_mm"))
                    if row_ctrl["rem"]: row_ctrl["rem"].Text = "" if matched_b.get("min_remainder_mm") is None else ui_text(matched_b.get("min_remainder_mm"))
                    if row_ctrl["joint"]: row_ctrl["joint"].Text = ui_text(matched_b.get("joint_type") or "")
                    if row_ctrl["thick"]: row_ctrl["thick"].Text = ui_text(matched_b.get("sheet_thickness") or "")
                    if row_ctrl["mat"]: row_ctrl["mat"].Text = ui_text(matched_b.get("material") or "")
                else:
                    if row_ctrl["len"]: row_ctrl["len"].Text = ""
                    if row_ctrl["rem"]: row_ctrl["rem"].Text = ""
                    if row_ctrl["joint"]: row_ctrl["joint"].Text = ""
                    if row_ctrl["thick"]: row_ctrl["thick"].Text = ""
                    if row_ctrl["mat"]: row_ctrl["mat"].Text = ""

                row_ctrl["_initial_text"] = {
                    "len": ui_text(row_ctrl["len"].Text or "") if row_ctrl.get("len") else "",
                    "rem": ui_text(row_ctrl["rem"].Text or "") if row_ctrl.get("rem") else "",
                    "joint": ui_text(row_ctrl["joint"].Text or "") if row_ctrl.get("joint") else "",
                    "thick": ui_text(row_ctrl["thick"].Text or "") if row_ctrl.get("thick") else "",
                    "mat": ui_text(row_ctrl["mat"].Text or "") if row_ctrl.get("mat") else "",
                }

            self._unmatched_duct_bands = [
                copy.deepcopy(b) for b_idx, b in enumerate(d_bands)
                if b_idx not in used_d_indices
            ]

            # 4 Local Sections của Duct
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

            if callable(getattr(self, "_populate_datagrid", None)):
                self._populate_datagrid(self.dg_metal, "sheet_bands")
                self._populate_datagrid(self.dg_stiffener, "stiffening_bands")
                self._populate_datagrid(self.dg_supports, "support_bands")
                self._populate_datagrid(self.dg_fire, "ei_rules")

            if callable(getattr(self, "_load_selected_row_to_editor", None)):
                for key in mep_quantity_setup.DUCT_TABLE_KEYS:
                    self._load_selected_row_to_editor(key)

            if callable(getattr(self, "_load_duct_dicts_to_ui", None)):
                self._load_duct_dicts_to_ui()

            if hasattr(self, "duct_config_editor"):
                self.duct_config_editor.load(cfg)

            # 2. Áp dụng Tabs Hệ thống nước (Chiller, Plumbing, Fire)
            if hasattr(self, "water_editors") and self.water_editors:
                for sys_key, ed in self.water_editors.items():
                    ed.load(cfg)
        finally:
            self._loading_duct_ui = previous_loading

    def _collect_ui_to_dict(self):
        def _to_float(txt, fallback=0.0):
            try:
                return float(ui_text(txt).strip())
            except Exception:
                return fallback

        duct_sp_s = _to_float(self.txt_duct_sp_s.Text, 2000.0)

        # Khởi tạo từ bản copy của config nạp để bảo toàn các key lạ có sẵn
        res = copy.deepcopy(self.loaded_raw_cfg) if hasattr(self, "loaded_raw_cfg") and isinstance(self.loaded_raw_cfg, dict) else {}

        res.update({
            # Tab 1: Duct
            "duct_hanger": ui_text(self.cb_duct_hanger.SelectedItem or ""),
            "round_duct_hanger": ui_text(self.cb_round_duct_hanger.SelectedItem or ""),
            "duct_spacing_mm": duct_sp_s,
            "duct_spacing_small_mm": duct_sp_s,
            "duct_spacing_med_mm": _to_float(self.txt_duct_sp_m.Text, 1500.0),
            "duct_spacing_large_mm": _to_float(self.txt_duct_sp_l.Text, 1200.0),
            "duct_rod_small": ui_text(self.cb_duct_rod_s.Text or "M8"),
            "duct_rod_med": ui_text(self.cb_duct_rod_m.Text or "M10"),
            "duct_rod_large": ui_text(self.cb_duct_rod_l.Text or "M12"),
            "duct_fitting_offset_mm": _to_float(self.txt_duct_fitting_offset.Text, 300.0),
            "duct_clearance_width_mm": _to_float(self.txt_duct_clearance.Text, 60.0),
            "duct_fit_insulation": bool(self.chk_duct_fit_insul.IsChecked),

            # Cable tray legacy keys preserved directly from loaded_raw_cfg
            "tray_hanger": (self.loaded_raw_cfg.get("tray_hanger", "") if isinstance(getattr(self, "loaded_raw_cfg", None), dict) and "tray_hanger" in self.loaded_raw_cfg else ""),
            "tray_spacing_mm": (self.loaded_raw_cfg.get("tray_spacing_mm", 1500.0) if isinstance(getattr(self, "loaded_raw_cfg", None), dict) and "tray_spacing_mm" in self.loaded_raw_cfg else 1500.0),
            "tray_fitting_offset_mm": (self.loaded_raw_cfg.get("tray_fitting_offset_mm", 300.0) if isinstance(getattr(self, "loaded_raw_cfg", None), dict) and "tray_fitting_offset_mm" in self.loaded_raw_cfg else 300.0),
            "clearance_width_mm": (self.loaded_raw_cfg.get("clearance_width_mm", 100.0) if isinstance(getattr(self, "loaded_raw_cfg", None), dict) and "clearance_width_mm" in self.loaded_raw_cfg else 100.0),
            "tray_rod": (self.loaded_raw_cfg.get("tray_rod", "M10") if isinstance(getattr(self, "loaded_raw_cfg", None), dict) and "tray_rod" in self.loaded_raw_cfg else "M10"),
        })

        dj_type = ui_text(self.cb_duct_joint_type.Text or self.cb_duct_joint_type.SelectedItem or "").strip()

        # Thu thập các bands của Duct
        duct_bands = []
        for row_ctrl in self.duct_band_rows:
            l_val = ui_text(row_ctrl["len"].Text or "").strip() if row_ctrl["len"] else ""
            rem_val = ui_text(row_ctrl["rem"].Text or "").strip() if row_ctrl["rem"] else ""
            j_val = ui_text(row_ctrl["joint"].Text or "").strip() if row_ctrl["joint"] else ""
            th_val = ui_text(row_ctrl["thick"].Text or "").strip() if row_ctrl["thick"] else ""
            m_val = ui_text(row_ctrl["mat"].Text or "").strip() if row_ctrl["mat"] else ""

            matched_b = row_ctrl.get("matched_band")
            init_vals = row_ctrl.get("_initial_text") or {}
            is_modified = (
                l_val != init_vals.get("len", "") or
                rem_val != init_vals.get("rem", "") or
                j_val != init_vals.get("joint", "") or
                th_val != init_vals.get("thick", "") or
                m_val != init_vals.get("mat", "")
            )

            has_user_input = bool(l_val or rem_val or j_val or th_val or m_val)

            should_emit = False
            if has_user_input:
                should_emit = True
            elif matched_b and not is_modified:
                should_emit = True

            if should_emit:
                base_b = copy.deepcopy(matched_b or {})
                base_b["shape"] = row_ctrl["shape"]
                base_b["min_val"] = row_ctrl["min_val"]
                base_b["max_val"] = row_ctrl["max_val"]
                if is_modified or has_user_input:
                    base_b["standard_length_mm"] = l_val if l_val else None
                    base_b["min_remainder_mm"] = rem_val if rem_val else None
                    base_b["joint_type"] = j_val
                    base_b["sheet_thickness"] = th_val
                    base_b["material"] = m_val
                if "item_code" not in base_b:
                    base_b["item_code"] = ""
                if "unit" not in base_b:
                    base_b["unit"] = ""
                duct_bands.append(base_b)

        if hasattr(self, "_unmatched_duct_bands") and self._unmatched_duct_bands:
            duct_bands.extend(copy.deepcopy(self._unmatched_duct_bands))

        loaded_raw = getattr(self, "loaded_raw_cfg", {})
        raw_qs = loaded_raw.get("quantity_setup") if isinstance(loaded_raw, dict) else None

        if isinstance(raw_qs, dict):
            loaded_qs = copy.deepcopy(raw_qs)
        else:
            loaded_qs = {}

        # Thu thập 4 bảng và 3 dict của Duct
        if callable(getattr(self, "_save_editor_to_selected_row", None)):
            for key in mep_quantity_setup.DUCT_TABLE_KEYS:
                self._save_editor_to_selected_row(key)
        if callable(getattr(self, "_collect_duct_dicts_from_ui", None)):
            self._collect_duct_dicts_from_ui()

        user_entered_duct = bool(
            ui_text(self.txt_duct_std_len.Text or "").strip() or ui_text(self.txt_duct_min_rem.Text or "").strip() or
            dj_type or ui_text(self.txt_duct_sheet_thick.Text or "").strip() or ui_text(self.txt_duct_item_code.Text or "").strip() or
            ui_text(self.txt_duct_unit.Text or "").strip() or ui_text(self.txt_duct_basis_note.Text or "").strip() or duct_bands
        )
        raw_duct = raw_qs.get("duct") if isinstance(raw_qs, dict) else None
        if raw_duct is not None and not isinstance(raw_duct, dict) and not user_entered_duct:
            loaded_qs["duct"] = copy.deepcopy(raw_duct)
        else:
            d_sec = copy.deepcopy(raw_duct) if isinstance(raw_duct, dict) else {}
            d_sec.update({
                "standard_length_mm": ui_text(self.txt_duct_std_len.Text or "").strip(),
                "min_remainder_mm": ui_text(self.txt_duct_min_rem.Text or "").strip(),
                "joint_type": dj_type,
                "sheet_thickness": ui_text(self.txt_duct_sheet_thick.Text or "").strip(),
                "item_code": ui_text(self.txt_duct_item_code.Text or "").strip(),
                "unit": ui_text(self.txt_duct_unit.Text or "").strip(),
                "basis_note": ui_text(self.txt_duct_basis_note.Text or "").strip(),
                "bands": self._raw_duct_bands if (getattr(self, "_malformed_duct_bands", False) and not duct_bands) else duct_bands,
            })
            for key in mep_quantity_setup.DUCT_TABLE_KEYS:
                if getattr(self, "_raw_duct_malformed", {}).get(key) is not None and not getattr(self, "_table_user_modified", {}).get(key, False):
                    d_sec[key] = copy.deepcopy(self._raw_duct_malformed[key])
                elif key in self.duct_tables:
                    d_sec[key] = copy.deepcopy(self.duct_tables[key])
            for key in mep_quantity_setup.DUCT_DICT_KEYS:
                if getattr(self, "_raw_duct_malformed", {}).get(key) is not None and not getattr(self, "_dict_user_modified", {}).get(key, False):
                    d_sec[key] = copy.deepcopy(self._raw_duct_malformed[key])
                elif key in self.duct_dicts:
                    d_sec[key] = copy.deepcopy(self.duct_dicts[key])
            if isinstance(d_sec.get("support_setup"), dict):
                d_sec["support_setup"]["size_basis"] = "width"
            loaded_qs["duct"] = d_sec

        raw_tray = raw_qs.get("tray") if isinstance(raw_qs, dict) else None
        if raw_tray is not None:
            loaded_qs["tray"] = copy.deepcopy(raw_tray)

        res["quantity_setup"] = loaded_qs

        # Các thiết lập công cụ đã ẩn: không ghi đè bằng giá trị UI/default
        raw = getattr(self, "loaded_raw_cfg", {})
        if isinstance(raw, dict):
            for key in ("duct_hanger", "round_duct_hanger", "duct_spacing_mm",
                        "duct_spacing_small_mm", "duct_spacing_med_mm", "duct_spacing_large_mm",
                        "duct_rod_small", "duct_rod_med", "duct_rod_large",
                        "duct_fitting_offset_mm", "duct_clearance_width_mm", "duct_fit_insulation"):
                if key in raw:
                    res[key] = copy.deepcopy(raw[key])

        if hasattr(self, "duct_config_editor"):
            res = self.duct_config_editor.collect(res)

        # Thu thập từ 3 hệ thống nước
        if hasattr(self, "water_editors") and self.water_editors:
            for sys_key, ed in self.water_editors.items():
                res = ed.collect(res)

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

    def on_drag_window(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass

    def on_key_down(self, sender, args):
        try:
            from System.Windows.Input import Key
            if args.Key == Key.Escape:
                self.on_cancel(sender, args)
            elif args.Key == Key.Return or args.Key == Key.Enter:
                self.on_ok(sender, args)
        except Exception:
            pass

    def on_cancel(self, sender, args):
        self.Close()

    def _alert(self, msg, title="Pykhang MEP Config"):
        if getattr(self, "alert_fn", None) is not None:
            self.alert_fn(msg, title=title)
        else:
            forms.alert(msg, title=title)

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

            # Chuẩn hóa dữ liệu quy cách
            cfg["quantity_setup"] = mep_quantity_setup.normalize_quantity_setup(q_setup)
            to_save = mep_quantity_setup.sanitize_for_persistence(cfg)
            project_specs = copy.deepcopy(to_save['quantity_setup']['duct']['fabrication_rules'])
            to_save['quantity_setup']['duct']['fabrication_rules'].pop('connection_matrix', None)
            to_save['quantity_setup']['duct']['fabrication_rules'].pop('order_rules', None)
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
        for role in ('duct', 'round_duct')
    }
    pipe_insul_types = collect_pipe_insulation_types()
    duct_insul_types = collect_duct_insulation_types()
    pipe_types = collect_pipe_types()
    piping_system_types = collect_piping_system_types()

    win = MepConfigWindow(support_symbols, pipe_insul_types, duct_insul_types, pipe_types, piping_system_types)
    win.ShowDialog()


if __name__ == "__main__":
    main()
