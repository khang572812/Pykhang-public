# -*- coding: utf-8 -*-
from __future__ import unicode_literals

__title__ = 'Bóc nhanh\nkhối lượng'
__doc__ = 'Thống kê MEP theo Hệ/Tầng/Loại/Size, chọn lại phần tử và xuất Excel.'
__author__ = 'Pykhang'
__persistentengine__ = True

import os
import re
import time
import clr
clr.AddReference('System.Data')
try:
    clr.AddReference('System.Data.Common')
except Exception:
    pass  # .NET Framework resolves DataTable from System.Data directly.
from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException
from System import Boolean, Double, Int32, Int64, String
from System.Collections.Generic import List
from System.Data import DataTable
from System.Windows import Visibility, SystemParameters
from Microsoft.Win32 import SaveFileDialog
import quick_takeoff as qto
import settings_manager
import mep_quantity_setup
import mep_setting_access
from unit_converter import feet_to_mm

XAML = os.path.join(os.path.dirname(__file__), 'QuickTakeoff.xaml')
logger = script.get_logger()
try:
    _RESULT_WINDOWS
except NameError:
    _RESULT_WINDOWS = []


def _export_initial_dir():
    """Last export folder from settings key ExportDir, or None if unset/missing/corrupt."""
    try:
        folder = settings_manager.load_settings('ExportDir', {}).get('dir')
    except Exception:
        return None
    if folder and hasattr(folder, 'lower') and os.path.isdir(folder):
        return folder
    return None


def _export_remember_dir(path):
    folder = os.path.dirname(path or '')
    if folder:
        settings_manager.save_settings('ExportDir', {'dir': folder})


class FocusEventHandler(UI.IExternalEventHandler):
    def __init__(self, window):
        self.window = window
        self.pending_ids = None
        self.deadline = 0

    def Execute(self, uiapp):
        window, values = self.window, self.pending_ids
        self.pending_ids = None
        if window is None or window._closed or not values:
            return
        try:
            if time.time() > self.deadline:
                raise ValueError(u'Yêu cầu Show vị trí đã hết thời gian chờ. Hãy bấm lại.')
            uidoc = uiapp.ActiveUIDocument
            if uidoc is None or not window.doc.IsValidObject or not uidoc.Document.Equals(window.doc):
                raise ValueError(u'Hãy chuyển về model {} rồi bấm Show vị trí lại.'.format(window.model_title))
            result = qto.focus_elements_in_plan(window.doc, uidoc, values)
            window.set_focus_status(u'Đã chọn {} phần tử; zoom {} phần tử trên {}.'.format(
                result['selected_count'], result['zoomed_count'], result['view_name']))
        except Exception as ex:
            logger.exception('QuickTakeoff modeless focus failed')
            window.set_focus_status(u'Không show được vị trí: {}'.format(ex))
        finally:
            if not window._closed:
                window._focus_pending = False
                window.FindName('btnShowLocation').IsEnabled = True
                window.FindName('btnSelect').IsEnabled = True

    def GetName(self):
        return 'Pykhang QuickTakeoff - Show location'


class TakeoffWindow(forms.WPFWindow):
    def __init__(self):
        forms.WPFWindow.__init__(self, XAML)
        try:
            import pk_styles
            pk_styles.apply(self)
        except Exception:
            pass
        self.MaxHeight = max(400, SystemParameters.WorkArea.Height - 30)
        self.MaxWidth = max(700, SystemParameters.WorkArea.Width - 30)
        self.FindName('HeaderBar').MouseLeftButtonDown += self.drag_header
        self.FindName('btnClose').Click += self.close_window
        self.KeyDown += self.on_key_down

    def drag_header(self, sender, args):
        self.DragMove()

    def close_window(self, sender, args):
        self.Close()


    def on_key_down(self, sender, args):
        from System.Windows.Input import Key
        if args.Key == Key.Escape:
            self.close_window(sender, args)


