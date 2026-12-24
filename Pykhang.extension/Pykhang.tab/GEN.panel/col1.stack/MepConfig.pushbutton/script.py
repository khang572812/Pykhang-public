# -*- coding: utf-8 -*-
from __future__ import unicode_literals
__title__ = "MEP\nSetting"
__doc__ = ("Thiết lập dùng chung cho các lệnh ống gió và ống nước của dự án: phân loại hệ, quy cách, bọc, giá đỡ, "
           "xuất đơn, vật tư. Màn hình Tổng quan cho biết từng lệnh còn thiếu gì. Lưu vào file Revit đang mở.")
__author__ = "Pykhang"

import os
import copy
import clr
# Before any screen is built: Revit 2025 (.NET 8) does not load DataTable by itself.
for _assembly in ("System.Data.Common", "System.Data"):
    try:
        clr.AddReference(_assembly)
    except Exception:
        pass  # .NET Framework has DataTable in System.Data and no System.Data.Common.
import System
from pyrevit import revit, DB, forms, script
import settings_manager
import mep_quantity_setup
import support_family_library
import support_family_profile
import duct_joint_project
import water_material_rules
import mep_setup_checks
import mep_setup_inventory
import mep_setting_excel
import xlsx_tables
from water_config_editor import WaterConfigEditor
from water_table_editor import WaterTableEditor, WaterCatalogScreen
from support_band_editor import SupportBandEditor
from support_family_editor import SupportFamilyEditor
from overview_editor import OverviewEditor
from duct_joint_json import dumps_ascii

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
SAVE, DISCARD, BACK = u"Lưu", u"Bỏ thay đổi", u"Quay lại sửa"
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


