# -*- coding: utf-8 -*-
from __future__ import unicode_literals
__title__ = 'Xuất đơn\nống gió thử'
__doc__ = 'Xuất theo Excel Template: Data_Revit → Detail → DHCT. Chỉ các phần tử đang chọn, tôn theo MEP Setting. Chỉ ghi vào dự án khi đồng ý lưu EI riêng của phụ kiện.'
__author__ = 'Pykhang'
import os
import re
import sys
import runpy
from pyrevit import revit, DB, UI, forms, script
from Microsoft.Win32 import SaveFileDialog
import settings_manager
import duct_joint_project
import mep_setting_access
import duct_order_export as exporter
import duct_order_rules


def open_mep_config():
    folder=os.path.abspath(os.path.join(os.path.dirname(__file__),'..','..','..',
        'Pykhang.tab','GEN.panel','col1.stack','MepConfig.pushbutton'))
    previous=list(sys.path)
    try:
        sys.path.insert(0,folder)
        runpy.run_path(os.path.join(folder,'script.py'),run_name='__main__')
    finally:
        sys.path[:]=previous


def review_saved_ei(doc, elements):
    """Fittings whose EI was stored earlier: keep it, or drop it so that it is asked again."""
    saved=duct_joint_project.saved_element_ei(doc)
    uids=[e.UniqueId for e in elements if e.UniqueId in saved]
    if not uids:
        return
    again='Bỏ EI đã lưu và chọn lại'
    if forms.CommandSwitchWindow.show(['Dùng EI đã lưu',again],
            message='{} phụ kiện đang chọn có EI riêng đã lưu trong dự án.'.format(len(uids)))==again:
        duct_joint_project.save_element_ei(doc,dict((uid,'') for uid in uids))


def setup_text(doc):
    """What MEP Setting still misses for this order; '' when it is complete."""
    notes=mep_setting_access.setup_notes(doc,None,('duct_order',))
    return '\n\n'+'\n'.join(notes) if notes else ''


def offer_to_save_ei(doc, chosen_ei):
    if not chosen_ei or not forms.alert('Lưu EI vừa chọn của {} phụ kiện vào dự án?\nLần xuất sau sẽ không hỏi lại các phụ kiện này.'.format(len(chosen_ei)),
                                       title='Pykhang — Xuất đơn ống gió',yes=True,no=True):
        return
    try:
        duct_joint_project.save_element_ei(doc,chosen_ei)
    except Exception as ex:
        forms.alert('Chưa lưu được EI, vẫn dùng cho lần xuất này.\n{}'.format(ex),title='Pykhang — Xuất đơn ống gió')


def resolve_before_export(doc, elements):
    """Explicitly ask about missing facts. Esc cancels; no automatic omission."""
    chosen_ei={}
    while True:
        groups,issues=exporter.collect(doc,elements,settings_manager.load_settings('MepConfig',{}),chosen_ei)
        pending=exporter.pending_rows(issues)
        changed=False
        for row in pending:
            if not row.get('ei_choices'):
                continue
            answer=forms.CommandSwitchWindow.show(list(duct_order_rules.EI_VALUES)+['Để chờ bổ sung'],
                message='Chọn EI RIÊNG cho phụ kiện {}\n{}\nỐng nối: {}\nDùng cho lần xuất này; chọn xong sẽ hỏi có lưu vào dự án không.'.format(
                    row['id'],row['family_type'],' / '.join(row['ei_choices'])))
            if answer is None:
                return None
            if answer in duct_order_rules.EI_VALUES:
                chosen_ei[row['uid']]=answer
                changed=True
        if changed:
            offer_to_save_ei(doc,chosen_ei)
            groups,issues=exporter.collect(doc,elements,settings_manager.load_settings('MepConfig',{}),chosen_ei)
            pending=exporter.pending_rows(issues)
        if not pending:
            return groups,issues
        message='Còn {} đối tượng cần bổ sung:\n\n{}\n\nĐề xuất: bổ sung Family/Type, cách xử lý và parameter ở MEP Setting → Xuất đơn ống gió.\nNếu xuất lúc này, các đối tượng này vẫn nằm trong Data_Revit với trạng thái CHỜ BỔ SUNG; chưa được đưa vào DHCT.'.format(
            len(pending),'\n'.join('{} — {}: {}'.format(row['id'],row['family_type'],row['notes']) for row in pending[:8]))+setup_text(doc)
        action=forms.CommandSwitchWindow.show(['Mở MEP Setting để bổ sung','Xuất kèm dữ liệu chờ bổ sung','Hủy'],message=message)
        if action=='Mở MEP Setting để bổ sung':
            open_mep_config()
        elif action=='Xuất kèm dữ liệu chờ bổ sung':
            return groups,issues
        else:
            return None


def main():
    doc=revit.doc
    if doc is None or doc.IsFamilyDocument:
        forms.alert('Hãy mở dự án và chọn ống gió/phụ kiện cần đặt hàng.',title='Pykhang — Xuất đơn ống gió')
        return
    elements=[doc.GetElement(i) for i in revit.uidoc.Selection.GetElementIds()]
    if not elements:
        forms.alert('Chọn các ống gió và phụ kiện cần xuất trước khi bấm nút.',title='Pykhang — Xuất đơn ống gió')
        return
    review_saved_ei(doc,elements)
    result=resolve_before_export(doc,elements)
    if result is None:return
    groups,issues=result
    dialog=SaveFileDialog()
    dialog.Title='Xuất đơn ống gió theo Excel Template — bản thử'
    dialog.Filter='Excel workbook (*.xlsx)|*.xlsx'
    dialog.DefaultExt='.xlsx';dialog.AddExtension=True;dialog.OverwritePrompt=True
    dialog.FileName=re.sub(r'[<>:"/\\|?*]','_',doc.Title)+'_DonOngGio_Thu.xlsx'
    if dialog.ShowDialog()!=True:return
    exporter.write(dialog.FileName,groups,issues,doc.Title,len(elements))
    forms.alert('Đã nhận {} đối tượng. Đưa vào DHCT: {} cấu kiện / {} dòng.\nChờ bổ sung trong Data_Revit: {} đối tượng.\nCó {} ghi chú cần kiểm tra.\nThông tin đầu đơn để trống để nhập trong Excel.\n\n{}'.format(
        len(elements),sum(g['quantity'] for g in groups),len(groups),len(exporter.pending_rows(issues)),len(issues),dialog.FileName)+setup_text(doc),title='Pykhang — Xuất đơn ống gió')
    script.get_output().print_md('Đã xuất đơn thử: `{}`'.format(dialog.FileName))


if __name__=='__main__':
    try:main()
    except Exception as ex:
        script.get_logger().exception('Duct order export failed')
        forms.alert('Không xuất được đơn: {}'.format(ex),title='Pykhang — Xuất đơn ống gió',warn_icon=True)
