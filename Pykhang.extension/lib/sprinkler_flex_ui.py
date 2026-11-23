# -*- coding: utf-8 -*-
"""Shared options and pick loop for the three PLUMBING sprinkler commands."""
from __future__ import unicode_literals

import os

from pyrevit import DB, UI, forms, script
from Autodesk.Revit.DB.Plumbing import Pipe, FlexPipeType
from Autodesk.Revit.Exceptions import OperationCanceledException

import conn_utils as cu
import pk_styles
import settings_manager
import sprinkler_flex_rules as rules
import sprinkler_flex_runner as runner
from pick_loop import run_until_cancel


TITLES = {1: "1 · Kép đứng trên ống chính", 2: "2 · Nhánh cứng + kép đứng",
          3: "3 · Đoạn đứng + kép ngang"}
ROUTES = {1: "Giữa ống: tê lên; click trong 100 mm từ đầu hở: co lên → kép đứng → ống mềm → đầu phun",
          2: "Ống chính → tê lên → đứng H → co → ngang A → co lên → kép → ống mềm → đầu phun",
          3: "Ống chính → tê lên → đứng H → co ra ngang → kép → ống mềm → đầu phun"}
DEFAULTS = {"diameter_mm": 25.0, "rise_mm": 300.0, "branch_mm": 300.0,
            "arch_mm": 200.0, "flex_name": "", "nipple_name": "",
            "batch": False, "radius_mm": 2000.0}


def _name(element):
    param = element.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
    return param.AsString() if param else DB.Element.Name.GetValue(element)


class OptionsWindow(forms.WPFWindow):
    def __init__(self, doc, mode):
        forms.WPFWindow.__init__(self, os.path.join(os.path.dirname(__file__), "SprinklerFlexWindow.xaml"))
        pk_styles.apply(self)
        self.options = None
        self.mode = mode
        self.key = "sprinkler_flex_{}".format(mode)
        self.saved = settings_manager.load_settings(self.key, DEFAULTS)
        self.txt_title.Text = "Ống mềm PCCC · " + TITLES[mode]
        self.txt_route.Text = ROUTES[mode]
        self.flexes = sorted([(_name(t), t.Id) for t in
                              DB.FilteredElementCollector(doc).OfClass(FlexPipeType)], key=lambda p: p[0])
        self.nipples = sorted([("{} : {}".format(t.Family.Name, _name(t)), t.Id) for t in
                               DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol)
                               .OfCategory(DB.BuiltInCategory.OST_PipeFitting)], key=lambda p: p[0])
        self._fill(self.cb_flex, self.flexes, self.saved["flex_name"])
        preferred = self.saved["nipple_name"]
        if not preferred:
            preferred = next((name for name, eid in self.nipples if "kép" in name.lower()), "")
        self._fill(self.cb_nipple, self.nipples, preferred)
        for name in ("diameter", "rise", "branch", "arch"):
            getattr(self, "tb_" + name).Text = str(self.saved[name + "_mm"])
        self.tb_rise.IsEnabled = self.lbl_rise.IsEnabled = mode != 1
        self.tb_branch.IsEnabled = self.lbl_branch.IsEnabled = mode == 2
        self.ck_batch.IsChecked = bool(self.saved["batch"])
        self.tb_radius.Text = str(self.saved["radius_mm"])

    def _fill(self, combo, choices, saved):
        for label, eid in choices:
            combo.Items.Add(label)
        names = [p[0] for p in choices]
        combo.SelectedIndex = names.index(saved) if saved in names else (0 if names else -1)

    def drag_header(self, sender, event):
        self.DragMove()

    def cancel_click(self, sender, event):
        self.Close()

    def run_click(self, sender, event):
        try:
            if self.cb_flex.SelectedIndex < 0 or self.cb_nipple.SelectedIndex < 0:
                raise ValueError("Cần load FlexPipeType và family kép Pipe Fittings vào model trước.")
            data = dict(self.saved)
            data["batch"] = bool(self.ck_batch.IsChecked)
            if data["batch"]:
                data["radius_mm"] = rules.positive_mm(self.tb_radius.Text, "Bán kính tìm tuyến")
            for name in ("diameter", "arch") + (("rise",) if self.mode != 1 else ()) + (("branch",) if self.mode == 2 else ()):
                data[name + "_mm"] = rules.positive_mm(getattr(self, "tb_" + name).Text, name)
            if data["arch_mm"] < 100 or (self.mode != 1 and data["rise_mm"] < 100) or (self.mode == 2 and data["branch_mm"] < 100):
                raise ValueError("Độ vồng, chiều cao H và nhánh A đang dùng phải từ 100 mm.")
            data["flex_name"], flex_id = self.flexes[self.cb_flex.SelectedIndex]
            data["nipple_name"], nipple_id = self.nipples[self.cb_nipple.SelectedIndex]
            settings_manager.save_settings(self.key, data)
            data.update(flex_id=flex_id, nipple_id=nipple_id)
            self.options = data
            self.Close()
        except ValueError as exc:
            forms.alert(str(exc), title="Ống mềm PCCC")


