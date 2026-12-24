# -*- coding: utf-8 -*-
"""Screens "Ống nước" (one row per water system) and "Danh mục vật tư nước"."""
from __future__ import unicode_literals

import water_material_rules as wmr

text_type = type(u"")
NOT_CHOSEN = u"<Chưa chọn>"
FIELDS = ("pipe_type", "slope_pct", "use_wye", "insulated", "insulation_type", "hanger_symbol")


# ------------------------------------------------------------------ rows (pure)

def _shown(value):
    """Placeholders of older versions ("<Tất cả các loại ống>"...) all read as not chosen."""
    value = text_type(value if value is not None else u"").strip()
    return NOT_CHOSEN if not value or value.startswith(u"<") else value


def system_row(system, key):
    system = system if isinstance(system, dict) else {}
    build = wmr.build_conventions(system, key)
    insulation, supports = system.get("insulation") or {}, system.get("supports") or {}
    return {
        "pipe_type": _shown(system.get("pipe_type")),
        "slope_pct": u"{:g}".format(build["slope_pct"]),
        "use_wye": bool(build["use_wye"]),
        "insulated": bool(insulation.get("enabled", True)),
        "insulation_type": _shown(insulation.get("insulation_type")),
        "hanger_symbol": _shown(supports.get("hanger_symbol")),
    }


def apply_row(system, key, row):
    """Write a table row onto the stored system; a cell left alone keeps its stored value."""
    before = system_row(system, key)

    def put(section, name, field, value):
        if row[field] != before[field]:
            section[name] = value

    def chosen(field):
        return u"" if row[field] == NOT_CHOSEN else row[field]

    text = row["slope_pct"].strip().replace(",", ".")
    try:
        slope = float(text or 0)
    except ValueError:
        slope = -1.0
    if not 0 <= slope < float("inf"):
        raise ValueError(u"Độ dốc hệ {} phải là số ≥ 0 (đang nhập: {}).".format(
            wmr.SYSTEM_DISPLAY_NAMES.get(key, key), row["slope_pct"]))
    build = dict(system["build"]) if isinstance(system.get("build"), dict) else {}
    build.update(slope_pct=slope, use_wye=bool(row["use_wye"]))
    system["build"] = build
    put(system, "pipe_type", "pipe_type", chosen("pipe_type"))
    insulation = system.setdefault("insulation", {})
    insulation["enabled"] = bool(row["insulated"])
    put(insulation, "insulation_type", "insulation_type", chosen("insulation_type"))
    put(system.setdefault("supports", {}), "hanger_symbol", "hanger_symbol", chosen("hanger_symbol"))
    return system


def _names(items):
    return [item[0] if isinstance(item, (tuple, list)) else item for item in items or []]


# ------------------------------------------------------------------ screens

