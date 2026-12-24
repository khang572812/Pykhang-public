# -*- coding: utf-8 -*-
"""Ribbon entry points for independent Pykhang Manage commands."""
import traceback
from pyrevit import revit, script
from Autodesk.Revit import DB
from System.Collections.Generic import List
from Autodesk.Revit.UI.Selection import ObjectType, ISelectionFilter, PickBoxStyle
from Autodesk.Revit.Exceptions import OperationCanceledException
import manage_actions as actions
from manage_geometry import finite_number, positive_count, parse_color
from manage_ui import ask, message
import settings_manager

TITLES = dict(ChangeLevel=u"Đổi tầng", CropView=u"Crop View", DuplicateSheet=u"Nhân bản Sheet",
              DuplicateView=u"Nhân bản View", Create3DView=u"Tạo View 3D", OverrideGraphic=u"Ghi đè đồ họa",
              AlignTop=u"Căn mép trên", AlignBottom=u"Căn mép dưới", AlignLeft=u"Căn mép trái",
              AlignRight=u"Căn mép phải", AlignCenter=u"Căn tâm dọc", AlignMiddle=u"Căn tâm ngang",
              AlignHorizontal=u"Dàn đều ngang", AlignVertical=u"Dàn đều dọc")
MODES = dict(AlignTop='top', AlignBottom='bottom', AlignLeft='left', AlignRight='right',
             AlignCenter='center', AlignMiddle='middle', AlignHorizontal='horizontal', AlignVertical='vertical')


class _Filter(ISelectionFilter):
    def __init__(self, predicate):
        self.predicate = predicate

    def AllowElement(self, element):
        try:
            return bool(self.predicate(element))
        except ValueError:
            return False

    def AllowReference(self, reference, position):
        return False


def _selected(doc, uidoc):
    return [doc.GetElement(identifier) for identifier in uidoc.Selection.GetElementIds()]


def _pick(doc, uidoc, elements, predicate=None):
    if elements:
        return elements
    if predicate:
        refs = uidoc.Selection.PickObjects(ObjectType.Element, _Filter(predicate), u"Pykhang · Chọn đối tượng, Finish để tiếp tục; Esc để thoát")
    else:
        refs = uidoc.Selection.PickObjects(ObjectType.Element, u"Pykhang · Chọn đối tượng, Finish để tiếp tục; Esc để thoát")
    return [doc.GetElement(reference.ElementId) for reference in refs]


def _partition(elements, check):
    accepted, skipped = [], []
    for element in elements:
        try:
            check(element)
            accepted.append(element)
        except ValueError as error:
            skipped.append(u"{}: {}".format(actions.element_key(element), error))
    return accepted, skipped


def _summary(title, result, skipped=None):
    text = u"Đã xử lý {} đối tượng.".format(len(result))
    if skipped:
        text += u"\n\nBỏ qua {} đối tượng:\n{}".format(len(skipped), '\n'.join(skipped[:30]))
    message(title, text)


AUTO_LEVEL = u"Tự động theo cao độ"


def _kept_by_revit(kept):
    return [u"{}: Revit không cho đổi tầng phụ kiện đang nối.".format(int(i.Value)) for i in kept]


def _system_label(element):
    parameter = element.get_Parameter(DB.BuiltInParameter.RBS_SYSTEM_CLASSIFICATION_PARAM)
    system = parameter.AsString() if parameter is not None else None
    name = element.Category.Name if element.Category is not None else u"MEP"
    return u"{} ({})".format(name, system) if system else name


