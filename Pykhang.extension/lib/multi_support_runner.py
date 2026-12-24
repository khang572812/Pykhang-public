# -*- coding: utf-8 -*-
"""Support dialog entry point for parallel multi-service assemblies."""
from __future__ import division, unicode_literals
import os
from System.Collections.Generic import List
from pyrevit import DB, UI, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException
import settings_manager
import multi_support
import multi_support_revit as native

XAML = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'Pykhang.tab', 'GEN.panel', 'col1.stack', 'SupportTools.pulldown', 'MultiSupport.pushbutton', 'MultiSupport.xaml'))
DEFAULTS = dict(spacing_mm=1500, end_mm=300, overhang_mm=100, tier_mm=5,
                section_mm=100, rod_mm=12, rod_height_mm=1000,
                insulation=True, clamps=True, raycast=True)
FIELDS = [('spacing_mm','txtSpacing'), ('end_mm','txtEnd'), ('overhang_mm','txtOverhang'),
          ('tier_mm','txtTier'), ('section_mm','txtSection'), ('rod_mm','txtRod'),
          ('rod_height_mm','txtRodHeight')]


def _label(symbol):
    p = symbol.get_Parameter(DB.BuiltInParameter.ALL_MODEL_TYPE_NAME)
    return '{} : {}'.format(symbol.Family.Name, p.AsString() if p else symbol.Id.Value)


class MultiSupportWindow(forms.WPFWindow):
    def __init__(self, doc, initial=None):
        forms.WPFWindow.__init__(self, XAML)
        self.values = None
        self.action = 'create'
        self.frames = [s for s in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol) if s.Family.Name == native.FRAME_FAMILY]
        self.clamps = [s for s in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol) if s.Family.Name == native.CLAMP_FAMILY]
        self.views = sorted([v for v in DB.FilteredElementCollector(doc).OfClass(DB.View3D) if not v.IsTemplate and not v.IsPerspective],key=lambda v:v.Name)
        self.links = sorted([e for e in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance) if e.GetLinkDocument()],key=lambda e:e.Name)
        for name, label, rows in [('cbFrame','<Nạp / dùng REE_MultiSupport_U>',self.frames),
                                  ('cbClamp','<Nạp / dùng REE_Ubolt>',self.clamps),
                                  ('cbView','<Chọn View 3D để dò ty>',self.views),
                                  ('cbLink','<Model hiện hành và các Link đã nạp>',self.links)]:
            combo = self.FindName(name)
            combo.Items.Add(label)
            for row in rows:
                combo.Items.Add(_label(row) if isinstance(row,DB.FamilySymbol) else row.Name)
            combo.SelectedIndex = 0
        if self.views:
            self.FindName('cbView').SelectedIndex = 1
        values = dict(DEFAULTS)
        values.update(settings_manager.load_settings('MultiSupport', {}))
        if initial:
            values.update(initial)
            self.FindName('cbAction').SelectedIndex = 1
        for key, name in FIELDS:
            self.FindName(name).Text = '{}'.format(values.get(key,DEFAULTS[key]))
        for key, name in [('insulation','chkInsulation'),('clamps','chkClamps'),('raycast','chkRaycast')]:
            self.FindName(name).IsChecked = bool(values.get(key,True))
        self.chk_chiller_mode = self.FindName('chkChillerMode')
        if self.chk_chiller_mode:
            ticked = bool(values.get('chiller_mode', False))
            if ticked and not initial:
                # Remembered from the last run on this machine; this project may have the table off.
                # An existing assembly keeps its own mode, so an update cannot turn it into a plain one.
                import chiller_support_rules
                import water_material_rules
                try:
                    ticked = chiller_support_rules.project_preset(water_material_rules.read_project(doc))[0]
                except ValueError:
                    pass  # prepare() reports the corrupted data when Chiller mode is really used
            self.chk_chiller_mode.IsChecked = ticked
        # Family and view choices belong to this document; never resolve IDs saved by another model.
        for name, rows, key in [('cbFrame',self.frames,'frame_uid'),('cbClamp',self.clamps,'clamp_uid'),
                                ('cbView',self.views,'view_uid'),('cbLink',self.links,'link_uid')]:
            if initial:
                for i,row in enumerate(rows):
                    if row.UniqueId == initial.get(key):
                        self.FindName(name).SelectedIndex = i+1
        self.FindName('btnClose').Click += self.cancel
        self.FindName('btnCancel').Click += self.cancel
        self.FindName('btnContinue').Click += self.accept
        self.FindName('HeaderBar').MouseLeftButtonDown += self.drag
        self.KeyDown += self.key_down

    def drag(self, sender, args):
        self.DragMove()

    def key_down(self, sender, args):
        from System.Windows.Input import Key
        if args.Key == Key.Escape:
            self.cancel(sender,args)
            args.Handled = True

    def cancel(self, sender, args):
        self.Close()

    def accept(self, sender, args):
        try:
            values = dict((key,float(self.FindName(name).Text.replace(',','.'))) for key,name in FIELDS)
            values.update(insulation=bool(self.FindName('chkInsulation').IsChecked),
                          clamps=bool(self.FindName('chkClamps').IsChecked),
                          raycast=bool(self.FindName('chkRaycast').IsChecked))
            if self.chk_chiller_mode:
                values['chiller_mode'] = bool(self.chk_chiller_mode.IsChecked)
            values = multi_support.normalize_options(values)
            for name,rows,key in [('cbFrame',self.frames,'frame_uid'),('cbClamp',self.clamps,'clamp_uid'),
                                  ('cbView',self.views,'view_uid'),('cbLink',self.links,'link_uid')]:
                index = self.FindName(name).SelectedIndex
                values[key] = rows[index-1].UniqueId if index > 0 else None
            if values['raycast'] and not values['view_uid']:
                raise ValueError('Chọn View 3D để dò neo hoặc bỏ Dò ty để nhập chiều cao neo thủ công.')
            self.action = 'update' if self.FindName('cbAction').SelectedIndex == 1 else 'create'
            # Save numeric UI preferences only. Project family/link identity is stored on managed assemblies.
            settings_manager.save_settings('MultiSupport',dict((k,v) for k,v in values.items() if not k.endswith('_uid')))
            self.values = values
            self.Close()
        except (ValueError,TypeError) as ex:
            self.FindName('txtError').Text = '{}'.format(ex)


