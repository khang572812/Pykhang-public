# -*- coding: utf-8 -*-
from __future__ import unicode_literals
__title__ = 'Xuất đơn\nống gió thử'
__doc__ = 'Xuất theo Excel Template: Data_Revit → Detail → DHCT. Chỉ các phần tử đang chọn, tôn theo MEP Config. Chỉ đọc model.'
__author__ = 'Pykhang'
import os
import re
import sys
import runpy
from pyrevit import revit, DB, UI, forms, script
from Microsoft.Win32 import SaveFileDialog
import settings_manager
import duct_order_export as exporter
import duct_order_rules


def open_mep_config():
    folder=os.path.abspath(os.path.join(os.path.dirname(__file__),'..','..','..',
        'Pykhang.tab','GEN.panel','MepConfig.pushbutton'))
    previous=list(sys.path)
    try:
        sys.path.insert(0,folder)
        runpy.run_path(os.path.join(folder,'script.py'),run_name='__main__')
    finally:
        sys.path[:]=previous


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
                message='Chọn EI RIÊNG cho phụ kiện {}\n{}\nỐng nối: {}\nLựa chọn này chỉ dùng cho lần xuất; có thể lưu theo phụ kiện trong MEP Config.'.format(
                    row['id'],row['family_type'],' / '.join(row['ei_choices'])))
            if answer is None:
                return None
            if answer in duct_order_rules.EI_VALUES:
                chosen_ei[row['uid']]=answer
                changed=True
        if changed:
            groups,issues=exporter.collect(doc,elements,settings_manager.load_settings('MepConfig',{}),chosen_ei)
            pending=exporter.pending_rows(issues)
        if not pending:
            return groups,issues
        message='Còn {} đối tượng cần bổ sung:\n\n{}\n\nĐề xuất: bổ sung Family/Type, cách xử lý và parameter trong MEP Config → Quy cách ống gió → Xuất đơn ống gió.\nNếu xuất lúc này, các đối tượng này vẫn nằm trong Data_Revit với trạng thái CHỜ BỔ SUNG; chưa được đưa vào DHCT.'.format(
            len(pending),'\n'.join('{} — {}: {}'.format(row['id'],row['family_type'],row['notes']) for row in pending[:8]))
        action=forms.CommandSwitchWindow.show(['Mở MEP Config để bổ sung','Xuất kèm dữ liệu chờ bổ sung','Hủy'],message=message)
        if action=='Mở MEP Config để bổ sung':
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
        len(elements),sum(g['quantity'] for g in groups),len(groups),len(exporter.pending_rows(issues)),len(issues),dialog.FileName),title='Pykhang — Xuất đơn ống gió')
    script.get_output().print_md('Đã xuất đơn thử: `{}`'.format(dialog.FileName))


if __name__=='__main__':
    try:main()
    except Exception as ex:
        script.get_logger().exception('Duct order export failed')
        forms.alert('Không xuất được đơn: {}'.format(ex),title='Pykhang — Xuất đơn ống gió',warn_icon=True)
