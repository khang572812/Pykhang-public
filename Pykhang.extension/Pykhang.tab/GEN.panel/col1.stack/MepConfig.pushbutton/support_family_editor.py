# -*- coding: utf-8 -*-
"""Dialog "Family giá đỡ": which Families Support may use, what was measured on them, and the user's corrections."""
from __future__ import unicode_literals

import copy

import support_family_library as library
import support_family_profile as sfp

text_type = type(u"")
MARKS = {"ok": (u"✓", "#4ADE80"), "warn": (u"⚠", "#FACC15"), "error": (u"✗", "#F87171")}
NO_ROD = u"<Không có tham số nào kéo được>"


# ------------------------------------------------------------------ choices (pure)

def entry_of(choices, name):
    """The user's choices of a Family with every field filled in."""
    entry = choices.get(name) if isinstance(choices.get(name), dict) else {}
    rods = entry.get("rods") if isinstance(entry.get("rods"), dict) else {}
    result = {"roles": sorted(library.roles_of(name, choices)), "rods": dict(rods)}
    for field in ("seat", "span", "ring", "size"):
        result[field] = entry.get(field) or u""
    return result


def store(choices, name, entry):
    """Keep only what differs from the library and from the measurement; nothing left: nothing stored."""
    kept = dict((field, entry[field]) for field in ("seat", "span", "ring", "size") if entry[field])
    rods = dict((side, value) for side, value in entry["rods"].items() if value)
    if rods:
        kept["rods"] = rods
    standard = library.roles_of(name)
    if not standard or set(entry["roles"]) != standard:
        kept["roles"] = sorted(entry["roles"])
    if kept:
        choices[name] = kept
    else:
        choices.pop(name, None)


def fields_of(found, prof):
    """[(field, side, caption, [(value, text)])] of the lists shown; '' = the measured one."""
    options = sfp.options_of(found, prof["axis"])

    def rows(values, measured, labels=None):
        shown = (labels or {}).get(measured, measured) or u"chưa rõ"
        return [(u"", u"<Theo kết quả đo: {}>".format(shown))] + [(v, (labels or {}).get(v, v)) for v in values]

    seats = dict(sfp.SEATS)
    result = [("seat", u"", u"Mặt tựa", rows([v for v, _t in sfp.SEATS], prof["seat"], seats))]
    for field, caption in (("span", u"Chiều dài thanh"), ("ring", u"Cỡ vòng ôm")):
        if options[field]:
            result.append((field, u"", caption, rows(options[field], (prof[field] or {}).get("param"))))
    rods = dict((rod["side"], rod["param"]) for rod in prof["rods"])
    for side in sorted(options["rods"]):
        names = options["rods"][side]
        result.append(("rods", side, sfp.side_label(side),
                       rows(names, rods.get(side)) if names else [(u"", NO_ROD)]))
    if options["size"]:
        result.append(("size", u"", u"Cỡ ty", rows(options["size"], prof["size"])))
    return result


# ------------------------------------------------------------------ dialog

