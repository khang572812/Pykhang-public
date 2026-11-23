# -*- coding: utf-8 -*-
from __future__ import unicode_literals
from pyrevit import revit, DB, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException
from manage_ui import ask
import shared_parameter as engine


def run(mode):
    title = 'Shared Parameter · {}'.format(mode)
    doc = revit.doc
    if doc is None or doc.IsReadOnly or (mode=='Model' and doc.IsFamilyDocument):
        forms.alert('Cần tài liệu Revit có thể chỉnh sửa phù hợp với lệnh.',title=title)
        return
    try:
        path = forms.pick_file(file_ext='txt',title='Chọn file Shared Parameter')
        if not path:
            return
        definitions = engine.definitions(doc.Application,path)
        if not definitions:
            raise ValueError('File không có định nghĩa tham số.')
        fields = [('definition','Định nghĩa từ file .txt','combo',0,['{} / {} · {}'.format(g,d.Name,d.GUID) for g,d in definitions]),
                  ('scope','Phạm vi tham số','combo',0,['Instance','Type']),
                  ('seed','Giá trị ban đầu (để trống: chỉ thêm tham số)','text','')]
        selected = [doc.GetElement(i) for i in revit.uidoc.Selection.GetElementIds()]
        records = None
        selected_indices = None
        if mode=='Model':
            cats = sorted([c for c in doc.Settings.Categories if c.AllowsBoundParameters and c.CategoryType==DB.CategoryType.Model],key=lambda c:c.Name)
            records = [dict(label=c.Name,category=c) for c in cats]
            selected_cat_ids = set(int(e.Category.Id.Value) for e in selected if e and e.Category)
            selected_indices = [i for i,c in enumerate(cats) if int(c.Id.Value) in selected_cat_ids]
            description = 'Chọn Category để thêm binding mới. Giá trị ban đầu chỉ ghi cho đối tượng đang chọn; Type dùng chung sẽ ảnh hưởng mọi instance của Type đó. Giá trị số theo Units của project.'
        else:
            families = []
            if not doc.IsFamilyDocument:
                families = sorted([f for f in DB.FilteredElementCollector(doc).OfClass(DB.Family) if f.IsEditable and not f.IsInPlace],key=lambda f:f.Name)
                if not families:
                    raise ValueError('Project không có Family loadable chỉnh sửa được.')
                selected_family_ids = set(int(e.Symbol.Family.Id.Value) for e in selected if isinstance(e,DB.FamilyInstance))
                default = next((i for i,f in enumerate(families) if int(f.Id.Value) in selected_family_ids),0)
                fields.insert(0,('family','Family cần thêm tham số','combo',default,[f.Name for f in families]))
            description = 'Thêm một Shared Parameter cho Family. Giá trị tùy chọn là mặc định cho TẤT CẢ Type trong Family, theo Units của Family. Khi nạp lại, giữ giá trị ghi đè cũ và không lưu đè file RFA nguồn.'
        result = ask(title,description,fields=fields,records=records,selected=selected_indices,
                     require_selection=mode=='Model',checkbox_selection=True,compact=True,apply_text='Xem trước',
                     settings_key='SharedParameter_' + mode)
        if result is None:
            return
        values,chosen = result
        definition = definitions[values['definition']][1]
        instance = values['scope']==0
        seed = values['seed'] if values['seed'] else None
        detail = '\n'.join(r['label'] for r in chosen) if mode=='Model' else (doc.Title if doc.IsFamilyDocument else families[values['family']].Name)
        preview = '{}\nGUID: {}\n{}\n{}\nGiá trị ban đầu: {}\n\nTiếp tục?'.format(
            definition.Name,definition.GUID,'Instance' if instance else 'Type',detail,seed if seed is not None else '(chỉ thêm tham số)')
        if not forms.alert(preview,title=title,yes=True,no=True,ok=False):
            return
        if mode=='Model':
            count = engine.bind_model(doc,definition,[r['category'] for r in chosen],instance,selected,seed)
            text = 'Đã thêm Shared Parameter cho {} Category.'.format(count)
        elif doc.IsFamilyDocument:
            engine.add_family_parameter(doc,definition,instance,seed,path)
            text = 'Đã thêm Shared Parameter trong Family hiện hành. Bạn có thể lưu/nạp Family khi cần.'
        else:
            engine.edit_loaded_family(doc,families[values['family']],definition,instance,seed,path)
            text = 'Đã thêm Shared Parameter và nạp lại Family trong project.'
        forms.alert(text+' Có thể Undo cả lượt.',title=title)
    except OperationCanceledException:
        return
    except Exception as error:
        script.get_logger().exception('Shared Parameter failed')
        forms.alert('Không hoàn tất: {}'.format(error),title=title)
