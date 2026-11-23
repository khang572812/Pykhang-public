# -*- coding: utf-8 -*-
"""Pykhang modal UI. UI callbacks only handle cached data, never Revit API."""
import os
from pyrevit import forms
from System.Windows import Visibility, Thickness, SystemParameters
from System.Windows.Controls import TextBlock, TextBox, ComboBox, CheckBox, ListBoxItem, StackPanel, Button, Slider, Expander, Orientation
from System.Windows.Controls.Primitives import UniformGrid
from System.Windows.Media import BrushConverter
from manage_geometry import parse_color
import settings_manager

try:
    text_type = unicode
except NameError:
    text_type = str


class ColorChoice(object):
    COLORS = ('#38BDF8', '#2563EB', '#2ECC71', '#F59E0B', '#EF4444', '#A855F7', '#F1F5F9', '#64748B')

    def __init__(self, value):
        self.view = StackPanel()
        self.swatches = []
        self.on_change = None
        grid = UniformGrid()
        grid.Columns = len(self.COLORS)
        for color in self.COLORS:
            button = Button()
            button.Tag, button.ToolTip = color, color
            button.Background = BrushConverter().ConvertFromString(color)
            button.Height, button.Margin = 30, Thickness(2)
            button.Padding = Thickness(0)
            button.Click += self._choose
            grid.Children.Add(button)
            self.swatches.append(button)
        self.view.Children.Add(grid)
        row = StackPanel()
        row.Orientation = Orientation.Horizontal
        self.label = TextBlock()
        self.label.Width, self.label.Margin = 100, Thickness(0, 5, 8, 0)
        row.Children.Add(self.label)
        custom = Button()
        custom.Content, custom.Padding = u'Màu khác…', Thickness(8, 4, 8, 4)
        custom.Click += self._custom
        row.Children.Add(custom)
        self.view.Children.Add(row)
        try:
            self.set_value(value)
        except ValueError:
            self.set_value('#38BDF8')

    def set_value(self, value):
        rgb = parse_color(text_type(value))
        self.value = '#{:02X}{:02X}{:02X}'.format(*rgb)
        self.label.Text = self.value
        for button in self.swatches:
            button.BorderThickness = Thickness(3 if button.Tag == self.value else 1)
            button.BorderBrush = BrushConverter().ConvertFromString('#F59E0B' if button.Tag == self.value else '#334155')
        if self.on_change:
            self.on_change()

    def _choose(self, sender, event):
        self.set_value(sender.Tag)

    def _custom(self, sender, event):
        import clr
        clr.AddReference('System.Windows.Forms')
        clr.AddReference('System.Drawing')
        from System.Windows.Forms import ColorDialog, DialogResult
        from System.Drawing import Color
        dialog = ColorDialog()
        try:
            dialog.FullOpen = True
            dialog.Color = Color.FromArgb(*parse_color(self.value))
            if dialog.ShowDialog() == DialogResult.OK:
                self.set_value('#{:02X}{:02X}{:02X}'.format(dialog.Color.R, dialog.Color.G, dialog.Color.B))
        finally:
            dialog.Dispose()


class PercentChoice(object):
    def __init__(self, value):
        self.view = StackPanel()
        self.label = TextBlock()
        self.slider = Slider()
        self.slider.Minimum, self.slider.Maximum = 0, 100
        self.slider.TickFrequency, self.slider.IsSnapToTickEnabled = 1, True
        self.slider.Margin = Thickness(0, 8, 0, 8)
        try:
            self.slider.Value = max(0, min(100, float(value)))
        except (TypeError, ValueError):
            self.slider.Value = 0
        self.slider.ValueChanged += self._changed
        self.view.Children.Add(self.label)
        self.view.Children.Add(self.slider)
        self._changed(None, None)

    def _changed(self, sender, event):
        self.label.Text = u'{}%'.format(int(self.slider.Value))

    @property
    def value(self):
        return int(self.slider.Value)


