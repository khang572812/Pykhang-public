# -*- coding: utf-8 -*-
"""Style Transfer — cửa sổ (IronPython 2.7, pyRevit WPF)."""
import os

from pyrevit import forms, script

import pk_styles
import settings_manager
import style_transfer_core as core
import style_transfer_revit as st

TITLE = u"Hợp nhất kiểu"
SETTINGS_KEY = "style_transfer"
ALL_SUB = u"(Tất cả)"
logger = script.get_logger()


class StyleRow(object):
    def __init__(self, item):
        self.item = item
        self.IsChecked = False
        self.Name = item["name"]
        self.Info = item["info"]
        self.Usage = item["usage"]
        self.Note = u"Hệ thống" if item["builtin"] else (u"Không dùng" if not item["usage"] else u"")


class StyleTransferWindow(forms.WPFWindow):
    def __init__(self, uidoc):
        forms.WPFWindow.__init__(self, os.path.join(os.path.dirname(os.path.abspath(__file__)), "StyleTransferWindow.xaml"))
        pk_styles.apply(self)
        self.doc = uidoc.Document
        self.items = []
        self.ready = False
        saved = settings_manager.load_settings(SETTINGS_KEY, {"kind": "dim", "purge": True}) or {}
        self.cb_purge.IsChecked = bool(saved.get("purge", True))
        for k in core.KINDS:
            self.cb_kind.Items.Add(core.KIND_LABELS[k])
        self.tb_search.TextChanged += self.filter_changed
        self.ready = True
        kind = saved.get("kind")
        self.cb_kind.SelectedIndex = list(core.KINDS).index(kind) if kind in core.KINDS else 0

    @property
    def kind(self):
        return core.KINDS[max(0, self.cb_kind.SelectedIndex)]

    def load(self):
        self.items = st.list_styles(self.doc, self.kind)
        subs = sorted(set(it["sub"] for it in self.items if it["sub"]))
        self.ready = False
        self.cb_sub.Items.Clear()
        self.cb_sub.Items.Add(ALL_SUB)
        for s in subs:
            self.cb_sub.Items.Add(s)
        self.cb_sub.SelectedIndex = 0
        self.cb_sub.IsEnabled = bool(subs)
        self.ready = True
        self.refresh()

    def refresh(self):
        sub = self.cb_sub.SelectedItem
        sub = None if sub in (None, ALL_SUB) else sub
        shown = core.filter_items(self.items, sub, self.tb_search.Text, bool(self.cb_unused.IsChecked))
        checked = set(r.item["id"] for r in (self.dg_source.ItemsSource or []) if r.IsChecked)
        rows = []
        for it in shown:
            row = StyleRow(it)
            row.IsChecked = it["id"] in checked
            rows.append(row)
        self.dg_source.ItemsSource = rows
        self.dg_target.ItemsSource = [StyleRow(it) for it in core.filter_items(self.items, sub)]
        self.update_summary()

    def _sources(self):
        try:
            self.dg_source.CommitEdit()
            self.dg_source.CommitEdit()
        except Exception:
            pass
        return [r.item["id"] for r in (self.dg_source.ItemsSource or []) if r.IsChecked]

    def update_summary(self):
        target = self.dg_target.SelectedItem
        if target is None:
            self.lbl_summary.Text = u"Chưa chọn kiểu đích."
            return
        self.lbl_summary.Text = u"Đích: {}".format(target.Name)

    # ------------------------------------------------------------ events
    def header_drag(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass

    def close_click(self, sender, args):
        settings_manager.save_settings(SETTINGS_KEY, {"kind": self.kind, "purge": bool(self.cb_purge.IsChecked)})
        self.Close()

    def kind_changed(self, sender, args):
        if self.ready:
            self.load()

    def filter_changed(self, sender, args):
        if getattr(self, "ready", False):
            self.refresh()

    def target_changed(self, sender, args):
        self.update_summary()

    def _set_all(self, value):
        for r in self.dg_source.ItemsSource or []:
            r.IsChecked = value
        self.dg_source.Items.Refresh()

    def check_all_click(self, sender, args):
        self._set_all(True)

    def uncheck_all_click(self, sender, args):
        self._set_all(False)

    def merge_click(self, sender, args):
        target = self.dg_target.SelectedItem
        source_ids = self._sources()
        sources, mismatched, err = core.plan_merge(self.items, source_ids, target.item["id"] if target else None,
                                                   self.kind)
        if err:
            forms.alert(err, title=TITLE)
            return
        purge = bool(self.cb_purge.IsChecked)
        msg = core.summary_text(sources, target.item)
        if mismatched:
            msg += u"\nBỏ qua {} kiểu khác loại con với kiểu đích.".format(len(mismatched))
        if purge:
            msg += u"\nSau khi chuyển sẽ xoá các kiểu nguồn không còn dùng."
        if not forms.alert(msg + u"\n(Ctrl+Z trong Revit để hoàn tác.)", title=TITLE, yes=True, no=True):
            return
        try:
            stats = st.merge(self.doc, self.kind, self.items, source_ids, target.item["id"], purge)
        except Exception as ex:
            logger.error(u"Style Transfer: {}".format(ex))
            self.lbl_result.Text = u"Có lỗi - mô hình không bị thay đổi:\n{}".format(ex)
            return
        self.lbl_result.Text = u"\n".join(core.result_lines(stats)) + u"\n(Ctrl+Z để hoàn tác)"
        self.load()


def run(uidoc):
    if uidoc.Document.IsFamilyDocument:
        forms.alert(u"Công cụ chỉ dùng trong file dự án (.rvt).", title=TITLE)
        return
    StyleTransferWindow(uidoc).ShowDialog()