class SupportFamilyEditor(object):
    def __init__(self, owner, doc, choices, used=()):
        """``owner``: the MEP Setting window (styles, alert/confirm). ``choices`` is copied; see ``show``.

        ``used``: Families the duct bands point to; they are listed even when they are not library ones.
        """
        from System.Windows import (GridLength, GridUnitType, HorizontalAlignment, TextWrapping, Thickness, Window,
                                    WindowStartupLocation)
        from System.Windows.Controls import (Button, DockPanel, Dock, Grid, ColumnDefinition, ListBox, Orientation,
                                             ScrollBarVisibility, ScrollViewer, StackPanel, TextBlock)
        from System.Windows.Media import BrushConverter
        self.owner, self.doc, self.used = owner, doc, set(used)
        self.choices = copy.deepcopy(choices)
        self.found, self.symbols, self.pick_fn = {}, {}, None
        self._loading = False
        self.brush = BrushConverter().ConvertFromString
        self.window = Window(Title=u"Pykhang — Family giá đỡ", Width=980, Height=600, MinWidth=820, MinHeight=460,
                             WindowStartupLocation=WindowStartupLocation.CenterOwner,
                             Background=self.brush("#1E1E2D"), FontFamily=owner.FontFamily)
        self.window.Resources = owner.Resources
        if owner.IsVisible:
            self.window.Owner = owner
        root = DockPanel(Margin=Thickness(12))
        self.window.Content = root

        hint = TextBlock(TextWrapping=TextWrapping.Wrap, Margin=Thickness(0, 0, 0, 8), Text=(
            u"Addin đặt thử một giá, đổi từng kích thước để xem bộ phận nào chạy theo, rồi hoàn tác. "
            u"Chỉ cần chọn lại ở bên phải khi kết quả đo chưa đúng ý."))
        hint.Style = owner.FindResource("FieldLabel")
        DockPanel.SetDock(hint, Dock.Top)
        root.Children.Add(hint)

        def button(text, handler, parent, primary=False):
            item = Button(Content=text, Margin=Thickness(0, 8, 8, 0))
            item.Style = owner.FindResource("PrimaryButtonStyle" if primary else "SecondaryButtonStyle")
            item.Click += handler
            parent.Children.Add(item)
            return item

        line = DockPanel(LastChildFill=False)
        DockPanel.SetDock(line, Dock.Bottom)
        root.Children.Add(line)
        self.btn_add = button(u"＋ Thêm Family của dự án", self._add, line)
        self.btn_remove = button(u"Bỏ khỏi danh sách", self._remove, line)
        self.btn_reload = button(u"Nạp lại từ thư viện", self._reload, line)
        self.btn_lock = button(u"Khóa lại ty", self._lock, line)
        self.btn_lock.ToolTip = u"Sửa ngay trong Family của dự án: khóa đỉnh ty vào mặt phẳng do tham số cao độ điều khiển"
        done = button(u"Xong", self._done, line, True)
        DockPanel.SetDock(done, Dock.Right)

        body = Grid()
        for width in (GridLength(360), GridLength(1, GridUnitType.Star)):
            body.ColumnDefinitions.Add(ColumnDefinition(Width=width))
        root.Children.Add(body)
        self.list = ListBox()
        self.list.Style = owner.FindResource("StepList")
        self.list.SelectionChanged += lambda sender, args: self._show_selected()
        body.Children.Add(self.list)
        self.detail = StackPanel(Margin=Thickness(14, 0, 6, 0), HorizontalAlignment=HorizontalAlignment.Stretch,
                                 Orientation=Orientation.Vertical)
        scroll = ScrollViewer(VerticalScrollBarVisibility=ScrollBarVisibility.Auto, Content=self.detail)
        Grid.SetColumn(scroll, 1)
        body.Children.Add(scroll)
        self._read_symbols()
        self._fill()

    # -------------------------------------------------------------- data
    def _read_symbols(self):
        from pyrevit import DB
        self.symbols = {}
        for symbol in DB.FilteredElementCollector(self.doc).OfClass(DB.FamilySymbol):
            self.symbols.setdefault(text_type(symbol.Family.Name), symbol)

    def names(self):
        """Library Families of the project, then the ones added or already used (even when no longer loaded)."""
        return sorted(name for name in self.symbols if library.roles_of(name)) + sorted(
            name for name in set(self.choices) | self.used if name and not library.roles_of(name))

    def state(self, name):
        """(mark key, profile or None, [messages]) of a Family with the choices made so far."""
        if name not in self.symbols:
            return "error", None, [u"Family không có trong dự án."]
        if name not in self.found:
            try:
                self.found[name] = sfp.measure(self.doc, self.symbols[name])
            except ValueError as ex:
                self.found[name] = text_type(ex)
        found = self.found[name]
        if isinstance(found, text_type):
            return "error", None, [found]
        prof, errors, warnings = sfp.profile(found, self.choices.get(name))
        return "error" if errors else "warn" if warnings else "ok", prof, errors + warnings

    # -------------------------------------------------------------- list
    def _fill(self, selected=None):
        from System.Windows.Controls import ListBoxItem
        from System.Windows.Input import Cursors, Mouse
        Mouse.OverrideCursor = Cursors.Wait  # about a third of a second per Family not measured yet
        self._loading = True
        try:
            self.list.Items.Clear()
            for name in self.names():
                item = ListBoxItem(Tag=name)
                self._mark(item)
                self.list.Items.Add(item)
                if name == selected:
                    self.list.SelectedItem = item
            if self.list.SelectedItem is None and self.list.Items.Count:
                self.list.SelectedIndex = 0
        finally:
            self._loading = False
            Mouse.OverrideCursor = None
        self._show_selected()

    def _mark(self, item):
        name = text_type(item.Tag)
        mark, color = MARKS[self.state(name)[0]]
        unused = u"" if name in self.used or library.roles_of(name, self.choices) else u"  (chưa dùng)"
        item.Content = u"{} {}{}".format(mark, name, unused)
        item.Foreground = self.brush(color)

    def selected(self):
        item = self.list.SelectedItem
        return text_type(item.Tag) if item is not None else None

    # -------------------------------------------------------------- detail
    def _show_selected(self):
        if self._loading:
            return
        from System.Windows import HorizontalAlignment, TextWrapping, Thickness
        from System.Windows.Controls import CheckBox, ComboBox, TextBlock, WrapPanel
        self.detail.Children.Clear()
        name = self.selected()
        self.btn_remove.IsEnabled = name in self.choices and name not in self.used and not library.roles_of(name)
        self.btn_reload.IsEnabled = bool(name) and name in self.symbols and library.library_path(name) is not None
        self.btn_lock.IsEnabled = False
        if not name:
            return

        def text(value, style="FieldLabel", color=None, top=0):
            block = TextBlock(Text=value, TextWrapping=TextWrapping.Wrap, Margin=Thickness(0, top, 0, 4))
            block.Style = self.owner.FindResource(style)
            if color:
                block.Foreground = self.brush(color)
            self.detail.Children.Add(block)

        status, prof, messages = self.state(name)
        self.btn_lock.IsEnabled = bool(prof and prof["loose"])
        text(name, "SectionTitle")
        for message in messages or [u"Đo được đủ các bộ phận cần thiết."]:
            text(u"{} {}".format(MARKS[status][0], message), color=MARKS[status][1])
        entry = entry_of(self.choices, name)
        text(u"Dùng cho", top=10)
        line = WrapPanel()
        self.detail.Children.Add(line)
        self.role_boxes = {}
        for role, label in sfp.ROLES:
            box = CheckBox(Content=label, IsChecked=role in entry["roles"], Margin=Thickness(0, 2, 18, 4),
                           Foreground=self.brush("#E2E8F0"))
            self.role_boxes[role] = box
            box.Click += lambda sender, args: self._store()
            line.Children.Add(box)
        self.combos = []
        found = self.found.get(name)
        if not isinstance(found, dict):
            return
        for field, side, caption, rows in fields_of(found, prof):
            text(caption, top=8)
            combo = ComboBox(Height=26, Width=420, HorizontalAlignment=HorizontalAlignment.Left)
            wanted = entry["rods"].get(side, u"") if field == "rods" else entry[field]
            if wanted and wanted not in [value for value, _shown in rows]:
                rows = rows + [(wanted, u"{} (không còn tác dụng)".format(wanted))]
            for value, shown in rows:
                combo.Items.Add(shown)
            combo.SelectedIndex = [value for value, _shown in rows].index(wanted)
            combo.SelectionChanged += lambda sender, args: self._store()
            self.combos.append((field, side, [value for value, _shown in rows], combo))
            self.detail.Children.Add(combo)

    def _store(self):
        name = self.selected()
        if not name or self._loading:
            return
        entry = entry_of(self.choices, name)
        entry["roles"] = [role for role, box in self.role_boxes.items() if box.IsChecked]
        for field, side, values, combo in self.combos:
            value = values[combo.SelectedIndex]
            if field == "rods":
                entry["rods"][side] = value
            else:
                entry[field] = value
        store(self.choices, name, entry)
        self._mark(self.list.SelectedItem)
        self._show_selected()

    # -------------------------------------------------------------- buttons
    def _add(self, sender, args):
        from pyrevit import DB, forms
        labels, listed = {}, set(self.names())
        for name, symbol in self.symbols.items():
            family = symbol.Family
            if (name not in listed and symbol.Category is not None
                    and symbol.Category.CategoryType == DB.CategoryType.Model
                    and family.FamilyPlacementType == DB.FamilyPlacementType.OneLevelBased):
                labels[u"[{}] {}".format(symbol.Category.Name, name)] = name
        picked = (self.pick_fn or forms.SelectFromList.show)(
            sorted(labels), title=u"Chọn Family làm giá đỡ", button_name=u"Đo Family này", multiselect=False)
        if not picked:
            return
        name = labels[picked]
        status, prof, messages = self.state(name)
        if prof is None:
            self.owner._alert(u"Không dùng được '{}' làm giá đỡ:\n{}".format(name, u"\n".join(messages)))
            return
        self.choices[name] = {"roles": []}
        self._fill(name)

    def _remove(self, sender, args):
        self.choices.pop(self.selected(), None)
        self._fill()

    def _reload(self, sender, args):
        self._change(u"Thay Family '{}' trong dự án bằng bản trong thư viện Pykhang?",
                     lambda name: library.reload(self.doc, name))

    def _lock(self, sender, args):
        self._change(u"Khóa lại các ty không kéo được của Family '{}' trong dự án?",
                     lambda name: sfp.lock_loose_rods(self.doc, self.symbols[name], self.found[name]))

    def _change(self, question, action):
        """Change the Family in the project at once, after asking; then measure it again."""
        from System.Windows.Input import Cursors, Mouse
        name = self.selected()
        if not self.owner._confirm(question.format(name) + u"\n\nCác giá đã đặt bằng Family này sẽ đổi theo ngay, "
                                                          u"không chờ bấm Lưu. Có thể mất khoảng nửa phút."):
            return
        Mouse.OverrideCursor = Cursors.Wait
        error = None
        try:
            action(name)
        except Exception as ex:
            error = ex
        finally:
            Mouse.OverrideCursor = None
        if error is not None:
            self.owner._alert(u"Chưa sửa được '{}':\n{}".format(name, error))
            return
        self.found.pop(name, None)
        self._read_symbols()
        self._fill(name)

    def _done(self, sender, args):
        broken = [name for name in self.names()
                  if (name in self.used or library.roles_of(name, self.choices)) and self.state(name)[0] == "error"]
        if broken and not self.owner._confirm(u"Support sẽ từ chối các Family chưa dùng được:\n  {}\n\nVẫn đóng?".format(
                u"\n  ".join(broken))):
            return
        self.window.DialogResult = True

    def show(self):
        """The choices to store, or None when the dialog was closed without Xong."""
        return self.choices if self.window.ShowDialog() else None
