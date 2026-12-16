# -*- coding: utf-8 -*-
"""
water_config_editor.py — Trình điều khiển giao diện WPF cấu hình và yêu cầu vật tư hệ nước:
Chiller, Cấp thoát nước, Chữa cháy.
Tương thích hoàn toàn cả IronPython 2.7 (Revit) và CPython 3.
"""
from __future__ import unicode_literals
import copy
import datetime
import json
import math
import os
import re
import sys

# Hỗ trợ chuỗi tương thích Python 2/3
if sys.version_info[0] < 3:
    text_type = unicode
    string_types = (str, unicode)
else:
    text_type = str
    string_types = (str,)

import water_material_rules
import water_material_collector
import water_material_export
import catalog_xlsx

XAML_PATH = os.path.join(os.path.dirname(__file__), "WaterConfig.xaml")

_ROW_PAYLOAD_REGISTRY = {}


def _json_serialize_safe(obj):
    try:
        return json.dumps(obj, ensure_ascii=False)
    except Exception:
        def _default_serializer(o):
            if hasattr(o, "ToString"):
                return o.ToString()
            return text_type(o)
        try:
            return json.dumps(obj, default=_default_serializer, ensure_ascii=False)
        except Exception:
            return ""


def _clean_str(val):
    if val is None:
        return ""
    if sys.version_info[0] < 3:
        if isinstance(val, unicode):
            return val.strip()
        elif isinstance(val, str):
            try:
                return val.decode("utf-8").strip()
            except Exception:
                return text_type(val).strip()
        return text_type(val).strip()
    return str(val).strip()


def _clean_num(val, fallback=None):
    if val is None or val == "":
        return fallback
    if isinstance(val, (int, float)):
        return val
    s = _clean_str(val).replace(",", ".")
    try:
        f = float(s)
        if math.isnan(f) or math.isinf(f):
            return fallback
        return int(f) if f.is_integer() else f
    except (ValueError, TypeError):
        return fallback


def _parse_positive_num(val, field_name, allow_blank=True, default=None):
    """
    Xác thực số thực/nguyên không âm.
    Nếu sai định dạng: ném ValueError với thông báo rõ ràng, không âm thầm fallback sang giá trị mặc định.
    Nếu để trống và allow_blank=True: trả về default (None hoặc "").
    """
    s = _clean_str(val)
    if not s:
        if allow_blank:
            return default
        raise ValueError("Trường '{}' không được để trống.".format(field_name))
    s_norm = s.replace(",", ".")
    try:
        f = float(s_norm)
        if math.isnan(f) or math.isinf(f):
            raise ValueError()
    except Exception:
        raise ValueError("Giá trị nhập '{}' cho trường '{}' không phải là số hợp lệ.".format(s, field_name))
    if f < 0:
        raise ValueError("Trường '{}' phải là số không âm (giá trị hiện tại: '{}').".format(field_name, s))
    return int(f) if f.is_integer() else f


CATALOG_COLUMNS = ["group", "category", "dn", "dn2", "angle", "name", "brand", "unit", "code", "bound_type_name", "bound_type_id", "bound_type_uid"]
SUPPORT_COLUMNS = ["min_dn", "max_dn", "spacing_steel_mm", "spacing_plastic_mm", "rod"]
CHILLER_DOUBLE_PIPE_COLUMNS = ["dn", "max_spacing_mm", "rod", "support_section", "drop_in", "foam", "kg_per_m", "u_channel", "channel_bolt"]
INSUL_COLUMNS = ["min_dn", "max_dn", "indoor_mm", "outdoor_mm"]


def _make_datatable(name, columns, data_list):
    """
    Tạo System.Data.DataTable chuẩn .NET cho WPF DataGrid để các cột DataGridTextColumn
    Binding="{Binding ...}" hiển thị đúng giá trị văn bản trực tiếp và cho phép người dùng click sửa ô trên bảng.
    BẢO TOÀN TOÀN BỘ dữ liệu ẩn và mở rộng (material, pipe_types, element_ids, unique_ids, unknown fields)
    thông qua cả _ROW_PAYLOAD_REGISTRY lẫn cột ẩn __raw_payload__ trong DataRow.
    """
    try:
        from System.Data import DataTable
        from System import String
        table = DataTable(name)
        table.Columns.Add("__row_id__", String)
        table.Columns.Add("__raw_payload__", String)
        for col in columns:
            table.Columns.Add(col, String)

        for i, d in enumerate(data_list or []):
            row_id = ""
            if isinstance(d, dict):
                row_id = text_type(d.get("__row_id__", ""))
            else:
                row_id = text_type(getattr(d, "__row_id__", ""))
            if not row_id:
                row_id = "row_{}_{}_{}".format(name, i, id(d))

            d_copy = copy.deepcopy(d) if isinstance(d, dict) else d
            _ROW_PAYLOAD_REGISTRY[row_id] = d_copy
            row = table.NewRow()
            row["__row_id__"] = row_id
            row["__raw_payload__"] = _json_serialize_safe(d_copy)
            for col in columns:
                v = d.get(col, "") if isinstance(d, dict) else getattr(d, col, "")
                row[col] = "" if v is None else text_type(v)
            table.Rows.Add(row)

        return table
    except Exception:
        # Fallback cho kiểm thử CPython không có .NET runtime
        class _MockCol(object):
            def __init__(self, col_name):
                self.ColumnName = col_name
        class _MockTableDef(object):
            def __init__(self, cols):
                self.Columns = [_MockCol("__row_id__"), _MockCol("__raw_payload__")] + [_MockCol(c) for c in cols]
        class _MockRow(dict):
            def __init__(self, d, tdef):
                super(_MockRow, self).__init__(d)
                self.Row = self
                self.Table = tdef
        class _MockDataTable(object):
            def __init__(self, rows):
                tdef = _MockTableDef(columns)
                self.Rows = []
                for i, d in enumerate(rows or []):
                    row_id = ""
                    if isinstance(d, dict):
                        row_id = text_type(d.get("__row_id__", ""))
                    else:
                        row_id = text_type(getattr(d, "__row_id__", ""))
                    if not row_id:
                        row_id = "row_{}_{}_{}".format(name, i, id(d))
                    d_copy = copy.deepcopy(d) if isinstance(d, dict) else d
                    _ROW_PAYLOAD_REGISTRY[row_id] = d_copy
                    row_dict = {"__row_id__": row_id, "__raw_payload__": _json_serialize_safe(d_copy)}
                    for c in columns:
                        v = d.get(c, "") if isinstance(d, dict) else getattr(d, c, "")
                        row_dict[c] = text_type(v if v is not None else "")
                    self.Rows.append(_MockRow(row_dict, tdef))
                self.DefaultView = self.Rows
                self.Columns = tdef.Columns
        return _MockDataTable(data_list)


