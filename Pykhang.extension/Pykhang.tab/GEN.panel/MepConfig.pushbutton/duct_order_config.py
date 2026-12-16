# -*- coding: utf-8 -*-
"""Editor for the order section of the existing duct specification tab."""
from __future__ import unicode_literals
import copy
import duct_order_rules

text = type(u'')
from duct_order_rules import MODE_LABELS, POLICY_LABELS  # noqa: F401


class OrderConfigEditor(object):
    def __init__(self, window, find):
        self.window, self.find = window, find
        find('orderEiParameter').Style=window.FindResource('DarkTextBox')
        for name in ('addOrderMapping','removeOrderMapping','addOrderEi','removeOrderEi'):
            find(name).Style=window.FindResource('SecondaryButtonStyle')
        find('orderMappings').Style = window.FindResource('DarkDataGrid')
        find('addOrderMapping').Click += self.add_mapping
        find('removeOrderMapping').Click += self.remove_mapping
        find('addOrderEi').Click += self.add_ei
        find('removeOrderEi').Click += self.remove_ei
        find('orderEiOverrides').Style = window.FindResource('DarkDataGrid')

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
        self.ei_table=DataTable('duct_order_element_ei')
        for name in ('uid','label','ei'):
            self.ei_table.Columns.Add(name,String)
        grid=self.find('orderEiOverrides')
        grid.Columns.Clear()
        for name,caption in [('label','Phụ kiện (ElementId / Family / Type)'),('ei','EI riêng')]:
            if name=='ei':
                col=DataGridComboBoxColumn()
                col.ItemsSource=ObservableCollection[String](list(duct_order_rules.EI_VALUES))
                binding=Binding('ei');binding.Mode=BindingMode.TwoWay
                binding.UpdateSourceTrigger=UpdateSourceTrigger.PropertyChanged
                col.SelectedItemBinding=binding
            else:
                col=DataGridTextColumn();col.Binding=Binding(name);col.IsReadOnly=True
            col.Header=caption;col.Width=DataGridLength(450 if name=='label' else 120)
            grid.Columns.Add(col)
        from pyrevit import revit
        for uid,ei in self.raw['element_ei_overrides'].items():
            element=revit.doc.GetElement(uid)
            self._append_ei(uid,ei,self._element_label(element) if element else '<Không tìm thấy> '+uid)
        grid.ItemsSource=self.ei_table.DefaultView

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

    def _element_label(self, element):
        from pyrevit import DB
        return '{} / {} : {}'.format(element.Id.Value,element.Symbol.Family.Name,DB.Element.Name.__get__(element.Symbol))

    def _append_ei(self, uid, ei, label):
        if any(text(row['uid'])==uid for row in self.ei_table.Rows):
            return
        row=self.ei_table.NewRow()
        row['uid'],row['label'],row['ei']=uid,label,ei
        self.ei_table.Rows.Add(row)

    def add_ei(self, sender, args):
        from pyrevit import DB, revit, forms
        selected=[revit.doc.GetElement(eid) for eid in revit.uidoc.Selection.GetElementIds()]
        fittings=[e for e in selected if isinstance(e,DB.FamilyInstance) and e.Category and e.Category.Id.Value==int(DB.BuiltInCategory.OST_DuctFitting)]
        if not fittings:
            choices={self._element_label(e):e for e in DB.FilteredElementCollector(revit.doc).OfCategory(DB.BuiltInCategory.OST_DuctFitting).WhereElementIsNotElementType()}
            chosen=forms.SelectFromList.show(sorted(choices),title='Chọn phụ kiện để gán EI riêng',multiselect=True)
            fittings=[choices[label] for label in chosen or []]
        for element in fittings:
            self._append_ei(element.UniqueId,'',self._element_label(element))

    def remove_ei(self, sender, args):
        item=self.find('orderEiOverrides').SelectedItem
        if item is not None and hasattr(item,'Row'):
            self.ei_table.Rows.Remove(item.Row)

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
        grid=self.find('orderEiOverrides')
        if not grid.CommitEdit(DataGridEditingUnit.Cell,True) or not grid.CommitEdit(DataGridEditingUnit.Row,True):
            raise ValueError('Hãy hoàn tất ô EI phụ kiện đang nhập.')
        result['element_ei_overrides']={}
        for row in self.ei_table.Rows:
            ei=text(row['ei']).strip()
            if not ei:
                raise ValueError('Hãy chọn EI riêng cho '+text(row['label']))
            result['element_ei_overrides'][text(row['uid'])]=ei
        return duct_order_rules.validate(result)