class WaterTableEditor(object):
    """Table of the water systems; the DN bands of the selected system are edited below it."""

    def __init__(self, window, editors):
        from System.Windows import GridLength, GridUnitType, HorizontalAlignment, Thickness, TextWrapping
        from System.Windows.Controls import (Button, ContentControl, DataGrid, DataGridSelectionMode, Grid, RowDefinition,
                                             ScrollViewer, ScrollBarVisibility, StackPanel, TextBlock)
        self.window, self.editors = window, editors
        self.table = None
        self.panel = Grid(Margin=Thickness(8))
        for height in (GridLength.Auto, GridLength(1, GridUnitType.Star)):
            self.panel.RowDefinitions.Add(RowDefinition(Height=height))
        top = StackPanel()
        hint = TextBlock(Text=u"Mỗi hệ một dòng, sửa ngay trong bảng. Bấm vào dòng để sửa dải DN của hệ đó ở bên dưới.",
                         TextWrapping=TextWrapping.Wrap)
        hint.Style = window.FindResource("FieldLabel")
        top.Children.Add(hint)
        self.grid = DataGrid(AutoGenerateColumns=False, CanUserAddRows=False, CanUserDeleteRows=False,
                             CanUserSortColumns=False, Margin=Thickness(0, 4, 0, 8))
        self.grid.SelectionMode = DataGridSelectionMode.Single
        self.grid.Style = window.FindResource("DarkDataGrid")
        top.Children.Add(self.grid)
        self.btn_families = Button(Content=u"Family giá đỡ…", HorizontalAlignment=HorizontalAlignment.Left,
                                   Margin=Thickness(0, 0, 0, 8))
        self.btn_families.Style = window.FindResource("SecondaryButtonStyle")
        top.Children.Add(self.btn_families)
        self.title = TextBlock()
        self.title.Style = window.FindResource("SectionTitle")
        top.Children.Add(self.title)
        self.panel.Children.Add(top)
        self.host = ContentControl()
        scroll = ScrollViewer(VerticalScrollBarVisibility=ScrollBarVisibility.Auto, Content=self.host)
        Grid.SetRow(scroll, 1)
        self.panel.Children.Add(scroll)
        self.load(window.loaded_raw_cfg)
        self.grid.SelectionChanged += self._show_detail

    def _build_columns(self, rows):
        from System import String
        from System.Collections.ObjectModel import ObservableCollection
        from System.Windows.Controls import (DataGridCheckBoxColumn, DataGridComboBoxColumn, DataGridLength,
                                             DataGridLengthUnitType, DataGridTextColumn)
        from System.Windows.Data import Binding, BindingMode, UpdateSourceTrigger
        window = self.window
        choices = {
            "pipe_type": _names(window.pipe_types),
            "insulation_type": _names(window.pipe_insul_types),
            "hanger_symbol": _names((getattr(window, "support_symbols_by_role", None) or {}).get("pipe")),
        }
        self.grid.Columns.Clear()
        for field, caption, width in (("mark", u"", 34), ("label", u"Hệ", 105), ("pipe_type", u"Pipe Type", 240),
                                      ("slope_pct", u"Độ dốc (%)", 80), ("use_wye", u"Rẽ bằng Y", 76),
                                      ("insulated", u"Bọc bảo ôn", 82), ("insulation_type", u"Loại bảo ôn", 190),
                                      ("hanger_symbol", u"Family giá đỡ", None)):
            binding = Binding(field)
            if field in ("use_wye", "insulated"):
                column = DataGridCheckBoxColumn()
            elif field in choices:
                column = DataGridComboBoxColumn()
            else:
                column = DataGridTextColumn()
                column.IsReadOnly = field in ("mark", "label")
            if not isinstance(column, DataGridTextColumn):
                binding.Mode = BindingMode.TwoWay
                binding.UpdateSourceTrigger = UpdateSourceTrigger.PropertyChanged
            if field in choices:
                # A stored name the project does not have stays visible (and is reported) instead of vanishing.
                names = [NOT_CHOSEN]
                for name in choices[field] + [row[field] for row in rows.values()]:
                    if name not in names:
                        names.append(name)
                column.ItemsSource = ObservableCollection[String](names)
                column.SelectedItemBinding = binding
            else:
                column.Binding = binding
            column.Header = caption
            column.Width = (DataGridLength(1, DataGridLengthUnitType.Star) if width is None else DataGridLength(width))
            self.grid.Columns.Add(column)

    def load(self, cfg):
        """Call after the editors have loaded: they hold the migrated system data."""
        from System import Boolean, String
        from System.Data import DataTable
        rows = dict((key, system_row(self.editors[key].system_config, key)) for key in wmr.SYSTEM_KEYS)
        table = DataTable("water_systems")
        for name in ("key", "mark", "label") + FIELDS:
            table.Columns.Add(name, Boolean if name in ("use_wye", "insulated") else String)
        for key in wmr.SYSTEM_KEYS:
            item = table.NewRow()
            item["key"], item["mark"], item["label"] = key, u"·", wmr.SYSTEM_DISPLAY_NAMES[key]
            for field in FIELDS:
                item[field] = rows[key][field]
            table.Rows.Add(item)
        # Changing ItemsSource with the old columns in place would push values into the wrong lists.
        self.grid.ItemsSource = None
        self._build_columns(rows)
        self.table = table
        self.grid.ItemsSource = table.DefaultView

    def collect(self, cfg):
        from System.Windows.Controls import DataGridEditingUnit
        if not self.grid.CommitEdit(DataGridEditingUnit.Cell, True) or not self.grid.CommitEdit(DataGridEditingUnit.Row, True):
            raise ValueError(u"Hãy hoàn tất ô đang nhập ở bảng Ống nước.")
        for item in self.table.Rows:
            key = text_type(item["key"])
            row = dict((f, bool(item[f]) if f in ("use_wye", "insulated") else text_type(item[f])) for f in FIELDS)
            apply_row(cfg["water_systems"][key], key, row)
        return cfg

    # -------------------------------------------------------------- shown systems and status
    def show_systems(self, present):
        """Rows of the systems the project has; the data of the others stays in the table."""
        keys = [key for key in wmr.SYSTEM_KEYS if present.get(key)]
        view = self.table.DefaultView
        wanted = u"key IN ({})".format(u", ".join(u"'{}'".format(key) for key in keys)) if keys else u"key = ''"
        if view.RowFilter != wanted:
            view.RowFilter = wanted
        if keys and self.grid.SelectedItem is None:
            self.grid.SelectedIndex = 0
        self._show_detail(None, None)

    def show_marks(self, marks):
        for item in self.table.Rows:
            mark = marks.get(text_type(item["key"]), u"·")
            if text_type(item["mark"]) != mark:
                item["mark"] = mark

    def select(self, key):
        for item in self.grid.ItemsSource:
            if text_type(item.Row["key"]) == key:
                self.grid.SelectedItem = item

    def _show_detail(self, sender, args):
        item = self.grid.SelectedItem
        key = text_type(item.Row["key"]) if item is not None and hasattr(item, "Row") else u""
        self.title.Text = u"DẢI DN CỦA HỆ " + wmr.SYSTEM_DISPLAY_NAMES[key].upper() if key else u""
        panel = self.editors[key].detail_panel if key else None
        if self.host.Content is not panel:
            self.host.Content = panel