class OptionsWindow(TakeoffWindow):
    def __init__(self, doc, levels, boxes, selected_count):
        TakeoffWindow.__init__(self)
        self.options = None
        self.levels, self.boxes = levels, boxes
        self.model_key = doc.ProjectInformation.UniqueId
        saved = settings_manager.load_settings('QuickTakeoff', qto.DEFAULTS)
        # A whole-scope exception must be explicitly chosen on each run.
        saved['straight_c_cleat'] = False
        if saved.get('model_key') != self.model_key:
            saved.update(levels=[], scope_box='')
        self.scope = self.FindName('cbScope')
        self.level_list = self.FindName('lstLevels')
        self.box_list = self.FindName('cbScopeBox')
        self.system_mode = self.FindName('cbSystem')
        self.keywords = self.FindName('txtKeywords')
        self.joint_styles = ('auto', 'TDC', 'TDF', 'V', 'C')
        self.joint_style = self.FindName('cbJointStyle')
        for label in (u'Tự nhận theo tên Family / Type', 'TDC', 'TDF', u'Nẹp V', u'Nẹp C — không tính phần Q'):
            self.joint_style.Items.Add(label)
        style = saved.get('joint_style', 'auto')
        if style == 'C' or style not in self.joint_styles:
            style = 'auto'
        self.joint_style.SelectedIndex = self.joint_styles.index(style)
        self.checks = {}
        for key, control in (('pipe', 'ckPipe'), ('duct', 'ckDuct'),
                             ('tray', 'ckTray'), ('equip', 'ckEquip'),
                             ('metal', 'ckMetal'), ('insulation', 'ckInsulation'),
                             ('fitting_formula', 'ckFittingFormula'),
                             ('straight_formula', 'ckStraightFormula'),
                             ('real_level', 'ckRealLevel')):
            self.checks[key] = self.FindName(control)
            self.checks[key].IsChecked = bool(saved.get(key, qto.DEFAULTS.get(key, True)))
        for label in (u'Theo tầng / Toàn bộ model', u'Vùng chọn sẵn / Quét chọn', 'Scope Box'):
            self.scope.Items.Add(label)
        for level in levels:
            self.level_list.Items.Add(u'{} ({:g} mm)'.format(
                qto.element_name(level), round(feet_to_mm(qto.level_elevation(level)), 1)))
        for i, level in enumerate(levels):
            if qto.text_type(level.Id.Value) in saved.get('levels', []):
                self.level_list.SelectedItems.Add(self.level_list.Items[i])
        for box in boxes:
            self.box_list.Items.Add(qto.element_name(box))
        if boxes:
            self.box_list.SelectedIndex = next((i for i, b in enumerate(boxes)
                if qto.text_type(b.Id.Value) == saved.get('scope_box')), 0)
        self.system_mode.Items.Add('System Type - Loại hệ')
        self.system_mode.Items.Add('System Name - Tên hệ')
        self.system_mode.SelectedIndex = max(0, min(1, int(saved.get('system_mode', 0))))
        self.keywords.Text = saved.get('keywords', '')
        self.FindName('txtSelection').Text = (
            u'Có {} phần tử chọn sẵn. Chế độ Vùng chọn sẽ dùng vùng này.'.format(selected_count)
            if selected_count else u'Chế độ Quét chọn sẽ đóng bảng để bạn khoanh vùng trong Revit.')
        self.scope.SelectionChanged += self.scope_changed
        self.scope.SelectedIndex = max(0, min(2, int(saved.get('scope', 0))))
        self.scope_changed(None, None)
        self.FindName('btnAllLevels').Click += self.all_levels
        self.FindName('btnClearLevels').Click += self.clear_levels
        self.FindName('btnRun').Click += self.accept
        self.FindName('btnCancel').Click += self.close_window
        for key in ('insulation', 'fitting_formula', 'straight_formula'):
            self.checks[key].Checked += self.insulation_changed
            self.checks[key].Unchecked += self.insulation_changed
        self.insulation_changed(None, None)
        self.joint_style.SelectionChanged += self.insulation_changed

    def insulation_changed(self, sender, args):
        enabled = self.checks['insulation'].IsChecked == True
        self.checks['fitting_formula'].IsEnabled = enabled
        self.FindName('pnlFittingInfo').IsEnabled = enabled and self.checks['fitting_formula'].IsChecked == True
        self.checks['straight_formula'].IsEnabled = enabled
        self.FindName('pnlStraightInputs').IsEnabled = enabled and self.checks['straight_formula'].IsChecked == True
        self.joint_style.IsEnabled = enabled
        forced_c = enabled and self.joint_style.SelectedIndex == 4
        self.FindName('txtStraightCCleatWarning').Visibility = Visibility.Visible if forced_c else Visibility.Collapsed

    def scope_changed(self, sender, args):
        self.FindName('pnlLevels').Visibility = Visibility.Visible if self.scope.SelectedIndex == 0 else Visibility.Collapsed
        self.FindName('pnlScopeBox').Visibility = Visibility.Visible if self.scope.SelectedIndex == 2 else Visibility.Collapsed

    def all_levels(self, sender, args):
        self.level_list.SelectAll()

    def clear_levels(self, sender, args):
        self.level_list.UnselectAll()

    def accept(self, sender, args):
        options = dict((key, control.IsChecked == True) for key, control in self.checks.items())
        if not any(options[key] for key in ('pipe', 'duct', 'tray', 'equip')):
            forms.alert(u'Chọn ít nhất một bộ môn.', title='Pykhang')
            return
        if self.scope.SelectedIndex == 2 and self.box_list.SelectedIndex < 0:
            forms.alert(u'Model chưa có Scope Box hợp lệ. Hãy chọn phạm vi khác.', title='Pykhang')
            return
        options.update(scope=self.scope.SelectedIndex,
                       elbow_joints=1, elbow_formula=options['fitting_formula'], straight_c_cleat=False,
                       joint_style=self.joint_styles[max(0, self.joint_style.SelectedIndex)],
                       system_mode=self.system_mode.SelectedIndex,
                       keywords=self.keywords.Text.strip(), model_key=self.model_key,
                       levels=[qto.text_type(level.Id.Value) for i, level in enumerate(self.levels)
                               if self.level_list.SelectedItems.Contains(self.level_list.Items[i])],
                       scope_box=qto.text_type(self.boxes[self.box_list.SelectedIndex].Id.Value)
                       if self.box_list.SelectedIndex >= 0 else '')
        settings_manager.save_settings('QuickTakeoff', dict(options, straight_c_cleat=False,
            joint_style='auto' if options['joint_style']=='C' else options['joint_style']))
        self.options = options
        self.Close()


