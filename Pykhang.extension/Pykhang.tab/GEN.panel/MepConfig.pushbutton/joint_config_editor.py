# -*- coding: utf-8 -*-
"""Editable pair rows and explicit Family/Type mappings inside MepConfig."""
from __future__ import unicode_literals
import copy
from System import String
from System.Data import DataTable
from System.Windows import Thickness
from System.Windows.Controls import (StackPanel, TextBlock, TextBox, CheckBox, Button,
                                    DataGrid, DataGridTextColumn, DataGridEditingUnit)
from System.Windows.Data import Binding
from pyrevit import DB, forms
import duct_joint_rules as rules

text_type = type(u'')


class JointConfigEditor(object):
    def __init__(self, window, host):
        self.window = window
        self.panel = StackPanel(Margin=Thickness(8))
        host.Content = self.panel
        self.enabled = CheckBox(Content=u'Dùng ma trận hai đầu để chia đốt và ghi thông tin gia công')
        self.panel.Children.Add(self.enabled)
        self.label(u'Lưu theo dự án Revit khi bấm Lưu. L đo từ mặt nối đến mặt nối; kích thước tính bằng mm.')
        self.label(u'Đốt ngắn tối thiểu chung (mm); dòng có L min riêng sẽ dùng giá trị riêng:')
        self.minimum = TextBox(Text='100', Width=100, HorizontalAlignment=__import__('System').Windows.HorizontalAlignment.Left)
        self.minimum.Style = window.FindResource('DarkTextBox')
        self.panel.Children.Add(self.minimum)
        self.symmetric = CheckBox(Content=u'Cho phép đảo đầu A–B và B–A dùng chung một dòng')
        self.panel.Children.Add(self.symmetric)
        self.tables, self.grids = {}, {}
        self.make_table('pair_rules', [("a", u'Đầu A'), ('b', u'Đầu B'), ('min_mm', u'L min (trống: chung)'), ('max_mm', u'L max mặt–mặt')])
        self.label(u'Chọn Family/Type có sẵn cho từng mã nối. Công cụ tự kiểm tra kích thước mối nối từ Family khi lập phương án chia đốt.')
        self.make_table('mappings', [('code', u'Mã nối'), ('family_type', u'Family / Type')])
        button = Button(Content=u'Chọn Family/Type cho dòng ánh xạ đang chọn', Padding=Thickness(8))
        button.Click += self.pick_type
        self.panel.Children.Add(button)
        self.label(u'TDF55 dùng mã TDF trong bảng chiều dài. Hãy chọn Type đúng kích thước đã có trong dự án.')
        self.version = TextBlock()
        self.panel.Children.Add(self.version)

    def label(self, value):
        block = TextBlock(Text=value, TextWrapping=__import__('System').Windows.TextWrapping.Wrap, Margin=Thickness(0,8,0,5))
        block.Style = self.window.FindResource('FieldLabel')
        self.panel.Children.Add(block)

    def make_table(self, name, fields):
        table = DataTable(name)
        grid = DataGrid(AutoGenerateColumns=False, CanUserAddRows=False, MinHeight=100, MaxHeight=280)
        grid.Style = self.window.FindResource('DarkDataGrid')
        for key, caption in fields:
            table.Columns.Add(key, String)
            column = DataGridTextColumn()
            column.Header, column.Binding = caption, Binding(key)
            grid.Columns.Add(column)
        grid.ItemsSource = table.DefaultView
        self.tables[name], self.grids[name] = table, grid
        self.panel.Children.Add(grid)
        buttons = StackPanel(Orientation=__import__('System').Windows.Controls.Orientation.Horizontal)
        for title, action in [(u'Thêm dòng', 'add'), (u'Sao chép dòng', 'copy'), (u'Xóa dòng', 'delete')]:
            button = Button(Content=title, Padding=Thickness(8), Margin=Thickness(0,5,8,5))
            def handle(sender, args, key=name, operation=action):
                self.commit(key)
                current = self.grids[key].SelectedItem
                if operation == 'delete':
                    if current is not None:
                        self.tables[key].Rows.Remove(current.Row)
                else:
                    row = self.tables[key].NewRow()
                    if operation == 'copy' and current is not None:
                        row.ItemArray = current.Row.ItemArray
                    self.tables[key].Rows.Add(row)
            button.Click += handle
            buttons.Children.Add(button)
        self.panel.Children.Add(buttons)

    def commit(self, name):
        grid = self.grids[name]
        if not grid.CommitEdit(DataGridEditingUnit.Cell, True) or not grid.CommitEdit(DataGridEditingUnit.Row, True):
            raise ValueError(u'Hãy hoàn tất ô ma trận đang nhập.')

    def pick_type(self, sender, args):
        from pyrevit import revit
        self.commit('mappings')
        selected = self.grids['mappings'].SelectedItem
        if selected is None:
            forms.alert(u'Chọn một dòng ánh xạ trước.', title='Pykhang')
            return
        symbols = {}
        for symbol in DB.FilteredElementCollector(revit.doc).OfClass(DB.FamilySymbol):
            if symbol.Category and symbol.Category.Id.Value == int(DB.BuiltInCategory.OST_DuctFitting):
                name = symbol.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM).AsString()
                symbols[symbol.Family.Name + ' : ' + name] = symbol
        value = forms.SelectFromList.show(sorted(symbols), title=u'Chọn Family/Type mối nối')
        if value:
            selected.Row['family_type'] = value

    def load(self, raw):
        self.raw = copy.deepcopy(raw) if raw is not None else rules.defaults()
        if raw is None:
            # Only values explicitly supplied in the user's image; no same-pair guesses.
            self.raw['pair_rules'] = [dict(a=a,b=b,max_mm=n) for a,b,n in [
                ('C','TDF',1195),('C','V30',1180),('C','V40',1180),('TDC','TDF',1160),
                ('TDC','V30',1145),('TDC','V40',1145),('TDF','V30',1195),('TDF','V40',1195)]]
            self.raw['mappings'] = [dict(code=c) for c in ('C','TDC','TDF','V30','V40')]
        self.enabled.IsChecked = bool(self.raw.get('enabled'))
        self.symmetric.IsChecked = bool(self.raw.get('symmetric'))
        self.minimum.Text = text_type(self.raw.get('minimum_mm',100))
        for key, table in self.tables.items():
            table.Rows.Clear()
            for entry in self.raw.get(key, []):
                row = table.NewRow()
                for column in table.Columns:
                    value = entry.get(column.ColumnName)
                    row[column.ColumnName] = '' if value is None else text_type(value)
                table.Rows.Add(row)
        self.version.Text = u'Bảng gợi ý từ ảnh; bổ sung các cặp còn thiếu trước khi dùng.' if raw is None else u'Ma trận đang áp dụng cho dự án hiện hành.'

    def collect(self):
        value = copy.deepcopy(self.raw)
        value.update(enabled=bool(self.enabled.IsChecked), symmetric=bool(self.symmetric.IsChecked), minimum_mm=self.minimum.Text)
        for key, table in self.tables.items():
            self.commit(key)
            value[key] = []
            for row in table.Rows:
                entry = {column.ColumnName: text_type(row[column.ColumnName]).strip() for column in table.Columns}
                if any(entry.values()):
                    if key == 'mappings':
                        entry['auto_span'] = True
                    value[key].append(entry)
        return rules.validate(value)
