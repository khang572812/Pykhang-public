# -*- coding: utf-8 -*-
"""Approved duct configuration editor; no model writes or settings I/O."""
from __future__ import unicode_literals
import copy
import math
import os
import re
import duct_type_rules
import duct_type_revit

text_type = type(u"")


def interval(text):
    """Parse the visible W condition into explicit millimetre bounds."""
    text = text.strip().replace(u"≤", "<=").replace(u"≥", ">=").upper()
    number = r"([0-9]+(?:\.[0-9]+)?)"
    pair = re.match(r"^" + number + r"\s*(<=|<)\s*W\s*(<=|<)\s*" + number + r"$", text)
    if pair:
        lo, lop, hop, hi = pair.groups()
        lo, hi = float(lo), float(hi)
        if lo >= hi:
            raise ValueError(u"Cận dưới phải nhỏ hơn cận trên: " + text)
        return dict(min_mm=lo, min_op=">=" if lop == "<=" else ">", max_mm=hi, max_op=hop)
    single = re.match(r"^W\s*(<=|<|>=|>)\s*" + number + r"$", text)
    if single:
        op, value = single.groups()
        return dict(min_mm=float(value) if op.startswith(">") else None,
                    min_op=op if op.startswith(">") else "",
                    max_mm=float(value) if op.startswith("<") else None,
                    max_op=op if op.startswith("<") else "")
    raise ValueError(u"Điều kiện W không hợp lệ: " + text)


def positive(value, caption, optional=False):
    if optional and not text_type(value).strip():
        return None
    try:
        result = float(text_type(value).replace(",", "."))
        if math.isnan(result) or math.isinf(result) or result <= 0:
            raise ValueError()
        return result
    except (ValueError, TypeError):
        raise ValueError(caption + u" phải là số lớn hơn 0.")


def defaults():
    ordinary = [("W < 600", .58, "Nẹp C"), ("600 <= W <= 760", .58, "Nẹp TDC"),
                ("760 < W <= 1370", .75, "Nẹp TDC"), ("1370 < W <= 1600", .95, "Nẹp TDC"),
                ("1600 < W <= 1800", .95, "Bích V30"), ("1800 < W <= 2130", .95, "Bích V40"),
                ("W > 2130", 1.15, "Bích V40")]
    normal = [dict(source_label=w, thickness_mm=t, joint_type=j, **interval(w)) for w, t, j in ordinary]
    fire = []
    for ei, joint in [("EI30, EI45, EI60", "Bích TDC"), ("EI120", "Bích TDF55")]:
        for w, thickness in [("W < 600", .75), ("600 <= W < 1000", None),
                             ("1000 <= W < 1250", .95), ("W >= 1250", 1.15)]:
            fire.append(dict(source_label=w, thickness_mm=thickness, joint_type=joint,
                             ei_label=ei, **interval(w)))
    return dict(ordinary=normal, fire=fire, wrapping_rules=[], default_insulation_type="")


