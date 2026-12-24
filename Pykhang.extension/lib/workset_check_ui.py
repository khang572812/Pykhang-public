# -*- coding: utf-8 -*-
"""Workset Check - cửa sổ (IronPython 2.7, pyRevit WPF)."""
import os

from pyrevit import forms

import model_health_revit as mh
import pk_styles
import workset_check_core as core
import workset_check_revit as wr
import xlsx_tables
from model_health_ui import save_path

TITLE = u"Kiểm tra workset"
DIR_KEY = "workset_check_export"


class ItemRow(object):
    def __init__(self, row):
        self.row = row
        self.IsChecked = row["status"] == core.WRONG
        self.StatusKey = row["status"]
        self.StatusText = core.STATUS_TEXT[row["status"]]
        self.Name = row["name"]
        self.Id = row["id"]
        self.System = row["system"]
        self.Current = row["current"]
        self.Expected = row["expected"]
        self.Reason = row["reason"]


class RuleRow(object):
    def __init__(self, part, key, group, label, choice):
        self.part, self.key = part, key
        self.Group, self.Label, self.Choice = group, label, choice


class WorksetCheckWindow(forms.WPFWindow):
    def __init__(self, uidoc):
        forms.WPFWindow.__init__(self, os.path.join(os.path.dirname(os.path.abspath(__file__)), "WorksetCheckWindow.xaml"))
        pk_styles.apply(self)
        self.uidoc = uidoc
        self.doc = uidoc.Document
        self.rows = []
        self.rules = wr.load_rules(self.doc)
        self._ready = False
        self.cb_scope.ItemsSource = [label for _k, label in wr.SCOPES]
        self.cb_scope.SelectedIndex = 0
        self._ready = True
        self.fill_rules()
        if core.is_empty(self.rules):
            self.tabs.SelectedIndex = 1
            self.lbl_status.Text = u"Dự án chưa có luật workset: gán workset cho từng System Type / nhóm rồi bấm \"Lưu luật và quét\"."
        else:
            self.scan()

    # ------------------------------------------------------------ data
    def fill_rules(self):
        worksets = wr.user_worksets(self.doc)
        self.col_workset.ItemsSource = [core.UNSET, core.IGNORE] + sorted(worksets.values())
        rows = []
        for uid, name, group in wr.system_types(self.doc):
            rows.append(RuleRow("system_types", uid, group, name,
                                core.choice_of(self.rules["system_types"].get(uid), worksets)))
        for key, label in core.CATEGORY_GROUPS:
            rows.append(RuleRow("categories", key, u"Theo nhóm đối tượng", label,
                                core.choice_of(self.rules["categories"].get(key), worksets)))
        self.dg_rules.ItemsSource = rows

    def scan(self):
        scope = wr.SCOPES[max(self.cb_scope.SelectedIndex, 0)][0]
        try:
            rows, counts = wr.scan(self.doc, self.rules, scope, self.doc.ActiveView)
        except Exception as ex:
            if scope != "view":
                raise
            forms.alert(u"View đang mở không quét được (hãy mở mặt bằng, mặt cắt hoặc 3D).\n{}".format(ex), title=TITLE)
            return
        self.rows = [ItemRow(r) for r in rows]
        self.show_rows()
        self.lbl_summary.Text = u"{}: sai {} · cần xem {} · đúng {}".format(
            wr.SCOPES[max(self.cb_scope.SelectedIndex, 0)][1], counts.get(core.WRONG, 0), counts.get(core.REVIEW, 0), counts.get(core.OK, 0))
        unmapped = counts.get(core.UNMAPPED, 0)
        self.lbl_status.Text = (u"{} đối tượng thuộc hệ/nhóm chưa gán luật - xem tab \"Luật workset\".".format(unmapped)
                                if unmapped else u"Đã quét xong.")

    def show_rows(self):
        self.dg_items.CommitEdit()
        review = bool(self.chk_review.IsChecked)
        self.dg_items.ItemsSource = [r for r in self.rows if review or r.StatusKey == core.WRONG]

    def _checked(self):
        self.dg_items.CommitEdit()
        return [r for r in self.dg_items.ItemsSource or [] if r.IsChecked]

    # ------------------------------------------------------------ events
    def header_drag(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass

    def close_click(self, sender, args):
        self.Close()

    def scope_changed(self, sender, args):
        if self._ready and not core.is_empty(self.rules):
            self.scan()

    def filter_click(self, sender, args):
        self.show_rows()

    def _set_all(self, value):
        for row in self.dg_items.ItemsSource or []:
            row.IsChecked = value
        self.dg_items.Items.Refresh()

    def check_all_click(self, sender, args):
        self._set_all(True)

    def uncheck_all_click(self, sender, args):
        self._set_all(False)

    def item_double_click(self, sender, args):
        row = self.dg_items.SelectedItem
        if row is not None:
            mh.select(self.uidoc, [row.Id])

    def _ids(self):
        ids = [r.Id for r in self._checked()]
        if not ids:
            forms.alert(u"Tích ít nhất một dòng.", title=TITLE)
        return ids

    def select_click(self, sender, args):
        ids = self._ids()
        if ids:
            self.lbl_status.Text = u"Đã chọn {} đối tượng trong Revit.".format(mh.select(self.uidoc, ids))

    def isolate_click(self, sender, args):
        ids = self._ids()
        if not ids:
            return
        try:
            n = mh.isolate(self.uidoc, ids)
            self.lbl_status.Text = u"Đã cô lập {} đối tượng - Reset Temporary Hide/Isolate để trở lại.".format(n)
        except Exception as ex:
            forms.alert(u"View đang mở không cô lập được (hãy mở mặt bằng, mặt cắt hoặc 3D).\n{}".format(ex), title=TITLE)

    def rescan_click(self, sender, args):
        self.scan()

    def move_click(self, sender, args):
        rows = [r.row for r in self._checked() if r.StatusKey == core.WRONG]
        if not rows:
            forms.alert(u"Tích ít nhất một dòng \"Sai workset\" (mục \"Cần xem\" phải tự xử lý).", title=TITLE)
            return
        with forms.ProgressBar(title=u"Chuyển workset {value}/{max_value}", cancellable=True) as bar:
            def progress(n, total):
                bar.update_progress(n, total)
                return bar.cancelled
            done, failed = wr.move(self.doc, rows, progress)
        self.scan()
        msg = u"Đã chuyển {} đối tượng (Ctrl+Z để hoàn tác).".format(done)
        if failed:
            msg += u" Không chuyển được {}.".format(len(failed))
            reasons = {}
            for _i, why in failed:
                reasons[why] = reasons.get(why, 0) + 1
            top = sorted(reasons.items(), key=lambda x: -x[1])[:6]
            forms.alert(msg + u"\n" + u"\n".join(u"{} × {}".format(n, why) for why, n in top), title=TITLE)
        self.lbl_status.Text = msg

    def export_click(self, sender, args):
        path = save_path(u"Xuất danh sách sai workset", u"{}_KiemTraWorkset.xlsx".format(self.doc.Title), DIR_KEY)
        if not path:
            return
        data = [[r.StatusText, r.Name, r.Id, r.System, r.Current, r.Expected, r.Reason] for r in self.rows]
        try:
            xlsx_tables.write(path, [(u"Workset", [u"Trạng thái", u"Đối tượng", u"ID", u"Hệ / nhóm", u"Workset hiện tại",
                                                   u"Workset đúng", u"Ghi chú"], data, [14, 50, 12, 30, 24, 24, 40])])
        except Exception as ex:
            forms.alert(u"Không ghi được file Excel:\n{}".format(ex), title=TITLE)
            return
        self.lbl_status.Text = u"Đã xuất: {}".format(path)

    def save_rules_click(self, sender, args):
        self.dg_rules.CommitEdit()
        worksets = wr.user_worksets(self.doc)
        rules = {"system_types": {}, "categories": {}}
        for row in self.dg_rules.ItemsSource or []:
            entry = core.entry_from_choice(row.Choice, worksets, row.Label)
            old = self.rules[row.part].get(row.key)
            if entry is None and old and not old.get("ignore") and core.resolve(old, worksets) is None:
                entry = old  # workset trong luật đã mất: giữ luật cũ để vẫn báo "Cần xem"
            if entry is not None:
                rules[row.part][row.key] = entry
        err = wr.save_rules(self.doc, rules)
        if err:
            forms.alert(u"Không lưu được luật workset:\n{}".format(err), title=TITLE)
            return
        self.rules = core.normalize(rules)
        self.tabs.SelectedIndex = 0
        self.scan()


def run(uidoc):
    doc = uidoc.Document
    if doc.IsFamilyDocument:
        forms.alert(u"Công cụ chỉ dùng trong file dự án (.rvt).", title=TITLE)
        return
    if not doc.IsWorkshared:
        forms.alert(u"Model chưa bật Worksharing nên không có workset để kiểm.", title=TITLE)
        return
    WorksetCheckWindow(uidoc).ShowDialog()