def _auto_level(doc, uidoc, elements, skipped):
    """Preview levels found by elevation, then write only the ticked groups."""
    title = TITLES['ChangeLevel']
    moves, risers, others = actions.plan_levels(doc, elements)
    notes = u""
    if risers:
        notes += u"\nGiữ nguyên {} ống đứng xuyên sàn; tool sẽ chọn sẵn để bạn kiểm tra.".format(len(risers))
    if others:
        notes += u"\nGiữ nguyên {} thiết bị/phụ kiện không suy được tầng từ ống nối.".format(len(others))

    def select_risers():
        if risers:
            uidoc.Selection.SetElementIds(List[DB.ElementId]([e.Id for e in risers]))

    if not moves:
        select_risers()
        message(title, u"Không có đối tượng nào cần đổi tầng." + notes)
        return
    groups = {}
    for move in moves:
        element, current, target = move
        key = (target.ProjectElevation, u"{} → {} · {}".format(
            current.Name if current is not None else u"(chưa có tầng)", target.Name, _system_label(element)))
        groups.setdefault(key, []).append(move)
    records = [dict(label=u"{} · {} đối tượng".format(key[1], len(groups[key])), moves=groups[key])
               for key in sorted(groups)]
    result = ask(title, u"Sẽ đổi {} đối tượng. Ống treo dưới sàn thuộc tầng bên dưới.\n"
                        u"Bỏ dấu nhóm không muốn đổi.".format(len(moves)) + notes,
                 records=records, selected=range(len(records)), checkbox_selection=True, compact=True,
                 list_label=u"Tầng hiện tại → tầng mới", apply_text=u'Đổi tầng')
    if result is None:
        return
    chosen = [move for record in result[1] for move in record['moves']]
    changed, kept = actions.change_level(doc, [m[0] for m in chosen], [m[2] for m in chosen])
    select_risers()
    _summary(title, changed, skipped + _kept_by_revit(kept))
    return changed


def _level(doc, uidoc, elements):
    levels = sorted(DB.FilteredElementCollector(doc).OfClass(DB.Level), key=lambda l: l.ProjectElevation)
    if not levels:
        raise ValueError(u"Dự án chưa có tầng.")
    if not elements:
        elements = list(uidoc.Selection.PickElementsByRectangle(
            _Filter(lambda e: isinstance(e, (DB.MEPCurve, DB.FamilyInstance))),
            u'Pykhang · Quét nhóm MEP/Family cần đổi tầng; Esc để thoát.'))
    supported, skipped = _partition(elements, actions.level_parameters)
    if not supported:
        raise ValueError(u"Không có đối tượng hỗ trợ.\n" + '\n'.join(skipped[:20]))
    counts = {}
    for element in supported:
        identifier = int(actions.level_parameters(element)[0].AsElementId().Value)
        counts[identifier] = counts.get(identifier, 0) + 1
    majority = max(counts, key=counts.get)
    default = next((i for i, level in enumerate(levels) if int(level.Id.Value) == majority), 0)
    description = u'Đã chọn {} vật · Xử lý được {} · Bỏ qua {}.\nGiữ nguyên vị trí và kết nối; chọn tầng đích rồi bấm Đổi tầng.'.format(
        len(elements), len(supported), len(skipped))
    if any(isinstance(e, DB.FamilyInstance) and e.Host is not None for e in supported):
        description += u'\nFamily có host chỉ đổi được tầng tham chiếu/thống kê đang cho phép ghi; vật chủ giữ nguyên.'
    stories = actions.storey_levels(doc)
    risers = sum(1 for e in supported if isinstance(e, DB.MEPCurve)
                 and isinstance(e.Location, DB.LocationCurve) and actions.curve_level(e, stories) is None)
    if risers:
        description += u'\nCó {} ống đứng xuyên sàn: chọn một tầng cụ thể sẽ đổi cả các ống này.'.format(risers)
    result = ask(TITLES['ChangeLevel'], description,
                 fields=[('target', u'Tầng đích', 'combo', default + 1, [AUTO_LEVEL] + [l.Name for l in levels])],
                 compact=True, apply_text=u'Đổi tầng')
    if result is None:
        return
    choice = result[0]['target']
    if choice == 0:
        return _auto_level(doc, uidoc, supported, skipped)
    changed, kept = actions.change_level(doc, supported, [levels[choice - 1]] * len(supported))
    skipped += _kept_by_revit(kept)
    if skipped:
        _summary(TITLES['ChangeLevel'], changed, skipped)
    return changed


def _align(command, doc, uidoc, elements):
    if MODES[command] not in ('horizontal', 'vertical'):
        from manage_align_host import open_panel
        return open_panel(MODES[command], start=True)
    from manage_distribution import run as run_distribution
    return run_distribution(uidoc, MODES[command])