class ResultsWindow(TakeoffWindow):
    def __init__(self, doc, uidoc, rows, options, scope, warnings, matrix_snapshot=None):
        TakeoffWindow.__init__(self)
        self.doc, self.uidoc, self.rows = doc, uidoc, rows
        self.model_title = doc.Title
        self.options, self.scope, self.warnings = options, scope, warnings
        self.matrix_snapshot = matrix_snapshot or {}
        self._closed, self._focus_pending = False, False
        self.focus_handler = FocusEventHandler(self)
        self.focus_event = UI.ExternalEvent.Create(self.focus_handler)
        self.Closed += self.results_closed
        self.roots = qto.build_tree(rows)
        self.Width = min(1320, self.MaxWidth)
        self.MinWidth = min(950, self.MaxWidth)
        self.Height = min(790, self.MaxHeight)
        self.FindName('pnlOptions').Visibility = Visibility.Collapsed
        self.FindName('pnlResults').Visibility = Visibility.Visible
        self.grid = self.FindName('resultsGrid')
        t = qto.totals(rows)
        self.FindName('txtSummary').Text = (
            u'{} | {}\nSố lượng tổng: {:n} · dài {:,.3f} m · tôn {:,.3f} m² · cách nhiệt {:,.3f} m²'
            .format(doc.Title, scope, t['count'], t['length'], t['metal'], t['ins_area']))
        self.FindName('txtWarnings').Text = '\n'.join(warnings) or u'Không có cảnh báo đọc dữ liệu.'
        self.txt_matrix_basis = self.FindName('txtMatrixBasis')
        if self.txt_matrix_basis:
            self.txt_matrix_basis.Text = mep_quantity_setup.build_matrix_explanation(self.matrix_snapshot)
        self.FindName('btnExpand').Click += self.expand_all
        self.FindName('btnCollapse').Click += self.collapse_all
        self.FindName('btnToggle').Click += self.toggle
        self.FindName('btnShowLocation').Click += self.show_selected_locations
        self.FindName('btnSelect').Click += self.select_elements
        self.FindName('btnExport').Click += self.export
        self.FindName('btnResultClose').Click += self.close_window
        from System.Windows import RoutedEventHandler
        from System.Windows.Controls import Button
        self.grid.AddHandler(Button.ClickEvent, RoutedEventHandler(self.toggle_glyph), True)
        self.grid.MouseDoubleClick += self.double_click
        self.refresh()

    def on_key_down(self, sender, args):
        from System.Windows.Input import Key
        if args.Key == Key.Escape:
            self.close_window(sender, args)
        elif args.Key == Key.Enter:
            if self.grid.IsKeyboardFocusWithin and self.grid.SelectedItem is not None:
                self.queue_focus(self.node_for_item(self.grid.SelectedItem))
                args.Handled = True

    def results_closed(self, sender, args):
        self._closed = True
        self.focus_handler.window = None
        self.focus_handler.pending_ids = None
        self.focus_event.Dispose()
        if self in _RESULT_WINDOWS:
            _RESULT_WINDOWS.remove(self)

    def set_focus_status(self, text):
        self.FindName('txtFocusStatus').Text = text

    def refresh(self):
        # Keep selected rows that remain visible after expanding/collapsing a branch.
        selected_keys = set(node.key for node in self.selected_nodes()) if hasattr(self, 'visible_nodes') else set()
        self.visible_nodes = qto.flatten(self.roots)
        table = DataTable('Takeoff')
        for name, dtype in (('NodeId', Int32), ('Label', String), ('Glyph', String),
                            ('IndentWidth', Double), ('HasChildren', Boolean), ('Count', Int32),
                            ('Length', Double), ('Metal', Double), ('Thickness', String),
                            ('InsArea', Double)):
            table.Columns.Add(name, dtype)
        for index, node in enumerate(self.visible_nodes):
            row = table.NewRow()
            row['NodeId'] = index
            row['Label'] = node.label
            row['Glyph'] = ('−' if node.open else '+') if node.children else ''
            row['IndentWidth'] = 18.0 * node.depth
            row['HasChildren'] = bool(node.children)
            row['Count'] = node.count
            row['Length'], row['Metal'] = node.values['length'], node.values['metal']
            row['InsArea'] = node.values['ins_area']
            row['Thickness'] = ('{:g}'.format(next(iter(node.thickness)))
                                if node.depth == 3 and len(node.thickness) == 1 else '—')
            table.Rows.Add(row)
        self.table = table
        self.grid.ItemsSource = table.DefaultView
        for index, node in enumerate(self.visible_nodes):
            if node.key in selected_keys:
                self.grid.SelectedItems.Add(table.DefaultView[index])

    def selected_node(self):
        return self.node_for_item(self.grid.SelectedItem)

    def selected_nodes(self):
        nodes = [self.node_for_item(item) for item in list(self.grid.SelectedItems)]
        return [node for node in nodes if node is not None]

    def node_for_item(self, item):
        return self.visible_nodes[int(item['NodeId'])] if item is not None else None

    def toggle_node(self, node):
        if node and node.children:
            node.open = not node.open
            self.refresh()

    def toggle_glyph(self, sender, args):
        # The tree markers are real WPF buttons inside the first data column;
        # their bubbling Click event reaches this DataGrid even with virtualized rows.
        from System.Windows.Controls import Button, DataGridRow
        from System.Windows.Media import VisualTreeHelper
        source, row, marker = args.OriginalSource, None, None
        while source is not None and source is not self.grid:
            if isinstance(source, Button) and source.Tag == 'qto-toggle':
                marker = source
            if isinstance(source, DataGridRow):
                row = source
                break
            try:
                source = VisualTreeHelper.GetParent(source)
            except Exception:
                source = None
        if marker is not None and row is not None:
            node = self.node_for_item(row.Item)
            if node and node.children:
                node.open = not node.open
                from System import Action
                from System.Windows.Threading import DispatcherPriority
                self.Dispatcher.BeginInvoke(DispatcherPriority.Background, Action(self.refresh))

    def expand_all(self, sender, args):
        for node in qto.flatten(self.roots, True):
            node.open = True
        self.refresh()

    def collapse_all(self, sender, args):
        for node in qto.flatten(self.roots, True):
            node.open = False
        self.refresh()

    def toggle(self, sender, args):
        self.toggle_node(self.selected_node())

    def double_click(self, sender, args):
        # Headers and +/- buttons must not navigate away from the quantity table.
        from System.Windows.Media import VisualTreeHelper
        from System.Windows.Controls import Button, DataGridRow
        source = args.OriginalSource
        while source is not None and not isinstance(source, DataGridRow):
            if isinstance(source, Button):
                return
            try:
                source = VisualTreeHelper.GetParent(source)
            except Exception:
                source = None
        if source is not None:
            args.Handled = True
            self.queue_focus(self.node_for_item(source.Item))

    def select_elements(self, sender, args):
        self.show_selected_locations(sender, args)

    def show_selected_locations(self, sender, args):
        nodes = self.selected_nodes()
        if not nodes:
            forms.alert(u'Hãy chọn ít nhất một dòng trong bảng. Giữ Ctrl/Shift để chọn nhiều dòng.', title='Pykhang')
            return
        self.queue_focus_nodes(nodes)

    def queue_focus(self, node):
        if node is None:
            return
        self.queue_focus_nodes([node])

    def queue_focus_nodes(self, nodes):
        if self._focus_pending:
            return
        try:
            values = set()
            for node in nodes:
                values.update(node.ids)
            if not values:
                self.set_focus_status(u'Không có phần tử trong các dòng đã chọn.')
                return
            # A modeless WPF callback must not read/write the Revit document.
            self.focus_handler.pending_ids = sorted(values)
            self.focus_handler.deadline = time.time()+30
            self._focus_pending = True
            self.FindName('btnShowLocation').IsEnabled = False
            self.FindName('btnSelect').IsEnabled = False
            request = self.focus_event.Raise().ToString()
            if request not in ('Accepted', 'Pending'):
                self._focus_pending = False
                self.FindName('btnShowLocation').IsEnabled = True
                self.FindName('btnSelect').IsEnabled = True
                self.set_focus_status(u'Revit đang bận ({}). Hãy bấm Show vị trí lại.'.format(request))
            else:
                self.set_focus_status(u'Đang chọn và zoom {} phần tử; bảng vẫn mở.'.format(len(values)))
        except Exception as ex:
            self._focus_pending = False
            self.FindName('btnShowLocation').IsEnabled = True
            self.FindName('btnSelect').IsEnabled = True
            logger.exception('QuickTakeoff selection failed')
            self.set_focus_status(qto.text_type(ex))

    def export(self, sender, args):
        dialog = SaveFileDialog()
        dialog.Title = u'Xuất khối lượng Pykhang'
        dialog.Filter = 'Excel workbook (*.xlsx)|*.xlsx'
        dialog.DefaultExt = '.xlsx'
        dialog.AddExtension = True
        dialog.OverwritePrompt = True
        dialog.FileName = re.sub(r'[<>:"/\\|?*]', '_', self.model_title) + '_KhoiLuong.xlsx'
        initial_dir = _export_initial_dir()
        if initial_dir:
            dialog.InitialDirectory = initial_dir
        if dialog.ShowDialog() != True:
            return
        _export_remember_dir(dialog.FileName)
        try:
            sheets = qto.report_sheets(self.rows, self.options, self.scope,
                                       self.warnings, self.model_title)
            extra_notes = mep_quantity_setup.build_notes_sheet_rows(self.matrix_snapshot)
            for sheet_name, sheet_data in sheets:
                if sheet_name == u'Ghi chú':
                    sheet_data.extend(extra_notes)
                    break
            qto.write_xlsx(dialog.FileName, sheets)
            forms.alert(u'Đã xuất 5 sheet:\n{}'.format(dialog.FileName), title='Pykhang')
        except Exception as ex:
            logger.exception('QuickTakeoff export failed')
            forms.alert(u'Không xuất được Excel. Nếu file đang mở, hãy đóng file rồi xuất lại.\n{}'.format(ex), title='Pykhang')