class WaterCatalogScreen(object):
    """Choose a system, then edit its catalog."""

    def __init__(self, window, editors):
        from System.Windows import HorizontalAlignment, Thickness
        from System.Windows.Controls import (ComboBox, ContentControl, Orientation, ScrollBarVisibility, ScrollViewer,
                                             StackPanel, TextBlock)
        self.editors, self.keys = editors, []
        stack = StackPanel(Margin=Thickness(8))
        line = StackPanel(Orientation=Orientation.Horizontal, Margin=Thickness(0, 0, 0, 8))
        caption = TextBlock(Text=u"Hệ nước:", Margin=Thickness(0, 5, 8, 0))
        caption.Style = window.FindResource("FieldLabel")
        line.Children.Add(caption)
        self.combo = ComboBox(Width=220, Height=26, HorizontalAlignment=HorizontalAlignment.Left)
        line.Children.Add(self.combo)
        stack.Children.Add(line)
        self.host = ContentControl()
        stack.Children.Add(self.host)
        self.panel = ScrollViewer(VerticalScrollBarVisibility=ScrollBarVisibility.Auto, Content=stack)
        self.combo.SelectionChanged += self._show_catalog

    def show_systems(self, present):
        keys = [key for key in wmr.SYSTEM_KEYS if present.get(key)]
        if keys != self.keys:
            current = self.current()
            self.keys = []  # quiet while the list is rebuilt
            self.combo.Items.Clear()
            for key in keys:
                self.combo.Items.Add(wmr.SYSTEM_DISPLAY_NAMES[key])
            self.keys = keys
            self.combo.SelectedIndex = keys.index(current) if current in keys else (0 if keys else -1)
        self._show_catalog(None, None)

    def current(self):
        index = self.combo.SelectedIndex
        return self.keys[index] if 0 <= index < len(self.keys) else u""

    def select(self, key):
        if key in self.keys:
            self.combo.SelectedIndex = self.keys.index(key)

    def _show_catalog(self, sender, args):
        key = self.current()
        panel = self.editors[key].catalog_panel if key else None
        if self.host.Content is not panel:
            self.host.Content = panel