def _crop(doc, uidoc):
    view = doc.ActiveView
    if view.IsTemplate or not isinstance(view, (DB.ViewPlan, DB.ViewSection)):
        raise ValueError(u"Hãy mở mặt bằng, mặt đứng hoặc mặt cắt cần crop.")
    scope = view.get_Parameter(DB.BuiltInParameter.VIEWER_VOLUME_OF_INTEREST_CROP)
    if scope is not None and scope.AsElementId() != DB.ElementId.InvalidElementId:
        raise ValueError(u'View đang dùng Scope Box. Hãy bỏ gán Scope Box trong Properties trước khi cắt vùng riêng.')
    picked = uidoc.Selection.PickBox(PickBoxStyle.Enclosing, u"Pykhang · Quét hai góc vùng crop; Esc để thoát")
    actions.crop_view(doc, view, picked.Min, picked.Max)


def _show_created(uidoc, doc, identifiers):
    if uidoc is not None and identifiers:
        try:
            uidoc.ActiveView = doc.GetElement(identifiers[0])
        except Exception:
            script.get_logger().error(traceback.format_exc())
            message(u'View đã tạo', u'Đã tạo thành công nhưng chưa mở được view. Hãy mở view mới trong Project Browser.')


def _copies(command, doc, elements, uidoc=None):
    sheet = command == 'DuplicateSheet'
    candidates = list(DB.FilteredElementCollector(doc).OfClass(DB.ViewSheet if sheet else DB.View))
    candidates = [v for v in candidates if not v.IsTemplate and (sheet or not isinstance(v, DB.ViewSheet))]
    if not sheet:
        candidates = [v for v in candidates if any(v.CanViewBeDuplicated(opt) for opt in
                      (DB.ViewDuplicateOption.Duplicate, DB.ViewDuplicateOption.WithDetailing, DB.ViewDuplicateOption.AsDependent))]
    candidates.sort(key=lambda v: (v.SheetNumber + ' - ' + v.Name) if sheet else v.Name)
    view_labels = {'FloorPlan': u'Mặt bằng', 'CeilingPlan': u'Mặt bằng trần', 'EngineeringPlan': u'Mặt bằng kỹ thuật',
                   'Section': u'Mặt cắt', 'Elevation': u'Mặt đứng', 'ThreeD': '3D',
                   'DraftingView': u'Chi tiết', 'Legend': u'Chú giải', 'Schedule': u'Bảng thống kê'}
    records = [dict(label=(v.SheetNumber + ' · ' + v.Name) if sheet else
                   (v.Name + ' · ' + view_labels.get(str(v.ViewType), str(v.ViewType))),
                   element=v, key=actions.element_key(v)) for v in candidates]
    defaults = set(actions.element_key(e) for e in elements)
    if not defaults and doc.ActiveView is not None:
        defaults.add(actions.element_key(doc.ActiveView))
    selected = [i for i, record in enumerate(records) if actions.element_key(record['element']) in defaults]
    if sheet:
        options = [DB.SheetDuplicateOption.DuplicateEmptySheet, DB.SheetDuplicateOption.DuplicateSheetWithDetailing,
                   DB.SheetDuplicateOption.DuplicateSheetWithViewsOnly, DB.SheetDuplicateOption.DuplicateSheetWithViewsAndDetailing,
                   DB.SheetDuplicateOption.DuplicateSheetWithViewsAsDependent]
        labels = [u"Khung tên", u"Khung tên và chi tiết Sheet", u"Kèm View", u"Kèm View và chi tiết", u"Kèm View phụ thuộc"]
    else:
        options = [DB.ViewDuplicateOption.Duplicate, DB.ViewDuplicateOption.WithDetailing, DB.ViewDuplicateOption.AsDependent]
        labels = [u"Nhân bản", u"Nhân bản kèm chi tiết", u"View phụ thuộc"]
    fields = [('mode', u"Kiểu nhân bản", 'combo', 0, labels), ('count', u"Số bản sao cho mỗi mục (1–100)", 'text', '1'),
              ('prefix', u"Tiền tố tên", 'text', ''), ('suffix', u"Hậu tố tên", 'text', u" - Bản sao")]
    if sheet:
        fields.append(('number_prefix', u"Tiền tố số Sheet (tự thêm -Copy và số chống trùng)", 'text', ''))
    # Capability validation uses cached values below, keeping UI callbacks API-free.
    capabilities = {}
    for record in records:
        capabilities[record['key']] = [record['element'].CanBeDuplicated(o) if sheet else record['element'].CanViewBeDuplicated(o) for o in options]
    def validate_cached(values, chosen):
        positive_count(values['count'])
        invalid = [r['label'] for r in chosen if not capabilities[r['key']][values['mode']]]
        if invalid:
            raise ValueError(u"Kiểu nhân bản không hỗ trợ:\n" + '\n'.join(invalid[:10]))
    result = ask(TITLES[command], u"Chọn các mục cần nhân bản. Tên và số Sheet tự tránh trùng; toàn bộ lượt thực hiện dùng một Undo.",
                 fields, records, selected, validator=validate_cached, settings_key='ManageNative_' + command,
                 compact=True, checkbox_selection=True, list_label=u'Tích chọn View/Sheet cần nhân bản',
                 advanced_keys=['prefix', 'suffix', 'number_prefix'], apply_text=u'Nhân bản')
    if result is None:
        return
    values, chosen = result
    args = [doc, [r['element'] for r in chosen], options[values['mode']], positive_count(values['count']), values['prefix'], values['suffix']]
    if sheet:
        args.append(values['number_prefix'])
    created = (actions.duplicate_sheets if sheet else actions.duplicate_views)(*args)
    _show_created(uidoc, doc, created)
    return created