def main():
    doc, uidoc = revit.doc, revit.uidoc
    if doc is None or uidoc is None or doc.IsFamilyDocument:
        forms.alert(u'Hãy mở một project Revit để bóc khối lượng.', title='Pykhang')
        return
    levels = sorted(DB.FilteredElementCollector(doc).OfClass(DB.Level), key=qto.level_elevation)
    boxes = sorted(DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_VolumeOfInterest)
                   .WhereElementIsNotElementType(), key=qto.element_name)
    preselected = list(uidoc.Selection.GetElementIds())
    window = OptionsWindow(doc, levels, boxes, len(preselected))
    window.ShowDialog()
    options = window.options
    if options is None:
        return
    elements, mapping, scope = qto.collect(doc, uidoc, levels, boxes, options, preselected)
    if not elements:
        forms.alert(u'Không có cấu kiện MEP trong phạm vi đã chọn.', title='Pykhang')
        return
    with forms.ProgressBar(title=u'Bóc khối lượng MEP ({value}/{max_value})',
                           cancellable=True, step=max(1, len(elements)//100)) as progress:
        rows, warnings = qto.measure(doc, elements, levels, options, mapping, progress)
    if rows is None:
        return
    if not rows:
        forms.alert(u'Không có phần tử khớp bộ lọc.\n' + '\n'.join(warnings), title='Pykhang')
        return
    for previous in list(_RESULT_WINDOWS):
        if not previous._closed and previous.doc.Equals(doc):
            previous.Close()
    mep_cfg = mep_setting_access.load(doc)
    matrix_snapshot = mep_quantity_setup.create_run_snapshot(mep_cfg)
    result = ResultsWindow(doc, uidoc, rows, options, scope, warnings, matrix_snapshot=matrix_snapshot)
    _RESULT_WINDOWS.append(result)
    result.Show()


try:
    main()
except OperationCanceledException:
    pass
except Exception as error:
    logger.exception('QuickTakeoff failed')
    forms.alert(u'Lỗi bóc khối lượng:\n{}\nGửi toàn bộ traceback trong Output để xử lý.'.format(error), title='Pykhang')