class DuctConfigEditor(object):
    def __init__(self, window):
        import clr
        clr.AddReference("System.Data.Common")
        clr.AddReference("System.Data")
        from System.Windows.Markup import XamlReader
        from System.Windows import LogicalTreeHelper, Visibility, Thickness
        from System.Windows.Controls import TabControl, StackPanel, TextBlock, TextBox
        from System.Windows.Data import Binding
        from System.Windows.Controls import DataGridTextColumn
        self.window = window
        self.Visibility = Visibility
        from pyrevit import revit
        self.type_catalog = duct_type_revit.catalog(revit.doc)
        self.type_choices = {u'<Chưa chọn>': {}}
        for entry in self.type_catalog:
            label = entry['duct_type_name']
            if label in self.type_choices:
                label += u' [' + entry['duct_type_unique_id'][-8:] + u']'
            self.type_choices[label] = entry
        import codecs
        with codecs.open(os.path.join(os.path.dirname(__file__), "DuctConfig.xaml"), "r", "utf-8") as stream:
            self.view = XamlReader.Parse(stream.read())
        self.find = self.view.FindName
        for name in ("ordinary", "fire"):
            self.find(name).Style = window.FindResource("DarkDataGrid")
        local = window.dg_metal
        while not isinstance(local, TabControl):
            local = LogicalTreeHelper.GetParent(local)
        old_items = list(local.Items)
        support = old_items[2].Content
        old_items[2].Content = None
        self.find("supportHost").Content = support
        # Legacy length/joint controls stay referenced by the old editor for
        # compatibility, but are no longer reparented into the visible duct tab.
        outer = LogicalTreeHelper.GetParent(local)
        # The current local TabControl is the direct content of the duct TabItem.
        while not hasattr(outer, "Header"):
            outer = LogicalTreeHelper.GetParent(outer)
        outer.Content = self.view
        for index in (1, 2, 3, 4, 6):
            window.dg_supports.Columns[index].Visibility = Visibility.Collapsed
        spacing = DataGridTextColumn()
        spacing.Header = u"Khoảng cách giá đỡ (mm)"
        spacing.Binding = Binding("C9")
        window.dg_supports.Columns.Insert(8, spacing)
        for name in ("sheet_mm", "batten_text", "reinforcement_text", "steel_c_text", "steel_u_text"):
            control = window._find_duct_control("support_bands", name)
            if control is not None:
                control.Parent.Visibility = Visibility.Collapsed
                parent = control.Parent
                from System.Windows.Controls import Grid
                from System.Windows import GridLength
                if isinstance(parent.Parent, Grid):
                    parent.Parent.ColumnDefinitions[Grid.GetColumn(parent)].Width = GridLength(0)
        label = TextBlock(Text=u"Khoảng cách giá đỡ ngang (mm)")
        self.spacing = TextBox(Margin=Thickness(0, 4, 0, 8))
        target = window.cb_support_band_family.Parent.Parent
        target.Children.Add(label)
        target.Children.Add(self.spacing)
        self.support_index = window.selected_table_row.get("support_bands", 0)
        self.spacing.TextChanged += self._spacing_changed
        window.dg_supports.SelectionChanged += self._support_selected
        self.wrap_types = [name for name, element_id in window.duct_insul_types]
        legacy_card = window.cb_duct_insul.Parent
        from System.Windows.Controls import Border
        while legacy_card is not None and not isinstance(legacy_card, Border):
            legacy_card = LogicalTreeHelper.GetParent(legacy_card)
        if legacy_card is not None:
            legacy_card.Visibility = Visibility.Collapsed
        self.find("addWrap").Click += self.on_add_wrap
        self.find("copyWrap").Click += self.copy_wrap
        self.find("removeWrap").Click += self.remove_wrap
        for name, key in (('Ordinary', 'ordinary'), ('Fire', 'fire')):
            self.find('add' + name).Click += self._row_handler(key, False)
            self.find('remove' + name).Click += self._row_handler(key, True)
        from joint_config_editor import JointConfigEditor
        self.joints = JointConfigEditor(window, self.find('jointMatrixHost'))
        from duct_order_config import OrderConfigEditor
        self.order = OrderConfigEditor(window, self.find)
        self.load(window.loaded_raw_cfg)

    def _type_label(self, entry):
        if not duct_type_rules.has_type(entry):
            return u'<Chưa chọn>'
        for label, candidate in list(self.type_choices.items()):
            if duct_type_rules.type_matches(entry, candidate.get('duct_type_unique_id', ''), candidate.get('duct_type_name', '')):
                return label
        label = u'<Không tìm thấy: {}>'.format(entry.get('duct_type_name') or entry.get('duct_type_unique_id'))
        self.type_choices[label] = dict((key, entry.get(key, '')) for key in duct_type_rules.TYPE_KEYS)
        return label

    def _row_handler(self, key, remove):
        def handler(sender, args):
            grid = self.find(key)
            table = self.tables[key]
            if remove:
                if grid.SelectedItem is not None and hasattr(grid.SelectedItem, 'Row'):
                    table.Rows.Remove(grid.SelectedItem.Row)
            else:
                row = table.NewRow()
                for column in table.Columns:
                    row[column.ColumnName] = ''
                row['duct_type_choice'] = u'<Chưa chọn>'
                table.Rows.Add(row)
            self._refresh_wrap_rows(None, None)
        return handler

    def _refresh_wrap_rows(self, sender, args):
        if not hasattr(self, "wrap_table") or getattr(self, "refreshing_wrap", False):
            return
        self.refreshing_wrap = True
        try:
            for row in self.wrap_table.Rows:
                if text_type(row["kind_choice"]) != u"Bọc cách nhiệt chống cháy":
                    if text_type(row["ei"]):
                        row["ei"] = ""
                    continue
                selected = self.type_choices.get(text_type(row["duct_type_choice"]), {})
                exact_ei = self._wrap_ei(selected) if selected else ""
                if exact_ei and text_type(row["ei"]) != exact_ei:
                    row["ei"] = exact_ei
        finally:
            self.refreshing_wrap = False

    def _support_selected(self, sender, args):
        self.support_index = self.window.selected_table_row.get("support_bands", 0)
        bands = self.window.duct_tables.get("support_bands", [])
        value = bands[self.support_index].get("spacing_h_mm") if self.support_index < len(bands) else None
        self.loading_spacing = True
        self.spacing.Text = "" if value is None else text_type(value)
        self.loading_spacing = False

    def _spacing_changed(self, sender, args):
        if getattr(self, "loading_spacing", False):
            return
        bands = self.window.duct_tables.get("support_bands", [])
        if self.support_index < len(bands):
            bands[self.support_index]["spacing_h_mm"] = self.spacing.Text
            self.window._table_user_modified["support_bands"] = True
            item = self.window.dg_supports.SelectedItem
            if item is not None and hasattr(item, "Row"):
                item.Row["C9"] = self.spacing.Text

    def load(self, cfg):
        from System.Data import DataTable
        from System import String
        from System.Windows.Controls import DataGridTextColumn, DataGridComboBoxColumn, DataGridLength, DataGridLengthUnitType
        from System.Windows.Data import Binding, BindingMode, UpdateSourceTrigger
        duct = cfg.get("quantity_setup", {}).get("duct", {}) if isinstance(cfg.get("quantity_setup"), dict) else {}
        stored = duct.get("fabrication_rules") if isinstance(duct, dict) else None
        self.raw = copy.deepcopy(stored) if isinstance(stored, dict) else defaults()
        # Preserve saved geometry/conditions; the new convention narrows TDF55 to EI120.
        for entry in self.raw.get('fire', []):
            if 'TDF55' in text_type(entry.get('joint_type') or '').upper():
                entry['ei_label'] = 'EI120'
        for key in ('ordinary', 'fire'):
            for entry in self.raw.get(key, []):
                self._type_label(entry)
        for entry in self.raw.get('wrapping_rules', []):
            self._type_label(entry)
        self.joints.load(self.raw.get('connection_matrix'))
        self.order.load(self.raw.get('order_rules'))
        self.tables = {}
        for key in ("ordinary", "fire"):
            grid = self.find(key)
            grid.Columns.Clear()
            table = DataTable(key)
            table.Columns.Add('_source_index', String)
            fields = [("ei_label", "Cấp EI")] if key == "fire" else []
            fields += [("source_label", "Kích thước W"), ("thickness_mm", "Tôn (mm)"), ("joint_type", "Mối nối")]
            for name, caption in fields:
                table.Columns.Add(name, String)
                col = DataGridTextColumn()
                col.Header = caption
                col.Binding = Binding(name)
                grid.Columns.Add(col)
            table.Columns.Add('duct_type_choice', String)
            col = DataGridComboBoxColumn()
            col.Header = u'Loại ống gió (Duct Type)'
            col.Width = DataGridLength(1, DataGridLengthUnitType.Star)
            col.MinWidth = 150
            from System.Collections.ObjectModel import ObservableCollection
            col.ItemsSource = ObservableCollection[String](sorted(self.type_choices))
            binding = Binding('duct_type_choice')
            binding.Mode = BindingMode.TwoWay
            binding.UpdateSourceTrigger = UpdateSourceTrigger.PropertyChanged
            col.SelectedItemBinding = binding
            grid.Columns.Add(col)
            for index, entry in enumerate(self.raw.get(key, [])):
                row = table.NewRow()
                row['_source_index'] = text_type(index)
                row['duct_type_choice'] = self._type_label(entry)
                for name, caption in fields:
                    value = entry.get(name)
                    row[name] = "" if value is None else text_type(value)
                table.Rows.Add(row)
            grid.ItemsSource = table.DefaultView
            self.tables[key] = table
            table.ColumnChanged += self._refresh_wrap_rows
        self.wrap_table = DataTable("wrapping_rules")
        for name in ("_source_index", "kind_choice", "duct_type_choice", "material", "ei", "thickness_mm", "system_filter"):
            self.wrap_table.Columns.Add(name, String)
        grid = self.find("wrappingGrid")
        grid.Style = self.window.FindResource("DarkDataGrid")
        grid.Columns.Clear()
        from System.Collections.ObjectModel import ObservableCollection
        choices = {
            "kind_choice": [u"Bọc ống gió thường", u"Bọc cách nhiệt chống cháy"],
            "duct_type_choice": [u"<Theo nhóm Type trong quy cách>"] + [label for label in sorted(self.type_choices) if label != u"<Chưa chọn>"],
        }
        for name, caption, width in (("kind_choice", u"Kiểu bọc", 170),
                                     ("duct_type_choice", u"Duct Type áp dụng", 185),
                                     ("material", u"Vật liệu / Insulation Type", 195),
                                     ("ei", u"EI", 80),
                                     ("thickness_mm", u"Dày mỗi lớp (mm)", 128),
                                     ("system_filter", u"Lọc hệ thống", 165)):
            if name in choices:
                col = DataGridComboBoxColumn()
                col.ItemsSource = ObservableCollection[String](choices[name])
                binding = Binding(name)
                binding.Mode = BindingMode.TwoWay
                binding.UpdateSourceTrigger = UpdateSourceTrigger.PropertyChanged
                col.SelectedItemBinding = binding
            else:
                col = DataGridTextColumn()
                col.Binding = Binding(name)
            col.Header = caption
            col.Width = DataGridLength(width)
            grid.Columns.Add(col)
        for index, entry in enumerate(self.raw.get("wrapping_rules", [])):
            self.add_wrap(entry, index)
        grid.ItemsSource = self.wrap_table.DefaultView
        self.wrap_table.ColumnChanged += self._refresh_wrap_rows
        self._refresh_wrap_rows(None, None)
        self._support_selected(None, None)

    def add_wrap(self, saved, source_index=None):
        row = self.wrap_table.NewRow()
        row["_source_index"] = "" if source_index is None else text_type(source_index)
        row["kind_choice"] = u"Bọc cách nhiệt chống cháy" if saved.get("kind") == "fire" else u"Bọc ống gió thường"
        row["duct_type_choice"] = self._type_label(saved) if duct_type_rules.has_type(saved) else u"<Theo nhóm Type trong quy cách>"
        for field in ("material", "ei", "thickness_mm", "system_filter"):
            value = saved.get(field)
            row[field] = "" if value is None else text_type(value)
        self.wrap_table.Rows.Add(row)

    def on_add_wrap(self, sender, args):
        self.add_wrap({})
        grid = self.find("wrappingGrid")
        grid.SelectedIndex = self.wrap_table.Rows.Count - 1
        grid.ScrollIntoView(grid.SelectedItem)

    def copy_wrap(self, sender, args):
        selected = self.find("wrappingGrid").SelectedItem
        if selected is None:
            return
        row = self.wrap_table.NewRow()
        for field in ("kind_choice", "duct_type_choice", "material", "ei", "thickness_mm", "system_filter"):
            row[field] = selected.Row[field]
        row["_source_index"] = ""
        self.wrap_table.Rows.Add(row)
        self.find("wrappingGrid").SelectedIndex = self.wrap_table.Rows.Count - 1

    def remove_wrap(self, sender, args):
        selected = self.find("wrappingGrid").SelectedItem
        if selected is not None:
            self.wrap_table.Rows.Remove(selected.Row)

    def _wrap_mode(self, selected):
        modes = set()
        table = getattr(self, 'tables', {}).get('fire')
        if table is not None:
            for row in table.Rows:
                entry = self.type_choices.get(text_type(row['duct_type_choice']), {})
                if entry and entry == selected:
                    joint = text_type(row['joint_type']).upper()
                    if 'TDF55' in joint:
                        modes.add('TDF55')
                    elif 'TDC' in joint:
                        modes.add('TDC')
        if len(modes) > 1:
            return 'AMBIGUOUS'
        return next(iter(modes)) if modes else ''

    def _wrap_ei(self, selected):
        levels = set()
        table = getattr(self, 'tables', {}).get('fire')
        if table is not None:
            for row in table.Rows:
                entry = self.type_choices.get(text_type(row['duct_type_choice']), {})
                if entry and entry == selected:
                    if 'TDF55' in text_type(row['joint_type']).upper():
                        levels.add('EI120')
                    else:
                        levels.update(re.findall(r'EI\d+', text_type(row['ei_label']).upper()))
        return next(iter(levels)) if len(levels) == 1 else ''

    def collect(self, cfg):
        from System.Windows.Controls import DataGridEditingUnit
        result = copy.deepcopy(self.raw)
        result['connection_matrix'] = self.joints.collect()
        result['order_rules'] = self.order.collect()
        for key, table in self.tables.items():
            grid = self.find(key)
            if not grid.CommitEdit(DataGridEditingUnit.Cell, True) or not grid.CommitEdit(DataGridEditingUnit.Row, True):
                raise ValueError(u"Hãy hoàn tất ô quy cách đang nhập.")
            result[key] = []
            for index, row in enumerate(table.Rows):
                source_index = text_type(row['_source_index'])
                entry = copy.deepcopy(self.raw[key][int(source_index)]) if source_index else {}
                if (not any(text_type(row[name]).strip() for name in ('source_label', 'joint_type', 'thickness_mm'))
                        and text_type(row['duct_type_choice']) in ('', u'<Chưa chọn>')):
                    continue
                chosen = self.type_choices.get(text_type(row['duct_type_choice']), {})
                for field in duct_type_rules.TYPE_KEYS:
                    entry.pop(field, None)
                entry.update(chosen)
                for name in ("source_label", "joint_type"):
                    entry[name] = text_type(row[name]).strip()
                entry.update(interval(entry["source_label"]))
                entry["thickness_mm"] = positive(row["thickness_mm"], u"Độ dày tôn", optional=True)
                if key == "fire":
                    ei = text_type(row["ei_label"]).strip()
                    if not re.match(r"^EI(?:30|45|60|90|120)(?:\s*,\s*EI(?:30|45|60|90|120))*$", ei):
                        raise ValueError(u"Cấp EI không hợp lệ: " + ei)
                    entry["ei_label"] = ei
                    if 'TDF55' in entry['joint_type'].upper():
                        entry['ei_label'] = 'EI120'
                    elif 'TDC' in entry['joint_type'].upper() and any(token not in ('EI30', 'EI45', 'EI60') for token in re.findall(r'EI\d+', ei)):
                        raise ValueError(u'Square TDC chỉ dùng EI30, EI45 hoặc EI60.')
                result[key].append(entry)
        result["default_insulation_type"] = self.raw.get("default_insulation_type") or cfg.get("duct_insul_type") or ""
        result["wrapping_rules"] = []
        result['type_classification_enabled'] = True
        wrap_grid = self.find("wrappingGrid")
        if not wrap_grid.CommitEdit(DataGridEditingUnit.Cell, True) or not wrap_grid.CommitEdit(DataGridEditingUnit.Row, True):
            raise ValueError(u"Hãy hoàn tất ô quy tắc bọc đang nhập.")
        for row in self.wrap_table.Rows:
            source_index = text_type(row["_source_index"])
            raw = self.raw["wrapping_rules"][int(source_index)] if source_index else {}
            entry = copy.deepcopy(raw)
            fire = text_type(row["kind_choice"]) == u"Bọc cách nhiệt chống cháy"
            chosen = self.type_choices.get(text_type(row["duct_type_choice"]), {})
            if (not any(text_type(row[field]).strip() for field in ("material", "ei", "thickness_mm", "system_filter"))
                    and not chosen and not source_index):
                continue
            if chosen:
                expected_group = 'fire' if fire else 'ordinary'
                if not any(duct_type_rules.type_matches(band, chosen.get('duct_type_unique_id', ''), chosen.get('duct_type_name', ''))
                           for band in result.get(expected_group, [])):
                    raise ValueError(u'Duct Type của dòng bọc chưa gán trong đúng nhóm quy cách: ' + chosen.get('duct_type_name', ''))
            for field in duct_type_rules.TYPE_KEYS:
                entry.pop(field, None)
            entry.update(chosen)
            entry.update(kind="fire" if fire else "ordinary", material=text_type(row["material"]).strip(),
                         system_filter=text_type(row["system_filter"]).strip(),
                         thickness_mm=positive(row["thickness_mm"], u"Độ dày lớp bọc", optional=True))
            if fire:
                entry["ei"] = text_type(row["ei"]).strip()
                mode = self._wrap_mode(chosen) if chosen else ''
                exact_ei = self._wrap_ei(chosen) if chosen else ''
                if exact_ei:
                    entry['ei'] = exact_ei
                if entry['ei'] not in ('EI30', 'EI45', 'EI60', 'EI90', 'EI120'):
                    raise ValueError(u'Cấp EI của dòng bọc chống cháy không hợp lệ: ' + entry['ei'])
                if mode == 'TDC' and entry['ei'] not in ('EI30', 'EI45', 'EI60'):
                    raise ValueError(u'Square TDC chỉ dùng EI30, EI45 hoặc EI60.')
                entry["layers"] = 2 if entry["ei"] in ("EI90", "EI120") else 1
            else:
                entry.pop("ei", None)
                entry.pop("layers", None)
            if entry["material"] and entry["thickness_mm"] is None:
                raise ValueError(u"Hãy nhập độ dày cho vật liệu bọc đã chọn.")
            result["wrapping_rules"].append(entry)
        duct = cfg.setdefault("quantity_setup", {}).setdefault("duct", {})
        if not isinstance(duct, dict):
            raise ValueError(u"Dữ liệu ống gió cũ không hợp lệ; cần kiểm tra trước khi lưu.")
        for band in duct.get("support_bands", []):
            if isinstance(band, dict):
                band["spacing_h_mm"] = positive(band.get("spacing_h_mm", "") or "", u"Khoảng cách giá đỡ", optional=True)
        duct["fabrication_rules"] = result
        cfg["duct_insul_type"] = result["default_insulation_type"]
        return cfg