class SprinklerFilter(UI.Selection.ISelectionFilter):
    def AllowElement(self, elem):
        return elem.Category is not None and cu.get_id_val(elem.Category.Id) == int(DB.BuiltInCategory.OST_Sprinklers)

    def AllowReference(self, reference, point):
        return False


class PipeFilter(UI.Selection.ISelectionFilter):
    def AllowElement(self, elem):
        return isinstance(elem, Pipe)

    def AllowReference(self, reference, point):
        return False


class BatchFilter(UI.Selection.ISelectionFilter):
    def AllowElement(self, elem):
        return isinstance(elem, Pipe) or SprinklerFilter().AllowElement(elem)

    def AllowReference(self, reference, point):
        return False


def _run_batch(uidoc, mode, options):
    try:
        elements = list(uidoc.Selection.PickElementsByRectangle(
            BatchFilter(), "Quét chọn ống nhánh chữa cháy và các đầu phun cần nối — ESC hủy"))
    except OperationCanceledException:
        return
    pipe_ids = sorted(set(e.Id for e in elements if isinstance(e, Pipe)), key=cu.get_id_val)
    head_ids = sorted(set(e.Id for e in elements if SprinklerFilter().AllowElement(e)), key=cu.get_id_val)
    if not pipe_ids or not head_ids:
        forms.alert("Cần quét chọn cả ống nhánh và đầu phun.", title="Ống mềm PCCC")
        return
    with forms.ProgressBar(title="Nối đầu phun {value}/{max_value}", cancellable=True) as bar:
        def progress(index, total):
            bar.update_progress(index, total)
            return not bar.cancelled

        result = runner.run_batch(uidoc.Document, head_ids, pipe_ids, mode, options, progress)
        bar.update_progress(len(result["rows"]), len(head_ids))
    rows = result["rows"]
    for row in rows:
        if "traceback" in row:
            script.get_logger().error(row["traceback"])
    forms.alert("Đã nối: {}\nBỏ qua: {}\nLỗi: {}\nChưa xử lý: {}".format(
        sum(r["status"] == "Đã nối" for r in rows), sum(r["status"] == "Bỏ qua" for r in rows),
        sum(r["status"] == "Lỗi" for r in rows), result["remaining"]), title="Ống mềm PCCC")


def run(uidoc, mode):
    doc = uidoc.Document
    if doc.IsFamilyDocument or doc.IsReadOnly:
        forms.alert("Mở model dự án có thể chỉnh sửa để nối ống mềm PCCC.")
        return
    win = OptionsWindow(doc, mode)
    win.ShowDialog()
    if win.options is None:
        return
    if win.options["batch"]:
        _run_batch(uidoc, mode, win.options)
        return

    def pick():
        sprinkler_ref = uidoc.Selection.PickObject(UI.Selection.ObjectType.Element, SprinklerFilter(),
                                                  "Chọn đầu phun cần nối — ESC kết thúc")
        main_ref = uidoc.Selection.PickObject(UI.Selection.ObjectType.Element, PipeFilter(),
                                             "Click vị trí lấy nhánh trên ống chính — ESC kết thúc")
        return sprinkler_ref.ElementId, main_ref.ElementId, main_ref.GlobalPoint

    def connect(picked):
        sprinkler_id, main_id, point = picked
        runner.run_connection(doc, doc.GetElement(sprinkler_id), doc.GetElement(main_id),
                              point, mode, win.options)

    try:
        run_until_cancel(pick, connect, OperationCanceledException)
    except Exception as exc:
        script.get_logger().exception("Sprinkler flex connection failed")
        forms.alert("Không hoàn tất lượt nối này; đã yêu cầu hoàn tác cụm.\n{}".format(exc), title="Ống mềm PCCC")
