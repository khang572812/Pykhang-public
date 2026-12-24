# -*- coding: utf-8 -*-
"""
[PYKHANG] Split Duct - Công cụ chia đốt ống gió tự động theo quy cách.
Pykhang Extension - HVAC Toolset.
"""
__title__ = "Split\nDuct"
__doc__ = "Chia đốt hàng loạt ống gió theo khoảng cách tiêu chuẩn hoặc bảng quy cách kích thước."
__author__ = "Pykhang"

import math
import os
import sys

# Đảm bảo thư mục lib luôn nằm trong sys.path
_current_dir = os.path.dirname(__file__)
_ext_dir = os.path.abspath(os.path.join(_current_dir, "..", "..", "..", ".."))
_lib_dir = os.path.join(_ext_dir, "lib")
if _lib_dir not in sys.path:
    sys.path.insert(0, _lib_dir)

from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.DB.Mechanical import Duct, MechanicalUtils

import settings_manager
import copy
import duct_segmentation
import duct_split_runner
import duct_joint_project
import mep_setting_access
from unit_converter import mm_to_feet, feet_to_mm

# WPF References
import clr
clr.AddReference("PresentationFramework")
clr.AddReference("PresentationCore")
clr.AddReference("WindowsBase")
clr.AddReference("System.Data.Common")
clr.AddReference("System.Data")
import System
from System.Windows.Controls import Grid, ColumnDefinition, TextBox, Button
from System.Windows import GridLength, GridUnitType, Thickness, VerticalAlignment, HorizontalAlignment
from System.Windows.Media import SolidColorBrush, Color
from System.Windows.Input import Key, Cursors

logger = script.get_logger()
uidoc = revit.uidoc
doc = revit.doc

XAML_FILE = os.path.join(os.path.dirname(__file__), "SplitDuct.xaml")

# Cấu hình mặc định (Erik Frits Pattern)
DEFAULT_SETTINGS = {
    "scope": "manual",          # "manual" | "view"
    "method": "matrix",         # "matrix" | "manual" | "auto"
    "manual_dist": "1180",
    "keep_coupling": True,
    "skip_short_end": True,
    "min_remainder_mm": "100",
    "reverse": False,
    "equal": False,
    "stock": True,
    "rules": [
        {"min": "0", "max": "350", "dist": "1180"},
        {"min": "350", "max": "9999", "dist": "1120"}
    ]
}


class WarningSwallower(DB.IFailuresPreprocessor):
    """Tự động nuốt các cảnh báo nhỏ của Revit khi cắt ống gió."""
    def PreprocessFailures(self, failuresAccessor):
        failuresAccessor.DeleteAllWarnings()
        return DB.FailureProcessingResult.Continue


class DuctSelectionFilter(UI.Selection.ISelectionFilter):
    """Bộ lọc chỉ cho phép chọn ống gió (Duct)."""
    def AllowElement(self, elem):
        return isinstance(elem, Duct)

    def AllowReference(self, ref, pos):
        return True