class SelectionFilter(UI.Selection.ISelectionFilter):
    def __init__(self, update):
        self.update = update

    def AllowElement(self, element):
        if self.update:
            try:
                return isinstance(element, DB.FamilyInstance) and native.read_record(element) is not None
            except ValueError:
                return False
        return isinstance(element,(DB.Plumbing.Pipe,DB.Mechanical.Duct,DB.Electrical.CableTray))

    def AllowReference(self, reference, point):
        return True


def run(uidoc):
    doc = uidoc.Document
    if doc.IsFamilyDocument or doc.IsReadOnly:
        forms.alert('Cần project Revit có thể chỉnh sửa.', title='Pykhang — Giá đỡ nhiều tuyến')
        return
    try:
        current = [doc.GetElement(eid) for eid in uidoc.Selection.GetElementIds()]
        initial = None
        for element in current:
            record = native.read_record(element)
            if record:
                initial = record['options']
                break
        window = MultiSupportWindow(doc,initial)
        window.ShowDialog()
        if window.values is None:
            return
        update = window.action == 'update'
        selector = SelectionFilter(update)
        selected = [e for e in current if selector.AllowElement(e)]
        if not selected:
            prompt = 'Chọn giá/U-bolt thuộc cụm cần cập nhật; Finish để tiếp tục.' if update else 'Chọn ít nhất hai tuyến thẳng nằm ngang, song song; Finish để tiếp tục.'
            refs = uidoc.Selection.PickObjects(UI.Selection.ObjectType.Element, selector, prompt)
            selected = [doc.GetElement(r.ElementId) for r in refs]
        jobs = native.prepare_update(doc,selected,window.values) if update else [native.prepare(doc,selected,window.values)]
        bars = sum(j['plan']['bar_count'] for j in jobs)
        clamps = sum(j['plan']['clamp_count'] for j in jobs)
        lines = ['{} cụm · {} xà · {} U-bolt'.format(len(jobs),bars,clamps)]
        shim_count = 0
        for i,job in enumerate(jobs):
            p = job['plan']
            ch_info = job['options'].get('chiller_info')
            if ch_info:
                shim_count += sum(1 for tier in p['tiers'] for lane in tier['lanes']
                                  if lane['kind'] == 'Pipe' and lane['bottom'] - tier['bottom'] > 0.05) * len(p['stations'])
                lines.append('Cụm {} [Chiller DN{}]: xà {:.0f} mm ({}), ty {} (M{:.0f}), foam {}, bước max {:.0f} mm (áp dụng {:.0f} mm); {} vị trí; đoạn chung {:.0f} mm.'.format(
                    i+1, ch_info['nominal_dn'], p['span_mm'], ch_info['section_name'], ch_info['rod_name'], ch_info['rod_mm'],
                    ch_info['foam'], ch_info['max_spacing_mm'], ch_info['effective_spacing_mm'],
                    len(p['stations']), p['common_end']-p['common_start']))
            else:
                lines.append('Cụm {}: {} tuyến, {} tầng, {} vị trí; xà {:.0f} mm; đoạn chung {:.0f} mm.'.format(
                    i+1,len(job['records']),len(p['tiers']),len(p['stations']),p['span_mm'],p['common_end']-p['common_start']))
        if shim_count:
            lines.append('{} tấm căn cao độ REE sẽ bù chênh đáy để foam tiếp xúc với xà.'.format(shim_count))
        lines.append('Hai ty chung cho các tầng. Chỉ cập nhật cụm do chế độ này tạo; các support khác giữ nguyên.')
        lines.append('Tiếp tục {}?'.format('cập nhật/căn lại cụm đã chọn' if update else 'tạo cụm giá'))
        if not forms.alert('\n\n'.join(lines),title='Pykhang — Xem trước giá đỡ nhiều tuyến',yes=True,no=True,ok=False):
            return
        result = native.execute(doc,jobs,update)
        try:
            uidoc.Selection.SetElementIds(List[DB.ElementId](result['created_ids']))
        except Exception:
            # Selection is presentation only; do not report a rollback after the model already committed.
            script.get_logger().warning('Cụm giá đã tạo, nhưng không đổi được selection.')
        shim_summary = ', {} tấm căn cao độ'.format(result.get('height_shims', 0)) if result.get('height_shims') else ''
        forms.alert('Đã {} {} cụm: {} xà, {} U-bolt{}. Có thể Undo toàn bộ trong một bước.'.format(
            'cập nhật' if update else 'tạo',result['groups'],result['bars'],result['clamps'],shim_summary),
            title='Pykhang — Giá đỡ nhiều tuyến')
    except OperationCanceledException:
        return
    except Exception as ex:
        script.get_logger().exception('Multi-support failed')
        forms.alert('Không hoàn tất: {}\n\nCác thay đổi của lượt bố trí đã được hủy.'.format(ex),title='Pykhang — Giá đỡ nhiều tuyến')
