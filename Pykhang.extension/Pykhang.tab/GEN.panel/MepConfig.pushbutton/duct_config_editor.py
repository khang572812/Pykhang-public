# -*- coding: utf-8 -*-
"""Approved duct configuration editor; no model writes or settings I/O."""
from __future__ import unicode_literals
import copy
import math
import os
import re
import duct_joint_rules
import duct_spec_groups as spec_groups
import duct_type_rules
import duct_type_revit
from duct_band_text import interval, positive  # noqa: F401 (shared with mep_setting_excel)

text_type = type(u"")
KIND_CHOICES = [spec_groups.KIND_LABELS["ordinary"], spec_groups.KIND_LABELS["fire"]]
UNASSIGNED = u"<Chưa gán>"
DEFAULT_JOINTS = (u"Nẹp C", u"Nẹp TDC", u"Bích TDC", u"Bích TDF55", u"Bích V30", u"Bích V40")
SHAPE_LABELS = {"rect": u"Chữ nhật", "round": u"Tròn", "oval": u"Oval"}
ROW_FIELDS = ("ei_label", "source_label", "thickness_mm", "joint_type")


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
    # Untyped rows become the two starting groups "Ống thường" and "Ống chống cháy".
    return spec_groups.migrate(dict(ordinary=normal, fire=fire, wrapping_rules=[], default_insulation_type=""))


ALL_SYSTEMS = u"<Tất cả hệ>"


def _system_filter(value):
    value = text_type(value or u"").strip()
    return u"" if value == ALL_SYSTEMS else value