class WaterConfigEditor(object):
    """
    Quản lý giao diện và nghiệp vụ của một tab hệ thống nước (Chiller, Plumbing hoặc Fire Protection).
    Được tái sử dụng 3 lần cho 3 hệ thống với cấu hình độc lập.
    """
    # Sub-tab index in WaterConfig.xaml -> step title, in setup order
    # (spec & catalog, then insulation, then supports that wrap the insulation).
    STEP_TABS = ((0, u"Quy cách & catalog"), (2, u"Bảo ôn"), (1, u"Giá đỡ"))

    def __init__(self, window, system_key, container_grid=None):
        self.window = window
        self.system_key = system_key
        self.container = container_grid
        self.system_config = water_material_rules.default_water_system_config(system_key)
        self._updating_catalog_detail = False

        # Tải XAML
        self.view = self._load_xaml()
        self.panels = []
        if self.container is not None and self.view is not None:
            if hasattr(self.container, "Children"):
                self.container.Children.Add(self.view)
            elif hasattr(self.container, "Content"):
                self.container.Content = self.view
        elif self.view is not None:
            # Step mode: hand each sub-tab's content to the window as its own step.
            # Names stay registered on the parsed root, so find() keeps working.
            items = list(self.view.Items)
            for index, title in self.STEP_TABS:
                content = items[index].Content
                items[index].Content = None
                self.panels.append((title, content))

        if system_key == "chiller" and self.view is not None:
            from System.Windows import GridLength, Visibility
            for name in ("lblSystemType", "cbSystemType", "lblPipeBrand", "txtBrand",
                         "pipeMetadata", "btnBindType", "btnResetDefaultCatalog",
                         "multiDnRow", "lblCatalogHelp"):
                self.find(name).Visibility = Visibility.Collapsed
            dimensions = self.find("pipeDimensions")
            for index in (2, 3):
                dimensions.ColumnDefinitions[index].Width = GridLength(0)
            self.find("lblPipeSpec").Text = u"Quy cách ống"
            self.find("lblCatalog").Text = u"Danh mục vật tư"

        self._bind_controls()
        self._populate_static_combos()
        self._attach_events()
        self.load({"water_systems": {system_key: self.system_config}})

    def _load_xaml(self):
        try:
            import codecs
            from System.Windows.Markup import XamlReader
            with codecs.open(XAML_PATH, "r", "utf-8") as stream:
                return XamlReader.Parse(stream.read())
        except Exception:
            return None

    def find(self, name):
        if self.view is not None and hasattr(self.view, "FindName"):
            return self.view.FindName(name)
        return None

    def _alert(self, msg, title="Pykhang"):
        if hasattr(self.window, "_alert") and callable(self.window._alert):
            self.window._alert(msg, title=title)
        elif getattr(self.window, "alert_fn", None) is not None:
            self.window.alert_fn(msg, title=title)
        else:
            try:
                from pyrevit import forms
                forms.alert(msg, title=title)
            except Exception:
                pass

    def _bind_controls(self):
        # Subtab 01: Quy cách & Mẫu vật tư
        self.cb_sys_type = self.find("cbSystemType")
        self.txt_sys_filter = self.find("txtSystemFilter")
        self.cb_pipe_type = self.find("cbPipeType")
        self.txt_standard = self.find("txtStandard")
        self.cb_joint_type = self.find("cbJointType")
        self.txt_brand = self.find("txtBrand")
        self.txt_std_len = self.find("txtStdLength")
        self.txt_min_rem = self.find("txtMinRemainder")
        self.txt_unit = self.find("txtUnit")
        self.txt_item_code = self.find("txtItemCode")
        self.txt_basis_note = self.find("txtBasisNote")
        self.txt_build_slope = self.find("txtBuildSlope")
        self.chk_build_wye = self.find("chkBuildWye")

        self.btn_add_catalog = self.find("btnAddCatalog")
        self.btn_remove_catalog = self.find("btnRemoveCatalog")
        self.btn_reset_catalog = self.find("btnResetDefaultCatalog")
        self.btn_bind_type = self.find("btnBindType")
        self.btn_dup_catalog = self.find("btnDupCatalog")
        self.btn_export_catalog = self.find("btnExportCatalog")
        self.btn_import_catalog = self.find("btnImportCatalog")
        self.btn_multi_dn = self.find("btnMultiDN")
        self.txt_cat_dn_list = self.find("txtCatDnList")
        self.dg_catalog = self.find("dgCatalog")

        self.txt_cat_group = self.find("txtCatGroup")
        self.cb_cat_category = self.find("cbCatCategory")
        self.txt_cat_dn = self.find("txtCatDN")
        self.txt_cat_dn2 = self.find("txtCatDN2")
        self.txt_cat_angle = self.find("txtCatAngle")
        self.txt_cat_name = self.find("txtCatName")
        self.txt_cat_brand = self.find("txtCatBrand")
        self.txt_cat_unit = self.find("txtCatUnit")
        self.txt_cat_material = self.find("txtCatMaterial")
        self.txt_cat_pipe_types = self.find("txtCatPipeTypes")
        self.txt_cat_code = self.find("txtCatCode")

        # Subtab 02: Giá đỡ
        self.cb_support_symbol = self.find("cbSupportSymbol")
        self.txt_fitting_offset = self.find("txtFittingOffset")
        self.txt_max_slope = self.find("txtMaxSlope")
        self.txt_min_pipe_len = self.find("txtMinPipeLength")
        self.chk_raycast_floor = self.find("chkRaycastFloor")
        self.chk_fit_insul = self.find("chkFitInsulation")
        self.chk_ignore_vertical = self.find("chkIgnoreVertical")
        self.dg_support_spacing = self.find("dgSupportSpacing")
        self.txt_support_note = self.find("txtSupportConsumerNote")
        self.card_chiller_double_pipe = self.find("cardChillerDoublePipe")
        self.chk_enable_chiller_preset = self.find("chkEnableChillerDoublePreset")
        self.btn_apply_chiller_preset = self.find("btnApplyChillerDoublePreset")
        self.txt_chiller_source = self.find("txtChillerSupportSource")
        self.txt_chiller_rev = self.find("txtChillerSupportRev")
        self.txt_chiller_vertical_note = self.find("txtChillerVerticalNote")
        self.dg_chiller_double_pipe = self.find("dgChillerDoublePipe")

        # Subtab 03: Bảo ôn
        self.chk_enable_insul = self.find("chkEnableInsul")
        self.cb_insul_type = self.find("cbInsulType")
        self.txt_insul_sys_filter = self.find("txtInsulSysFilter")
        self.cb_cond_insul_type = self.find("cbCondInsulType")
        self.txt_cond_sys_filter = self.find("txtCondSysFilter")
        self.txt_cond_thickness = self.find("txtCondThickness")
        self.txt_default_thickness = self.find("txtDefaultThickness")
        self.dg_insul_thickness = self.find("dgInsulThickness")
        self.cb_insul_calc_method = self.find("cbInsulCalcMethod")
        self.txt_insul_desc = self.find("txtInsulDesc")
        self.txt_insul_unit = self.find("txtInsulUnit")
        self.txt_insul_note = self.find("txtInsulNote")
        self.txt_insul_consumer_note = self.find("txtInsulConsumerNote")

    def _populate_static_combos(self):
        # 0. Piping System Types
        if self.cb_sys_type:
            self.cb_sys_type.Items.Add("<Tất cả / Theo bộ lọc>")
            if hasattr(self.window, "piping_system_types") and self.window.piping_system_types:
                for item in self.window.piping_system_types:
                    name = item[0] if (isinstance(item, (tuple, list)) and len(item) > 0) else item
                    self.cb_sys_type.Items.Add(name)
            self.cb_sys_type.SelectedIndex = 0

        # 1. Pipe Types
        if self.cb_pipe_type:
            self.cb_pipe_type.Items.Add("<Chưa chọn Pipe Type>")
            if hasattr(self.window, "pipe_types") and self.window.pipe_types:
                for item in self.window.pipe_types:
                    name = item[0] if (isinstance(item, (tuple, list)) and len(item) > 0) else item
                    self.cb_pipe_type.Items.Add(name)
            self.cb_pipe_type.SelectedIndex = 0

        # 2. Joint Types
        if self.cb_joint_type:
            for j in ["Hàn (Welded)", "Mặt bích (Flanged)", "Rãnh (Grooved)", "Ren (Threaded)", "Dán keo (Solvent)", "Hàn nhiệt (Fusion)"]:
                self.cb_joint_type.Items.Add(j)

        # 3. Categories
        if self.cb_cat_category:
            for c in ["Pipe", "Elbow", "Tee", "Transition", "Coupling", "Cap", "Valve", "Equipment"]:
                self.cb_cat_category.Items.Add(c)

        # 4. Support Symbols
        if self.cb_support_symbol:
            self.cb_support_symbol.Items.Add("<Chưa chọn / Dùng Symbol dự án>")
            # Pipe hangers only; window.support_symbols is the duct role list.
            by_role = getattr(self.window, "support_symbols_by_role", None) or {}
            pipe_symbols = by_role.get("pipe", [])
            if pipe_symbols:
                for item in pipe_symbols:
                    name = item[0] if (isinstance(item, (tuple, list)) and len(item) > 0) else item
                    self.cb_support_symbol.Items.Add(name)
            self.cb_support_symbol.SelectedIndex = 0

        # 5. Insulation Types
        for combo in [self.cb_insul_type, self.cb_cond_insul_type]:
            if combo:
                combo.Items.Add("<Không / Mặc định>")
                if hasattr(self.window, "pipe_insul_types") and self.window.pipe_insul_types:
                    for item in self.window.pipe_insul_types:
                        name = item[0] if (isinstance(item, (tuple, list)) and len(item) > 0) else item
                        combo.Items.Add(name)
                combo.SelectedIndex = 0

        # 6. Insulation Calc Method
        if self.cb_insul_calc_method:
            self.cb_insul_calc_method.Items.Add("<Chưa chọn (Mặc định)>")
            self.cb_insul_calc_method.Items.Add("Bảng tính chuẩn (Workbook formulas - QTO approved)")
            self.cb_insul_calc_method.Items.Add("Hình học mô hình (Model geometry)")
            self.cb_insul_calc_method.SelectedIndex = 0

    def _attach_events(self):
        if self.btn_add_catalog:
            self.btn_add_catalog.Click += self.on_add_catalog
        if self.btn_remove_catalog:
            self.btn_remove_catalog.Click += self.on_remove_catalog
        if self.btn_reset_catalog:
            self.btn_reset_catalog.Click += self.on_reset_catalog
        if self.btn_bind_type:
            self.btn_bind_type.Click += self.on_bind_catalog_type
        if self.btn_export_catalog:
            self.btn_export_catalog.Click += self.on_export_catalog_xlsx
        if self.btn_import_catalog:
            self.btn_import_catalog.Click += self.on_import_catalog_xlsx
        if self.btn_dup_catalog:
            self.btn_dup_catalog.Click += self.on_duplicate_catalog
        if self.btn_multi_dn:
            self.btn_multi_dn.Click += self.on_multi_dn_catalog
        if self.btn_apply_chiller_preset:
            self.btn_apply_chiller_preset.Click += self.on_apply_chiller_double_preset
        if self.dg_catalog:
            self.dg_catalog.SelectionChanged += self.on_catalog_selected

        # Hook LostFocus trên các textboxes chi tiết catalog để đồng bộ hai chiều
        for ctrl in [self.txt_cat_group, self.cb_cat_category, self.txt_cat_dn, self.txt_cat_dn2,
                     self.txt_cat_angle, self.txt_cat_name, self.txt_cat_brand, self.txt_cat_unit,
                     self.txt_cat_material, self.txt_cat_pipe_types, self.txt_cat_code]:
            if ctrl is not None and hasattr(ctrl, "LostFocus"):
                ctrl.LostFocus += self.on_catalog_detail_changed

    def _commit_datagrids(self, strict=False):
        """Cam kết dứt điểm việc chỉnh sửa các ô trong tất cả DataGrids.

        strict=True (khi Lưu): ô chưa commit được thì báo lỗi thay vì bỏ qua.
        """
        for dg in [self.dg_catalog, self.dg_support_spacing, self.dg_insul_thickness, self.dg_chiller_double_pipe]:
            if dg is None:
                continue
            try:
                from System.Windows.Controls import DataGridEditingUnit
                ok = dg.CommitEdit(DataGridEditingUnit.Cell, True) and dg.CommitEdit(DataGridEditingUnit.Row, True)
            except Exception as ex:
                if strict:
                    raise ValueError(u"Không hoàn tất được ô đang nhập trong bảng hệ nước: {}".format(ex))
                continue
            if strict and not ok:
                raise ValueError(u"Hãy hoàn tất ô đang nhập trong bảng hệ nước trước khi lưu.")

    def _extract_grid_items(self, datagrid, fallback_list=None, strict=False):
        """
        Trích xuất an toàn danh sách các bản ghi (dict) từ ItemsSource của DataGrid,
        đảm bảo các thay đổi do người dùng trực tiếp gõ vào bảng không bị bỏ rơi,
        đồng thời BẢO TOÀN 100% TOÀN BỘ các trường ẩn / cấu hình nâng cao / source provenance
        (material, pipe_types, pipe_type_ids, element_ids, unique_ids, raw_length_m, custom_source).
        """
        if datagrid is None or datagrid.ItemsSource is None:
            return copy.deepcopy(fallback_list or [])
        try:
            items = []
            for row in datagrid.ItemsSource:
                if hasattr(row, "Row"):  # System.Data.DataRowView hoặc MockRow
                    row_id = ""
                    t_cols = getattr(row.Row.Table, "Columns", [])
                    col_names = [getattr(c, "ColumnName", str(c)) for c in t_cols]
                    if "__row_id__" in col_names:
                        try:
                            row_id = text_type(row["__row_id__"])
                        except Exception:
                            pass

                    base_d = None
                    if row_id and row_id in _ROW_PAYLOAD_REGISTRY:
                        base_d = copy.deepcopy(_ROW_PAYLOAD_REGISTRY[row_id])
                    elif "__raw_payload__" in col_names and row["__raw_payload__"]:
                        try:
                            base_d = json.loads(text_type(row["__raw_payload__"]))
                        except Exception:
                            pass

                    if not isinstance(base_d, dict):
                        base_d = {}

                    # Phủ các giá trị cột hiển thị vừa được người dùng chỉnh sửa trên bảng
                    for c_name in col_names:
                        if c_name.startswith("__"):
                            continue
                        val = row[c_name]
                        base_d[c_name] = text_type(val) if val is not None else ""

                    base_d.pop("__row_id__", None)
                    base_d.pop("__raw_payload__", None)
                    items.append(base_d)
                elif isinstance(row, dict):
                    row_id = text_type(row.get("__row_id__", ""))
                    base_d = None
                    if row_id and row_id in _ROW_PAYLOAD_REGISTRY:
                        base_d = copy.deepcopy(_ROW_PAYLOAD_REGISTRY[row_id])
                    elif "__raw_payload__" in row and row["__raw_payload__"]:
                        try:
                            base_d = json.loads(text_type(row["__raw_payload__"]))
                        except Exception:
                            pass
                    if not isinstance(base_d, dict):
                        base_d = {}
                    base_d.update(dict(row))
                    base_d.pop("__row_id__", None)
                    base_d.pop("__raw_payload__", None)
                    items.append(base_d)
                else:
                    try:
                        items.append(dict(row))
                    except Exception:
                        items.append(row)
            return items
        except Exception as ex:
            if strict:
                raise ValueError(u"Không đọc được dữ liệu bảng hệ nước, thay đổi chưa được lưu: {}".format(ex))
            return copy.deepcopy(fallback_list or [])

    def _select_combo_text(self, combo, text):
        if not combo or text is None:
            return
        s_txt = _clean_str(text)
        for i, item in enumerate(combo.Items):
            if _clean_str(item) == s_txt:
                combo.SelectedIndex = i
                return
        combo.Text = s_txt

    def _refresh_catalog_grid(self):
        if self.dg_catalog:
            items = list(self.system_config.get("catalog_items", []))
            self._catalog_table = _make_datatable("Catalog", CATALOG_COLUMNS, items)
            view = getattr(self._catalog_table, "DefaultView", None) or getattr(self._catalog_table, "Rows", None) or items
            self.dg_catalog.ItemsSource = view

    def load(self, cfg):
        """Nạp dữ liệu cấu hình của hệ thống này lên giao diện."""
        cfg = water_material_rules.migrate_legacy_settings(cfg)
        ws = cfg.get("water_systems", {})
        sys_cfg = ws.get(self.system_key)
        if not isinstance(sys_cfg, dict):
            sys_cfg = water_material_rules.default_water_system_config(self.system_key)
        self.system_config = copy.deepcopy(sys_cfg)

        # 1. Quy cách
        if self.cb_sys_type: self._select_combo_text(self.cb_sys_type, sys_cfg.get("system_type", ""))
        if self.txt_sys_filter: self.txt_sys_filter.Text = _clean_str(sys_cfg.get("system_filter", ""))
        if self.cb_pipe_type:
            self._select_combo_text(self.cb_pipe_type, sys_cfg.get("pipe_type", ""))
            if self.cb_pipe_type.SelectedIndex < 0 and self.cb_pipe_type.Items.Count > 0:
                self.cb_pipe_type.SelectedIndex = 0
        if self.txt_standard: self.txt_standard.Text = _clean_str(sys_cfg.get("standard", ""))
        self._select_combo_text(self.cb_joint_type, sys_cfg.get("joint_type", ""))
        if self.txt_brand: self.txt_brand.Text = _clean_str(sys_cfg.get("brand", ""))
        if self.txt_std_len: self.txt_std_len.Text = _clean_str(sys_cfg.get("standard_length_mm", ""))
        if self.txt_min_rem: self.txt_min_rem.Text = _clean_str(sys_cfg.get("min_remainder_mm", ""))
        if self.txt_unit: self.txt_unit.Text = _clean_str(sys_cfg.get("unit", "m"))
        if self.txt_item_code: self.txt_item_code.Text = _clean_str(sys_cfg.get("item_code", ""))
        if self.txt_basis_note: self.txt_basis_note.Text = _clean_str(sys_cfg.get("basis_note", ""))
        build = water_material_rules.build_conventions(sys_cfg, self.system_key)
        if self.txt_build_slope: self.txt_build_slope.Text = "{:g}".format(build["slope_pct"])
        if self.chk_build_wye: self.chk_build_wye.IsChecked = bool(build["use_wye"])

        # Catalog items DataGrid (DataTable)
        self._refresh_catalog_grid()

        # 2. Giá đỡ
        sp = sys_cfg.get("supports", {})
        self._select_combo_text(self.cb_support_symbol, sp.get("hanger_symbol"))
        if self.txt_fitting_offset: self.txt_fitting_offset.Text = _clean_str(sp.get("fitting_offset_mm", 300.0))
        if self.txt_max_slope: self.txt_max_slope.Text = _clean_str(sp.get("max_slope_percent", 2.5))
        if self.txt_min_pipe_len: self.txt_min_pipe_len.Text = _clean_str(sp.get("min_pipe_length_mm", 400.0))
        if self.chk_raycast_floor: self.chk_raycast_floor.IsChecked = bool(sp.get("raycast_floor", True))
        if self.chk_fit_insul: self.chk_fit_insul.IsChecked = bool(sp.get("fit_insulation", True))
        if self.chk_ignore_vertical: self.chk_ignore_vertical.IsChecked = bool(sp.get("ignore_vertical", True))
        if self.dg_support_spacing:
            sp_items = list(sp.get("spacing_matrix", water_material_rules.get_default_support_matrix()))
            self._support_table = _make_datatable("Supports", SUPPORT_COLUMNS, sp_items)
            view = getattr(self._support_table, "DefaultView", None) or getattr(self._support_table, "Rows", None) or sp_items
            self.dg_support_spacing.ItemsSource = view

        if self.card_chiller_double_pipe:
            from System.Windows import Visibility
            self.card_chiller_double_pipe.Visibility = Visibility.Visible if self.system_key == "chiller" else Visibility.Collapsed

        if self.system_key == "chiller":
            dp_preset = sp.get("double_pipe_preset")
            if not isinstance(dp_preset, dict):
                try:
                    import chiller_support_rules
                    dp_preset = chiller_support_rules.get_default_chiller_double_support_preset()
                except Exception:
                    dp_preset = {}
            if self.chk_enable_chiller_preset: self.chk_enable_chiller_preset.IsChecked = bool(dp_preset.get("enabled", True))
            if self.txt_chiller_source: self.txt_chiller_source.Text = _clean_str(dp_preset.get("source", ""))
            if self.txt_chiller_rev: self.txt_chiller_rev.Text = _clean_str(dp_preset.get("revision", ""))
            if self.txt_chiller_vertical_note: self.txt_chiller_vertical_note.Text = _clean_str(dp_preset.get("vertical_note", ""))
            if self.dg_chiller_double_pipe:
                dp_rows = list(dp_preset.get("rows", []))
                self._chiller_double_table = _make_datatable("ChillerDoublePipe", CHILLER_DOUBLE_PIPE_COLUMNS, dp_rows)
                view = getattr(self._chiller_double_table, "DefaultView", None) or getattr(self._chiller_double_table, "Rows", None) or dp_rows
                self.dg_chiller_double_pipe.ItemsSource = view

        # 3. Bảo ôn
        insul = sys_cfg.get("insulation", {})
        if self.chk_enable_insul: self.chk_enable_insul.IsChecked = bool(insul.get("enabled", True))
        self._select_combo_text(self.cb_insul_type, insul.get("insulation_type"))
        if self.txt_insul_sys_filter: self.txt_insul_sys_filter.Text = _clean_str(insul.get("system_filter", ""))
        self._select_combo_text(self.cb_cond_insul_type, insul.get("condensate_type"))
        if self.txt_cond_sys_filter: self.txt_cond_sys_filter.Text = _clean_str(insul.get("cond_sys_filter", ""))
        if self.txt_cond_thickness: self.txt_cond_thickness.Text = _clean_str(insul.get("condensate_thickness_mm", 19.0))
        if self.txt_default_thickness: self.txt_default_thickness.Text = _clean_str(insul.get("default_thickness_mm", 25.0))
        if self.dg_insul_thickness:
            insul_items = list(insul.get("thickness_matrix", water_material_rules.get_default_insulation_matrix()))
            self._insul_table = _make_datatable("Insulation", INSUL_COLUMNS, insul_items)
            view = getattr(self._insul_table, "DefaultView", None) or getattr(self._insul_table, "Rows", None) or insul_items
            self.dg_insul_thickness.ItemsSource = view

        method_key = insul.get("calc_method", "")
        if method_key == "workbook":
            self._select_combo_text(self.cb_insul_calc_method, "Bảng tính chuẩn (Workbook formulas - QTO approved)")
        elif method_key == "geometry":
            self._select_combo_text(self.cb_insul_calc_method, "Hình học mô hình (Model geometry)")
        else:
            self._select_combo_text(self.cb_insul_calc_method, "<Chưa chọn (Mặc định)>")

        if self.txt_insul_desc: self.txt_insul_desc.Text = _clean_str(insul.get("material_description", ""))
        if self.txt_insul_unit: self.txt_insul_unit.Text = _clean_str(insul.get("unit", "m2"))
        if self.txt_insul_note: self.txt_insul_note.Text = _clean_str(insul.get("basis_note", ""))

    def collect(self, cfg):
        """
        Thu thập các giá trị người dùng vừa sửa đổi từ giao diện vào dict.
        Trích xuất trực tiếp từ ItemsSource của tất cả các bảng (dg_catalog, dg_support_spacing,
        dg_insul_thickness, dg_requisition) để không bỏ sót bất kỳ chỉnh sửa nào.
        Xác thực số rõ ràng, báo lỗi nếu dữ liệu không hợp lệ.
        """
        self._commit_datagrids(strict=True)
        cfg = copy.deepcopy(cfg) if isinstance(cfg, dict) else {}
        ws = cfg.setdefault("water_systems", {})
        sys_cfg = copy.deepcopy(self.system_config)

        # 1. Quy cách
        if self.cb_sys_type: sys_cfg["system_type"] = _clean_str(self.cb_sys_type.Text or self.cb_sys_type.SelectedItem)
        if self.txt_sys_filter: sys_cfg["system_filter"] = _clean_str(self.txt_sys_filter.Text)
        if self.cb_pipe_type: sys_cfg["pipe_type"] = _clean_str(self.cb_pipe_type.Text or self.cb_pipe_type.SelectedItem)
        if self.txt_standard: sys_cfg["standard"] = _clean_str(self.txt_standard.Text)
        if self.cb_joint_type: sys_cfg["joint_type"] = _clean_str(self.cb_joint_type.Text or self.cb_joint_type.SelectedItem)
        if self.txt_brand: sys_cfg["brand"] = _clean_str(self.txt_brand.Text)

        # Kiểm tra xác thực số: không âm thầm fallback sang 6000 hay 400
        if self.txt_std_len:
            sys_cfg["standard_length_mm"] = _parse_positive_num(self.txt_std_len.Text, "Dài cây chuẩn (mm)", allow_blank=True, default="")
        if self.txt_min_rem:
            sys_cfg["min_remainder_mm"] = _parse_positive_num(self.txt_min_rem.Text, "Đoạn min (mm)", allow_blank=True, default="")
        if self.txt_unit: sys_cfg["unit"] = _clean_str(self.txt_unit.Text)
        if self.txt_item_code: sys_cfg["item_code"] = _clean_str(self.txt_item_code.Text)
        if self.txt_basis_note: sys_cfg["basis_note"] = _clean_str(self.txt_basis_note.Text)
        build = dict(sys_cfg.get("build") or {}) if isinstance(sys_cfg.get("build"), dict) else {}
        if self.txt_build_slope is not None:
            slope_text = _clean_str(self.txt_build_slope.Text)
            slope = _clean_num(slope_text) if slope_text else 0.0
            if slope is None or slope < 0:
                raise ValueError(u"Độ dốc dựng ống phải là số ≥ 0 (nhận: {}).".format(slope_text))
            build["slope_pct"] = slope
        if self.chk_build_wye is not None:
            build["use_wye"] = bool(self.chk_build_wye.IsChecked)
        sys_cfg["build"] = build

        # Thu thập danh mục vật tư trực tiếp từ dg_catalog.ItemsSource
        raw_cat = self._extract_grid_items(self.dg_catalog, sys_cfg.get("catalog_items", []), strict=True)
        validated_cat = []
        for c_item in raw_cat:
            c_dict = dict(c_item)
            if c_dict.get("dn") not in (None, ""):
                c_dict["dn"] = _parse_positive_num(c_dict.get("dn"), "DN quy cách")
            if c_dict.get("dn2") not in (None, ""):
                c_dict["dn2"] = _parse_positive_num(c_dict.get("dn2"), "DN giảm")
            if c_dict.get("angle") not in (None, ""):
                c_dict["angle"] = _parse_positive_num(c_dict.get("angle"), "Góc co/lơi")
            validated_cat.append(c_dict)
        sys_cfg["catalog_items"] = validated_cat

        # 2. Giá đỡ
        sp = sys_cfg.setdefault("supports", {})
        if self.cb_support_symbol: sp["hanger_symbol"] = _clean_str(self.cb_support_symbol.Text or self.cb_support_symbol.SelectedItem)
        if self.txt_fitting_offset:
            sp["fitting_offset_mm"] = _parse_positive_num(self.txt_fitting_offset.Text, "Khoảng lùi cút/co (mm)", allow_blank=True, default=300.0)
        if self.txt_max_slope:
            sp["max_slope_percent"] = _parse_positive_num(self.txt_max_slope.Text, "Độ dốc tối đa (%)", allow_blank=True, default=2.5)
        if self.txt_min_pipe_len:
            sp["min_pipe_length_mm"] = _parse_positive_num(self.txt_min_pipe_len.Text, "Chiều dài ống tối thiểu (mm)", allow_blank=True, default=400.0)
        if self.chk_raycast_floor: sp["raycast_floor"] = bool(self.chk_raycast_floor.IsChecked)
        if self.chk_fit_insul: sp["fit_insulation"] = bool(self.chk_fit_insul.IsChecked)
        if self.chk_ignore_vertical: sp["ignore_vertical"] = bool(self.chk_ignore_vertical.IsChecked)

        # Thu thập ma trận giá đỡ trực tiếp từ dg_support_spacing.ItemsSource
        raw_sp = self._extract_grid_items(self.dg_support_spacing, sp.get("spacing_matrix", []), strict=True)
        validated_sp = []
        for s_row in raw_sp:
            s_dict = dict(s_row)
            if s_dict.get("min_dn") not in (None, ""):
                s_dict["min_dn"] = _parse_positive_num(s_dict.get("min_dn"), "DN từ (Giá đỡ)")
            if s_dict.get("max_dn") not in (None, ""):
                s_dict["max_dn"] = _parse_positive_num(s_dict.get("max_dn"), "DN đến (Giá đỡ)")
            if s_dict.get("spacing_steel_mm") not in (None, ""):
                s_dict["spacing_steel_mm"] = _parse_positive_num(s_dict.get("spacing_steel_mm"), "Khoảng cách ống thép")
            if s_dict.get("spacing_plastic_mm") not in (None, ""):
                s_dict["spacing_plastic_mm"] = _parse_positive_num(s_dict.get("spacing_plastic_mm"), "Khoảng cách ống nhựa")
            validated_sp.append(s_dict)
        sp["spacing_matrix"] = validated_sp

        if self.system_key == "chiller" and self.dg_chiller_double_pipe:
            dp_preset = sp.setdefault("double_pipe_preset", {})
            raw_dp = self._extract_grid_items(self.dg_chiller_double_pipe, dp_preset.get("rows", []), strict=True)
            validated_dp = []
            for d_row in raw_dp:
                d_dict = dict(d_row)
                if d_dict.get("dn") not in (None, ""):
                    d_dict["dn"] = _clean_num(d_dict.get("dn"))
                if d_dict.get("max_spacing_mm") not in (None, ""):
                    d_dict["max_spacing_mm"] = _clean_num(d_dict.get("max_spacing_mm"))
                if d_dict.get("kg_per_m") not in (None, ""):
                    d_dict["kg_per_m"] = _clean_num(d_dict.get("kg_per_m"))
                validated_dp.append(d_dict)
            dp_preset["rows"] = validated_dp
            if self.chk_enable_chiller_preset: dp_preset["enabled"] = bool(self.chk_enable_chiller_preset.IsChecked)
            if self.txt_chiller_source: dp_preset["source"] = _clean_str(self.txt_chiller_source.Text)
            if self.txt_chiller_rev: dp_preset["revision"] = _clean_str(self.txt_chiller_rev.Text)
            if self.txt_chiller_vertical_note: dp_preset["vertical_note"] = _clean_str(self.txt_chiller_vertical_note.Text)

        # 3. Bảo ôn
        insul = sys_cfg.setdefault("insulation", {})
        if self.chk_enable_insul: insul["enabled"] = bool(self.chk_enable_insul.IsChecked)
        if self.cb_insul_type: insul["insulation_type"] = _clean_str(self.cb_insul_type.Text or self.cb_insul_type.SelectedItem)
        if self.txt_insul_sys_filter: insul["system_filter"] = _clean_str(self.txt_insul_sys_filter.Text)
        if self.cb_cond_insul_type: insul["condensate_type"] = _clean_str(self.cb_cond_insul_type.Text or self.cb_cond_insul_type.SelectedItem)
        if self.txt_cond_sys_filter: insul["cond_sys_filter"] = _clean_str(self.txt_cond_sys_filter.Text)
        if self.txt_cond_thickness:
            insul["condensate_thickness_mm"] = _parse_positive_num(self.txt_cond_thickness.Text, "Dày ngưng (mm)", allow_blank=True, default=19.0)
        if self.txt_default_thickness:
            insul["default_thickness_mm"] = _parse_positive_num(self.txt_default_thickness.Text, "Fallback bảo ôn (mm)", allow_blank=True, default=25.0)

        # Thu thập ma trận bảo ôn trực tiếp từ dg_insul_thickness.ItemsSource
        raw_insul = self._extract_grid_items(self.dg_insul_thickness, insul.get("thickness_matrix", []), strict=True)
        validated_insul = []
        for i_row in raw_insul:
            i_dict = dict(i_row)
            if i_dict.get("min_dn") not in (None, ""):
                i_dict["min_dn"] = _parse_positive_num(i_dict.get("min_dn"), "DN từ (Bảo ôn)")
            if i_dict.get("max_dn") not in (None, ""):
                i_dict["max_dn"] = _parse_positive_num(i_dict.get("max_dn"), "DN đến (Bảo ôn)")
            if i_dict.get("indoor_mm") not in (None, ""):
                i_dict["indoor_mm"] = _parse_positive_num(i_dict.get("indoor_mm"), "Dày trong nhà")
            if i_dict.get("outdoor_mm") not in (None, ""):
                i_dict["outdoor_mm"] = _parse_positive_num(i_dict.get("outdoor_mm"), "Dày ngoài trời")
            validated_insul.append(i_dict)
        insul["thickness_matrix"] = validated_insul

        calc_txt = _clean_str(self.cb_insul_calc_method.Text if self.cb_insul_calc_method else "").lower()
        if "workbook" in calc_txt or "bảng tính" in calc_txt:
            insul["calc_method"] = "workbook"
        elif "geometry" in calc_txt or "hình học" in calc_txt:
            insul["calc_method"] = "geometry"
        else:
            insul["calc_method"] = ""

        if self.txt_insul_desc: insul["material_description"] = _clean_str(self.txt_insul_desc.Text)
        if self.txt_insul_unit: insul["unit"] = _clean_str(self.txt_insul_unit.Text)
        if self.txt_insul_note: insul["basis_note"] = _clean_str(self.txt_insul_note.Text)

        # Bảo toàn cấu hình đề nghị và lịch sử phiếu nếu đã có sẵn trong dữ liệu dự án cũ
        if "requisition_defaults" in self.system_config:
            sys_cfg["requisition_defaults"] = copy.deepcopy(self.system_config["requisition_defaults"])
        if "requisitions" in self.system_config:
            sys_cfg["requisitions"] = copy.deepcopy(self.system_config["requisitions"])

        ws[self.system_key] = sys_cfg
        self.system_config = sys_cfg
        cfg["water_systems"] = ws
        cfg = water_material_rules.populate_legacy_keys_from_water(cfg)
        return cfg

    def on_add_catalog(self, sender, args):
        self._commit_datagrids()
        mat = _clean_str(self.txt_cat_material.Text if self.txt_cat_material else "")
        pt_str = _clean_str(self.txt_cat_pipe_types.Text if self.txt_cat_pipe_types else "")
        pts = [x.strip() for x in pt_str.split(",") if x.strip()]
        new_row = {
            "group": _clean_str(self.txt_cat_group.Text if self.txt_cat_group else "Vật tư quy cách"),
            "category": _clean_str(self.cb_cat_category.Text if self.cb_cat_category else "Elbow"),
            "dn": _clean_num(self.txt_cat_dn.Text if self.txt_cat_dn else 0, 0),
            "dn2": _clean_num(self.txt_cat_dn2.Text if self.txt_cat_dn2 else None, None),
            "angle": _clean_num(self.txt_cat_angle.Text if self.txt_cat_angle else None, None),
            "name": _clean_str(self.txt_cat_name.Text if self.txt_cat_name else "Quy cách mới"),
            "brand": _clean_str(self.txt_cat_brand.Text if self.txt_cat_brand else "Việt Nam"),
            "unit": _clean_str(self.txt_cat_unit.Text if self.txt_cat_unit else "Cái"),
            "code": _clean_str(self.txt_cat_code.Text if self.txt_cat_code else ""),
            "material": mat,
            "pipe_types": pts
        }
        items = self._extract_grid_items(self.dg_catalog, self.system_config.get("catalog_items", []))
        items.append(new_row)
        self.system_config["catalog_items"] = items
        self._refresh_catalog_grid()
        if self.dg_catalog:
            try:
                self.dg_catalog.SelectedIndex = len(items) - 1
            except Exception:
                pass

    def _clone_selected_catalog(self, dn=None):
        """Trả về (items, bản sao dòng đang chọn) hoặc (items, None); đổi DN/tên/mã nếu có dn."""
        self._commit_datagrids()
        items = self._extract_grid_items(self.dg_catalog, self.system_config.get("catalog_items", []))
        idx = self.dg_catalog.SelectedIndex if self.dg_catalog else -1
        if not (0 <= idx < len(items)):
            self._alert("Hãy chọn một dòng trong bảng trước.")
            return items, None
        row = copy.deepcopy(items[idx])
        row.pop("__row_id__", None)
        if dn is not None:
            old = _clean_str(row.get("dn"))
            row["dn"] = dn
            if old:
                row["name"] = re.sub(r"DN\s*" + re.escape(old) + r"(?!\d)", "DN" + dn, _clean_str(row.get("name")))
                code, o3 = _clean_str(row.get("code")), old.zfill(3)
                if code.endswith("-" + o3):
                    row["code"] = code[:-3] + dn.zfill(3)
        return items, row

    def _append_catalog_rows(self, items, rows):
        pos = len(items)
        for row in rows:
            # Chèn vào cuối nhóm cùng (Nhóm hiển thị, Phân loại), theo thứ tự DN tăng dần.
            same = [i for i, it in enumerate(items)
                    if _clean_str(it.get("group")) == _clean_str(row.get("group"))
                    and _clean_str(it.get("category")) == _clean_str(row.get("category"))]
            pos = len(items)
            if same:
                pos = same[-1] + 1
                new_dn = _clean_num(row.get("dn"), 0)
                for i in same:
                    if _clean_num(items[i].get("dn"), 0) > new_dn:
                        pos = i
                        break
            items.insert(pos, row)
        self.system_config["catalog_items"] = items
        self._refresh_catalog_grid()
        if self.dg_catalog:
            try:
                self.dg_catalog.SelectedIndex = pos
                self.dg_catalog.ScrollIntoView(self.dg_catalog.SelectedItem)
            except Exception:
                pass

    def on_duplicate_catalog(self, sender, args):
        items, row = self._clone_selected_catalog()
        if row is not None:
            self._append_catalog_rows(items, [row])

    def on_multi_dn_catalog(self, sender, args):
        raw = _clean_str(self.txt_cat_dn_list.Text if self.txt_cat_dn_list else "")
        dns = []
        for part in raw.replace(";", ",").split(","):
            if not part.strip():
                continue
            num = _clean_num(part, None)
            if num is None or num <= 0:
                self._alert("DN '{}' không hợp lệ.".format(part.strip()))
                return
            dns.append(text_type(num))
        if not dns:
            self._alert("Nhập các DN cần tạo, ví dụ: 50, 150.")
            return
        items, base = self._clone_selected_catalog()
        if base is None:
            return
        existing = set((_clean_str(i.get("category")), _clean_str(i.get("dn")), _clean_str(i.get("dn2")), _clean_str(i.get("angle")),
                        _clean_str(i.get("group"))) for i in items)
        rows = []
        for dn in dns:
            key = (_clean_str(base.get("category")), dn, _clean_str(base.get("dn2")), _clean_str(base.get("angle")), _clean_str(base.get("group")))
            if key in existing:
                continue
            existing.add(key)
            rows.append(self._clone_selected_catalog(dn)[1])
        if rows:
            self._append_catalog_rows(items, rows)
        self._alert("Đã tạo {} dòng mới ({} DN đã tồn tại bị bỏ qua). Hãy kiểm tra Mã/Hãng/Tên rồi lưu.".format(len(rows), len(dns) - len(rows)))
    def _file_dialog(self, save):
        import System.Windows.Forms as WF
        dlg = WF.SaveFileDialog() if save else WF.OpenFileDialog()
        dlg.Filter = "Excel (*.xlsx)|*.xlsx"
        dlg.Title = "Xuất catalog MEP Config" if save else "Nhập catalog MEP Config"
        if save:
            dlg.FileName = "Catalog_{}.xlsx".format(self.system_key)
            dlg.OverwritePrompt = True
        return dlg.FileName if dlg.ShowDialog() == WF.DialogResult.OK else None

    def on_export_catalog_xlsx(self, sender, args):
        self._commit_datagrids()
        path = self._file_dialog(True)
        if not path:
            return
        items = self._extract_grid_items(self.dg_catalog, self.system_config.get("catalog_items", []))
        try:
            catalog_xlsx.write_catalog_xlsx(path, items)
        except Exception as ex:
            self._alert("Không ghi được file Excel (file có đang mở không?):\n{}".format(ex))
            return
        self._alert("Đã xuất {} dòng:\n{}".format(len(items), path))

    def on_import_catalog_xlsx(self, sender, args):
        from pyrevit import forms
        self._commit_datagrids()
        path = self._file_dialog(False)
        if not path:
            return
        try:
            imported, errors = catalog_xlsx.read_catalog_xlsx(path)
        except Exception as ex:
            self._alert("Không đọc được file Excel:\n{}".format(ex))
            return
        mode = forms.alert("Chọn cách nhập {} dòng hợp lệ:\n\n"
                           "• Gộp: cập nhật dòng trùng (theo Mã hiệu, hoặc Nhóm+Phân loại+DN+DN giảm+Góc), thêm dòng mới, giữ dòng cũ.\n"
                           "• Thay toàn bộ: catalog đúng theo file, dòng cũ không có trong file bị bỏ.".format(len(imported)),
                           title="Nhập Excel", options=["Gộp", "Thay toàn bộ"], exitscript=False)
        if mode not in ("Gộp", "Thay toàn bộ"):
            return
        existing = self._extract_grid_items(self.dg_catalog, self.system_config.get("catalog_items", []))
        merged, rep, merge_errors = catalog_xlsx.merge_catalog(existing, imported, replace=(mode == "Thay toàn bộ"))
        errors = errors + merge_errors
        msg = "Xem trước ({}):\n  + Thêm mới: {}\n  ~ Cập nhật: {}\n  = Không đổi: {}\n  - Bỏ: {}\n  ! Lỗi, bỏ qua: {}".format(
            mode, rep["added"], rep["updated"], rep["unchanged"], rep["removed"], len(errors))
        if errors:
            msg += "\n\n" + "\n".join(errors[:12]) + ("\n..." if len(errors) > 12 else "")
        msg += "\n\nÁp dụng lên bảng? (chưa ghi vào dự án cho tới khi bấm Lưu Cấu Hình)"
        if not forms.alert(msg, title="Nhập Excel", yes=True, no=True, exitscript=False):
            return
        for row in merged:
            row.pop("__xlsx_row__", None)
        self.system_config["catalog_items"] = merged
        self._refresh_catalog_grid()
    def on_apply_chiller_double_preset(self, sender, args):
        try:
            import chiller_support_rules
            preset = chiller_support_rules.get_default_chiller_double_support_preset()
            sp = self.system_config.setdefault("supports", {})
            sp["double_pipe_preset"] = preset
            if self.chk_enable_chiller_preset: self.chk_enable_chiller_preset.IsChecked = bool(preset.get("enabled", True))
            if self.txt_chiller_source: self.txt_chiller_source.Text = preset.get("source", "")
            if self.txt_chiller_rev: self.txt_chiller_rev.Text = preset.get("revision", "")
            if self.txt_chiller_vertical_note: self.txt_chiller_vertical_note.Text = preset.get("vertical_note", "")
            if self.dg_chiller_double_pipe:
                rows = list(preset.get("rows", []))
                self._chiller_double_table = _make_datatable("ChillerDoublePipe", CHILLER_DOUBLE_PIPE_COLUMNS, rows)
                view = getattr(self._chiller_double_table, "DefaultView", None) or getattr(self._chiller_double_table, "Rows", None) or rows
                self.dg_chiller_double_pipe.ItemsSource = view
            self._alert("Đã nạp lại bảng quy cách chuẩn giá đỡ đôi Chiller (16 cỡ DN).")
        except Exception as ex:
            self._alert("Không nạp được preset: {}".format(ex))

    def on_remove_catalog(self, sender, args):
        if not self.dg_catalog:
            return
        self._commit_datagrids()
        sel_idx = self.dg_catalog.SelectedIndex
        items = self._extract_grid_items(self.dg_catalog, self.system_config.get("catalog_items", []))
        if 0 <= sel_idx < len(items):
            items.pop(sel_idx)
            self.system_config["catalog_items"] = items
            self._refresh_catalog_grid()

    def on_reset_catalog(self, sender, args):
        def_cfg = water_material_rules.default_water_system_config(self.system_key)
        items = copy.deepcopy(def_cfg.get("catalog_items", []))
        self.system_config["catalog_items"] = items
        self._refresh_catalog_grid()

    def on_bind_catalog_type(self, sender, args):
        """
        Liên kết dòng quy cách đang chọn trong bảng catalog với một PipeType hoặc FamilySymbol
        thật đang có trong dự án Revit (sử dụng list picker).
        Lưu giữ lại bound_type_id, bound_type_uid, bound_type_name trên dòng catalog.
        """
        if not self.dg_catalog:
            return
        self._commit_datagrids()
        sel_idx = self.dg_catalog.SelectedIndex
        items = self._extract_grid_items(self.dg_catalog, self.system_config.get("catalog_items", []))
        if sel_idx < 0 or sel_idx >= len(items):
            self._alert("Vui lòng chọn một dòng quy cách trong bảng catalog trước khi gán loại đối tượng.", title="Pykhang")
            return

        cur_item = items[sel_idx]
        cat = _clean_str(cur_item.get("category", "")).lower()

        # Thu thập các loaded types từ Revit document
        from pyrevit import revit, forms
        target_doc = getattr(self.window, "doc", getattr(revit, "doc", None))
        if not target_doc:
            self._alert("Không tìm thấy tài liệu Revit hợp lệ để đọc danh sách loại đối tượng.", title="Pykhang")
            return

        import clr
        clr.AddReference('RevitAPI')
        from Autodesk.Revit import DB

        options = []
        # Lấy PipeTypes
        if cat == "pipe" or not cat:
            try:
                for pt in DB.FilteredElementCollector(target_doc).OfClass(DB.Plumbing.PipeType).ToElements():
                    t_name = DB.Element.Name.__get__(pt)
                    eid = int(pt.Id.Value) if hasattr(pt.Id, "Value") else int(pt.Id.IntegerValue)
                    uid = pt.UniqueId if hasattr(pt, "UniqueId") else str(eid)
                    options.append({"id": eid, "uid": uid, "name": t_name, "category": "PipeType", "label": "Ống: {} [ID: {}]".format(t_name, eid)})
            except Exception:
                pass

        # Lấy FamilySymbols cho phụ kiện / van
        if cat in ("elbow", "tee", "transition", "cap", "coupling", "cross", "valve") or not cat:
            cat_filter = DB.BuiltInCategory.OST_PipeFitting if cat != "valve" else DB.BuiltInCategory.OST_PipeAccessory
            try:
                col = DB.FilteredElementCollector(target_doc).OfClass(DB.FamilySymbol).OfCategory(cat_filter)
                for fs in col.ToElements():
                    fam_name = fs.Family.Name if (fs.Family and hasattr(fs.Family, "Name")) else ""
                    t_name = DB.Element.Name.__get__(fs)
                    full_name = "{} : {}".format(fam_name, t_name)
                    eid = int(fs.Id.Value) if hasattr(fs.Id, "Value") else int(fs.Id.IntegerValue)
                    uid = fs.UniqueId if hasattr(fs, "UniqueId") else str(eid)
                    options.append({"id": eid, "uid": uid, "name": full_name, "category": "FamilySymbol", "label": "{}: {} [ID: {}]".format(cat.title() or "Phụ kiện", full_name, eid)})
            except Exception:
                pass

        if not options:
            self._alert("Không tìm thấy loại đối tượng phù hợp nào trong mô hình Revit hiện hành.", title="Pykhang")
            return

        # Cho phép test adapter override hàm chọn picker
        select_fn = getattr(self, "select_type_fn", None) or getattr(self.window, "select_type_fn", None)
        selected_obj = None
        if callable(select_fn):
            selected_obj = select_fn(options, cur_item)
        else:
            labels = [o["label"] for o in options]
            sel_label = forms.SelectFromList.show(labels, title="Chọn Loại Đối Tượng Revit (PipeType / FamilySymbol)", multiselect=False)
            if sel_label:
                selected_obj = next((o for o in options if o["label"] == sel_label), None)

        if not selected_obj:
            return

        cur_item["bound_type_id"] = selected_obj["id"]
        cur_item["bound_type_uid"] = selected_obj["uid"]
        cur_item["bound_type_name"] = selected_obj["name"]
        pts = cur_item.get("pipe_types", [])
        if not isinstance(pts, list):
            pts = [pts] if pts else []
        if selected_obj["name"] not in pts:
            pts.append(selected_obj["name"])
        cur_item["pipe_types"] = pts

        self.system_config["catalog_items"] = items
        self._refresh_catalog_grid()
        self._alert("Đã gán thành công loại đối tượng '{}' (ID: {}) cho dòng '{}'.".format(
            selected_obj["name"], selected_obj["id"], cur_item.get("name", "")
        ), title="Pykhang")

    def on_catalog_selected(self, sender, args):
        if not self.dg_catalog:
            return
        item = self.dg_catalog.SelectedItem
        if item is None:
            return

        def _get_val(k):
            if hasattr(item, "Row"):
                try:
                    return item[k]
                except Exception:
                    return ""
            if isinstance(item, dict):
                return item.get(k, "")
            return getattr(item, k, "")

        self._updating_catalog_detail = True
        try:
            if self.txt_cat_group: self.txt_cat_group.Text = _clean_str(_get_val("group"))
            self._select_combo_text(self.cb_cat_category, _get_val("category"))
            if self.txt_cat_dn: self.txt_cat_dn.Text = _clean_str(_get_val("dn"))
            if self.txt_cat_dn2: self.txt_cat_dn2.Text = _clean_str(_get_val("dn2"))
            if self.txt_cat_angle: self.txt_cat_angle.Text = _clean_str(_get_val("angle"))
            if self.txt_cat_name: self.txt_cat_name.Text = _clean_str(_get_val("name"))
            if self.txt_cat_brand: self.txt_cat_brand.Text = _clean_str(_get_val("brand"))
            if self.txt_cat_unit: self.txt_cat_unit.Text = _clean_str(_get_val("unit"))
            if self.txt_cat_material: self.txt_cat_material.Text = _clean_str(_get_val("material"))
            pts = _get_val("pipe_types")
            if isinstance(pts, (list, tuple)):
                pts_str = ", ".join(text_type(x) for x in pts)
            else:
                pts_str = text_type(pts or "")
            if self.txt_cat_pipe_types: self.txt_cat_pipe_types.Text = _clean_str(pts_str)
            if self.txt_cat_code: self.txt_cat_code.Text = _clean_str(_get_val("code"))
        finally:
            self._updating_catalog_detail = False

    def on_catalog_detail_changed(self, sender, args):
        """Đồng bộ khi người dùng sửa đổi chi tiết ở các ô nhập bên dưới bảng catalog."""
        if not self.dg_catalog or self._updating_catalog_detail:
            return
        sel_idx = self.dg_catalog.SelectedIndex
        item = self.dg_catalog.SelectedItem
        items = self._extract_grid_items(self.dg_catalog, self.system_config.get("catalog_items", []))
        if 0 <= sel_idx < len(items):
            cur = items[sel_idx]
            g = _clean_str(self.txt_cat_group.Text if self.txt_cat_group else "")
            cat = _clean_str(self.cb_cat_category.Text or self.cb_cat_category.SelectedItem if self.cb_cat_category else "")
            dn = _clean_str(self.txt_cat_dn.Text if self.txt_cat_dn else "")
            dn2 = _clean_str(self.txt_cat_dn2.Text if self.txt_cat_dn2 else "")
            ang = _clean_str(self.txt_cat_angle.Text if self.txt_cat_angle else "")
            nm = _clean_str(self.txt_cat_name.Text if self.txt_cat_name else "")
            br = _clean_str(self.txt_cat_brand.Text if self.txt_cat_brand else "")
            un = _clean_str(self.txt_cat_unit.Text if self.txt_cat_unit else "")
            mat = _clean_str(self.txt_cat_material.Text if self.txt_cat_material else "")
            pt_str = _clean_str(self.txt_cat_pipe_types.Text if self.txt_cat_pipe_types else "")
            pts = [x.strip() for x in pt_str.split(",") if x.strip()]
            cd = _clean_str(self.txt_cat_code.Text if self.txt_cat_code else "")

            cur.update({
                "group": g, "category": cat, "dn": dn, "dn2": dn2,
                "angle": ang, "name": nm, "brand": br, "unit": un,
                "material": mat, "pipe_types": pts, "code": cd
            })
            if hasattr(item, "Row"):
                cols = [getattr(c, "ColumnName", str(c)) for c in item.Row.Table.Columns]
                for k, v in [("group", g), ("category", cat), ("dn", dn), ("dn2", dn2),
                             ("angle", ang), ("name", nm), ("brand", br), ("unit", un), ("code", cd)]:
                    if k in cols:
                        item[k] = v
                if "__row_id__" in cols:
                    rid = text_type(item["__row_id__"])
                    if rid in _ROW_PAYLOAD_REGISTRY:
                        _ROW_PAYLOAD_REGISTRY[rid].update(cur)
            self.system_config["catalog_items"] = items