class ManageDialog(forms.WPFWindow):
    def __init__(self, title, description, fields=None, records=None,
                 selected=None, list_label=u"Chọn đối tượng · Ctrl/Shift để chọn nhiều",
                 require_selection=True, validator=None, settings_key=None,
                 compact=False, checkbox_selection=False, advanced_keys=None,
                 list_visible_when=None, values_override=None, apply_text=None,
                 secondary_label=None, secondary_result=None):
        forms.WPFWindow.__init__(self, os.path.join(os.path.dirname(__file__), 'manage_dialog.xaml'))
        try:
            import pk_styles
            pk_styles.apply(self)
        except Exception:
            pass
        self.Title = u"Pykhang · " + title
        self.txtHeading.Text = u"PYKHANG · " + title
        self.txtDescription.Text = description
        self.txtListLabel.Text = list_label
        self.result = None
        self._fields = fields or []
        self._records = records
        self._selected = set(selected or [])
        self._controls = {}
        self._require_selection = require_selection
        self._validator = validator
        self._settings_key = settings_key
        self._refreshing = False
        self._compact = compact
        self._checkbox_selection = checkbox_selection
        self._list_visible_when = list_visible_when
        self._advanced_keys = set(advanced_keys or [])
        self._secondary_result = secondary_result
        cached = settings_manager.load_settings(settings_key, {}) if settings_key else {}
        cached.update(values_override or {})
        advanced_panel = StackPanel()
        self.advanced = None
        if self._advanced_keys:
            self.advanced = Expander()
            self.advanced.Header = u'Tùy chọn thêm'
            self.advanced.Foreground = BrushConverter().ConvertFromString('#94A3B8')
            self.advanced.Margin = Thickness(0, 10, 0, 5)
            self.advanced.Content = advanced_panel
        for field in self._fields:
            key, label, kind, default = field[:4]
            panel = advanced_panel if key in self._advanced_keys else self.pnlFields
            value = cached.get(key, default)
            if kind == 'check':
                control = CheckBox()
                control.Content = label
                control.IsChecked = bool(value)
            else:
                heading = TextBlock()
                heading.Text = label
                heading.Margin = Thickness(0, 6, 0, 4)
                panel.Children.Add(heading)
                if kind == 'combo':
                    control = ComboBox()
                    for text in field[4]:
                        control.Items.Add(text)
                    if value in field[4]:
                        index = field[4].index(value)
                    else:
                        try:
                            index = int(value)
                        except (TypeError, ValueError):
                            index = int(default)
                    control.SelectedIndex = index if 0 <= index < len(field[4]) else int(default)
                elif kind == 'palette':
                    control = ColorChoice(value)
                elif kind == 'percent':
                    control = PercentChoice(value)
                else:
                    control = TextBox()
                    control.Text = text_type(value)
                if kind not in ('palette', 'percent'):
                    control.Margin = Thickness(0, 0, 0, 5)
            self._controls[key] = (control, kind)
            panel.Children.Add(control.view if kind in ('palette', 'percent') else control)
        if self.advanced is not None:
            self.pnlFields.Children.Add(self.advanced)
        if 'color' in self._controls and self._controls['color'][1] == 'palette' and 'change_color' in self._controls:
            self._controls['color'][0].on_change = lambda: setattr(self._controls['change_color'][0], 'IsChecked', True)
        if apply_text:
            self.btnApply.Content = apply_text
        if secondary_label:
            button = Button()
            button.Content = secondary_label
            button.Click += self._secondary
            self.btnCancel.Parent.Children.Insert(0, button)
        self.HeaderBar.MouseLeftButtonDown += self._drag
        self.btnClose.Click += self._cancel
        self.btnCancel.Click += self._cancel
        self.btnApply.Click += self._apply
        if records is None:
            self.pnlSelection.Visibility = Visibility.Collapsed
        else:
            self.txtSearch.TextChanged += self._filter
            self.lstItems.SelectionChanged += self._selection_changed
            self.btnAll.Click += self._all
            self.btnNone.Click += self._none
            self._populate('')
        if self._list_visible_when:
            self._controls[self._list_visible_when[0]][0].SelectionChanged += self._scope_changed
        self._scope_changed(None, None)

    def _scope_changed(self, sender, event):
        visible = self._records is not None
        if visible and self._list_visible_when:
            key, value = self._list_visible_when
            visible = self._controls[key][0].SelectedIndex == value
        self.pnlSelection.Visibility = Visibility.Visible if visible else Visibility.Collapsed
        if self._compact:
            self.MinWidth, self.Width, self.MinHeight = 480, 560, 280
            primary = [f for f in self._fields if f[0] not in self._advanced_keys]
            extra = sum(35 for f in primary if f[2] == 'palette')
            self.lstItems.Height = 145
            self.MaxHeight = max(300, SystemParameters.WorkArea.Height - 60)
            advanced_space = (30 if visible else 65) if self.advanced else 0
            self.Height = min(self.MaxHeight, max(300, 190 + 55 * len(primary) + extra + (270 if visible else 0) + advanced_space))

    def _secondary(self, sender, event):
        self.result = (dict(self._secondary_result or {}), [])
        self.Close()

    def _drag(self, sender, event):
        self.DragMove()

    def _cancel(self, sender, event):
        self.Close()

    def _remember_selection(self):
        for item in self.lstItems.Items:
            chosen = bool(item.Content.IsChecked) if self._checkbox_selection else item.IsSelected
            if chosen:
                self._selected.add(item.Tag)
            else:
                self._selected.discard(item.Tag)

    def _populate(self, query):
        self._refreshing = True
        try:
            self.lstItems.Items.Clear()
            for index, record in enumerate(self._records):
                if query.lower() not in record['label'].lower():
                    continue
                item = ListBoxItem()
                if self._checkbox_selection:
                    checkbox = CheckBox()
                    checkbox.Content, checkbox.Tag = record['label'], index
                    checkbox.Margin = Thickness(0, 1, 0, 1)
                    checkbox.IsChecked = index in self._selected
                    checkbox.Checked += self._check_changed
                    checkbox.Unchecked += self._check_changed
                    item.Content = checkbox
                else:
                    item.Content = record['label']
                item.Tag = index
                self.lstItems.Items.Add(item)
                item.IsSelected = index in self._selected if not self._checkbox_selection else False
        finally:
            self._refreshing = False
        self._count()

    def _filter(self, sender, event):
        self._remember_selection()
        self._populate(self.txtSearch.Text.strip())

    def _selection_changed(self, sender, event):
        if not self._refreshing and not self._checkbox_selection:
            self._remember_selection()
            self._count()

    def _check_changed(self, sender, event):
        if not self._refreshing:
            if sender.IsChecked:
                self._selected.add(sender.Tag)
            else:
                self._selected.discard(sender.Tag)
            self._count()

    def _count(self):
        self.txtSelectionCount.Text = u"Đã chọn: {}".format(len(self._selected))

    def _all(self, sender, event):
        if self._checkbox_selection:
            for item in self.lstItems.Items:
                item.Content.IsChecked = True
        else:
            self.lstItems.SelectAll()

    def _none(self, sender, event):
        self._selected.clear()
        if self._checkbox_selection:
            for item in self.lstItems.Items:
                item.Content.IsChecked = False
        else:
            self.lstItems.UnselectAll()
        self._count()

    def _apply(self, sender, event):
        if self._records is not None:
            self._remember_selection()
        values = {}
        for key, (control, kind) in self._controls.items():
            if kind == 'check':
                values[key] = bool(control.IsChecked)
            elif kind == 'combo':
                values[key] = control.SelectedIndex
            elif kind in ('palette', 'percent'):
                values[key] = control.value
            else:
                values[key] = control.Text.strip()
        chosen = [r for i, r in enumerate(self._records or []) if i in self._selected]
        if self._records is not None and self._require_selection and not chosen:
            self.txtValidation.Text = u"Hãy chọn ít nhất một mục trong danh sách."
            return
        try:
            if self._validator:
                self._validator(values, chosen)
        except (ValueError, TypeError) as error:
            self.txtValidation.Text = text_type(error)
            return
        if self._settings_key:
            # Names survive reordering and project-specific list differences.
            # Never persist a project element id or a dynamic list index.
            cached_values = dict(values)
            for key, (control, kind) in self._controls.items():
                if kind == 'combo':
                    cached_values[key] = text_type(control.SelectedItem)
            settings_manager.save_settings(self._settings_key, cached_values)
        self.result = (values, chosen)
        self.Close()


def ask(title, description, fields=None, records=None, selected=None,
        require_selection=True, validator=None, settings_key=None, list_label=None, **options):
    kwargs = dict(fields=fields, records=records, selected=selected,
                  require_selection=require_selection, validator=validator, settings_key=settings_key)
    if list_label is not None:
        kwargs['list_label'] = list_label
    kwargs.update(options)
    window = ManageDialog(title, description, **kwargs)
    window.ShowDialog()
    return window.result


def message(title, text):
    window = ManageDialog(title, text, require_selection=False)
    window.Height = 420
    window.btnApply.Content = u"Đóng"
    window.btnCancel.Visibility = Visibility.Collapsed
    window.ShowDialog()