class DuctConfigEditor(object):
    # (panel name in DuctConfig.xaml, step title) in setup order; the window
    # inserts its own "Giá đỡ" step before "Xuất đơn".
    PANELS = (
        ("panelDuctSpec", u"Quy cách gia công"),
        ("panelDuctJoint", u"Ma trận nối"),
        ("panelDuctWrap", u"Bọc / bọc EI"),
        ("panelDuctOrder", u"Xuất đơn"),
    )

    def __init__(self, window):
        import clr
        clr.AddReference("System.Data.Common")
        clr.AddReference("System.Data")
        from System.Windows.Markup import XamlReader
        from System.Windows import Visibility
        self.window = window
        self.Visibility = Visibility
        target_doc = getattr(window, "doc", None)
        if target_doc is None:
            from pyrevit import revit
            target_doc = revit.doc
        self.type_catalog = duct_type_revit.catalog(target_doc)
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
        for name in ("specGroups", "specRows", "specTypes"):
            self.find(name).Style = window.FindResource("DarkDataGrid")
        # Detach each panel so the window can host it as a step; FindName keeps
        # working because the names stay registered on the parsed root.
        self.panels = []
        for name, title in self.PANELS:
            panel = self.find(name)
            self.view.Children.Remove(panel)
            self.panels.append((name, title, panel))
        # Support step lives in MepConfig.xaml; only the spacing box is wired here.
        self.spacing = window.FindName("txtDuctSupportSpacing")
        self.support_index = window.selected_table_row.get("support_bands", 0)
        self.spacing.TextChanged += self._spacing_changed
        window.dg_supports.SelectionChanged += self._support_selected
        self.find("addWrap").Click += self.on_add_wrap
        self.find("copyWrap").Click += self.copy_wrap
        self.find("removeWrap").Click += self.remove_wrap
        from System.Collections.ObjectModel import ObservableCollection
        from System import String
        self.joint_choices = ObservableCollection[String]()
        self.find("addSpecGroup").Click += self.add_group
        self.find("copySpecGroup").Click += self.copy_group
        self.find("removeSpecGroup").Click += self.remove_group
        self.find("addSpecRow").Click += self.add_spec_row
        self.find("removeSpecRow").Click += self.remove_spec_row
        self.find("specGroups").SelectionChanged += self._show_group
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

    # ------------------------------------------------------------------ spec groups
    def _selected_group_id(self):
        item = self.find("specGroups").SelectedItem
        return text_type(item.Row["id"]) if item is not None and hasattr(item, "Row") else u""

    def _group_kind(self, group_id):
        for row in self.groups_table.Rows:
            if text_type(row["id"]) == group_id:
                return "fire" if text_type(row["kind_choice"]) == spec_groups.KIND_LABELS["fire"] else "ordinary"
        return ""

    def _commit_spec_grids(self):
        from System.Windows.Controls import DataGridEditingUnit
        for name in ("specGroups", "specRows", "specTypes"):
            grid = self.find(name)
            if not grid.CommitEdit(DataGridEditingUnit.Cell, True) or not grid.CommitEdit(DataGridEditingUnit.Row, True):
                raise ValueError(u"Hãy hoàn tất ô đang nhập ở bước Quy cách gia công.")

    def _next_group_id(self):
        used = set(text_type(row["id"]) for row in self.groups_table.Rows)
        number = 1
        while "g{}".format(number) in used:
            number += 1
        return "g{}".format(number)

    def _sync_group_choices(self, *args):
        """Choices of the Duct Type → group column follow the group list (names may change)."""
        if getattr(self, "_syncing_groups", False):
            return
        self._syncing_groups = True
        try:
            table = self.group_choices
            table.Rows.Clear()
            table.Rows.Add(u"", UNASSIGNED)
            table.Rows.Add(spec_groups.NONE, spec_groups.label({}, spec_groups.NONE))
            for row in self.groups_table.Rows:
                table.Rows.Add(text_type(row["id"]), text_type(row["name"]).strip() or u"(chưa đặt tên)")
        finally:
            self._syncing_groups = False

    def _show_group(self, sender, args):
        if not hasattr(self, "rows_view"):
            return  # Selection events fired while the grids are still being built.
        group_id = self._selected_group_id()
        kind = self._group_kind(group_id)
        self.rows_view.RowFilter = "group = '{}'".format(group_id.replace("'", "''"))
        self.ei_column.Visibility = self.Visibility.Visible if kind == "fire" else self.Visibility.Collapsed
        title = self.find("specGroupTitle")
        if not group_id:
            title.Text = u"Chọn một nhóm bên trái để xem các dải W."
            return
        name = u""
        for row in self.groups_table.Rows:
            if text_type(row["id"]) == group_id:
                name = text_type(row["name"])
        title.Text = u"Dải W của nhóm: {} ({})".format(name, spec_groups.KIND_LABELS.get(kind, u""))

    def _groups_changed(self, sender, args):
        self._sync_group_choices()
        self._show_group(None, None)
        self._refresh_wrap_rows(None, None)

    def add_group(self, sender, args):
        self._commit_spec_grids()
        group_id = self._next_group_id()
        self.groups_table.Rows.Add(group_id, u"Nhóm mới {}".format(group_id[1:]), KIND_CHOICES[0])
        self._select_group(group_id)

    def copy_group(self, sender, args):
        self._commit_spec_grids()
        source = self._selected_group_id()
        if not source:
            return
        group_id = self._next_group_id()
        for row in list(self.groups_table.Rows):
            if text_type(row["id"]) == source:
                self.groups_table.Rows.Add(group_id, text_type(row["name"]) + u" (bản sao)", row["kind_choice"])
        for row in list(self.rows_table.Rows):
            if text_type(row["group"]) == source:
                duplicate = self.rows_table.NewRow()
                duplicate.ItemArray = row.ItemArray
                duplicate["group"] = group_id
                self.rows_table.Rows.Add(duplicate)
        self._select_group(group_id)

    def remove_group(self, sender, args):
        self._commit_spec_grids()
        group_id = self._selected_group_id()
        if not group_id:
            return
        types = [text_type(r["label"]) for r in self.types_table.Rows if text_type(r["group"]) == group_id]
        if types and not self.window._confirm(
                u"Nhóm đang gán cho {} Duct Type ({}). Xóa nhóm thì các Type này thành 'Chưa gán'. Tiếp tục?".format(
                    len(types), u", ".join(types[:5]))):
            return
        for row in list(self.rows_table.Rows):
            if text_type(row["group"]) == group_id:
                self.rows_table.Rows.Remove(row)
        for row in self.types_table.Rows:
            if text_type(row["group"]) == group_id:
                row["group"] = u""
        for row in list(self.groups_table.Rows):
            if text_type(row["id"]) == group_id:
                self.groups_table.Rows.Remove(row)
        self.find("specGroups").SelectedIndex = 0 if self.groups_table.Rows.Count else -1
        self._groups_changed(None, None)

    def _select_group(self, group_id):
        grid = self.find("specGroups")
        for index, item in enumerate(self.groups_table.DefaultView):
            if text_type(item.Row["id"]) == group_id:
                grid.SelectedIndex = index
                grid.ScrollIntoView(grid.SelectedItem)
        self._show_group(None, None)

    def add_spec_row(self, sender, args):
        self._commit_spec_grids()
        group_id = self._selected_group_id()
        if not group_id:
            self.window._alert(u"Chọn nhóm quy cách trước khi thêm dải.")
            return
        row = self.rows_table.NewRow()
        for column in self.rows_table.Columns:
            row[column.ColumnName] = u""
        row["group"] = group_id
        self.rows_table.Rows.Add(row)

    def remove_spec_row(self, sender, args):
        item = self.find("specRows").SelectedItem
        if item is not None and hasattr(item, "Row"):
            self.rows_table.Rows.Remove(item.Row)

    def refresh_joint_choices(self):
        """Known joint texts, every text already used and every code of the joint matrix."""
        values = list(DEFAULT_JOINTS)
        rows = getattr(self, "rows_table", None)
        for row in (rows.Rows if rows is not None else []):
            value = text_type(row["joint_type"]).strip()
            if value and value not in values:
                values.append(value)
        known = set(duct_joint_rules.code(value) for value in values)
        mappings = getattr(self.joints, "tables", {}).get("mappings")
        for row in (mappings.Rows if mappings is not None else []):
            code = duct_joint_rules.code(text_type(row["code"]))
            if code and code not in known:
                values.append(code)
                known.add(code)
        if list(self.joint_choices) != values:
            self.joint_choices.Clear()
            for value in values:
                self.joint_choices.Add(value)

    def _type_group_rows(self, selected):
        """Band rows of the fire group a Duct Type entry is assigned to in the editor."""
        if not hasattr(self, "types_table"):
            return []
        uid, name = selected.get("duct_type_unique_id", ""), selected.get("duct_type_name", "")
        group_id = u""
        for row in self.types_table.Rows:
            if duct_type_rules.type_matches(dict(duct_type_unique_id=text_type(row["uid"]),
                                                 duct_type_name=text_type(row["type_name"])), uid, name):
                group_id = text_type(row["group"])
        if not group_id or self._group_kind(group_id) != "fire":
            return []
        return [row for row in self.rows_table.Rows if text_type(row["group"]) == group_id]

    def _load_spec(self):
        from System import String
        from System.Collections.ObjectModel import ObservableCollection
        from System.Data import DataTable
        from System.Windows.Controls import (DataGridTextColumn, DataGridComboBoxColumn, DataGridLength,
                                             DataGridLengthUnitType)
        from System.Windows.Data import Binding, BindingMode, UpdateSourceTrigger

        def width_of(width):
            return DataGridLength(1, DataGridLengthUnitType.Star) if width is None else DataGridLength(width)

        def text_column(field, caption, width=None, read_only=False):
            column = DataGridTextColumn()
            column.Header = caption
            column.Binding = Binding(field)
            column.IsReadOnly = read_only
            column.Width = width_of(width)
            return column

        def two_way(field):
            binding = Binding(field)
            binding.Mode = BindingMode.TwoWay
            binding.UpdateSourceTrigger = UpdateSourceTrigger.PropertyChanged
            return binding

        def combo_column(field, caption, items, width=None):
            column = DataGridComboBoxColumn()
            column.Header = caption
            column.ItemsSource = items
            column.SelectedItemBinding = two_way(field)
            column.Width = width_of(width)
            return column

        # Groups
        self.groups_table = DataTable("spec_groups")
        for name in ("id", "name", "kind_choice"):
            self.groups_table.Columns.Add(name, String)
        for group in spec_groups.groups(self.raw):
            self.groups_table.Rows.Add(group["id"], group.get("name") or u"",
                                       spec_groups.KIND_LABELS.get(group.get("kind"), KIND_CHOICES[0]))
        grid = self.find("specGroups")
        grid.Columns.Clear()
        grid.Columns.Add(text_column("name", u"Tên nhóm"))
        grid.Columns.Add(combo_column("kind_choice", u"Loại", ObservableCollection[String](KIND_CHOICES), 110))
        grid.ItemsSource = self.groups_table.DefaultView

        # Band rows of every group; the grid shows the selected group only.
        self._row_store = []
        self.rows_table = DataTable("spec_rows")
        for name in ("_ref", "group") + ROW_FIELDS:
            self.rows_table.Columns.Add(name, String)
        for kind in spec_groups.KINDS:
            for entry in self.raw.get(kind, []):
                if not isinstance(entry, dict):
                    continue
                row = self.rows_table.NewRow()
                row["_ref"] = text_type(len(self._row_store))
                self._row_store.append(entry)
                row["group"] = text_type(entry.get("group") or u"")
                for field in ROW_FIELDS:
                    value = entry.get(field)
                    row[field] = u"" if value is None else text_type(value)
                self.rows_table.Rows.Add(row)
        self.refresh_joint_choices()
        grid = self.find("specRows")
        grid.Columns.Clear()
        self.ei_column = text_column("ei_label", u"Cấp EI", 150)
        grid.Columns.Add(self.ei_column)
        grid.Columns.Add(text_column("source_label", u"Kích thước W"))
        grid.Columns.Add(text_column("thickness_mm", u"Tôn (mm)", 90))
        grid.Columns.Add(combo_column("joint_type", u"Mối nối", self.joint_choices, 140))
        self.rows_view = self.rows_table.DefaultView
        grid.ItemsSource = self.rows_view

        # Duct Type → group
        self.group_choices = DataTable("group_choices")
        self.group_choices.Columns.Add("id", String)
        self.group_choices.Columns.Add("name", String)
        self._sync_group_choices()
        shapes = (getattr(self.window, "inventory", None) or {}).get("duct_type_shapes") or {}
        self.types_table = DataTable("duct_type_groups")
        for name in ("label", "uid", "type_name", "shape", "group", "joints"):
            self.types_table.Columns.Add(name, String)
        for label, entry in sorted(self.type_choices.items()):
            if not isinstance(entry, dict) or not entry.get("duct_type_name"):
                continue
            uid, type_name = entry.get("duct_type_unique_id", u""), entry.get("duct_type_name", u"")
            self.types_table.Rows.Add(label, uid, type_name, SHAPE_LABELS.get(shapes.get(uid), u""),
                                      spec_groups.group_of(self.raw, uid, type_name),
                                      u", ".join(spec_groups.type_joints(self.raw, uid, type_name)))
        grid = self.find("specTypes")
        grid.Columns.Clear()
        grid.Columns.Add(text_column("label", u"Duct Type", read_only=True))
        grid.Columns.Add(text_column("shape", u"Tiết diện", 100, read_only=True))
        group_column = DataGridComboBoxColumn()
        group_column.Header = u"Nhóm quy cách"
        group_column.ItemsSource = self.group_choices.DefaultView
        group_column.SelectedValuePath = "id"
        group_column.DisplayMemberPath = "name"
        group_column.SelectedValueBinding = two_way("group")
        group_column.Width = DataGridLength(240)
        grid.Columns.Add(group_column)
        # Optional: joints the Type is drawn for (e.g. "C"); a duct of another band only warns.
        grid.Columns.Add(text_column("joints", u"Mối nối của Type (trống = mọi mối nối)", 260))
        grid.ItemsSource = self.types_table.DefaultView

        self.groups_table.ColumnChanged += self._groups_changed
        self.groups_table.RowDeleted += self._groups_changed
        self.rows_table.ColumnChanged += self._refresh_wrap_rows
        self.types_table.ColumnChanged += self._refresh_wrap_rows
        self.find("specGroups").SelectedIndex = 0 if self.groups_table.Rows.Count else -1
        self._show_group(None, None)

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
        self.raw = spec_groups.migrate(copy.deepcopy(stored)) if isinstance(stored, dict) else defaults()
        # Preserve saved geometry/conditions; the new convention narrows TDF55 to EI120.
        for entry in self.raw.get('fire', []):
            if 'TDF55' in text_type(entry.get('joint_type') or '').upper():
                entry['ei_label'] = 'EI120'
        for entry in self.raw.get('wrapping_rules', []) + spec_groups.type_entries(self.raw):
            self._type_label(entry)
        self.joints.load(self.raw.get('connection_matrix'))
        self.order.load(self.raw.get('order_rules'))
        self._load_spec()
        self.wrap_table = DataTable("wrapping_rules")
        for name in ("_source_index", "kind_choice", "duct_type_choice", "material", "ei", "thickness_mm", "system_filter"):
            self.wrap_table.Columns.Add(name, String)
        grid = self.find("wrappingGrid")
        grid.Style = self.window.FindResource("DarkDataGrid")
        grid.Columns.Clear()
        from System.Collections.ObjectModel import ObservableCollection
        # System Type of the project (one per row, so SAD 25 mm / RAD 19 mm are two rows).
        # Values typed in older versions stay selectable and keep matching as before.
        system_names = [item["system_type_name"] for item in
                        (getattr(self.window, "inventory", None) or {}).get("mechanical_system_types") or []]
        legacy = [text_type(r.get("system_filter")).strip() for r in self.raw.get("wrapping_rules", [])
                  if text_type(r.get("system_filter") or "").strip()
                  and text_type(r.get("system_filter")).strip() not in system_names]
        choices = {
            "kind_choice": [u"Bọc ống gió thường", u"Bọc cách nhiệt chống cháy"],
            "duct_type_choice": [u"<Theo nhóm Type trong quy cách>"] + [label for label in sorted(self.type_choices) if label != u"<Chưa chọn>"],
            "system_filter": [ALL_SYSTEMS] + system_names + sorted(set(legacy)),
        }
        for name, caption, width in (("kind_choice", u"Kiểu bọc", 170),
                                     ("duct_type_choice", u"Duct Type áp dụng", 185),
                                     ("material", u"Vật liệu / Insulation Type", 195),
                                     ("ei", u"EI", 80),
                                     ("thickness_mm", u"Dày mỗi lớp (mm)", 128),
                                     ("system_filter", u"System Type áp dụng", 220)):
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
        if not text_type(row["system_filter"]).strip():
            row["system_filter"] = ALL_SYSTEMS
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
        for row in self._type_group_rows(selected):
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
        for row in self._type_group_rows(selected):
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
        self._commit_spec_grids()
        kinds, groups = {}, []
        for row in self.groups_table.Rows:
            group_id = text_type(row["id"])
            kind = "fire" if text_type(row["kind_choice"]) == spec_groups.KIND_LABELS["fire"] else "ordinary"
            kinds[group_id] = kind
            groups.append(dict(id=group_id, name=text_type(row["name"]).strip(), kind=kind))
        result["spec_groups"] = groups
        result["ordinary"], result["fire"] = [], []
        for row in self.rows_table.Rows:
            group_id = text_type(row["group"])
            if group_id not in kinds or not any(text_type(row[name]).strip() for name in ROW_FIELDS):
                continue
            kind = kinds[group_id]
            ref = text_type(row["_ref"])
            entry = copy.deepcopy(self._row_store[int(ref)]) if ref else {}
            for field in duct_type_rules.TYPE_KEYS:
                entry.pop(field, None)
            entry["group"] = group_id
            for name in ("source_label", "joint_type"):
                entry[name] = text_type(row[name]).strip()
            entry.update(interval(entry["source_label"]))
            entry["thickness_mm"] = positive(row["thickness_mm"], u"Độ dày tôn", optional=True)
            if kind == "fire":
                ei = text_type(row["ei_label"]).strip()
                if 'TDF55' in entry['joint_type'].upper():
                    ei = 'EI120'
                if not re.match(r"^EI(?:30|45|60|90|120)(?:\s*,\s*EI(?:30|45|60|90|120))*$", ei):
                    raise ValueError(u"Cấp EI không hợp lệ: " + ei)
                if 'TDC' in entry['joint_type'].upper() and any(
                        token not in ('EI30', 'EI45', 'EI60') for token in re.findall(r'EI\d+', ei)):
                    raise ValueError(u'Square TDC chỉ dùng EI30, EI45 hoặc EI60.')
                entry["ei_label"] = ei
            else:
                entry.pop("ei_label", None)
            result[kind].append(entry)
        result["duct_type_groups"] = []
        for row in self.types_table.Rows:
            group_id = text_type(row["group"]) if row["group"] is not None else u""
            if group_id and group_id != u"None":
                entry = dict(duct_type_unique_id=text_type(row["uid"]), duct_type_name=text_type(row["type_name"]),
                             group=group_id)
                joints = spec_groups.parse_joints(row["joints"] if row["joints"] is not None else u"")
                if joints:
                    entry["joints"] = joints
                result["duct_type_groups"].append(entry)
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
            if (not any(text_type(row[field]).strip() for field in ("material", "ei", "thickness_mm"))
                    and not chosen and not source_index):
                continue
            if chosen:
                group = spec_groups.find(result, spec_groups.group_of(
                    result, chosen.get('duct_type_unique_id', ''), chosen.get('duct_type_name', '')))
                if group is None or group.get('kind') != ('fire' if fire else 'ordinary'):
                    raise ValueError(u'Duct Type của dòng bọc chưa gán vào nhóm quy cách {}: {}'.format(
                        u'chống cháy' if fire else u'thường', chosen.get('duct_type_name', '')))
            for field in duct_type_rules.TYPE_KEYS:
                entry.pop(field, None)
            entry.update(chosen)
            entry.update(kind="fire" if fire else "ordinary", material=text_type(row["material"]).strip(),
                         system_filter=_system_filter(row["system_filter"]),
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
