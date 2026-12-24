# -*- coding: utf-8 -*-
"""Gợi ý tuyến: cửa sổ các mẫu mặt cắt và mặt bằng duỗi thẳng, không khóa Revit (IronPython 2.7, pyRevit WPF)."""
import os

from pyrevit import DB, forms
from System.Collections.Generic import List
from System.Windows import FontWeights, Point, Thickness
from System.Windows.Controls import Border, Canvas, CheckBox, Orientation, StackPanel, TextBlock
from System.Windows.Input import Cursors
from System.Windows.Media import BrushConverter, DoubleCollection, PointCollection
from System.Windows.Shapes import Ellipse, Line, Polyline, Rectangle

import goi_y_tuyen_core as core
import goi_y_tuyen_revit as reader
import mau_combine_core as samples
import mau_combine_revit as sampler
import mep_rules
import soat_lien_revit as engine
from modeless_window import ModelessWindow
from settings_manager import load_settings, save_settings

KEY, SAMPLES = "GoiYTuyen", "MauCombine"
TITLE = u"Gợi ý tuyến"
COLOR = samples.COLOR
CARD_W, CARD_H = 250.0, 130.0
LABEL_W = 150.0


def _brush(color):
    return BrushConverter().ConvertFromString(color)


def _text(words, size=12, color="#1E293B", bold=False):
    t = TextBlock()
    t.Text, t.FontSize, t.Foreground = words, size, _brush(color)
    if bold:
        t.FontWeight = FontWeights.SemiBold
    return t


def _put(canvas, item, x, y):
    Canvas.SetLeft(item, x)
    Canvas.SetTop(item, y)
    canvas.Children.Add(item)
    return item


def _line(canvas, x0, y0, x1, y1, color, thick=1.0, dash=None):
    item = Line()
    item.X1, item.Y1, item.X2, item.Y2 = x0, y0, x1, y1
    item.Stroke, item.StrokeThickness = _brush(color), thick
    if dash:
        item.StrokeDashArray = DoubleCollection(List[float](dash))
    canvas.Children.Add(item)


def verdict(option):
    if not option["ok"]:
        return u"Không lọt: " + option["reason"]
    if not option["count"]:
        return u"Không tréo"
    cuts = u", {} chỗ cắt ống gió lớn".format(option["cuts"]) if option["cuts"] else u""
    return u"{} chỗ tréo{}".format(option["count"], cuts)


def explain(hit, names):
    a, b = names[hit["a"]], names[hit["b"]]
    if hit["kind"] == "in":
        return u"{} và {} phải đổi chỗ cho nhau ở đầu hành lang".format(a, b)
    if hit["kind"] == "same":
        return u"{} và {} rẽ tại cùng một chỗ".format(a, b)
    return u"{} rẽ, cắt qua {}".format(a, b)


def number(box, name, low, high):
    """Số trong ô nhập, nhận cả dấu phẩy."""
    try:
        value = float((box.Text or u"").strip().replace(u",", u"."))
    except ValueError:
        value = None
    if value is None or not low <= value <= high:
        raise core.LayoutError(u"{} phải là số từ {:g} đến {:g}.".format(name, low, high))
    return value


