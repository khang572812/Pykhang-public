# -*- coding: utf-8 -*-
"""Soát liền: cửa sổ mặt bằng minh họa, không khóa Revit (IronPython 2.7, pyRevit WPF)."""
from pyrevit import DB, forms
from System.Collections.Generic import List
from System.Windows import FontWeights, Point, Thickness
from System.Windows.Controls import Border, Canvas, CheckBox, TextBlock
from System.Windows.Input import Cursors
from System.Windows.Media import BrushConverter, FillRule, Matrix, MatrixTransform, StreamGeometry
from System.Windows.Shapes import Ellipse, Path

import soat_lien_core as core
import soat_lien_revit as engine
from modeless_window import ModelessWindow
from settings_manager import load_settings, save_settings

KEY = "SoatLien"
TITLE = u"Soát liền"
MANY = 4000
# thứ tự vẽ từ dưới lên
LAYERS = (("beam", "#DEDCD3"), ("duct", "#8FB3C9"), ("tray", "#A9C79B"), ("pipe", "#A9A3CF"), ("fire", "#C9A3A3"))
LABEL_HEIGHT = 18
MAX_LABELS = 250


def _brush(color):
    return BrushConverter().ConvertFromString(color)


class Row(object):
    def __init__(self, group):
        self.group = group
        self.Color = _brush(core.COLOR[group["k"]][0])
        ids = [u"{}".format(i) for i in group["ids"]]
        self.Ids = u", ".join(ids[:5]) + (u" và {} ID nữa".format(len(ids) - 5) if len(ids) > 5 else u"")
        text = u"{}, chồng cao {:.0f} mm".format(group["items"][0]["text"], max(float(group["height"]), 1.0))
        if group["beams"]:
            text += u" · dầm/cột {}".format(u", ".join(u"{}".format(b) for b in group["beams"][:3]))
        if len(group["items"]) > 1:
            text += u" · {} cặp".format(len(group["items"]))
        self.Text = text