def _three_d(doc, uidoc, elements):
    levels = sorted(DB.FilteredElementCollector(doc).OfClass(DB.Level), key=lambda l: l.ProjectElevation)
    records = [dict(label=l.Name, element=l) for l in levels]
    current = doc.ActiveView.GenLevel if doc.ActiveView is not None else None
    selected = [i for i, l in enumerate(levels) if current is not None and l.Id == current.Id]
    fields = [('scope', u"Phạm vi", 'combo', 0 if elements else 1, [u"Đối tượng được chọn", u"Các tầng trong danh sách"]),
              ('name', u"Tên View", 'text', 'Pykhang 3D'), ('margin', u"Nới phạm vi mỗi phía (mm)", 'text', '500'),
              ('height', u"Chiều cao tầng trên cùng khi không có tầng phía trên (mm)", 'text', '4000')]
    def validate(values, chosen):
        finite_number(values['margin'], 0, 100000)
        finite_number(values['height'], 1, 1000000)
        if not values['name']:
            raise ValueError(u"Hãy nhập tên View.")
        if values['scope'] == 1 and not chosen:
            raise ValueError(u"Hãy chọn tầng trong danh sách.")
    result = ask(TITLES['Create3DView'], u"Tạo View 3D có Section Box theo đối tượng, hoặc một View cho mỗi tầng. Phạm vi tầng dùng tầng kế tiếp làm giới hạn trên.",
                 fields, records, selected, require_selection=False, validator=validate, settings_key='ManageNative_Create3DView',
                 compact=True, checkbox_selection=True, list_label=u'Tích chọn các tầng', list_visible_when=('scope', 1),
                 values_override={'scope': 0} if elements else None,
                 advanced_keys=['margin', 'height'], apply_text=u'Tạo View 3D')
    if result is None:
        return
    values, chosen = result
    if values['scope'] == 0:
        if not elements:
            elements = list(uidoc.Selection.PickElementsByRectangle(
                _Filter(lambda e: not e.ViewSpecific and e.Category is not None and e.Category.CategoryType == DB.CategoryType.Model
                        and not isinstance(e, (DB.ElementType, DB.View, DB.Level))),
                u'Pykhang · Quét các vật model để tạo View 3D; Esc để thoát.'))
        levels_chosen = None
    else:
        elements, levels_chosen = None, [r['element'] for r in chosen]
    created = actions.create_3d_views(doc, elements, levels_chosen, float(values['margin']), float(values['height']), values['name'])
    _show_created(uidoc, doc, created)
    return created


