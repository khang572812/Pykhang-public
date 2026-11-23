# -*- coding: utf-8 -*-
"""Pykhang modeless alignment panel and API-safe interactive selection."""
import os
import traceback
from pyrevit import forms, script
from Autodesk.Revit import DB, UI
from Autodesk.Revit.UI.Selection import ISelectionFilter, ObjectType
from Autodesk.Revit.Exceptions import OperationCanceledException
from System import AppDomain
from System.Collections.Generic import List
from System.Windows import Thickness
from System.Windows.Controls import Button, StackPanel, TextBlock, Canvas
from System.Windows.Media import BrushConverter
from System.Windows.Shapes import Rectangle, Line, Ellipse
import manage_alignment as align
import settings_manager

_SESSION = 'Pykhang.Manage.Align.Reference.v1'
_BRUSHES = BrushConverter()


def _brush(color):
    return _BRUSHES.ConvertFromString(color)


class _Selectable(ISelectionFilter):
    def __init__(self, view):
        self.view = view

    def AllowElement(self, element):
        return align.selectable(element, self.view)

    def AllowReference(self, reference, point):
        return reference.LinkedElementId == DB.ElementId.InvalidElementId


def _pick_element(uidoc, view, prompt):
    reference = uidoc.Selection.PickObject(ObjectType.Element, _Selectable(view), prompt)
    return uidoc.Document.GetElement(reference.ElementId) if reference else None


def run_loop(uidoc, mode, picker=None, apply=None):
    """Preselected batch or immediate single picks; Esc: targets -> anchor -> exit."""
    doc, view = uidoc.Document, uidoc.Document.ActiveView
    if view is None or view.IsTemplate:
        raise ValueError(u'Hãy mở view hoặc Sheet cần căn lề.')
    pick = picker or (lambda prompt: _pick_element(uidoc, view, prompt))
    perform = apply or align.align_to_reference
    result = dict(moved=0, already=0, skipped=[], traces=[], batches=0)

    def once(reference, targets):
        report = perform(doc, view, reference, targets, mode)
        result['batches'] += 1
        result['moved'] += report['moved']
        result['already'] += report['already']
        result['skipped'].extend(report['skipped'])
        result['traces'].extend(report.get('traces', []))

    while True:
        selected = list(uidoc.Selection.GetElementIds())
        try:
            reference = pick(u'Pykhang · Bấm VẬT MỐC đứng yên (Esc để về bảng chọn)')
        except OperationCanceledException:
            break
        if reference is None:
            break
        if len(selected) >= 2 and reference.Id in selected:
            targets = [doc.GetElement(i) for i in selected if i != reference.Id]
            once(reference, targets)
            valid_ids = [i for i in selected if doc.GetElement(i) is not None]
            uidoc.Selection.SetElementIds(List[DB.ElementId](valid_ids))
            continue
        while True:
            try:
                target = pick(u'Pykhang · Bấm vật cần căn: chạy ngay, bấm tiếp để căn tiếp (Esc để đổi mốc)')
            except OperationCanceledException:
                break
            if target is None:
                break
            if target.Id != reference.Id:
                once(reference, [target])
    return result


def _picture(mode):
    canvas = Canvas()
    canvas.Width, canvas.Height = 64, 42
    vertical = mode in ('left', 'right', 'center', 'origin_column')
    positions = {'left': 6, 'right': 58, 'top': 5, 'bottom': 37,
                 'center': 32, 'middle': 21, 'origin_row': 21, 'origin_column': 32}
    rule = Line()
    if vertical:
        rule.X1 = rule.X2 = positions[mode]
        rule.Y1, rule.Y2 = 2, 40
    else:
        rule.Y1 = rule.Y2 = positions[mode]
        rule.X1, rule.X2 = 2, 62
    rule.Stroke, rule.StrokeThickness = _brush('#38BDF8'), 2
    canvas.Children.Add(rule)
    for i, size in enumerate((32, 20, 28)):
        if mode.startswith('origin_'):
            symbol = Ellipse()
            symbol.Width = symbol.Height = 6
            x, y = ((29, 5 + i * 12) if vertical else (10 + i * 18, 18))
        else:
            symbol = Rectangle()
            symbol.Width, symbol.Height = ((size, 6) if vertical else (6, size * 0.75))
            if vertical:
                x = 10 if mode == 'left' else (54 - size if mode == 'right' else 32 - size / 2.0)
                y = 5 + i * 12
            else:
                x = 10 + i * 18
                y = 9 if mode == 'top' else (33 - size * 0.75 if mode == 'bottom' else 21 - size * 0.375)
            symbol.RadiusX = symbol.RadiusY = 1
        symbol.Fill = _brush('#F1F5F9')
        Canvas.SetLeft(symbol, x)
        Canvas.SetTop(symbol, y)
        canvas.Children.Add(symbol)
    return canvas