class SoatLienWindow(ModelessWindow):
    XAML, SESSION, USER_ERRORS = "SoatLienWindow.xaml", "Pykhang.SoatLien.Window", (engine.ScanError,)

    def __init__(self, uidoc):
        ModelessWindow.__init__(self, uidoc)
        self.result, self.sources, self.groups = None, [], []
        self.origin, self.scale, self.offset = (0.0, 0.0), 1.0, (0.0, 0.0)
        self.matrix = MatrixTransform()
        self.drag = self.picked = None
        self._quiet = self.many_sources = False
        self.settings = load_settings(KEY, dict(links={}, ignored={}))
        self.lbl_status.Text = u"Đang soát…"

    # ------------------------------------------------------------ gọi Revit
    def run(self, uidoc):
        """Chạy trong ngữ cảnh API của Revit."""
        name, data = self.task
        if name == "focus":
            engine.focus(uidoc, data["ids"], data["pt"])
            return
        self.read_sources()
        view = uidoc.ActiveView
        chosen = None
        if name == "part":
            chosen = engine.selected_hard(self.doc, uidoc.Selection.GetElementIds())
            if not chosen:
                raise engine.ScanError(u"Hãy chọn ống, ống gió, máng hoặc phụ kiện trong Revit trước.")
        else:
            count = engine.count_in(self.doc, engine.view_region(self.doc, view))
            if count > MANY and not forms.alert(
                    u"Mặt bằng này có {} phần tử MEP, có thể mất vài phút.\n"
                    u"Nhanh hơn: bật crop quanh khu đang làm, hoặc chọn vùng trước khi soát.\n\n"
                    u"Vẫn soát cả mặt bằng?".format(count), title=TITLE, yes=True, no=True):
                self.lbl_status.Text = u"Chưa soát."
                return
        old = self.result if chosen else None
        result = engine.scan(self.doc, view, self.sources, chosen, old["axes"] if old else None)
        self.show(self.merged(old, result) if old else result, keep_view=old is not None)

    def merged(self, old, new):
        doc, subject = self.doc, new["subject"]

        def alive(key):
            return doc.GetElement(DB.ElementId(key)) is not None
        result = dict(old, clashes=core.merge(old["clashes"], new["clashes"], subject, alive),
                      unsure=[ids for ids in old["unsure"] if not set(ids) & subject] + new["unsure"],
                      # Phần không soát lại vẫn mang tình trạng của lượt cũ.
                      missing=old["missing"] + [m for m in new["missing"] if m not in old["missing"]],
                      structure=min(old["structure"], new["structure"]), seconds=new["seconds"])
        changed = u"danh sách link kết cấu đã đổi, cần soát lại cả mặt bằng"
        if old["used"] != new["used"] and changed not in result["missing"]:
            result["missing"].append(changed)
        result["shapes"] = dict((k, v) for k, v in old["shapes"].items() if k not in subject and alive(k))
        result["shapes"].update(new["shapes"])
        result["beams"] = dict(old["beams"])
        result["beams"].update(new["beams"])
        result["note"] = new["text"]
        return result

    def read_sources(self):
        for box in self.pnl_sources.Children:
            self.settings["links"][box.Tag] = bool(box.IsChecked)
        fresh = engine.structure_sources(self.doc, self.settings["links"])
        self.sources = fresh
        self.pnl_sources.Children.Clear()
        for s in fresh:
            box = CheckBox()
            box.Content = u"{} ({})".format(s["name"], s["count"] if s["loaded"] else u"chưa tải")
            box.Tag, box.IsChecked = s["uid"], s["on"]
            self.pnl_sources.Children.Add(box)
        self.many_sources = len([s for s in fresh if s["new"] and s["uid"] != engine.HOST]) > 1
        for s in fresh:
            self.settings["links"][s["uid"]] = s["on"]
        save_settings(KEY, self.settings)

    # ------------------------------------------------------------ hiện kết quả
    def show(self, result, keep_view=False):
        self.result = result
        self.picked = None
        points = [p for _k, poly in result["shapes"].values() for p in poly]
        if not points:
            points = [p for polys in result["beams"].values() for poly in polys for p in poly]
        self.extent = result["frame"] or (engine.frame(points) if points else (0, 0, 1000, 1000))
        if not keep_view:
            self.origin = self.extent[0], self.extent[1]
        self.build_layers()
        if not keep_view:
            self.fit()
        self.refresh()
        text = u"{} · {} phần tử MEP · {:.1f} giây".format(
            result.get("note", result["text"]), len(result["shapes"]), result["seconds"])
        if self.many_sources:
            text = u"Có nhiều link kết cấu: bỏ tick link cũ ở khung bên phải rồi bấm Soát lại. · " + text
        self.lbl_status.Text = text

    def refresh(self):
        result, saved = self.result, self.settings["ignored"]
        if result is None:
            return
        live = [c for c in result["clashes"] if not core.is_ignored(saved, c)]
        hidden = len(result["clashes"]) - len(live)
        shown = result["clashes"] if self.chk_ignored.IsChecked else live
        groups = core.group(shown)
        self.chk_beam.Content = u"Đỏ: {} chỗ vướng dầm, cột".format(len([g for g in groups if g["k"] == "beam"]))
        self.chk_mep.Content = u"Vàng: {} chỗ MEP vướng nhau".format(len([g for g in groups if g["k"] == "mep"]))
        self.chk_beam.Foreground, self.chk_mep.Foreground = _brush("#FCA5A5"), _brush("#FCD34D")
        self.groups = [g for g in groups if (self.chk_beam if g["k"] == "beam" else self.chk_mep).IsChecked]
        clean, text = core.verdict(len(live), len(result["unsure"]), result["missing"], result["structure"], hidden)
        if result["unsure"]:
            text += u" ID: " + u"; ".join(u" và ".join(u"{}".format(i) for i in ids) for ids in result["unsure"][:5])
        self.lbl_verdict.Text = text
        self.lbl_verdict.Foreground = _brush("#4ADE80" if clean else "#FBBF24")
        self.lbl_skip.Text = u"Không soát: {} ống mềm, {} giá đỡ, tường, sàn, MEP trong link.".format(
            result["flex"], result["supports"])
        self._quiet = True
        self.lst.ItemsSource = List[object]([Row(g) for g in self.groups])
        self._quiet = False
        self.picked = None
        self.draw_marks()

    # ------------------------------------------------------------ vẽ
    def build_layers(self):
        self.board.Children.Clear()
        polygons = dict((name, []) for name, _c in LAYERS)
        for outline in self.result["beams"].values():
            polygons["beam"] += outline
        for kind, poly in self.result["shapes"].values():
            polygons[kind].append(poly)
        for name, color in LAYERS:
            geometry = StreamGeometry()
            geometry.FillRule = FillRule.Nonzero
            context = geometry.Open()
            for poly in polygons[name]:
                if len(poly) < 3:
                    continue
                points = [Point(p[0] - self.origin[0], p[1] - self.origin[1]) for p in poly]
                context.BeginFigure(points[0], True, True)
                context.PolyLineTo(List[Point](points[1:]), True, False)
            context.Close()
            geometry.Freeze()
            path = Path()
            path.Data, path.Fill, path.RenderTransform = geometry, _brush(color), self.matrix
            path.IsHitTestVisible = False
            self.board.Children.Add(path)
        self.marks = Canvas()
        self.board.Children.Add(self.marks)

    def fit(self):
        width, height = self.board.ActualWidth, self.board.ActualHeight
        if self.result is None or width < 10 or height < 10:
            return
        x0, y0, x1, y1 = self.extent
        self.scale = 0.95 * min(width / max(x1 - x0, 1.0), height / max(y1 - y0, 1.0))
        self.center((x0 + x1) / 2.0, (y0 + y1) / 2.0)

    def center(self, x, y):
        self.offset = (self.board.ActualWidth / 2.0 - (x - self.origin[0]) * self.scale,
                       self.board.ActualHeight / 2.0 + (y - self.origin[1]) * self.scale)
        self.draw_marks()

    def draw_marks(self):
        self.matrix.Matrix = Matrix(self.scale, 0, 0, -self.scale, self.offset[0], self.offset[1])
        if self.result is None:
            return
        self.marks.Children.Clear()
        spots, texts = [], []
        width, height = self.board.ActualWidth, self.board.ActualHeight
        order = sorted(self.groups, key=lambda g: g is not self.picked)
        seen = []
        for g in order:
            x = (g["xy"][0] - self.origin[0]) * self.scale + self.offset[0]
            y = self.offset[1] - (g["xy"][1] - self.origin[1]) * self.scale
            r = max(8.0, g["r"] * self.scale)
            if -r < x < width + r and -r < y < height + r:
                seen.append(g)
                spots.append((x, y, r))
                more = len(g["ids"]) - 1
                texts.append(u"{}{}".format(g["ids"][0], u" +{}".format(more) if more else u""))
        widths = [7.2 * len(t) + 10 for t in texts]
        labels = core.place_labels(spots[:MAX_LABELS], widths[:MAX_LABELS], LABEL_HEIGHT)
        for i in reversed(range(len(seen))):
            g, (x, y, r) = seen[i], spots[i]
            fill, line = core.COLOR[g["k"]]
            dot = Ellipse()
            dot.Width = dot.Height = 2 * r
            dot.Fill, dot.Stroke = _brush("#80" + fill[1:]), _brush(line)
            dot.StrokeThickness = 4 if g is self.picked else 2
            self._place(dot, x - r, y - r, g)
            if i < len(labels) and labels[i]:
                box, text = Border(), TextBlock()
                text.Text, text.FontSize, text.FontWeight = texts[i], 12, FontWeights.SemiBold
                text.Foreground = _brush("#FFFFFF" if g["k"] == "beam" else "#3A2B00")
                box.Background = _brush(line if g["k"] == "beam" else "#FFF3C4")
                box.BorderBrush, box.BorderThickness = _brush(line), Thickness(1)
                box.Padding, box.Height, box.Child = Thickness(4, 0, 4, 0), LABEL_HEIGHT, text
                self._place(box, labels[i][0], labels[i][1], g)

    def _place(self, item, x, y, group):
        Canvas.SetLeft(item, x)
        Canvas.SetTop(item, y)
        item.Tag, item.Cursor = group, Cursors.Hand
        item.MouseLeftButtonDown += self.mark_down
        self.marks.Children.Add(item)

    # ------------------------------------------------------------ thao tác
    def pick(self, group, move):
        self.picked = group
        self._quiet = True
        self.lst.SelectedIndex = next((i for i, g in enumerate(self.groups) if g is group), -1)
        self._quiet = False
        if self.lst.SelectedItem is not None:
            self.lst.ScrollIntoView(self.lst.SelectedItem)
        if move:
            self.scale = max(self.scale, self.board.ActualWidth / 8000.0)
            self.center(*group["xy"])
        else:
            self.draw_marks()
        self.request(("focus", dict(ids=group["ids"], pt=group["pt"])), None)

    def mark_down(self, sender, args):
        args.Handled = True
        self.pick(sender.Tag, False)

    def row_changed(self, sender, args):
        if not self._quiet and self.lst.SelectedItem is not None:
            self.pick(self.lst.SelectedItem.group, True)

    def row_click(self, sender, args):
        row = self.lst.SelectedItem
        if row is not None and not self.busy and row.group is self.picked:
            self.request(("focus", dict(ids=row.group["ids"], pt=row.group["pt"])), None)

    def filter_click(self, sender, args):
        self.refresh()

    def scan_click(self, sender, args):
        self.request(("view", None), u"Đang soát mặt bằng…")

    def part_click(self, sender, args):
        self.request(("part", None), u"Đang soát phần đang chọn…")

    def ignore_click(self, sender, args):
        if self.picked is None:
            self.lbl_status.Text = u"Bấm vào một chỗ trên mặt bằng hoặc trong danh sách trước."
            return
        self.settings["ignored"] = core.ignore(self.settings["ignored"], self.picked["items"])
        save_settings(KEY, self.settings)
        self.refresh()

    def board_size(self, sender, args):
        if self.result is not None:
            self.fit()

    def board_wheel(self, sender, args):
        p, k = args.GetPosition(self.board), 1.2 if args.Delta > 0 else 1 / 1.2
        self.scale *= k
        self.offset = p.X - (p.X - self.offset[0]) * k, p.Y - (p.Y - self.offset[1]) * k
        self.draw_marks()

    def board_down(self, sender, args):
        p = args.GetPosition(self.board)
        self.drag = p.X - self.offset[0], p.Y - self.offset[1]
        self.board.CaptureMouse()

    def board_move(self, sender, args):
        if self.drag is not None:
            p = args.GetPosition(self.board)
            self.offset = p.X - self.drag[0], p.Y - self.drag[1]
            self.draw_marks()

    def board_up(self, sender, args):
        self.drag = None
        self.board.ReleaseMouseCapture()


def open_window(uidoc):
    doc = uidoc.Document
    if doc.IsFamilyDocument:
        forms.alert(u"Công cụ chỉ dùng trong file dự án (.rvt).", title=TITLE)
        return
    part = bool(engine.selected_hard(doc, uidoc.Selection.GetElementIds()))
    if not part and not engine.is_plan(uidoc.ActiveView):
        forms.alert(u"Hãy mở một mặt bằng, hoặc chọn sẵn phần tử MEP cần soát.", title=TITLE)
        return
    window = SoatLienWindow.open(uidoc)
    window.request(("part" if part else "view", None), u"Đang soát…")
