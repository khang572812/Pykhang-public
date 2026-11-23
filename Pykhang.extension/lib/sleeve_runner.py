# -*- coding: utf-8 -*-
from __future__ import unicode_literals
from System.Collections.Generic import List
from pyrevit import revit,DB,UI,forms,script
from Autodesk.Revit.Exceptions import OperationCanceledException
from manage_ui import ask
import sleeve_openings as engine


class MepFilter(UI.Selection.ISelectionFilter):
    def AllowElement(self,e):return isinstance(e,engine.MEP)
    def AllowReference(self,r,p):return True


def run(cut=False):
    title='Sleeve + lỗ mở thật' if cut else 'Đặt sleeve'
    uidoc=revit.uidoc
    if not uidoc or uidoc.Document.IsFamilyDocument or uidoc.Document.IsReadOnly:
        forms.alert('Cần project Revit có thể chỉnh sửa.',title=title);return
    doc=uidoc.Document
    try:
        elements=[doc.GetElement(i) for i in uidoc.Selection.GetElementIds()]
        elements=[e for e in elements if isinstance(e,engine.MEP)]
        if not elements:
            refs=uidoc.Selection.PickObjects(UI.Selection.ObjectType.Element,MepFilter(),'Chọn các tuyến thẳng xuyên kết cấu. Finish để tiếp tục.')
            elements=[doc.GetElement(r.ElementId) for r in refs]
        if not elements:return
        links=[] if cut else sorted([l for l in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance) if l.GetLinkDocument()],key=lambda l:l.Name)
        fields=[('clearance','Khe hở mỗi phía ngoài bảo ôn (mm)','text','25'),
                ('protrusion','Nhô mỗi đầu khỏi kết cấu (mm)','text','25'),
                ('thickness','Chiều dày sleeve (mm)','text','2.5'),
                ('insulation','Tính bảo ôn đã có trong model','check',True)]
        if not cut:fields.insert(0,('link','Kết cấu cần kiểm tra','combo',0,['Model hiện hành']+[l.Name for l in links]))
        text='{} tuyến. Tìm giao cắt thật với tường, sàn và dầm. Sleeve tròn/chữ nhật đặt theo phương tuyến; chiều dài có tính góc xuyên.'.format(len(elements))
        text+='\nLệnh này CẮT KẾT CẤU trong model hiện hành bằng void của sleeve; có xem trước và một bước Undo.' if cut else '\nChỉ đặt sleeve phối hợp; chưa cắt kết cấu. Link được đọc, không sửa.'
        result=ask(title,text,fields=fields,require_selection=False,compact=True,settings_key='CutOpening' if cut else 'Sleeve',apply_text='Tìm giao cắt')
        if result is None:return
        v=result[0];values=engine.options(v['clearance'],v['protrusion'],v['thickness'],v['insulation'])
        index=v.get('link',0);link=links[index-1] if index else None
        jobs,duplicates=engine.prepare(doc,elements,values,link,cut)
        if not jobs:
            forms.alert('Không có giao cắt mới. Đã bỏ qua {} cặp tuyến/kết cấu có sleeve do công cụ tạo.'.format(duplicates),title=title);return
        rows=['{} sleeve mới; bỏ qua {} cặp đã có.'.format(len(jobs),duplicates)]
        for j in jobs[:12]:
            d=j['data'];size='Ø{:.1f}'.format(engine.mm(d['inner_w'])) if d['shape']=='round' else '{:.1f} × {:.1f}'.format(engine.mm(d['inner_w']),engine.mm(d['inner_h']))
            rows.append('Tuyến {} → kết cấu {} · lòng {} mm · dài {:.1f} mm'.format(doc.GetElement(j['source']).Id.Value,(link.GetLinkDocument() if link else doc).GetElement(j['host']).Id.Value,size,engine.mm(j['length'])))
        if len(jobs)>12:rows.append('… còn {} sleeve.'.format(len(jobs)-12))
        rows.append('Tiếp tục đặt sleeve và CẮT kết cấu?' if cut else 'Tiếp tục chỉ đặt sleeve?')
        if not forms.alert('\n'.join(rows),title=title,yes=True,no=True,ok=False):return
        ids=engine.execute(doc,jobs,cut)
        try:uidoc.Selection.SetElementIds(List[DB.ElementId](ids))
        except Exception:script.get_logger().warning('Đã tạo sleeve; không đổi được selection.')
        forms.alert('Đã tạo {} sleeve{}. Có thể Undo cả lượt.'.format(len(ids),' và cắt kết cấu' if cut else ''),title=title)
    except OperationCanceledException:return
    except Exception as error:
        script.get_logger().exception('Sleeve/opening failed')
        forms.alert('Không hoàn tất: {}'.format(error),title=title)
