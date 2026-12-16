# -*- coding: utf-8 -*-
"""Model Health Check — cửa sổ (IronPython 2.7, pyRevit WPF).

Cửa sổ modal: thao tác chọn / cô lập / Pin / xoá chạy ngay trong ngữ cảnh lệnh.
"""
from __future__ import division

import datetime
import os
import re

from pyrevit import forms, script

import model_health_core as core
import model_health_revit as mh
import pk_styles
import settings_manager
import xlsx_tables

TITLE = u"Kiểm tra model"
HISTORY_KEY = "model_health_history"
DIR_KEY = "model_health_export"
logger = script.get_logger()


class CheckRow(object):
    def __init__(self, res):
        self.res = res
        self.Group = res["group"]
        self.Title = res["title"]
        sev = res["severity"]
        self.SeverityKey = sev
        self.SeverityText = (u"Lỗi khi quét" if res.get("error") else
                             u"Chưa quét" if res.get("skipped") else core.SEVERITY_TEXT[sev])
        metric = res["metric"]
        self.ValueText = u"N/A" if sev == core.NA else (u"{:g}".format(metric) if isinstance(metric, float)
                                                        else u"{:,}".format(metric))


class ItemRow(object):
    def __init__(self, item):
        self.item = item
        self.IsChecked = False
        self.Name = item["name"]
        self.Detail = item["detail"]


def save_path(title, filename, dir_key=DIR_KEY, file_filter="Excel workbook (*.xlsx)|*.xlsx", ext=".xlsx"):
    """Hộp Save As, nhớ thư mục lần trước theo dir_key. None nếu huỷ."""
    from Microsoft.Win32 import SaveFileDialog
    dialog = SaveFileDialog()
    dialog.Title = title
    dialog.Filter = file_filter
    dialog.DefaultExt = ext
    dialog.AddExtension = True
    dialog.OverwritePrompt = True
    dialog.FileName = re.sub(r'[<>:"/\\|?*]', "_", filename)
    last = (settings_manager.load_settings(dir_key, {"dir": ""}) or {}).get("dir")
    if last and os.path.isdir(last):
        dialog.InitialDirectory = last
    if dialog.ShowDialog() != True:  # noqa: E712 - .NET Nullable[bool]
        return None
    settings_manager.save_settings(dir_key, {"dir": os.path.dirname(dialog.FileName)})
    return dialog.FileName


