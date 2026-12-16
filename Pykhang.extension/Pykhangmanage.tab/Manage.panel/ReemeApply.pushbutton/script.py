# -*- coding: utf-8 -*-
"""Pick a *.revit-changes.json from REEME BIM VIEW, preview it, then apply it: one Transaction per
change inside one TransactionGroup, so a single Ctrl+Z undoes the whole set."""
from __future__ import unicode_literals

from pyrevit import forms, revit, script

import reeme_apply

doc = revit.doc
output = script.get_output()

path = forms.pick_file(file_ext="json", title="Chọn file thay đổi từ REEME BIM VIEW")
if not path:
    script.exit()

try:
    payload = reeme_apply.load_change_set(path)
except Exception as error:
    forms.alert("{0}".format(error), title="REEME", exitscript=True)

source = payload.get("model", {}).get("source", "")
preview = reeme_apply.apply_in_revit(doc, payload, dry_run=True)
ready = [item for item in preview if item["status"] == reeme_apply.APPLIED]
message = "File: {0}\nMô hình nguồn: {1}\nMô hình đang mở: {2}\n\nKiểm tra: {3}".format(
    path, source, doc.Title, reeme_apply.summarize(preview) or "không có thay đổi")
if not ready:
    forms.alert(message + "\n\nKhông có thay đổi nào ghi được.", title="REEME")
    results = preview
else:
    if not forms.alert(message + "\n\nGhi {0} thay đổi vào mô hình?".format(len(ready)),
                       title="REEME", yes=True, no=True):
        script.exit()
    results = reeme_apply.apply_in_revit(doc, payload)

output.print_md("## REEME · áp thay đổi\n{0}".format(reeme_apply.summarize(results)))
rows = []
for item in results:
    element_id = item.get("elementId")
    link = output.linkify(revit.DB.ElementId(int(element_id))) if element_id else item.get("uniqueId")
    rows.append([link, reeme_apply.describe(item), reeme_apply.STATUS_LABELS[item["status"]], item.get("message")])
output.print_table(rows, columns=["Cấu kiện", "Thay đổi", "Kết quả", "Chi tiết"])
