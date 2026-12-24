# -*- coding: utf-8 -*-
"""Step "Phân loại hệ": every Mechanical / Piping System Type of the project gets a system."""
from __future__ import unicode_literals
import copy

import mep_system_classification as cls
import water_material_rules

text_type = type(u"")
UNASSIGNED_LABEL = u"<Chưa gán>"
NO_TYPE_LABEL = u"<Không dùng>"
WATER_LABELS = [(key, water_material_rules.SYSTEM_DISPLAY_NAMES[key]) for key in water_material_rules.SYSTEM_KEYS]
WATER_LABELS.append((cls.WATER_NONE, u"Không thuộc"))


class SystemConfigEditor(object):
    TITLE = u"Phân loại hệ"

    def __init__(self, window, duct_editor):
        import clr
        clr.AddReference("System.Data")
        from System.Windows import Thickness, TextWrapping
        from System.Windows.Controls import ScrollViewer, StackPanel, TextBlock, DataGrid, ScrollBarVisibility
        self.window = window
        self.duct_editor = duct_editor
        self.inventory = getattr(window, "inventory", {}) or {}
        self.panel = ScrollViewer(VerticalScrollBarVisibility=ScrollBarVisibility.Auto)
        stack = StackPanel(Margin=Thickness(10))
        self.panel.Content = stack

        def label(text, title=False):
            block = TextBlock(Text=text, TextWrapping=TextWrapping.Wrap, Margin=Thickness(0, 10 if title else 2, 0, 6))
            block.Style = window.FindResource("SectionTitle" if title else "FieldLabel")
            stack.Children.Add(block)

        label(u"SYSTEM TYPE ỐNG GIÓ → DÙNG / KHÔNG THUỘC, ỐNG CHỐNG CHÁY VÀ DUCT TYPE ĐỂ DỰNG", True)
        label(u"Lệnh dựng ống gió (tab Automation) chỉ liệt kê System Type 'Dùng' và điền sẵn Duct Type theo System "
              u"Type đã chọn. System Type chống cháy chỉ được dùng Duct Type có trong quy cách ống gió chống cháy.")
        self.duct_grid = DataGrid(AutoGenerateColumns=False, CanUserAddRows=False, CanUserDeleteRows=False,
                                  MinHeight=120, MaxHeight=330)
        self.duct_grid.Style = window.FindResource("DarkDataGrid")
        stack.Children.Add(self.duct_grid)
        label(u"PIPING SYSTEM TYPE → HỆ NƯỚC", True)
        label(u"Xuất phiếu vật tư, bảo ôn, giá đỡ và lệnh dựng ống nước lọc đối tượng theo danh sách này. "
              u"System Type không dùng thì chọn 'Không thuộc'.")
        self.water_grid = DataGrid(AutoGenerateColumns=False, CanUserAddRows=False, CanUserDeleteRows=False,
                                   MinHeight=120, MaxHeight=330)
        self.water_grid.Style = window.FindResource("DarkDataGrid")
        stack.Children.Add(self.water_grid)
        self.panels = [(self.TITLE, self.panel)]
        self._build_duct_columns()
        self._build_water_columns()
        self.load(window.loaded_raw_cfg)

    # ------------------------------------------------------------------ columns
    def _combo_column(self, header, field, choices, width):
        from System import String
        from System.Collections.ObjectModel import ObservableCollection
        from System.Windows.Controls import DataGridComboBoxColumn, DataGridLength
        from System.Windows.Data import Binding, BindingMode, UpdateSourceTrigger
        column = DataGridComboBoxColumn()
        column.Header = header
        column.ItemsSource = ObservableCollection[String](choices)
        binding = Binding(field)
        binding.Mode = BindingMode.TwoWay
        binding.UpdateSourceTrigger = UpdateSourceTrigger.PropertyChanged
        column.SelectedItemBinding = binding
        column.Width = DataGridLength(width)
        return column

    def _text_column(self, header, field, width):
        from System.Windows.Controls import DataGridTextColumn, DataGridLength
        from System.Windows.Data import Binding
        column = DataGridTextColumn()
        column.Header = header
        column.Binding = Binding(field)
        column.IsReadOnly = True
        column.Width = DataGridLength(width)
        return column

    def _type_choices(self, shape):
        shapes = self.inventory.get("duct_type_shapes") or {}
        labels = []
        for label, entry in sorted(self.duct_editor.type_choices.items()):
            uid = entry.get("duct_type_unique_id") if isinstance(entry, dict) else None
            if not uid:
                continue
            kind = shapes.get(uid, "")
            if not kind or (kind == "round") == (shape == "round"):
                labels.append(label)
        return [NO_TYPE_LABEL] + labels

    def _build_duct_columns(self):
        from System.Windows.Controls import DataGridCheckBoxColumn, DataGridLength
        from System.Windows.Data import Binding, BindingMode, UpdateSourceTrigger
        grid = self.duct_grid
        grid.Columns.Add(self._text_column(u"System Type", "name", 210))
        grid.Columns.Add(self._combo_column(u"Sử dụng", "system_choice",
                                            [UNASSIGNED_LABEL] + [l for _k, l in cls.DUCT_SYSTEMS], 120))
        fire = DataGridCheckBoxColumn()
        fire.Header = u"Chống cháy"
        binding = Binding("fire")
        binding.Mode = BindingMode.TwoWay
        binding.UpdateSourceTrigger = UpdateSourceTrigger.PropertyChanged
        fire.Binding = binding
        fire.Width = DataGridLength(90)
        grid.Columns.Add(fire)
        grid.Columns.Add(self._combo_column(u"Duct Type chữ nhật", "rect_choice", self._type_choices("rect"), 240))
        grid.Columns.Add(self._combo_column(u"Duct Type tròn", "round_choice", self._type_choices("round"), 240))

    def _build_water_columns(self):
        grid = self.water_grid
        grid.Columns.Add(self._text_column(u"Piping System Type", "name", 260))
        grid.Columns.Add(self._combo_column(u"Hệ nước", "system_choice",
                                            [UNASSIGNED_LABEL] + [l for _k, l in WATER_LABELS], 180))

    # ------------------------------------------------------------------ load / collect
    def _type_label(self, entry):
        if not isinstance(entry, dict) or not entry.get("duct_type_name"):
            return NO_TYPE_LABEL
        return self.duct_editor._type_label(entry)

    def load(self, cfg):
        from System import String, Boolean
        from System.Data import DataTable
        specs = (((cfg or {}).get("quantity_setup") or {}).get("duct") or {}).get("fabrication_rules") or {}
        rows = cls.merge_duct_rows(cls.duct_rows(specs), self.inventory.get("mechanical_system_types") or [])
        table = DataTable("duct_system_types")
        for name in ("uid", "name", "system_choice", "rect_choice", "round_choice"):
            table.Columns.Add(name, String)
        table.Columns.Add("fire", Boolean)
        for row in rows:
            item = table.NewRow()
            item["uid"] = row["system_type_unique_id"]
            item["name"] = row["system_type_name"]
            item["system_choice"] = cls.duct_system_label(row.get("system")) or UNASSIGNED_LABEL
            item["fire"] = bool(row.get("fire"))
            item["rect_choice"] = self._type_label(row.get("rect"))
            item["round_choice"] = self._type_label(row.get("round"))
            table.Rows.Add(item)
        self.duct_table = table
        self.duct_grid.ItemsSource = table.DefaultView

        water = (cfg or {}).get("water_systems") or {}
        water_labels = dict(WATER_LABELS)
        wtable = DataTable("piping_system_types")
        for name in ("uid", "name", "system_choice"):
            wtable.Columns.Add(name, String)
        for item_type in self.inventory.get("piping_system_types") or []:
            uid, name = item_type["system_type_unique_id"], item_type["system_type_name"]
            key = cls.water_assignment(water, water_material_rules.SYSTEM_KEYS, uid, name)
            item = wtable.NewRow()
            item["uid"], item["name"] = uid, name
            item["system_choice"] = water_labels.get(key, UNASSIGNED_LABEL)
            wtable.Rows.Add(item)
        self.water_table = wtable
        self.water_grid.ItemsSource = wtable.DefaultView

    def _commit(self, grid):
        from System.Windows.Controls import DataGridEditingUnit
        if not grid.CommitEdit(DataGridEditingUnit.Cell, True) or not grid.CommitEdit(DataGridEditingUnit.Row, True):
            raise ValueError(u"Hãy hoàn tất ô đang nhập ở bảng Phân loại hệ.")

    def collect(self, cfg):
        self._commit(self.duct_grid)
        self._commit(self.water_grid)
        codes = dict((l, k) for k, l in cls.DUCT_SYSTEMS)
        choices = self.duct_editor.type_choices
        rows = []
        for item in self.duct_table.Rows:
            entry = dict(system_type_unique_id=text_type(item["uid"]), system_type_name=text_type(item["name"]),
                         system=codes.get(text_type(item["system_choice"]), cls.UNASSIGNED),
                         fire=bool(item["fire"]) if item["fire"] is not None else False)
            for field, column in (("rect", "rect_choice"), ("round", "round_choice")):
                chosen = choices.get(text_type(item[column])) if text_type(item[column]) != NO_TYPE_LABEL else None
                entry[field] = copy.deepcopy(chosen) if chosen else {}
            rows.append(entry)
        duct = cfg.setdefault("quantity_setup", {}).setdefault("duct", {})
        if isinstance(duct, dict):
            duct.setdefault("fabrication_rules", {})["system_types"] = rows

        water_codes = dict((l, k) for k, l in WATER_LABELS)
        assignments = [(text_type(item["uid"]), text_type(item["name"]),
                        water_codes.get(text_type(item["system_choice"]), cls.UNASSIGNED))
                       for item in self.water_table.Rows]
        ws = cfg.setdefault("water_systems", {})
        if isinstance(ws, dict):
            cls.apply_water_assignments(ws, water_material_rules.SYSTEM_KEYS, assignments)
        return cfg