def _graphics(doc, uidoc, elements, view=None):
    view = view or doc.ActiveView
    if view is None or view.IsTemplate or not view.AreGraphicsOverridesAllowed():
        raise ValueError(u"View hiện tại không hỗ trợ ghi đè đồ họa.")
    # Pre-selection may come from the Project Browser (views, types).
    elements = [e for e in elements if not isinstance(e, (DB.ElementType, DB.View))]
    if not elements:
        elements = list(uidoc.Selection.PickElementsByRectangle(
            _Filter(lambda e: not isinstance(e, (DB.ElementType, DB.View))),
            u'Pykhang · Quét nhóm đối tượng cần đổi màu/nét; Esc để thoát.'))
    if not elements:
        return
    patterns = sorted(DB.FilteredElementCollector(doc).OfClass(DB.LinePatternElement), key=lambda p: p.Name)
    cached = settings_manager.load_settings('ManageNative_OverrideGraphic', {})
    try:
        old_weight = int(float(cached.get('weight', 3))) if cached.get('change_weight') else 0
    except (TypeError, ValueError):
        old_weight = 0
    old_halftone = (1 if cached.get('halftone') else 2) if cached.get('change_halftone') else 0
    fields = [('change_color', u'Đổi màu nét theo màu đã chọn', 'check', True),
              ('color', u'Màu nét / màu tô', 'palette', '#38BDF8'),
              ('weight_pick', u'Độ đậm nét', 'combo', old_weight if 0 <= old_weight <= 16 else 0, [u'Giữ nguyên'] + [str(i) for i in range(1, 17)]),
              ('pattern', u'Kiểu nét', 'combo', 0, [u'Giữ nguyên', u'Nét liền'] + [p.Name for p in patterns]),
              ('cut', u"Áp dụng thêm cho nét/mặt cắt", 'check', True),
              ('solid_fill', u"Tô mặt bằng Solid Fill theo màu đã chọn", 'check', False),
              ('change_transparency', u"Đổi độ trong suốt bề mặt", 'check', False), ('transparency', u'Độ trong suốt', 'percent', 0),
              ('halftone_pick', u'Halftone', 'combo', old_halftone, [u'Giữ nguyên', u'Bật', u'Tắt'])]
    def validate(values, chosen):
        parse_color(values['color'])
    result = ask(TITLES['OverrideGraphic'], u'Đã chọn {} vật. Chọn màu và nét cần đổi; các mục Giữ nguyên sẽ không thay đổi. Xóa ghi đè chỉ tác động nhóm đang chọn trong view này.'.format(len(elements)),
                 fields, validator=validate, settings_key='ManageNative_OverrideGraphic', compact=True,
                 advanced_keys=['cut', 'solid_fill', 'change_transparency', 'transparency', 'halftone_pick'],
                 apply_text=u'Áp dụng', secondary_label=u'Xóa ghi đè', secondary_result={'reset': True})
    if result is None:
        return
    values = result[0]
    if values.get('reset'):
        return actions.override_graphics(doc, view, elements, {'reset': True})
    values['change_weight'] = values['weight_pick'] > 0
    values['weight'] = values['weight_pick']
    values['change_halftone'] = values['halftone_pick'] > 0
    values['halftone'] = values['halftone_pick'] == 1
    if values['pattern'] == 1:
        values['line_pattern'] = DB.LinePatternElement.GetSolidPatternId()
    elif values['pattern'] > 1:
        values['line_pattern'] = patterns[values['pattern'] - 2].Id
    changed = actions.override_graphics(doc, view, elements, values)
    return changed


def run(command):
    title = TITLES[command]
    doc, uidoc = revit.doc, revit.uidoc
    if doc is None or uidoc is None or doc.IsFamilyDocument:
        message(title, u"Hãy mở một dự án Revit trước khi sử dụng công cụ.")
        return
    try:
        elements = _selected(doc, uidoc)
        if command == 'ChangeLevel':
            _level(doc, uidoc, elements)
        elif command in MODES:
            _align(command, doc, uidoc, elements)
        elif command == 'CropView':
            _crop(doc, uidoc)
        elif command in ('DuplicateSheet', 'DuplicateView'):
            _copies(command, doc, elements, uidoc)
        elif command == 'Create3DView':
            _three_d(doc, uidoc, elements)
        elif command == 'OverrideGraphic':
            _graphics(doc, uidoc, elements)
    except OperationCanceledException:
        return
    except ValueError as error:
        message(title, str(error))
    except Exception as error:
        script.get_logger().error(traceback.format_exc())
        message(title, u"Lệnh không hoàn tất.\n{}\n\nChi tiết được ghi trong nhật ký pyRevit.".format(error))
