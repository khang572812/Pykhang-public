# -*- coding: utf-8 -*-
"""Screen "Tổng quan": systems of the project, what each command still misses, approval."""
from __future__ import unicode_literals

import mep_setup_checks as checks

text_type = type(u"")
STATUS_TEXT = {checks.OK: u"✓ Sẵn sàng", checks.WARN: u"⚠ Nên xem lại", checks.ERROR: u"✗ Còn thiếu"}


def missing_text(row):
    """First thing to complete (errors first) and how many more there are."""
    texts = ([text for level, text in row["messages"] if level == checks.ERROR]
             + [text for level, text in row["messages"] if level != checks.ERROR])
    if not texts:
        return u""
    return texts[0] + (u"  (+{} mục)".format(len(texts) - 1) if len(texts) > 1 else u"")


class OverviewEditor(object):
    def __init__(self, window, on_systems_changed, on_open):
        """``on_open(screen_id, system_key)`` goes to the place that completes a command."""
        from System.Windows import Thickness, TextWrapping
        from System.Windows.Controls import (CheckBox, DataGrid, DataGridLength, DataGridLengthUnitType,
                                             DataGridSelectionMode, DataGridTextColumn, ScrollBarVisibility,
                                             ScrollViewer, StackPanel, TextBlock, WrapPanel)
        from System.Windows.Data import Binding
        from System.Windows.Input import Cursors
        from System.Windows.Media import BrushConverter
        self.on_systems_changed, self.on_open = on_systems_changed, on_open
        self.rows, self._loading = [], False
        stack = StackPanel(Margin=Thickness(10))
        self.panel = ScrollViewer(VerticalScrollBarVisibility=ScrollBarVisibility.Auto, Content=stack)

        def label(text, title=False, top=0):
            block = TextBlock(Text=text, TextWrapping=TextWrapping.Wrap, Margin=Thickness(0, top, 0, 6))
            block.Style = window.FindResource("SectionTitle" if title else "FieldLabel")
            stack.Children.Add(block)

        def check(text, parent):
            box = CheckBox(Content=text, FontSize=12.5, Margin=Thickness(0, 4, 24, 4))
            box.Foreground = BrushConverter().ConvertFromString("#E2E8F0")
            parent.Children.Add(box)
            return box

        label(u"1. HỆ CÓ TRONG DỰ ÁN", True)
        label(u"Bỏ tick hệ dự án không có: màn hình và mục kiểm tra của hệ đó ẩn đi, dữ liệu đã nhập vẫn giữ.")
        line = WrapPanel()
        stack.Children.Add(line)
        self.boxes = {}
        for key in (checks.DUCT,) + checks.WATER_SYSTEMS:
            self.boxes[key] = check(checks.system_label(key), line)
            self.boxes[key].Checked += self._changed
            self.boxes[key].Unchecked += self._changed

        label(u"2. LỆNH DÙNG THIẾT LẬP NÀY", True, 16)
        label(u"Bấm vào một lệnh để tới chỗ cần bổ sung.")
        self.grid = DataGrid(AutoGenerateColumns=False, CanUserAddRows=False, CanUserDeleteRows=False,
                             IsReadOnly=True, CanUserSortColumns=False, Cursor=Cursors.Hand)
        self.grid.SelectionMode = DataGridSelectionMode.Single
        self.grid.Style = window.FindResource("DarkDataGrid")
        for field, caption, width in (("title", u"Lệnh", 270), ("status", u"Tình trạng", 130),
                                      ("missing", u"Cần bổ sung", None)):
            column = DataGridTextColumn()
            column.Header, column.Binding = caption, Binding(field)
            column.Width = (DataGridLength(1, DataGridLengthUnitType.Star) if width is None else DataGridLength(width))
            self.grid.Columns.Add(column)
        self.grid.MouseLeftButtonUp += self._open_selected
        stack.Children.Add(self.grid)

        label(u"3. DUYỆT", True, 16)
        self.approved = check(u"Đã duyệt thiết lập của cả dự án", stack)
        self.load(window.loaded_raw_cfg)

    def load(self, cfg):
        self._loading = True
        try:
            for key, present in checks.project_systems(cfg).items():
                self.boxes[key].IsChecked = present
            self.approved.IsChecked = checks.is_approved(checks.setup_basis(cfg))
        finally:
            self._loading = False

    def present(self):
        return dict((key, bool(box.IsChecked)) for key, box in self.boxes.items())

    def collect(self, cfg):
        """Writes next to the fabrication rules, which DuctConfigEditor.collect has rebuilt."""
        cfg["quantity_setup"]["duct"]["fabrication_rules"][checks.SCOPE_KEY] = self.present()
        return cfg

    def _changed(self, sender, args):
        if not self._loading:
            self.on_systems_changed()

    def show(self, rows):
        from System import String
        from System.Data import DataTable
        self.rows = rows
        table = DataTable("commands")
        for name in ("title", "status", "missing"):
            table.Columns.Add(name, String)
        for row in rows:
            table.Rows.Add(row["title"], STATUS_TEXT[row["status"]], missing_text(row))
        self.grid.ItemsSource = table.DefaultView

    def _open_selected(self, sender, args):
        index = self.grid.SelectedIndex
        self.grid.SelectedIndex = -1
        if 0 <= index < len(self.rows):
            self.on_open(*self.rows[index]["target"])