class GoiYTuyenWindow(ModelessWindow):
    XAML, SESSION = "GoiYTuyenWindow.xaml", "Pykhang.GoiYTuyen.Window"
    USER_ERRORS = (engine.ScanError, core.LayoutError, samples.SampleError)

    def __init__(self, uidoc):
        ModelessWindow.__init__(self, uidoc)
        self.data, self.options, self.chosen = None, [], None
        self.project = uidoc.Document.ProjectInformation.UniqueId  # giống nhau ở mọi bản local
        self.rules_note = self.use_rules()
        self.settings = load_settings(KEY, dict(clear=2.4, tray_gaps={}))
        self.txt_tray.Text = u"{:g}".format(float(self.settings["tray_gaps"].get(self.project, core.GAP_TRAY_STACK)))
        self.txt_clear.Text = u"{:g}".format(float(self.settings["clear"]))
        self.lbl_status.Text = u"Đang đọc…"

    def use_rules(self):
        """Bảng luật chung của BIM_AI nếu dự án đã chọn thư mục mẫu ở đó, không thì bản đi kèm."""
        rules, note = mep_rules.load(load_settings(SAMPLES, dict(folders={}))["folders"].get(self.project))
        core.use_rules(rules)
        return note

    def ceiling(self):
        """Ô mặt trần, mm tính từ sàn; để trống là không có trần."""
        return number(self.txt_fcl, u"Mặt trần", 1, 20) * 1000.0 if (self.txt_fcl.Text or u"").strip() else None

    # ------------------------------------------------------------ gọi Revit
    def run(self, uidoc):
        name, data = self.task
        if name == "focus":
            engine.focus(uidoc, data["ids"], None)
            return
        if name == "sample":
            self.save_sample(uidoc.ActiveView)
            return
        clear, tray = number(self.txt_clear, u"Thông thủy", 0, 10), number(self.txt_tray, u"Khe đứng giữa hai máng", 50, 500)
        self.rules_note = self.use_rules()
        sources = engine.structure_sources(self.doc, load_settings("SoatLien", dict(links={}))["links"])
        self.data = reader.read(self.doc, uidoc.ActiveView, uidoc.Selection.GetElementIds(), sources, clear * 1000.0)
        corridor = self.data["corridor"]
        corridor["tray_gap"] = tray
        self.txt_beam.Text = u"{:.3f}".format((corridor["beam"] - self.data["base"]) / 1000.0)
        self.txt_wide.Text = u"{:.0f}".format(corridor["hi"] - corridor["lo"])
        self.txt_fcl.Text = u"" if corridor["fcl"] is None else u"{:.3f}".format((corridor["fcl"] - self.data["base"]) / 1000.0)
        self.calc()
        self.lbl_status.Text = u" · ".join(
            [u"{} · đoạn dài {:.1f} m · {} tuyến".format(self.data["level"], self.data["length"] / 1000.0,
                                                        len(self.data["runs"]))] + self.data["notes"] + ([self.rules_note] if self.rules_note else []))

    # ------------------------------------------------------------ mẫu
    def folder(self):
        """Thư mục mẫu của dự án này, hỏi một lần rồi nhớ trên máy. None nếu không chọn."""
        folders = dict(load_settings(SAMPLES, dict(folders={}))["folders"])
        if not os.path.isdir(folders.get(self.project) or u""):
            picked = forms.pick_folder(title=u"Chọn thư mục mẫu của dự án (BIM_AI > 00_PROJECTS > tên dự án > MAU)")
            if not picked:
                return None
            folders[self.project] = picked
            save_settings(SAMPLES, dict(folders=folders))
        return folders[self.project]

    def save_sample(self, view):
        folder = self.folder()
        if folder is None:
            self.lbl_status.Text = u"Chưa lưu mẫu vì chưa chọn thư mục."
            return
        data, sources = self.data, engine.structure_sources(self.doc, load_settings("SoatLien", dict(links={}))["links"])
        ids = [DB.ElementId(i) for r in data["runs"] for i in r["ids"]]
        if samples.moved(data["runs"], reader.read(self.doc, view, ids, sources, 0.0)["runs"]):
            raise samples.SampleError(u"Tuyến đã đổi so với lúc đọc. Hãy chọn lại, bấm «Đọc phần đang chọn» rồi lưu.")
        check = sampler.check(self.doc, view, sources, data["runs"],
                              load_settings("SoatLien", dict(ignored={}))["ignored"])
        saved = samples.save(folder, samples.build(
            dict(data, runs=sampler.describe(self.doc, data["runs"])), self.options, check,
            sampler.meta(self.doc, data["level"]), self.txt_sample.Text))
        self.txt_sample.Text = u""
        self.lbl_status.Text = u"Đã lưu, đang chờ duyệt: {}".format(samples.summary(saved))

    def sample_click(self, sender, args):
        if self.data is None:
            self.lbl_status.Text = u"Hãy đọc một đoạn hành lang trước."
            return
        self.request(("sample", None), u"Đang soát va chạm rồi lưu mẫu…")

    def review_click(self, sender, args):
        """Mở hình từng mẫu để xem rồi mới duyệt; không đụng tới Revit."""
        folder = self.folder()
        if folder is None:
            return
        found, broken = samples.load_all(folder)
        waiting = dict((samples.summary(s), s) for s in found if s["status"] == samples.WAIT)
        text = u"{} mẫu đã duyệt, {} mẫu chờ duyệt.".format(len(samples.approved(found)), len(waiting))
        if broken:
            text += u" Không đọc được: {}.".format(u", ".join(broken))
        self.lbl_status.Text = text
        picked = forms.SelectFromList.show(sorted(waiting), title=u"Mẫu chờ duyệt", multiselect=False,
                                           button_name=u"Xem hình mẫu này") if waiting else None
        if not picked:
            return
        sample = waiting[picked]
        os.startfile(os.path.splitext(sample["file"])[0] + u".svg")
        answers = {u"Duyệt, cho máy học theo": samples.OK, u"Không dùng mẫu này": samples.DROP}
        answer = forms.alert(u"{}\n\nHình mặt cắt vừa mở ra. Mẫu này có đúng cách bạn muốn làm không?".format(picked), title=TITLE,
                             options=[u"Duyệt, cho máy học theo", u"Không dùng mẫu này", u"Để sau"])
        if answer in answers:
            samples.set_status(sample["file"], answers[answer])
            self.lbl_status.Text = u"{}: {}.".format(sample["code"], samples.STATUS_TEXT[answers[answer]])

    # ------------------------------------------------------------ tính
    def calc(self):
        self.options, self.chosen = [], None
        self.draw()
        self.options = core.suggest(self.data["runs"], self.data["corridor"])
        self.chosen = core.pick(self.options)
        self.draw()

    def calc_click(self, sender, args):
        if self.data is None:
            return
        try:
            beam = number(self.txt_beam, u"Đáy dầm", 1, 20) * 1000.0
            clear = number(self.txt_clear, u"Thông thủy", 0, 10)
            wide = number(self.txt_wide, u"Bề rộng hành lang", 300, 50000)
            tray = number(self.txt_tray, u"Khe đứng giữa hai máng", 50, 500)
            fcl = self.ceiling()
            corridor, base = self.data["corridor"], self.data["base"]
            corridor["tray_gap"], corridor["fcl"] = tray, None if fcl is None else base + fcl
            corridor["beam"], corridor["floor"] = base + beam, base + clear * 1000.0
            if abs(wide - (corridor["hi"] - corridor["lo"])) > 0.6:
                middle = (corridor["hi"] + corridor["lo"]) / 2.0
                corridor["lo"], corridor["hi"] = middle - wide / 2.0, middle + wide / 2.0
            self.settings["clear"] = clear
            self.settings["tray_gaps"] = dict(self.settings["tray_gaps"], **{self.project: tray})
            save_settings(KEY, self.settings)
            self.calc()
            self.lbl_status.Text = u"Đã tính lại."
        except core.LayoutError as error:
            self.lbl_status.Text = error.args[0]

    def lock_click(self, sender, args):
        sender.Tag["locked"] = bool(sender.IsChecked)
        self.calc_click(None, None)

    def read_click(self, sender, args):
        self.request(("read", None), u"Đang đọc phần đang chọn…")

    def run_click(self, sender, args):
        self.request(("focus", dict(ids=sender.Tag["ids"])), None)

    def card_click(self, sender, args):
        self.chosen = sender.Tag
        self.draw()

    def board_size(self, sender, args):
        if self.chosen is not None:
            self.draw_plan()

    # ------------------------------------------------------------ vẽ
    def draw(self):
        self.pnl_cards.Children.Clear()
        for option in self.options:
            self.pnl_cards.Children.Add(self.card(option))
        self.list_runs()
        self.draw_plan()

    def card(self, option):
        panel = StackPanel()
        panel.Children.Add(_text(option["name"], 12, bold=True))
        panel.Children.Add(self.section(option))
        good = option["ok"] and not option["count"]
        panel.Children.Add(_text(verdict(option), 13, "#15803D" if good else "#B45309" if option["ok"] else "#64748B", True))
        border = Border()
        border.Child, border.Tag, border.Width, border.Cursor = panel, option, CARD_W + 22, Cursors.Hand
        border.Background, border.Padding, border.Margin = _brush("#FFFFFF"), Thickness(8), Thickness(0, 0, 10, 0)
        border.BorderThickness = Thickness(3)
        border.BorderBrush = _brush("#2563EB" if option is self.chosen else "#FFFFFF")
        border.ToolTip = option["note"]
        border.Opacity = 1.0 if option["ok"] else 0.6
        border.MouseLeftButtonUp += self.card_click
        return border

    def section(self, option):
        canvas, corridor, base = Canvas(), self.data["corridor"], self.data["base"]
        canvas.Width, canvas.Height, canvas.ClipToBounds = CARD_W, CARD_H, True
        place = option["place"]
        floor = corridor["floor"]
        low = min([floor if corridor["fcl"] is None else min(floor, corridor["fcl"])] + [p[1] for p in place.values()]) - 60.0
        high = max([corridor["beam"]] + [p[2] for p in place.values()]) + 90.0
        lo, hi = corridor["lo"], corridor["hi"]
        k = min((CARD_W - 44.0) / (hi - lo), (CARD_H - 4.0) / (high - low))
        left = 40.0 + (CARD_W - 44.0 - (hi - lo) * k) / 2.0
        top = (CARD_H - (high - low) * k) / 2.0
        # Nhìn theo chiều đi: phía trên của mặt bằng (bên trái chiều đi) nằm bên trái mặt cắt.
        X, Z = (lambda y: left + (hi - y) * k), (lambda z: top + (high - z) * k)
        beam = Rectangle()
        beam.Width, beam.Height, beam.Fill = (hi - lo) * k, max(3.0, 90.0 * k), _brush("#CFCCC2")
        _put(canvas, beam, left, Z(corridor["beam"]) - beam.Height)
        for x in (X(hi), X(lo)):
            _line(canvas, x, Z(high), x, Z(low), "#8D8A82", 1.5)
        _line(canvas, X(hi), Z(floor), X(lo), Z(floor), "#334155", 1.0, (4.0, 3.0))
        if corridor["fcl"] is not None:
            _line(canvas, X(hi), Z(corridor["fcl"]), X(lo), Z(corridor["fcl"]), "#B45309", 1.5)
        _put(canvas, _text(u"{:.2f}".format((corridor["beam"] - base) / 1000.0), 10), 2, Z(corridor["beam"]) - 8)
        _put(canvas, _text(u"{:.2f}".format((floor - base) / 1000.0), 10), 2, min(Z(floor) - 8, CARD_H - 14))
        for r in self.data["runs"]:
            if r["k"] not in place:
                continue
            y, z0, z1 = place[r["k"]]
            fill, line = COLOR[r["sys"]]
            shape = Ellipse() if r["sys"] in core.WATER else Rectangle()
            shape.Width, shape.Height = max(4.0, r["w"] * k), max(4.0, (z1 - z0) * k)
            shape.Fill, shape.Stroke, shape.StrokeThickness = _brush(fill), _brush(line), 2.0 if r["locked"] else 1.0
            shape.ToolTip = u"{}. {}".format(r["n"], r["label"])
            _put(canvas, shape, X(y) - shape.Width / 2.0, Z(z1))
            if shape.Width >= 11 and shape.Height >= 9:
                _put(canvas, _text(u"{}".format(r["n"]), 9), X(y) - (3 if r["n"] < 10 else 6), Z((z0 + z1) / 2.0) - 6.5)
        return canvas

    def list_runs(self):
        self.pnl_runs.Children.Clear()
        option = self.chosen
        self.lbl_name.Text = option["name"] if option else u""
        self.lbl_note.Text = u"{}. {}.".format(verdict(option), option["note"]) if option else u""
        if self.data is None:
            return
        place = option["place"] if option else {}
        top = self.data["corridor"]["hi"]
        for r in sorted(self.data["runs"], key=lambda r: (-place[r["k"]][0], -place[r["k"]][1]) if r["k"] in place
                        else (-r["y"], -r["z0"])):
            box = CheckBox()
            box.IsChecked, box.Tag, box.ToolTip = r["locked"], r, u"Giữ nguyên chỗ"
            box.Click += self.lock_click
            box.Margin = Thickness(14, 8, 8, 0)
            words = StackPanel()
            words.Children.Add(_text(u"{}. {}".format(r["n"], r["label"]), 12, "#F8FAFC", True))
            if r["k"] in place:
                y, z0, _z1 = place[r["k"]]
                words.Children.Add(_text(u"đáy {:.3f} m · tim cách mép trên {:.0f} mm".format(
                    (z0 - self.data["base"]) / 1000.0, top - y), 12, "#94A3B8"))
            words.Margin, words.Tag, words.Cursor = Thickness(0, 6, 8, 6), r, Cursors.Hand
            words.Background = _brush("#181825")
            words.ToolTip = u"Bấm để chọn tuyến này trong Revit"
            words.MouseLeftButtonUp += self.run_click
            row = StackPanel()
            row.Orientation = Orientation.Horizontal
            row.Children.Add(box)
            row.Children.Add(words)
            self.pnl_runs.Children.Add(row)

    def draw_plan(self):
        board, option = self.board, self.chosen
        board.Children.Clear()
        self.lbl_plan.Text = u""
        width, height = board.ActualWidth, board.ActualHeight
        if option is None or not option["place"] or width < 300 or height < 80:
            return
        place, runs = option["place"], [r for r in self.data["runs"] if r["k"] in option["place"]]
        names = dict((r["k"], u"{}. {}".format(r["n"], r["label"])) for r in runs)
        self.lbl_plan.Text = u"{}: {}. Mặt bằng đã duỗi thẳng, bề ngang phóng to để dễ nhìn.".format(
            option["name"], verdict(option).lower())
        lo, hi = self.data["corridor"]["lo"], self.data["corridor"]["hi"]
        lo = min([lo] + [place[r["k"]][0] - r["w"] / 2.0 for r in runs])
        hi = max([hi] + [place[r["k"]][0] + r["w"] / 2.0 for r in runs])
        begin, finish = min(r["s0"] for r in runs), max(r["s1"] for r in runs)
        left, right, top, bottom = LABEL_W + 14.0, width - 34.0, 46.0, height - 46.0
        kx, ky = (right - left) / max(finish - begin, 1.0), (bottom - top) / max(hi - lo, 1.0)
        X, Y = (lambda s: left + (s - begin) * kx), (lambda y: top + (hi - y) * ky)
        floor = Rectangle()
        floor.Width, floor.Height, floor.Fill = right - left, bottom - top, _brush("#F6F4EE")
        _put(board, floor, left, top)
        for y in (self.data["corridor"]["lo"], self.data["corridor"]["hi"]):
            _line(board, left, Y(y), right, Y(y), "#8D8A82", 2.0)

        for r in sorted(runs, key=lambda r: (not r["big"], place[r["k"]][1])):
            y, color = place[r["k"]][0], COLOR[r["sys"]]
            thick = max(3.0, r["w"] * ky) if r["big"] else min(max(3.0, r["w"] * ky), 16.0)
            x0 = left - 8 if r["through"][0] else X(r["s0"])
            x1 = right + 20 if r["through"][1] else X(r["s1"])
            for s, side, w in r["turns"]:
                self.stroke([(X(s), Y(y)), (X(s), top - 20 if side > 0 else bottom + 20)], color,
                            min(thick, max(2.5, min(w * ky, 16.0))), r["big"])
            self.stroke([(x0, Y(y)), (x1, Y(y))], color, thick, r["big"])
        self.plan_labels(runs, place, names, left, top, bottom, Y)
        for hit in option["hits"]:
            r = 9.0 if hit["cut"] else 7.0
            dot = Ellipse()
            dot.Width = dot.Height = 2 * r
            dot.Fill, dot.Stroke, dot.StrokeThickness = _brush("#D0F5B800"), _brush("#8A6500"), 2.0
            dot.ToolTip = explain(hit, names)
            _put(board, dot, min(max(X(hit["s"]), left), right) - r, Y(hit["y"]) - r)

    def stroke(self, points, color, thick, big):
        for tint, size in ((color[1], thick), (color[0], thick - 2.0)):
            if size <= 0:
                continue
            item = Polyline()
            item.Points = PointCollection(List[Point]([Point(*p) for p in points]))
            item.Stroke, item.StrokeThickness = _brush(tint), size
            item.Opacity = 0.75 if big else 1.0
            self.board.Children.Add(item)

    def plan_labels(self, runs, place, names, left, top, bottom, Y):
        """Tên tuyến bên trái, tự giãn ra khi các tuyến sát nhau."""
        order = sorted(runs, key=lambda r: (-place[r["k"]][0], -place[r["k"]][1]))
        step = min(17.0, (bottom - top + 60.0) / max(len(order), 1))
        spots = [Y(place[r["k"]][0]) for r in order]
        for i in range(1, len(spots)):
            spots[i] = max(spots[i], spots[i - 1] + step)
        over = max(0.0, spots[-1] - (bottom + 30.0))
        for i in reversed(range(len(spots))):
            limit = spots[i + 1] - step if i + 1 < len(spots) else bottom + 30.0
            spots[i] = min(spots[i], limit) if over else spots[i]
        for r, y in zip(order, spots):
            t = _text(names[r["k"]], 11, "#1E293B", True)
            t.Width = LABEL_W - 14.0
            t.ToolTip = names[r["k"]]
            _put(self.board, t, 6, y - 8)
            _line(self.board, LABEL_W - 8, y, left - 2, Y(place[r["k"]][0]), COLOR[r["sys"]][1], 0.8)


def open_window(uidoc):
    if uidoc.Document.IsFamilyDocument:
        forms.alert(u"Công cụ chỉ dùng trong file dự án (.rvt).", title=TITLE)
        return
    if not engine.is_plan(uidoc.ActiveView) or uidoc.Selection.GetElementIds().Count < 2:
        forms.alert(u"Hãy mở mặt bằng, chọn các tuyến chính của một đoạn hành lang rồi bấm lại.", title=TITLE)
        return
    GoiYTuyenWindow.open(uidoc).request(("read", None), u"Đang đọc phần đang chọn…")