def collect_support_symbols(target_doc=None, role=None, choices=None):
    d = target_doc or doc
    if not d:
        return []
    try:
        return [(get_element_name(s), s.Id) for s in support_family_library.collect_symbols(d, role, choices)]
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
    def __init__(self, support_symbols, pipe_insul_types, duct_insul_types, pipe_types=None, doc=None):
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

        # Screen list (left) and its content host (right)
        self.lst_steps = self.FindName("lstSteps")
        self.step_host = self.FindName("stepHost")
        self.steps = []
        # Optional basis note per screen, stored with the project fabrication rules.
        self.txt_step_basis = self.FindName("txtStepBasis")
        self.setup_basis = {}
        self._current_step_id = None
        self.choose_fn = None
        self._close_confirmed = False

        # sheet_bands / stiffening_bands / ei_rules have no UI: their data is
        # loaded into duct_tables and written back unchanged.
        self.duct_tables = {}
        self.duct_dicts = {}
        self._raw_duct_malformed = {}
        self._support_family_choices = {}
        self.support_families = {}
        self._init_support_family_choices()
        self.support_editor = SupportBandEditor(self)
        self.water_editors = dict((key, WaterConfigEditor(self, key)) for key in mep_setup_checks.WATER_SYSTEMS)

        # Load cấu hình đã lưu
        self._load_saved_settings()

        from duct_config_editor import DuctConfigEditor
        from system_config_editor import SystemConfigEditor
        self.duct_config_editor = DuctConfigEditor(self)
        self.system_editor = SystemConfigEditor(self, self.duct_config_editor)
        self.water_table = WaterTableEditor(self, self.water_editors)
        self.water_catalog = WaterCatalogScreen(self, self.water_editors)
        self.overview = OverviewEditor(self, self._refresh_status, self._open_screen)
        self._build_steps()
        self._saved_state = self._state()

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

        self.FindName("btnSupportFamilies").Click += self.on_support_families
        self.water_table.btn_families.Click += self.on_support_families
        self.btn_ok.Click += self.on_ok
        self.btn_cancel.Click += self.on_cancel
        self.KeyDown += self.on_key_down
        self.Closing += self.on_closing

    def _build_steps(self):
        """Fill the screen list in the order of mep_setup_checks.SCREENS."""
        from System.Windows import Visibility
        from System.Windows.Controls import ListBoxItem
        panels = {
            "overview": self.overview.panel,
            "systems": self.system_editor.panels[0][1],
            "duct.support": self.FindName("stepDuctSupport"),
            "water.pipes": self.water_table.panel,
            "water.catalog": self.water_catalog.panel,
        }
        panels.update(self.duct_config_editor.panels)
        for number, (screen_id, title, _ids) in enumerate(mep_setup_checks.SCREENS, 1):
            panel = panels[screen_id]
            if panel.Parent is None:
                self.step_host.Children.Add(panel)
            panel.Visibility = Visibility.Collapsed
            item = ListBoxItem()
            item.Tag = len(self.steps)
            self.steps.append(dict(step_id=screen_id, title=u"{}. {}".format(number, title), panel=panel, item=item))
            self.lst_steps.Items.Add(item)
        self._refresh_status()
        self.lst_steps.SelectionChanged += self._on_step_changed
        self.txt_step_basis.LostFocus += lambda sender, args: self._store_basis()
        self.lst_steps.SelectedIndex = 0

    def _selected_step(self):
        item = self.lst_steps.SelectedItem
        if item is None or item.Tag is None:
            return None
        return self.steps[int(item.Tag)]

    def _open_screen(self, screen_id, system_key=""):
        """Go to the place that completes a command (row clicked in Tổng quan)."""
        for step in self.steps:
            if step["step_id"] == screen_id:
                self.lst_steps.SelectedItem = step["item"]
        if system_key:
            self.water_table.select(system_key)
            self.water_catalog.select(system_key)

    def _on_step_changed(self, sender, args):
        from System.Windows import Visibility
        current = self._selected_step()
        if current is None:
            return
        self._store_basis()
        self._current_step_id = current["step_id"]
        self._load_basis()
        # Joint codes added in the joint table become choices of the spec rows.
        self.duct_config_editor.refresh_joint_choices()
        self._refresh_status()
        for step in self.steps:
            step["panel"].Visibility = Visibility.Visible if step is current else Visibility.Collapsed

    def _store_basis(self):
        """Keep the note typed for the current screen and the project approval, when changed."""
        screen_id = self._current_step_id
        if screen_id and screen_id != "overview":
            note = ui_text(self.txt_step_basis.Text or u"").strip()
            if note != mep_setup_checks.screen_note(self.setup_basis, screen_id):
                self.setup_basis[screen_id] = {"note": note}
        approved = bool(self.overview.approved.IsChecked)
        if approved != mep_setup_checks.is_approved(self.setup_basis):
            self.setup_basis[mep_setup_checks.PROJECT_BASIS] = {"approved": approved}

    def _load_basis(self):
        from System.Windows import Visibility
        on_overview = self._current_step_id in (None, "overview")
        self.FindName("basisRow").Visibility = Visibility.Collapsed if on_overview else Visibility.Visible
        self.txt_step_basis.Text = (u"" if on_overview else
                                    mep_setup_checks.screen_note(self.setup_basis, self._current_step_id))

    def _step_titles(self):
        """(id, title) of the screens for Excel and the summary; Tổng quan carries the project approval."""
        return [(mep_setup_checks.PROJECT_BASIS if s["step_id"] == "overview" else s["step_id"], s["title"])
                for s in self.steps]

    def _refresh_status(self, cfg=None):
        """Re-evaluate the setup from the current UI: list marks, commands, water rows."""
        from System.Windows import Visibility
        from System.Windows.Media import BrushConverter
        try:
            if cfg is None:
                cfg = self._collect_ui_to_dict()
            results = mep_setup_checks.evaluate(cfg, self.inventory)
            self.command_rows = mep_setup_checks.command_results(cfg, self.inventory, results)
            self.step_results = mep_setup_checks.screen_results(results)
            self.overview.show(self.command_rows)
            self.water_table.show_marks(dict(
                (key, STATUS_MARKS[status][0]) for key, status in mep_setup_checks.water_status(results).items()))
            self.status_error = None
        except Exception as ex:
            # Half-typed input (e.g. an invalid W condition): keep the last marks.
            self.status_error = ui_text(ex)
        present = self.overview.present()
        self.water_table.show_systems(present)
        self.water_catalog.show_systems(present)
        visible = mep_setup_checks.visible_screens(present)
        converter = BrushConverter()
        for step in self.steps:
            status = getattr(self, "step_results", {}).get(step["step_id"], {}).get("status")
            mark, color = STATUS_MARKS.get(status, (u"  ", "#CBD5E1"))
            step["item"].Content = u"{} {}".format(mark, step["title"])
            step["item"].Foreground = converter.ConvertFromString(color)
            step["item"].Visibility = Visibility.Visible if step["step_id"] in visible else Visibility.Collapsed
        current = self._selected_step()
        if current is not None:
            if current["step_id"] not in visible:
                self.lst_steps.SelectedIndex = 0
            else:
                self._show_step_status(current)

    def _show_step_status(self, step):
        lines = []
        if self.status_error:
            lines.append(u"✗ Chưa kiểm tra được: " + self.status_error)
        result = getattr(self, "step_results", {}).get(step["step_id"])
        if step["step_id"] == "overview":
            rows = getattr(self, "command_rows", [])
            ready = len([row for row in rows if row["status"] == mep_setup_checks.OK])
            lines.append(u"{} / {} lệnh đã đủ thiết lập.".format(ready, len(rows)))
        elif result is not None:
            if result["status"] == mep_setup_checks.OK:
                lines.append(u"✓ Màn hình này đã đủ thông tin.")
            for level, text in result["messages"]:
                lines.append((u"✗ " if level == mep_setup_checks.ERROR else u"⚠ ") + text)
        self.FindName("txtStepStatus").Text = u"\n".join(lines)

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

    def _refresh_support_symbols(self):
        """Families offered per service, after the choices of the dialog "Family giá đỡ"."""
        target_doc = getattr(self, "doc", doc)
        if not target_doc:
            return
        self.support_symbols_by_role = dict(
            (role, collect_support_symbols(target_doc, role, self.support_families))
            for role in ("duct", "round_duct", "pipe"))
        self.support_symbols = self.support_symbols_by_role["duct"]
        self._init_support_family_choices()

    def on_support_families(self, sender, args):
        try:
            cfg = self._collect_ui_to_dict()
            used = set((band.get("support_family") or {}).get("family_name")
                       for band in cfg["quantity_setup"]["duct"].get("support_bands") or [])
            chosen = SupportFamilyEditor(self, self.doc, self.support_families, used).show()
            if chosen is None:
                return
            cfg["quantity_setup"]["duct"]["fabrication_rules"][support_family_profile.PROJECT_KEY] = chosen
            self._apply_dict_to_ui(cfg)
            self._refresh_status()
        except Exception as ex:
            self._alert(u"Không mở được bảng Family giá đỡ:\n{}".format(ui_text(ex)))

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
        if isinstance(cfg, dict):
            self.loaded_raw_cfg = copy.deepcopy(cfg)
        elif not hasattr(self, "loaded_raw_cfg") or self.loaded_raw_cfg is None:
            self.loaded_raw_cfg = {}

        q_setup = cfg.get("quantity_setup") if isinstance(cfg, dict) else None
        q_dict = q_setup if isinstance(q_setup, dict) else {}
        d = q_dict.get("duct") if isinstance(q_dict.get("duct"), dict) else {}
        self.setup_basis = copy.deepcopy(mep_setup_checks.setup_basis(cfg if isinstance(cfg, dict) else {}))
        families = copy.deepcopy(support_family_profile.choices_of(cfg))
        if families != self.support_families:
            self.support_families = families
            self._refresh_support_symbols()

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
        self.support_editor.load(self.duct_tables.get("support_bands", []))

        if hasattr(self, "duct_config_editor"):
            self.duct_config_editor.load(cfg)

        # 2. Áp dụng Tabs Hệ thống nước (Chiller, Cấp nước, Thoát nước, Chữa cháy)
        if hasattr(self, "water_editors") and self.water_editors:
            for sys_key, ed in self.water_editors.items():
                ed.load(cfg)
        if hasattr(self, "overview"):  # not built yet during the first load
            self.system_editor.load(cfg)
            self.water_table.load(cfg)
            self.overview.load(cfg)
            self._load_basis()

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

        duct_tables = dict(self.duct_tables, support_bands=self.support_editor.collect())

        raw_duct = raw_qs.get("duct") if isinstance(raw_qs, dict) else None
        if raw_duct is not None and not isinstance(raw_duct, dict):
            # Malformed legacy section: keep it; DuctConfigEditor.collect reports it.
            loaded_qs["duct"] = copy.deepcopy(raw_duct)
        else:
            d_sec = copy.deepcopy(raw_duct) if isinstance(raw_duct, dict) else {}
            malformed = getattr(self, "_raw_duct_malformed", {})
            for key in mep_quantity_setup.DUCT_TABLE_KEYS:
                if malformed.get(key) is not None and not duct_tables.get(key):
                    d_sec[key] = copy.deepcopy(malformed[key])
                elif key in duct_tables:
                    d_sec[key] = copy.deepcopy(duct_tables[key])
            for key in mep_quantity_setup.DUCT_DICT_KEYS:
                if malformed.get(key) is not None:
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
        res = self.water_table.collect(res)
        # Classification last: it writes into the fabrication rules and water systems built above.
        res = self.system_editor.collect(res)
        res = self.overview.collect(res)
        self._store_basis()
        duct = res.get("quantity_setup", {}).get("duct")
        if isinstance(duct, dict):
            rules = duct.setdefault("fabrication_rules", {})
            rules[mep_setup_checks.BASIS_KEY] = copy.deepcopy(self.setup_basis)
            rules[support_family_profile.PROJECT_KEY] = copy.deepcopy(self.support_families)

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
        # The project has no duct support bands of its own yet: those shown come from this machine.
        self.inventory["duct_supports_seeded"] = not duct_joint_project.has_support_bands(target_doc)
        self.loaded_raw_cfg = copy.deepcopy(cfg)
        self._apply_dict_to_ui(cfg)

    def on_import_spec(self, sender, args):
        old_raw_cfg = copy.deepcopy(getattr(self, "loaded_raw_cfg", {}))
        try:
            file_path = forms.pick_file(file_ext="json", title="Chọn file cấu hình BIM Spec (.json)")
            if not file_path:
                return
            if not os.path.exists(file_path):
                forms.alert("File không tồn tại: {}".format(file_path), title="Pykhang MEP Setting")
                return
            data = settings_manager._read_json_file(file_path)
            if not isinstance(data, dict):
                forms.alert("Nội dung file JSON không hợp lệ (phải là JSON Object).", title="Pykhang MEP Setting")
                return

            data = water_material_rules.migrate_legacy_settings(data)
            self._apply_dict_to_ui(data)
            self._refresh_status()

            if "quantity_setup" in data:
                qs = data.get("quantity_setup")
                if isinstance(qs, dict):
                    is_valid, errs = mep_quantity_setup.validate_quantity_setup(qs)
                    if not is_valid:
                        forms.alert("Cảnh báo: Cấu hình quy cách gia công nạp vào có lỗi:\n- " + "\n- ".join(errs[:5]), title="Pykhang MEP Setting")
            forms.alert("Đã nạp cấu hình dự án từ file JSON thành công!", title="Pykhang MEP Setting")
        except Exception as ex:
            self.loaded_raw_cfg = old_raw_cfg
            forms.alert("Lỗi khi nạp file JSON: {}".format(ex), title="Pykhang MEP Setting")

    def on_export_spec(self, sender, args):
        try:
            file_path = forms.save_file(file_ext="json", default_name="Pykhang_MEP_BIM_Spec.json", title="Lưu cấu hình BIM Spec ra file (.json)")
            if file_path:
                cfg = self._collect_ui_to_dict()
                q_setup = cfg.get("quantity_setup", {})
                cfg["quantity_setup"] = mep_quantity_setup.normalize_quantity_setup(q_setup)
                to_save = mep_quantity_setup.sanitize_for_persistence(cfg)
                settings_manager._write_json_file(file_path, to_save)
                forms.alert("Đã xuất file quy chuẩn BIM (.json) thành công!", title="Pykhang MEP Setting")
        except Exception as ex:
            forms.alert("Lỗi khi xuất file JSON: {}".format(ex), title="Pykhang MEP Setting")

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
        self.Close()  # on_closing asks when something is not saved

    def _state(self):
        """What would be saved now, as text; None while something typed is not valid yet."""
        try:
            return dumps_ascii(self._collect_ui_to_dict(), sort_keys=True)
        except Exception:
            return None

    def on_closing(self, sender, args):
        if self._close_confirmed:
            return
        state = self._state()
        if state is not None and state == self._saved_state:
            return
        choice = self._choose(u"Có thay đổi chưa lưu vào dự án.", [SAVE, DISCARD, BACK])
        if choice == DISCARD:
            return
        args.Cancel = True
        if choice == SAVE:
            # A window cannot be closed again from its own Closing event: save right after it.
            self.Dispatcher.BeginInvoke(System.Action(lambda: self.on_ok(None, None)))

    def _choose(self, msg, options, title="Pykhang MEP Setting"):
        if self.choose_fn is not None:
            return self.choose_fn(msg, options)
        return forms.alert(msg, title=title, options=options)

    def _alert(self, msg, title="Pykhang MEP Setting"):
        if getattr(self, "alert_fn", None) is not None:
            self.alert_fn(msg, title=title)
        else:
            forms.alert(msg, title=title)

    def _confirm(self, msg, title="Pykhang MEP Setting"):
        if getattr(self, "confirm_fn", None) is not None:
            return self.confirm_fn(msg, title=title)
        return bool(forms.alert(msg, title=title, yes=True, no=True))

    def _confirm_incomplete(self, cfg):
        """Saving an unfinished setup is allowed; show what is still missing first."""
        self._refresh_status(cfg)
        lines = mep_setup_checks.summary_lines(getattr(self, "step_results", {}), self._step_titles())
        if not lines:
            return True
        return self._confirm(u"Thiết lập chưa đủ ở các màn hình:\n" + u"\n".join(lines)
                             + u"\n\nCác lệnh dùng MEP Setting sẽ cảnh báo khi gặp phần còn thiếu.\nVẫn lưu?")

    def on_ok(self, sender, args):
        try:
            cfg = self._collect_ui_to_dict()
            q_setup = cfg.get("quantity_setup", {})
            is_valid, errors = mep_quantity_setup.validate_quantity_setup(q_setup)
            if not is_valid:
                self._alert("Cấu hình quy cách ống gió chưa hợp lệ:\n• " + "\n• ".join(errors), title="Pykhang MEP Setting")
                return

            is_water_valid, water_errors = water_material_rules.validate_water_config(cfg)
            if not is_water_valid:
                self._alert("Cấu hình quy cách hệ nước chưa hợp lệ:\n• " + "\n• ".join(water_errors), title="Pykhang MEP Setting")
                return
            if not self._confirm_incomplete(copy.deepcopy(cfg)):
                return

            # Chuẩn hóa dữ liệu quy cách
            cfg["quantity_setup"] = mep_quantity_setup.normalize_quantity_setup(q_setup)
            to_save = mep_quantity_setup.sanitize_for_persistence(cfg)
            # Set by mep_setting_access.load for the open project only; an imported file may carry them.
            to_save.pop("_water_from_project", None)
            to_save.pop("_supports_from_project", None)
            project_supports = to_save['quantity_setup']['duct'].get('support_bands')
            project_specs = copy.deepcopy(to_save['quantity_setup']['duct']['fabrication_rules'])
            to_save['quantity_setup']['duct']['fabrication_rules'].pop('connection_matrix', None)
            to_save['quantity_setup']['duct']['fabrication_rules'].pop('order_rules', None)
            to_save['quantity_setup']['duct']['fabrication_rules'].pop('system_types', None)
            to_save['quantity_setup']['duct']['fabrication_rules'].pop('setup_basis', None)
            to_save['quantity_setup']['duct']['fabrication_rules'].pop('project_systems', None)
            to_save['quantity_setup']['duct']['fabrication_rules'].pop(support_family_profile.PROJECT_KEY, None)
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
                    duct_joint_project.save_project(target_doc, project_specs, project_supports)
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
            self._alert("Đã lưu MEP Setting vào dự án.", title="Pykhang MEP Setting")
            self._close_confirmed = True
            self.Close()
        except Exception as ex:
            import traceback
            tb_str = traceback.format_exc()
            logger.error(tb_str)
            self._alert("Lỗi khi lưu cấu hình: {}\n{}".format(ex, tb_str), title="Pykhang MEP Setting")


def main():
    if not doc:
        forms.alert("Vui lòng mở một dự án Revit trước khi chạy lệnh.", title="Pykhang MEP Setting")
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

    win = MepConfigWindow(support_symbols, pipe_insul_types, duct_insul_types, pipe_types)
    win.ShowDialog()


if __name__ == "__main__":
    main()
