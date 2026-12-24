# -*- coding: utf-8 -*-
"""Screen "Xuất đơn ống gió": fitting mappings. EI of single fittings is chosen in the order command and kept here."""
from __future__ import unicode_literals
import copy
import duct_order_rules

text = type(u'')
from duct_order_rules import MODE_LABELS, POLICY_LABELS  # noqa: F401


class OrderConfigEditor(object):
    def __init__(self, window, find):
        self.window, self.find = window, find
        find('orderEiParameter').Style=window.FindResource('DarkTextBox')
        for name in ('addOrderMapping','removeOrderMapping'):
            find(name).Style=window.FindResource('SecondaryButtonStyle')
        find('orderMappings').Style = window.FindResource('DarkDataGrid')
        find('addOrderMapping').Click += self.add_mapping
        find('removeOrderMapping').Click += self.remove_mapping

    def load(self, raw):
        from System import String
        from System.Data import DataTable
        from System.Collections.ObjectModel import ObservableCollection
        from System.Windows.Controls import DataGridTextColumn, DataGridComboBoxColumn, DataGridLength
        from System.Windows.Data import Binding, BindingMode, UpdateSourceTrigger
        self.raw = duct_order_rules.validate(raw)
        self.find('orderEiPolicy').ItemsSource = list(POLICY_LABELS.values())
        self.find('orderEiPolicy').SelectedItem = POLICY_LABELS[self.raw['mixed_ei_policy']]
        self.find('orderEiParameter').Text = self.raw['ei_parameter']
        self.find('orderMiteredMeasure').ItemsSource = ['Để trống L/R','Shoulder Length']
        self.find('orderMiteredMeasure').SelectedIndex = 1 if self.raw['mitered_measure']=='shoulder' else 0
        grid = self.find('orderMappings')
        grid.Columns.Clear()
        self.table = DataTable('duct_order_mappings')
        fields = [('family','Family',280),('type_name','Type (* = mọi Type)',150),('mode','Cách xử lý',220),
                  ('code','Mã chi tiết',95),('angle_parameter','Parameter góc',145),
                  ('shoulder_parameter','Parameter cổ co',160),('radius_parameter','Parameter bán kính trong',190),
                  ('length_parameter','Parameter dài CNNC (trống = đo mặt nối)',230)]
        for name,caption,width in fields:
            self.table.Columns.Add(name,String)
            if name=='mode':
                col=DataGridComboBoxColumn()
                col.ItemsSource=ObservableCollection[String](list(MODE_LABELS.values()))
                binding=Binding(name)
                binding.Mode=BindingMode.TwoWay
                binding.UpdateSourceTrigger=UpdateSourceTrigger.PropertyChanged
                col.SelectedItemBinding=binding
            else:
                col=DataGridTextColumn()
                col.Binding=Binding(name)
            col.Header=caption
            col.Width=DataGridLength(width)
            grid.Columns.Add(col)
        for entry in self.raw['mappings']:
            self._append(entry)
        # List every loaded duct-fitting Family the order has no rule for yet, as
        # "Chờ bổ sung ánh xạ" (one row per Family, Type '*'), so none is forgotten.
        known=set(e.get('family') for e in self.raw['mappings'])
        labels=(getattr(self.window,'inventory',None) or {}).get('duct_fittings') or []
        for family in sorted(set(label.partition(' : ')[0] for label in labels)):
            if family and family not in known:
                self._append(dict(family=family,type_name='*',mode='pending'))
        grid.ItemsSource=self.table.DefaultView

    def _append(self, entry):
        row=self.table.NewRow()
        for column in self.table.Columns:
            name=column.ColumnName
            row[name]=MODE_LABELS.get(entry.get('mode'),'Chờ bổ sung ánh xạ') if name=='mode' else entry.get(name,'')
        self.table.Rows.Add(row)

    def add_mapping(self, sender, args):
        from pyrevit import DB, revit, forms
        choices={}
        for symbol in DB.FilteredElementCollector(revit.doc).OfClass(DB.FamilySymbol):
            if symbol.Category and symbol.Category.Id.Value==int(DB.BuiltInCategory.OST_DuctFitting):
                name=DB.Element.Name.__get__(symbol)
                choices[symbol.Family.Name+' : '+name]=(symbol.Family.Name,name)
        selected=forms.SelectFromList.show(sorted(choices),title='Chọn Family/Type để bổ sung quy tắc xuất đơn',multiselect=False)
        if selected:
            family,name=choices[selected]
            self._append(dict(family=family,type_name=name,mode='pending'))

    def remove_mapping(self, sender, args):
        item=self.find('orderMappings').SelectedItem
        if item is not None and hasattr(item,'Row'):
            self.table.Rows.Remove(item.Row)

    def collect(self):
        from System.Windows.Controls import DataGridEditingUnit
        grid=self.find('orderMappings')
        if not grid.CommitEdit(DataGridEditingUnit.Cell,True) or not grid.CommitEdit(DataGridEditingUnit.Row,True):
            raise ValueError('Hãy hoàn tất ô ánh xạ xuất đơn đang nhập.')
        result=copy.deepcopy(self.raw)
        policy=self.find('orderEiPolicy').SelectedItem
        result['mixed_ei_policy']=next((k for k,v in POLICY_LABELS.items() if v==policy),None)
        if result['mixed_ei_policy'] is None:
            raise ValueError('Hãy chọn cách xử lý "Phụ kiện nối nhiều cấp EI" trong phần xuất đơn.')
        result['ei_parameter']=self.find('orderEiParameter').Text.strip()
        result['mitered_measure']='shoulder' if self.find('orderMiteredMeasure').SelectedIndex==1 else 'blank'
        result['mappings']=[]
        for row in self.table.Rows:
            entry={c.ColumnName:text(row[c.ColumnName]).strip() for c in self.table.Columns}
            mode=next((k for k,v in MODE_LABELS.items() if v==entry['mode']),None)
            if mode is None:
                raise ValueError('Hãy chọn "Cách xử lý" cho ánh xạ xuất đơn: {} : {}'.format(entry['family'],entry['type_name']))
            entry['mode']=mode
            entry['code']=entry['code'].upper()
            result['mappings'].append(entry)
        return duct_order_rules.validate(result)