class AlignWindow(forms.WPFWindow):
    def __init__(self, preset=None, persist=True):
        forms.WPFWindow.__init__(self, os.path.join(os.path.dirname(__file__), 'manage_align.xaml'))
        try:
            import pk_styles
            pk_styles.apply(self)
        except Exception:
            pass
        cached = settings_manager.load_settings('ManageNative_AlignReference', {}) if persist else {}
        self.mode = preset or cached.get('mode', 'left')
        if self.mode not in align.MODES:
            self.mode = 'left'
        self.persist = persist
        self.busy, self.closed = False, False
        self.external_event = None
        self.handler = None
        self.cells = []
        for index, mode in enumerate(align.MODES):
            button = Button()
            button.Tag, button.ToolTip = mode, align.TIPS[index] + u' Bấm để chọn vật ngay.'
            button.Height = 82
            content = StackPanel()
            content.Children.Add(_picture(mode))
            label = TextBlock()
            label.Text = align.NAMES[index]
            label.Margin = Thickness(0, 6, 0, 0)
            content.Children.Add(label)
            button.Content = content
            button.Click += self._choose
            (self.pnlEdges if index < 4 else self.pnlCenters).Children.Add(button)
            self.cells.append(button)
        self.HeaderBar.MouseLeftButtonDown += self._drag
        self.btnClose.Click += self._close
        self.btnDone.Click += self._close
        self.btnPick.Click += self._request
        self.Closing += self._closing
        self.Closed += self._closed
        self.sync()

    def _drag(self, sender, event):
        self.DragMove()

    def _close(self, sender, event):
        self.Close()

    def _closing(self, sender, event):
        if self.busy:
            event.Cancel = True

    def _closed(self, sender, event):
        self.closed = True
        if self.persist:
            settings_manager.save_settings('ManageNative_AlignReference', {'mode': self.mode})
        if AppDomain.CurrentDomain.GetData(_SESSION) is self:
            AppDomain.CurrentDomain.SetData(_SESSION, None)
        if self.external_event is not None:
            self.external_event.Dispose()
            self.external_event = None
        self.handler = None

    def sync(self):
        for button in self.cells:
            chosen = button.Tag == self.mode
            button.Background = _brush('#1D4ED8' if chosen else '#334155')
            button.BorderBrush = _brush('#38BDF8' if chosen else '#334155')
            button.BorderThickness = Thickness(1)

    def _choose(self, sender, event):
        if not self.busy:
            self.mode = sender.Tag
            self.sync()
            self.request()

    def _request(self, sender, event):
        self.request()

    def request(self):
        if self.busy or self.closed:
            return
        if self.external_event is None:
            self.status(u'Chưa tạo được kênh Revit; hãy đóng bảng và mở lại.', True)
            return
        self.busy = True
        self.btnPick.IsEnabled = False
        try:
            response = self.external_event.Raise()
            if response != UI.ExternalEventRequest.Accepted:
                self.finish(u'Revit chưa nhận lệnh ({}); hãy thử lại.'.format(response), True, show=False)
                return
            self.Hide()
        except Exception:
            script.get_logger().error(traceback.format_exc())
            self.finish(u'Không gọi được lệnh Revit; hãy đóng bảng và mở lại.', True, show=False)

    def status(self, text, problem=False):
        self.txtStatus.Text = text
        self.txtStatus.Foreground = _brush('#F59E0B' if problem else '#38BDF8')

    def finish(self, text, problem=False, show=True):
        self.busy = False
        self.btnPick.IsEnabled = True
        self.status(text, problem)
        if show and not self.closed:
            self.Show()
            self.Activate()


class AlignHandler(UI.IExternalEventHandler):
    def __init__(self, window):
        self.window = window

    def GetName(self):
        return 'Pykhang - Can le'

    def Execute(self, uiapp):
        window = self.window
        if window is None or window.closed:
            return
        text, problem = u'Đã kết thúc chọn. Chọn kiểu căn để tiếp tục.', False
        try:
            uidoc = uiapp.ActiveUIDocument
            if uidoc is None or uidoc.Document.IsFamilyDocument:
                raise ValueError(u'Hãy mở một dự án Revit trước khi căn lề.')
            report = run_loop(uidoc, window.mode)
            text = u'Đã căn: {} · Đã đúng sẵn: {} · Bỏ qua: {}'.format(
                report['moved'], report['already'], len(report['skipped']))
            if report['skipped']:
                text += '\n' + '\n'.join(report['skipped'][:8])
                problem = True
            for trace in report['traces']:
                script.get_logger().error(trace)
        except OperationCanceledException:
            pass
        except ValueError as error:
            text, problem = u'{}'.format(error), True
        except Exception as error:
            script.get_logger().error(traceback.format_exc())
            text, problem = u'Lệnh không hoàn tất: {}'.format(error), True
        finally:
            window.finish(text, problem)


def open_panel(preset=None, start=False):
    window = AppDomain.CurrentDomain.GetData(_SESSION)
    if window is not None and not window.closed:
        if not window.busy:
            if preset in align.MODES:
                window.mode = preset
                window.sync()
            window.Show()
            window.Activate()
            if start:
                window.request()
        return window
    window = AlignWindow(preset)
    window.handler = AlignHandler(window)
    window.external_event = UI.ExternalEvent.Create(window.handler)
    AppDomain.CurrentDomain.SetData(_SESSION, window)
    window.Show()
    if start:
        window.request()
    return window
