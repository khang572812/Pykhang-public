# -*- coding: utf-8 -*-
"""Pykhang Data / Parameter commands using the existing modal form."""
from __future__ import unicode_literals
from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException
from manage_ui import ask
import data_parameter as engine

TITLES = dict(Number='Đánh số', Transfer='Transfer Parameter', Match='Match Parameter')


class InstanceFilter(UI.Selection.ISelectionFilter):
    def AllowElement(self, e):
        return not isinstance(e, DB.ElementType)
    def AllowReference(self, r, p):
        return True


def _display(doc, row, val):
    p = engine.parameter(doc.GetElement(row['uid']),row['name'])
    if p.StorageType == DB.StorageType.Double:
        return DB.UnitFormatUtils.Format(doc.GetUnits(),p.Definition.GetDataType(),val,False)
    if p.StorageType == DB.StorageType.ElementId:
        return 'ID {}'.format(val)
    return '{}'.format(val)


def run(command):
    title = TITLES[command]
    uidoc = revit.uidoc
    if not uidoc or uidoc.Document.IsReadOnly or uidoc.Document.IsFamilyDocument:
        forms.alert('Cần project Revit có thể chỉnh sửa.',title=title)
        return
    doc = uidoc.Document
    try:
        targets = [doc.GetElement(i) for i in uidoc.Selection.GetElementIds()]
        reference = None
        if command == 'Match':
            ref = uidoc.Selection.PickObject(UI.Selection.ObjectType.Element,InstanceFilter(),'Chọn đối tượng mẫu để lấy giá trị. Esc để thoát.')
            reference = doc.GetElement(ref.ElementId)
        if not targets:
            refs = uidoc.Selection.PickObjects(UI.Selection.ObjectType.Element,InstanceFilter(),'Chọn đối tượng đích; Finish để tiếp tục. Esc để thoát.')
            targets = [doc.GetElement(r.ElementId) for r in refs]
        if not targets:
            return
        destinations = engine.common_names(targets,writable=True,text_only=command=='Number')
        if not destinations:
            raise ValueError('Các đối tượng không có tham số instance ghi được chung, không trùng tên.')
        default = next((i for i,n in enumerate(destinations) if n in ('Mark','Ký hiệu')),0)
        fields = [('target','Tham số instance đích','combo',default,destinations)]
        if command == 'Number':
            fields += [('axis','Phương sắp thứ tự','combo',0,['X tăng','X giảm','Y tăng','Y giảm','Z tăng','Z giảm']),
                       ('start','Số đầu','text','1'),('step','Bước tăng','text','1'),
                       ('digits','Số chữ số tối thiểu','text','3'),('prefix','Tiền tố','text',''),('suffix','Hậu tố','text','')]
        else:
            names = engine.common_names([reference] if reference is not None else targets)
            if not names:
                raise ValueError('Không có tham số nguồn chung, không trùng tên.')
            fields.insert(0,('source','Tham số nguồn','combo',0,names))
        response = ask(title,'{} đối tượng đích · Tham số instance. Các giá trị đích sẽ được ghi đè sau khi bạn duyệt xem trước.'.format(len(targets)),
                       fields=fields,require_selection=False,compact=True,apply_text='Xem trước',
                       settings_key='DataParameter_' + command)
        if response is None:
            return
        values = response[0]
        target = destinations[values['target']]
        if command == 'Number':
            direction = values['axis']
            plan = engine.number_plan(targets,target,axis=direction//2,reverse=bool(direction%2),
                                      start=values['start'],step=values['step'],digits=values['digits'],
                                      prefix=values['prefix'],suffix=values['suffix'])
        else:
            plan = engine.transfer_plan(targets,names[values['source']],target,reference)
        rows = ['ID {} · {}: {} → {}'.format(row['id'],row['name'],_display(doc,row,row['before']),_display(doc,row,row['after'])) for row in plan[:15]]
        if len(plan)>15:
            rows.append('… còn {} đối tượng.'.format(len(plan)-15))
        rows.append('Ghi {} giá trị? Một bước Undo cho cả lượt.'.format(len(plan)))
        if not forms.alert('\n'.join(rows),title=title,yes=True,no=True,ok=False):
            return
        count = engine.execute(doc,plan)
        forms.alert('Đã ghi {} giá trị. Có thể Undo cả lượt.'.format(count),title=title)
    except OperationCanceledException:
        return
    except Exception as error:
        script.get_logger().exception('Data / Parameter failed')
        forms.alert('Không hoàn tất: {}'.format(error),title=title)