class ModelHealthWindow(forms.WPFWindow):
    def __init__(self, uidoc):
        forms.WPFWindow.__init__(self, os.path.join(os.path.dirname(os.path.abspath(__file__)), "ModelHealthWindow.xaml"))
        pk_styles.apply(self)
        self.uidoc = uidoc
        self.doc = uidoc.Document
        self.results = []
        self.current = None
        self.points = 0
        self.previous = None
        self._logged = False
        self.lbl_model.Text = u"Model: {}".format(self.doc.Title)
        self.scan()

    # ------------------------------------------------------------ data
    def scan(self, keep_key=None, deep=False):
        self.results = mh.scan(self.doc, log=logger.warning, deep=deep)
        self.points = core.score(self.results)
        letter, label = core.grade_label(self.points)
        self.lbl_score.Text = str(self.points)
        self.lbl_grade.Text = u"Hạng {} · {}".format(letter, label)
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        history = settings_manager.load_settings(HISTORY_KEY, {}) or {}
        key = mh.model_key(self.doc)
        if not self._logged:  # chỉ ghi lịch sử lần quét đầu mỗi lần mở cửa sổ
            history, self.previous = core.push_history(history, key, stamp, self.points)
            self._logged = True
            settings_manager.save_settings(HISTORY_KEY, history)
        self.lbl_trend.Text = core.trend_text(self.points, self.previous or {})
        rows = [CheckRow(r) for r in self.results]
        self.dg_checks.ItemsSource = rows
        target = keep_key or (self.current["key"] if self.current else None)
        pick = next((r for r in rows if r.res["key"] == target), None)
        if pick is None:
            pick = next((r for r in rows if r.SeverityKey in (core.CRITICAL, core.WARNING)), rows[0] if rows else None)
        if pick is not None:
            self.dg_checks.SelectedItem = pick
            self.show(pick.res)
        bad = sum(1 for r in self.results if r["severity"] in (core.WARNING, core.CRITICAL))
        self.lbl_status.Text = u"Đã quét {} hạng mục · {} cần xử lý.".format(len(self.results), bad)

    def show(self, res):
        self.current = res
        self.lbl_title.Text = res["title"]
        desc = res["description"]
        if res.get("error"):
            desc += u"\nLỗi khi quét: {}".format(res["error"])
        if res.get("skipped"):
            desc += u"\nHạng mục này chậm trên model lớn nên chưa quét - bấm \"Quét sâu\" để quét."
        if res["severity"] != core.NA:
            desc += u"\nNgưỡng: cảnh báo ≥ {:g} · nghiêm trọng ≥ {:g} (trừ tối đa {:g} điểm).".format(
                res["warn_at"], res["crit_at"], res["penalty"])
        self.lbl_desc.Text = desc
        self.lbl_reco.Text = u"Khuyến nghị: " + res["recommendation"]
        self.dg_items.ItemsSource = [ItemRow(i) for i in res["items"]]
        self.btn_select.IsEnabled = self.btn_isolate.IsEnabled = bool(res["selectable"])
        self.btn_pin.IsEnabled = res["fix"] == "pin"
        self.btn_delete.IsEnabled = res["fix"] == "delete"

    def _checked_ids(self):
        self.dg_items.CommitEdit()
        ids = []
        for row in self.dg_items.ItemsSource or []:
            if row.IsChecked:
                ids.extend(row.item["ids"])
        return ids

    # ------------------------------------------------------------ events
    def header_drag(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass

    def close_click(self, sender, args):
        self.Close()

    def check_selected(self, sender, args):
        row = self.dg_checks.SelectedItem
        if row is not None:
            self.show(row.res)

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
        if row is not None and self.current and self.current["selectable"]:
            n = mh.select(self.uidoc, row.item["ids"])
            self.lbl_status.Text = u"Đã chọn {} đối tượng trong Revit.".format(n)

    def select_click(self, sender, args):
        ids = self._checked_ids()
        if not ids:
            forms.alert(u"Tích ít nhất một dòng.", title=TITLE)
            return
        self.lbl_status.Text = u"Đã chọn {} đối tượng trong Revit.".format(mh.select(self.uidoc, ids))

    def isolate_click(self, sender, args):
        ids = self._checked_ids()
        if not ids:
            forms.alert(u"Tích ít nhất một dòng.", title=TITLE)
            return
        try:
            n = mh.isolate(self.uidoc, ids)
            self.lbl_status.Text = u"Đã cô lập {} đối tượng trong view \"{}\" - Reset Temporary Hide/Isolate để trở lại.".format(
                n, self.doc.ActiveView.Name)
        except Exception as ex:
            forms.alert(u"View đang mở không cô lập được (hãy mở mặt bằng, mặt cắt hoặc 3D).\n{}".format(ex), title=TITLE)

    def pin_click(self, sender, args):
        ids = self._checked_ids()
        if not ids:
            forms.alert(u"Tích ít nhất một dòng.", title=TITLE)
            return
        done, skipped = mh.pin(self.doc, ids)
        self.scan()
        self.lbl_status.Text = u"Đã Pin {} · bỏ qua {}. Đã quét lại (Ctrl+Z để hoàn tác).".format(done, skipped)

    def delete_click(self, sender, args):
        ids = self._checked_ids()
        if not ids:
            forms.alert(u"Tích ít nhất một dòng.", title=TITLE)
            return
        if not forms.alert(u"Xoá {} đối tượng của hạng mục \"{}\"?\nCó thể Ctrl+Z trong Revit để hoàn tác.".format(
                len(ids), self.current["title"]), title=TITLE, yes=True, no=True):
            return
        done, skipped = mh.delete(self.doc, ids)
        self.scan()
        self.lbl_status.Text = u"Đã xoá {} · không xoá được {}. Đã quét lại (Ctrl+Z để hoàn tác).".format(done, skipped)

    def rescan_click(self, sender, args):
        self.scan()

    def deep_scan_click(self, sender, args):
        self.scan(deep=True)

    def export_click(self, sender, args):
        path = save_path(u"Xuất báo cáo kiểm tra model", u"{}_KiemTraModel.xlsx".format(self.doc.Title))
        if not path:
            return
        letter, label = core.grade_label(self.points)
        summary = [[r["group"], r["title"], r["metric"], core.SEVERITY_TEXT[r["severity"]], r["penalty"],
                    r["recommendation"]] for r in self.results]
        summary.insert(0, [u"", u"ĐIỂM SỨC KHOẺ", self.points, u"Hạng {} · {}".format(letter, label), u"", self.doc.Title])
        detail = []
        for r in self.results:
            for it in r["items"]:
                detail.append([r["title"], it["name"], it["detail"], u", ".join(str(i) for i in it["ids"][:20])])
        runs = (settings_manager.load_settings(HISTORY_KEY, {}) or {}).get(mh.model_key(self.doc)) or []
        history = [[x.get("date"), x.get("score")] for x in runs]
        try:
            xlsx_tables.write(path, [
                (u"Tong hop", [u"Nhóm", u"Hạng mục", u"Giá trị", u"Mức", u"Điểm trừ", u"Khuyến nghị"], summary,
                 [14, 42, 10, 14, 10, 70]),
                (u"Chi tiet", [u"Hạng mục", u"Đối tượng", u"Chi tiết", u"ID"], detail, [36, 60, 30, 40]),
                (u"Lich su", [u"Ngày", u"Điểm"], history, [20, 10]),
            ])
        except Exception as ex:
            forms.alert(u"Không ghi được file Excel:\n{}".format(ex), title=TITLE)
            return
        self.lbl_status.Text = u"Đã xuất: {}".format(path)


def run(uidoc):
    doc = uidoc.Document
    if doc.IsFamilyDocument:
        forms.alert(u"Công cụ chỉ dùng trong file dự án (.rvt).", title=TITLE)
        return
    ModelHealthWindow(uidoc).ShowDialog()