class RuleRowUI:
    """Quản lý một dòng giao diện trong bảng quy tắc Auto Rules."""
    def __init__(self, parent_panel, min_val="0", max_val="350", dist_val="1180", on_delete_callback=None):
        self.parent_panel = parent_panel
        self.on_delete_callback = on_delete_callback

        self.grid = Grid()
        self.grid.Margin = Thickness(0, 2, 0, 2)

        # 4 Cột: > (mm), <= (mm), Dist (mm), Xóa
        col1 = ColumnDefinition()
        col1.Width = GridLength(80)
        col2 = ColumnDefinition()
        col2.Width = GridLength(80)
        col3 = ColumnDefinition()
        col3.Width = GridLength(1.0, GridUnitType.Star)
        col4 = ColumnDefinition()
        col4.Width = GridLength(34)

        self.grid.ColumnDefinitions.Add(col1)
        self.grid.ColumnDefinitions.Add(col2)
        self.grid.ColumnDefinitions.Add(col3)
        self.grid.ColumnDefinitions.Add(col4)

        bg_brush = SolidColorBrush(Color.FromRgb(15, 23, 42))       # #0F172A
        border_brush = SolidColorBrush(Color.FromRgb(51, 65, 85))   # #334155
        text_brush = SolidColorBrush(Color.FromRgb(226, 232, 240))  # #E2E8F0

        def create_box(val):
            tb = TextBox()
            tb.Text = str(val)
            tb.Background = bg_brush
            tb.BorderBrush = border_brush
            tb.BorderThickness = Thickness(1)
            tb.Foreground = text_brush
            tb.Height = 24
            tb.Padding = Thickness(4, 2, 4, 2)
            tb.VerticalContentAlignment = VerticalAlignment.Center
            tb.Margin = Thickness(2, 0, 2, 0)
            return tb

        self.txt_min = create_box(min_val)
        self.txt_max = create_box(max_val)
        self.txt_dist = create_box(dist_val)

        Grid.SetColumn(self.txt_min, 0)
        Grid.SetColumn(self.txt_max, 1)
        Grid.SetColumn(self.txt_dist, 2)

        self.btn_del = Button()
        self.btn_del.Content = "✕"
        self.btn_del.Width = 22
        self.btn_del.Height = 22
        self.btn_del.Background = SolidColorBrush(Color.FromArgb(0, 0, 0, 0))
        self.btn_del.Foreground = SolidColorBrush(Color.FromRgb(239, 68, 68)) # #EF4444
        self.btn_del.BorderThickness = Thickness(0)
        self.btn_del.Cursor = Cursors.Hand
        self.btn_del.Click += self.on_del_clicked
        Grid.SetColumn(self.btn_del, 3)

        self.grid.Children.Add(self.txt_min)
        self.grid.Children.Add(self.txt_max)
        self.grid.Children.Add(self.txt_dist)
        self.grid.Children.Add(self.btn_del)

        self.parent_panel.Children.Add(self.grid)

    def on_del_clicked(self, sender, args):
        self.parent_panel.Children.Remove(self.grid)
        if self.on_delete_callback:
            self.on_delete_callback(self)

    def get_data(self):
        try:
            return {
                "min": float(self.txt_min.Text.strip()),
                "max": float(self.txt_max.Text.strip()),
                "dist": float(self.txt_dist.Text.strip())
            }
        except Exception:
            return None


class SplitDuctWindow(forms.WPFWindow):
    """Cửa sổ Dark Mode cấu hình chia đốt ống gió Pykhang."""
    def __init__(self, setup_notes=()):
        forms.WPFWindow.__init__(self, XAML_FILE)
        try:
            import pk_styles
            pk_styles.apply(self)
        except Exception:
            pass

        self.header_bar = self.FindName("HeaderBar")
        self.btn_close = self.FindName("btnClose")
        self.rbManual = self.FindName("rbManual")
        self.rbCurrentView = self.FindName("rbCurrentView")
        self.rbMethodManual = self.FindName("rbMethodManual")
        self.rbMethodAuto = self.FindName("rbMethodAuto")
        self.rbMethodMatrix = self.FindName("rbMethodMatrix")
        self.txtMinRemainder = self.FindName("txtMinRemainder")
        self.chkReverse = self.FindName("chkReverse")
        self.chkEqual = self.FindName("chkEqual")
        self.chkStock = self.FindName('chkStock')
        self.cbFabrication = self.FindName('cbFabrication')
        self.gridManualDist = self.FindName("gridManualDist")
        self.txtManualDist = self.FindName("txtManualDist")
        self.pnlAutoRules = self.FindName("pnlAutoRules")
        self.spRulesList = self.FindName("spRulesList")
        self.btnAddRule = self.FindName("btnAddRule")
        self.btnResetRules = self.FindName("btnResetRules")
        self.chkKeepCoupling = self.FindName("chkKeepCoupling")
        self.chkSkipShortEnd = self.FindName("chkSkipShortEnd")
        self.btnRun = self.FindName("btnRun")
        self.btnCancel = self.FindName("btnCancel")

        if setup_notes:
            from System.Windows import Visibility
            self.txtSetupNote.Text = u"⚠ " + u"\n".join(setup_notes)
            self.txtSetupNote.Visibility = Visibility.Visible

        self.rule_rows = []
        self.is_confirmed = False

        # Khôi phục cấu hình người dùng
        self.saved_settings = settings_manager.load_settings("SplitDuct", DEFAULT_SETTINGS)
        self.apply_settings(self.saved_settings)

        # Đăng ký sự kiện UI
        if self.header_bar:
            self.header_bar.MouseLeftButtonDown += self.on_drag_window
        if self.btn_close:
            self.btn_close.Click += self.on_cancel
        if self.btnCancel:
            self.btnCancel.Click += self.on_cancel
        if self.btnRun:
            self.btnRun.Click += self.on_run

        self.rbMethodManual.Checked += self.on_method_changed
        self.rbMethodAuto.Checked += self.on_method_changed
        self.rbMethodMatrix.Checked += self.on_method_changed
        self.chkStock.Checked += self.on_method_changed
        self.chkStock.Unchecked += self.on_method_changed
        self.btnAddRule.Click += self.on_add_rule
        self.btnResetRules.Click += self.on_reset_rules

        self.KeyDown += self.on_key_down

    def apply_settings(self, settings):
        scope = settings.get("scope", "manual")
        if scope == "view":
            self.rbCurrentView.IsChecked = True
        else:
            self.rbManual.IsChecked = True

        method = settings.get("method", "matrix")
        if method == "auto":
            self.rbMethodAuto.IsChecked = True
        elif method == "matrix":
            self.rbMethodMatrix.IsChecked = True
        else:
            self.rbMethodManual.IsChecked = True

        self.txtManualDist.Text = str(settings.get("manual_dist", "1180"))
        self.chkKeepCoupling.IsChecked = bool(settings.get("keep_coupling", True))
        self.chkSkipShortEnd.IsChecked = bool(settings.get("skip_short_end", True))
        self.txtMinRemainder.Text = str(settings.get('min_remainder_mm', '100' if settings.get('skip_short_end', True) else '0'))
        self.chkReverse.IsChecked = bool(settings.get('reverse', False))
        self.chkEqual.IsChecked = bool(settings.get('equal', False))
        self.chkStock.IsChecked = bool(settings.get('stock', True))
        self.cbFabrication.SelectedIndex = int(settings.get('fabrication_index', 0))

        # Khôi phục các hàng rules
        self.spRulesList.Children.Clear()
        self.rule_rows = []
        raw_rules = settings.get("rules", DEFAULT_SETTINGS["rules"])
        for r in raw_rules:
            row = RuleRowUI(
                self.spRulesList,
                min_val=r.get("min", "0"),
                max_val=r.get("max", "350"),
                dist_val=r.get("dist", "1180"),
                on_delete_callback=self.on_row_deleted
            )
            self.rule_rows.append(row)

        self.update_method_ui()

    def update_method_ui(self):
        is_manual = bool(self.rbMethodManual.IsChecked)
        self.gridManualDist.IsEnabled = is_manual
        self.pnlAutoRules.IsEnabled = bool(self.rbMethodAuto.IsChecked)
        self.txtMinRemainder.IsEnabled = not bool(self.rbMethodMatrix.IsChecked)
        self.chkEqual.IsEnabled = not bool(self.chkStock.IsChecked)
        if self.chkStock.IsChecked:
            self.chkEqual.IsChecked = False

    def on_method_changed(self, sender, args):
        self.update_method_ui()

    def on_add_rule(self, sender, args):
        # Mặc định thêm dòng tiếp theo
        last_max = "1000"
        if self.rule_rows:
            last_max = self.rule_rows[-1].txt_max.Text.strip()
        row = RuleRowUI(
            self.spRulesList,
            min_val=last_max,
            max_val="9999",
            dist_val="1120",
            on_delete_callback=self.on_row_deleted
        )
        self.rule_rows.append(row)

    def on_reset_rules(self, sender, args):
        self.spRulesList.Children.Clear()
        self.rule_rows = []
        for r in DEFAULT_SETTINGS["rules"]:
            row = RuleRowUI(
                self.spRulesList,
                min_val=r["min"],
                max_val=r["max"],
                dist_val=r["dist"],
                on_delete_callback=self.on_row_deleted
            )
            self.rule_rows.append(row)

    def on_row_deleted(self, row):
        if row in self.rule_rows:
            self.rule_rows.remove(row)

    def on_drag_window(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass

    def on_cancel(self, sender, args):
        self.is_confirmed = False
        self.Close()

    def on_key_down(self, sender, args):
        if args.Key == Key.Escape:
            self.on_cancel(sender, args)
        elif args.Key == Key.Enter:
            self.on_run(sender, args)

    def on_run(self, sender, args):
        is_manual = bool(self.rbMethodManual.IsChecked)
        is_matrix = bool(self.rbMethodMatrix.IsChecked)
        rules_data = []
        try:
            minimum = 0.0 if is_matrix else duct_segmentation.number(self.txtMinRemainder.Text, 'Đốt min')
            if minimum < 0:
                raise ValueError('Đốt min phải ≥ 0 mm.')
            for r in self.rule_rows:
                d = r.get_data()
                if d is None and not (is_manual or is_matrix):
                    raise ValueError('Bảng riêng có dòng không hợp lệ.')
                if d is not None:
                    rules_data.append(d)
            if is_manual:
                duct_segmentation.plan_lengths(1, self.txtManualDist.Text, minimum)
            elif not is_matrix:
                for r in rules_data:
                    duct_segmentation.legacy_rule([r], (r['min']+r['max'])/2.0)
                    duct_segmentation.plan_lengths(1, r['dist'], minimum)
                if not rules_data:
                    raise ValueError('Bảng riêng chưa có quy tắc.')
        except ValueError as ex:
            forms.alert(str(ex), title='[PYKHANG] Split Duct')
            return

        save_dict = {
            "scope": "view" if self.rbCurrentView.IsChecked else "manual",
            "method": "matrix" if is_matrix else ("manual" if is_manual else "auto"),
            "manual_dist": self.txtManualDist.Text.strip(),
            "keep_coupling": bool(self.chkKeepCoupling.IsChecked),
            "skip_short_end": bool(self.chkSkipShortEnd.IsChecked),
            "min_remainder_mm": self.txtMinRemainder.Text.strip(),
            "reverse": bool(self.chkReverse.IsChecked),
            "equal": bool(self.chkEqual.IsChecked) and not bool(self.chkStock.IsChecked),
            "stock": bool(self.chkStock.IsChecked),
            "fabrication_index": self.cbFabrication.SelectedIndex,
            "fabrication_kind": 'ordinary' if self.cbFabrication.SelectedIndex == 0 else 'fire',
            "fabrication_ei": ['', 'EI30', 'EI45', 'EI60', 'EI90', 'EI120'][self.cbFabrication.SelectedIndex],
            "rules": rules_data
        }
        settings_manager.save_settings("SplitDuct", save_dict)

        self.validated_settings = save_dict
        self.is_confirmed = True
        self.Close()


class SplitPreviewWindow(forms.WPFWindow):
    def __init__(self, items, keep_coupling):
        forms.WPFWindow.__init__(self, os.path.join(_current_dir, 'SplitPreview.xaml'))
        try:
            import pk_styles
            pk_styles.apply(self)
        except Exception:
            pass
        from System.Data import DataTable
        self.is_confirmed = False
        table = DataTable()
        for name in ('Id', 'Size', 'Total', 'Rule', 'Source', 'Joint', 'Segments', 'Status', 'Tap'):
            table.Columns.Add(name, System.String)
        for item in items:
            values = [str(item['element_id']), '{:.1f}'.format(float(item['size_mm'])),
                      '{:.1f}'.format(float(item['total_mm'])),
                      '{}/{}'.format(item.get('standard_length_mm', ''), item.get('min_remainder_mm', '')),
                      item['source'], (item['joint_type']+'\n'+item['mapping'].get('family_type','')+' → '+item['mapping'].get('duplicate_as','')+'\nTôn: '+str(item['sheet_mm'])+' mm' if item.get('joint_matrix') else item['joint_type']),
                      ('; '.join('{}–{}: {:.1f} [{}…{}]'.format(p['a'],p['b'],p['length_mm'],p['min_mm'],p['max_mm']) for p in item['pieces']) if item.get('joint_matrix') else ' + '.join('{:.1f}'.format(n) for n in item['lengths_mm'])),
                      item['error'] or ('{} vết chia'.format(item['cuts']) if item['cuts'] else 'Đã đủ ngắn; giữ nguyên')]
            if item.get('stock_plan') and not item['error']:
                values[6] = '; '.join('{}–{}: {:.1f} / khổ {:.1f} ({})'.format(p['a'],p['b'],p['length_mm'],p['max_mm'], 'đủ khổ' if p['full_stock'] else 'đoạn bù') for p in item['pieces'])
                values[7] = '{} đốt đủ khổ; {} đoạn bù; {} vết chia'.format(item['full_count'],item['partial_count'],item['cuts'])
            if item.get('warning') and not item['error']:
                values[7] = u'{}\n⚠ {}'.format(values[7], item['warning'])
                if item.get('joint_sequence'):
                    values[5] = '\n'.join('{} @ {:.1f} mm: {}'.format(j['code'],j['station_mm'],j['mapping'].get('family_type','Nối trực tiếp')) for j in item['joint_sequence'])
                if item.get('virtual_split'):
                    values[7] = 'GIA CÔNG ẢO: {} đốt dự kiến / {} đường chia; giữ host liền, không chèn Union.'.format(len(item['pieces']),item['cuts'])
                    values[5] = 'Mối nối dự kiến (không chèn vật lý):\n' + values[5]
            values.append('\n'.join('Tap {}: {:.1f}–{:.1f} mm; {}'.format(t['id'],t['start_mm'],t['end_mm'],
                'chân dài hơn khổ: chia gia công ảo, giữ host/Tap liền' if t.get('long_tap') else 'vùng tránh cắt') for t in item.get('tap_zones',[])) or 'Không có Tap giữa thân')
            row = table.NewRow()
            for key, value in zip(('Id', 'Size', 'Total', 'Rule', 'Source', 'Joint', 'Segments', 'Status', 'Tap'), values):
                row[key] = value
            table.Rows.Add(row)
        self.FindName('dgPreview').ItemsSource = table.DefaultView
        ready = [i for i in items if not i['error'] and (i['cuts'] or i.get('joint_matrix'))]
        errors = len([i for i in items if i['error']])
        self.FindName('txtSummary').Text = '{} ống có thể chia / {} vết; {} ống lỗi sẽ bỏ qua. {}'.format(
            len(ready), sum(i['cuts'] for i in ready), errors,
            'Ma trận hai đầu: chèn Type đã ánh xạ, đo mặt–mặt và ghi hồ sơ từng đốt.' if any(i.get('joint_matrix') for i in items) else ('Chèn Union theo Duct Type hiện tại.' if keep_coupling else 'Nối connector trực tiếp; không yêu cầu Union.'))
        self.FindName('btnApply').IsEnabled = bool(ready)
        virtual = [i for i in ready if i.get('virtual_split')]
        if virtual:
            self.FindName('txtSummary').Text += '\n{} host chia gia công ảo: dấu màu cam là tâm mối nối dự kiến; hồ sơ riêng trong RVT, không phải đốt/Union vật lý.'.format(len(virtual))
        self.FindName('btnApply').Click += self.on_apply
        self.FindName('btnCancel').Click += self.on_cancel
        self.FindName('btnClose').Click += self.on_cancel
        self.FindName('HeaderBar').MouseLeftButtonDown += self.on_drag

    def on_drag(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass

    def on_cancel(self, sender, args):
        self.Close()

    def on_apply(self, sender, args):
        self.is_confirmed = True
        self.Close()


def main():
    # Snapshot once; no MEP Setting or QuickTakeoff settings are changed here.
    mep_cfg = copy.deepcopy(settings_manager.load_settings('MepConfig', {}))
    mep_cfg = duct_joint_project.overlay(doc, mep_cfg)
    win = SplitDuctWindow(mep_setting_access.setup_notes(doc, mep_cfg, ('split_duct',)))
    win.ShowDialog()
    if not win.is_confirmed:
        return
    cfg = win.validated_settings
    if cfg['scope'] == 'manual':
        selected = [doc.GetElement(i) for i in uidoc.Selection.GetElementIds()]
        ducts = [e for e in selected if isinstance(e, Duct)]
        if not ducts:
            try:
                refs = uidoc.Selection.PickObjects(UI.Selection.ObjectType.Element, DuctSelectionFilter(),
                    'Pykhang: chọn ống gió cần xem trước phân đốt, nhấn Finish.')
                ducts = [doc.GetElement(r.ElementId) for r in refs]
            except OperationCanceledException:
                return
    else:
        ducts = list(DB.FilteredElementCollector(doc, doc.ActiveView.Id).OfClass(Duct).WhereElementIsNotElementType())
    ducts = list({e.Id.Value: e for e in ducts}.values())
    if not ducts:
        forms.alert('Không có ống gió trong phạm vi đã chọn.', title='[PYKHANG] Split Duct')
        return
    items = [duct_split_runner.build_plan(doc, e, cfg, mep_cfg) for e in ducts]
    preview = SplitPreviewWindow(items, cfg['keep_coupling'])
    preview.ShowDialog()
    if not preview.is_confirmed:
        return
    results, failures = duct_split_runner.execute_plans(doc, items, cfg['keep_coupling'])
    lines = ['Đã xử lý {} ống; {} vết chia; {} Union.'.format(
        len(results), sum(i['cuts'] for i in results), sum(len(i['union_ids']) for i in results))]
    virtual = [i for i in results if i.get('virtual')]
    if virtual:
        lines.append('Gia công ảo: {} host giữ liền; {} đường chia dự kiến (không phải chia vật lý).'.format(
            len(virtual),sum(i['virtual_cuts'] for i in virtual)))
    rejected = [(i['element_id'], i['error']) for i in items if i['error']] + failures
    if rejected:
        lines.append('{} ống bỏ qua/đã hoàn tác:'.format(len(rejected)))
        lines.extend('{}: {}'.format(i, error) for i, error in rejected[:20])
        if len(rejected) > 20:
            lines.append('Chi tiết đầy đủ trong cửa sổ Output pyRevit.')
        for i, error in rejected:
            logger.warn('{}: {}'.format(i, error))
    forms.alert('\n'.join(lines), title='[PYKHANG] Split Duct')


if __name__ == '__main__':
    try:
        main()
    except OperationCanceledException:
        pass
    except Exception as ex:
        logger.exception('Split Duct failed')
        forms.alert(str(ex), title='[PYKHANG] Split Duct')
