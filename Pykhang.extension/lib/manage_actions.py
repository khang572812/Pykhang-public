# -*- coding: utf-8 -*-
"""Independent Revit API operations for Pykhang Manage (IronPython 2.7)."""
from Autodesk.Revit import DB
from manage_geometry import layout_offsets, unique_name, parse_color, storey_index
from unit_converter import mm_to_feet
import failure_log

TOLERANCE = 1e-5  # feet, about 0.003 mm


def element_key(element):
    return int(element.Id.Value)


def atomic(doc, name, action, verify=None):
    """Commit, verify, then assimilate one undo item. Failed checks roll back."""
    group = DB.TransactionGroup(doc, u"Pykhang · " + name)
    transaction = DB.Transaction(doc, u"Pykhang · " + name)
    try:
        group.Start()
        transaction.Start()
        options = transaction.GetFailureHandlingOptions()
        recorder = failure_log.FailureRecorder(delete_warnings=False)
        options.SetFailuresPreprocessor(recorder)
        options.SetClearAfterRollback(True)
        transaction.SetFailureHandlingOptions(options)
        result = action()
        doc.Regenerate()
        if transaction.Commit() != DB.TransactionStatus.Committed:
            raise RuntimeError(u"Revit không chấp nhận thay đổi. Đã hoàn tác lệnh."
                               + failure_log.error_suffix(recorder))
        if verify:
            verify(result)
        if group.Assimilate() != DB.TransactionStatus.Committed:
            raise RuntimeError(u"Không thể hoàn tất nhóm Undo.")
        return result
    except Exception:
        if transaction.GetStatus() == DB.TransactionStatus.Started:
            transaction.RollBack()
        if group.GetStatus() == DB.TransactionStatus.Started:
            group.RollBack()
        raise
    finally:
        transaction.Dispose()
        group.Dispose()


def box_points(box):
    if box is None:
        return []
    return [box.Transform.OfPoint(DB.XYZ(x, y, z))
            for x in (box.Min.X, box.Max.X)
            for y in (box.Min.Y, box.Max.Y)
            for z in (box.Min.Z, box.Max.Z)]


def bounds(points):
    if not points:
        raise ValueError(u"Không tìm được phạm vi hình học.")
    return (DB.XYZ(min(p.X for p in points), min(p.Y for p in points), min(p.Z for p in points)),
            DB.XYZ(max(p.X for p in points), max(p.Y for p in points), max(p.Z for p in points)))


def _xyz_tuple(point):
    return (point.X, point.Y, point.Z)


def _distance_tuple(a, b):
    return sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5


def connectors(element):
    manager = getattr(element, 'ConnectorManager', None)
    if manager is None:
        mep = getattr(element, 'MEPModel', None)
        manager = mep.ConnectorManager if mep else None
    return list(manager.Connectors) if manager else []


def geometry_snapshot(element):
    location = element.Location
    points = []
    if isinstance(location, DB.LocationCurve):
        points = [location.Curve.GetEndPoint(i) for i in (0, 1)]
    elif isinstance(location, DB.LocationPoint):
        points = [location.Point]
    extent = box_points(element.get_BoundingBox(None))
    records = []
    for connector in connectors(element):
        if connector.ConnectorType == DB.ConnectorType.Logical:
            continue
        peers = sorted((int(ref.Owner.Id.Value), _xyz_tuple(ref.Origin))
                       for ref in connector.AllRefs
                       if ref.ConnectorType != DB.ConnectorType.Logical
                       and ref.Owner.Id != element.Id)
        records.append((int(connector.Id), _xyz_tuple(connector.Origin), peers))
    return dict(points=[_xyz_tuple(p) for p in points],
                extent=[_xyz_tuple(p) for p in extent], connectors=sorted(records))


def _same_snapshot(old, new):
    for key in ('points', 'extent'):
        if len(old[key]) != len(new[key]):
            return False
        if any(_distance_tuple(a, b) > TOLERANCE for a, b in zip(old[key], new[key])):
            return False
    a, b = old['connectors'], new['connectors']
    if len(a) != len(b):
        return False
    for left, right in zip(a, b):
        if left[0] != right[0] or _distance_tuple(left[1], right[1]) > TOLERANCE:
            return False
        if len(left[2]) != len(right[2]):
            return False
        for peer_a, peer_b in zip(left[2], right[2]):
            if peer_a[0] != peer_b[0] or _distance_tuple(peer_a[1], peer_b[1]) > TOLERANCE:
                return False
    return True


def level_parameters(element):
    if element.Pinned or element.GroupId != DB.ElementId.InvalidElementId:
        raise ValueError(u"Đối tượng bị khóa hoặc thuộc Group.")
    if isinstance(element, DB.FamilyInstance):
        if element.SuperComponent is not None:
            raise ValueError(u"Family con phụ thuộc Family cha.")
        if element.Symbol.Family.FamilyPlacementType == DB.FamilyPlacementType.TwoLevelsBased:
            raise ValueError(u"Family ràng buộc hai tầng; cần chỉnh riêng tầng đáy/đỉnh.")
    elif not isinstance(element, DB.MEPCurve):
        raise ValueError(u"Chỉ hỗ trợ ống/máng MEP và Family có tham số tầng ghi được.")
    level = None
    # Use known reference/schedule level parameters, never an arbitrary custom
    # ElementId parameter which happens to reference a Level.
    for name in ('RBS_START_LEVEL_PARAM', 'INSTANCE_REFERENCE_LEVEL_PARAM', 'FAMILY_LEVEL_PARAM',
                 'SCHEDULE_LEVEL_PARAM', 'INSTANCE_SCHEDULE_ONLY_LEVEL_PARAM'):
        parameter = element.get_Parameter(getattr(DB.BuiltInParameter, name))
        if parameter is not None and not parameter.IsReadOnly and parameter.StorageType == DB.StorageType.ElementId:
            current = parameter.AsElementId()
            if current == DB.ElementId.InvalidElementId or isinstance(element.Document.GetElement(current), DB.Level):
                level = parameter
                break
    if level is None:
        raise ValueError(u"Tầng do vật chủ quyết định hoặc không có tham số tầng ghi được.")
    offset = None
    for name in ('RBS_OFFSET_PARAM', 'INSTANCE_FREE_HOST_OFFSET_PARAM', 'INSTANCE_ELEVATION_PARAM'):
        parameter = element.get_Parameter(getattr(DB.BuiltInParameter, name))
        if parameter is not None and not parameter.IsReadOnly and parameter.StorageType == DB.StorageType.Double:
            offset = parameter
            break
    return level, offset


def storey_levels(doc):
    """Building-story levels from low to high; all levels when none is marked."""
    levels = sorted(DB.FilteredElementCollector(doc).OfClass(DB.Level), key=lambda l: l.ProjectElevation)
    stories = [l for l in levels
               if l.get_Parameter(DB.BuiltInParameter.LEVEL_IS_BUILDING_STORY).AsInteger() == 1]
    return stories or levels


def curve_level(curve_element, levels):
    """Level by elevation; None for a riser passing through a floor."""
    curve = curve_element.Location.Curve
    index = storey_index([l.ProjectElevation for l in levels],
                         _xyz_tuple(curve.GetEndPoint(0)), _xyz_tuple(curve.GetEndPoint(1)))
    return None if index is None else levels[index]


def _inline_level(family, levels):
    """Level shared by the runs on both sides of an inline fitting/accessory, else None."""
    physical = [c for c in connectors(family) if c.ConnectorType != DB.ConnectorType.Logical]
    if len(physical) < 2:
        return None
    found = {}
    for connector in physical:
        for peer in connector.AllRefs:
            if peer.ConnectorType != DB.ConnectorType.Logical and isinstance(peer.Owner, DB.MEPCurve) \
                    and isinstance(peer.Owner.Location, DB.LocationCurve):
                level = curve_level(peer.Owner, levels)
                if level is not None:
                    found[element_key(level)] = level
    return list(found.values())[0] if len(found) == 1 else None


INLINE_CATEGORIES = ('OST_PipeFitting', 'OST_PipeAccessory', 'OST_DuctFitting', 'OST_DuctAccessory',
                     'OST_CableTrayFitting', 'OST_ConduitFitting')


def plan_levels(doc, elements):
    """Split elements into (moves, risers, others): moves are (element, current, target)."""
    levels = storey_levels(doc)
    inline = [int(getattr(DB.BuiltInCategory, name)) for name in INLINE_CATEGORIES]
    moves, risers, others = [], [], []
    for element in elements:
        if isinstance(element, DB.MEPCurve) and isinstance(element.Location, DB.LocationCurve):
            target = curve_level(element, levels)
            if target is None:
                risers.append(element)
                continue
        else:
            target = _inline_level(element, levels) \
                if element.Category is not None and int(element.Category.Id.Value) in inline else None
            if target is None:
                others.append(element)
                continue
        current = doc.GetElement(level_parameters(element)[0].AsElementId())
        # Two levels can share one elevation; keep the one already used.
        if current is None or abs(current.ProjectElevation - target.ProjectElevation) > TOLERANCE:
            moves.append((element, current, target))
    return moves, risers, others


def change_level(doc, elements, targets):
    """Set targets[i] on elements[i]. Returns (changed ids, ids whose level Revit kept)."""
    if any(not isinstance(t, DB.Level) or t.Document != doc for t in targets):
        raise ValueError(u"Tầng đích không thuộc dự án hiện tại.")
    wanted = dict((element_key(e), t.Id) for e, t in zip(elements, targets))
    watched, before, hosts = {}, {}, {}
    for element in elements:
        level_parameters(element)
        watched[element_key(element)] = element
        if isinstance(element, DB.FamilyInstance):
            host = element.Host
            hosts[element_key(element)] = host.Id if host is not None else DB.ElementId.InvalidElementId
            if host is not None:
                watched[element_key(host)] = host
        for connector in connectors(element):
            if connector.ConnectorType == DB.ConnectorType.Logical:
                continue
            for peer in connector.AllRefs:
                if peer.Owner.Id != element.Id and peer.ConnectorType != DB.ConnectorType.Logical:
                    watched[element_key(peer.Owner)] = peer.Owner
    for key, element in watched.items():
        before[key] = geometry_snapshot(element)
    skipped = set()

    def action():
        changed = []
        for element in elements:
            level, offset = level_parameters(element)
            target_id = wanted[element_key(element)]
            if level.AsElementId() == target_id:
                continue
            if not level.Set(target_id):
                # Revit refuses the schedule-only level of connected MEP fittings;
                # their level follows the connected curves, so leave them unchanged.
                if getattr(level.Definition, 'BuiltInParameter', None) == \
                        DB.BuiltInParameter.INSTANCE_SCHEDULE_ONLY_LEVEL_PARAM:
                    skipped.add(element.Id)
                    continue
                raise RuntimeError(u"Không gán được Level cho {}.".format(element_key(element)))
            doc.Regenerate()
            original = before[element_key(element)]['points']
            current = geometry_snapshot(element)['points']
            # Revit generally updates offset automatically; compensate only if it moved.
            if original and len(original) == len(current):
                dz = original[0][2] - current[0][2]
                if abs(dz) > TOLERANCE:
                    if offset is None or offset.IsReadOnly:
                        raise RuntimeError(u"Không giữ được cao độ của {}.".format(element_key(element)))
                    if not offset.Set(offset.AsDouble() + dz):
                        raise RuntimeError(u"Không đặt được offset.")
                    doc.Regenerate()
            changed.append(element.Id)
        return changed

    def verify(result):
        for key in watched:
            if not _same_snapshot(before[key], geometry_snapshot(doc.GetElement(DB.ElementId(key)))):
                raise RuntimeError(u"Hình học/kết nối của {} đã thay đổi; đã hoàn tác toàn bộ.".format(key))
        for element in elements:
            if element.Id in skipped:
                continue
            if level_parameters(doc.GetElement(element.Id))[0].AsElementId() != wanted[element_key(element)]:
                raise RuntimeError(u"Hậu kiểm Level không đạt; đã hoàn tác.")
        for key, identifier in hosts.items():
            host = doc.GetElement(DB.ElementId(key)).Host
            current = host.Id if host is not None else DB.ElementId.InvalidElementId
            if current != identifier:
                raise RuntimeError(u"Vật chủ của Family đã thay đổi; đã hoàn tác.")
    changed = atomic(doc, u"Đổi tầng", action, verify)
    kept = [i for i in skipped
            if level_parameters(doc.GetElement(i))[0].AsElementId() != wanted[int(i.Value)]]
    return changed, kept


def view_item_box(element, view):
    if element.OwnerViewId != view.Id or isinstance(element, DB.View):
        raise ValueError(u"Không phải đối tượng 2D của view hiện hành.")
    if element.Pinned or element.GroupId != DB.ElementId.InvalidElementId:
        raise ValueError(u"Đối tượng bị khóa hoặc thuộc Group.")
    if isinstance(element, DB.IndependentTag):
        # Head anchors avoid including leaders and host geometry in tag bounds.
        points = [element.TagHeadPosition]
    elif isinstance(element, DB.Viewport):
        outline = element.GetBoxOutline()
        points = [outline.MinimumPoint, outline.MaximumPoint]
    else:
        points = box_points(element.get_BoundingBox(view))
    if not points:
        raise ValueError(u"Đối tượng không có phạm vi hiển thị.")
    xy = [(p.DotProduct(view.RightDirection), p.DotProduct(view.UpDirection)) for p in points]
    return (element_key(element), min(p[0] for p in xy), min(p[1] for p in xy),
            max(p[0] for p in xy), max(p[1] for p in xy))


def align_items(doc, view, elements, mode):
    original = [view_item_box(element, view) for element in elements]
    offsets = layout_offsets(original, mode)

    def action():
        changed = []
        for element in elements:
            dx, dy = offsets[element_key(element)]
            if abs(dx) < TOLERANCE and abs(dy) < TOLERANCE:
                continue
            vector = view.RightDirection.Multiply(dx).Add(view.UpDirection.Multiply(dy))
            if isinstance(element, DB.IndependentTag):
                element.TagHeadPosition = element.TagHeadPosition.Add(vector)
            else:
                DB.ElementTransformUtils.MoveElement(doc, element.Id, vector)
            changed.append(element.Id)
        return changed

    def verify(result):
        for old in original:
            current = view_item_box(doc.GetElement(DB.ElementId(old[0])), view)
            dx, dy = offsets[old[0]]
            expected = (old[1] + dx, old[2] + dy, old[3] + dx, old[4] + dy)
            if any(abs(a - b) > TOLERANCE for a, b in zip(current[1:], expected)):
                raise RuntimeError(u"Đối tượng {} không di chuyển đúng; đã hoàn tác.".format(old[0]))
    return atomic(doc, u"Căn chỉnh 2D", action, verify)


def crop_view(doc, view, first, second):
    if view.IsTemplate or not isinstance(view, (DB.ViewPlan, DB.ViewSection)):
        raise ValueError(u"Crop View hỗ trợ mặt bằng, mặt đứng và mặt cắt.")
    scope = view.get_Parameter(DB.BuiltInParameter.VIEWER_VOLUME_OF_INTEREST_CROP)
    if scope is not None and scope.AsElementId() != DB.ElementId.InvalidElementId:
        raise ValueError(u"View đang dùng Scope Box. Hãy bỏ gán Scope Box trong Properties trước khi cắt vùng riêng.")
    crop = view.CropBox
    if crop is None:
        raise ValueError(u"View không hỗ trợ Crop.")
    transform = crop.Transform
    a, b = transform.Inverse.OfPoint(first), transform.Inverse.OfPoint(second)
    xmin, xmax = sorted((a.X, b.X))
    ymin, ymax = sorted((a.Y, b.Y))
    if min(xmax - xmin, ymax - ymin) <= doc.Application.ShortCurveTolerance:
        raise ValueError(u"Vùng crop quá nhỏ.")

    def action():
        view.CropBoxActive = True
        manager = view.GetCropRegionShapeManager()
        try:
            if manager.CanHaveShape:
                pts = [transform.OfPoint(DB.XYZ(x, y, a.Z))
                       for x, y in ((xmin, ymin), (xmax, ymin), (xmax, ymax), (xmin, ymax))]
                loop = DB.CurveLoop()
                for i in range(4):
                    loop.Append(DB.Line.CreateBound(pts[i], pts[(i + 1) % 4]))
                manager.SetCropShape(loop)
            else:
                box = DB.BoundingBoxXYZ()
                box.Min = DB.XYZ(xmin, ymin, crop.Min.Z)
                box.Max = DB.XYZ(xmax, ymax, crop.Max.Z)
                view.CropBox = box
        finally:
            manager.Dispose()
        view.CropBoxVisible = True
        return [view.Id]

    def verify(result):
        current = doc.GetElement(view.Id).CropBox
        if not view.CropBoxActive or any(abs(x - y) > TOLERANCE for x, y in
                zip((current.Min.X, current.Min.Y, current.Max.X, current.Max.Y),
                    (xmin, ymin, xmax, ymax))):
            raise RuntimeError(u"Không áp dụng được crop; kiểm tra View Template. Đã hoàn tác.")
    return atomic(doc, u"Crop View", action, verify)


def duplicate_views(doc, sources, option, count, prefix='', suffix=u" - Bản sao"):
    if any(isinstance(v, DB.ViewSheet) or not v.CanViewBeDuplicated(option) for v in sources):
        raise ValueError(u"Có View không hỗ trợ kiểu nhân bản đã chọn.")
    names = set(v.Name for v in DB.FilteredElementCollector(doc).OfClass(DB.View))

    def action():
        created = []
        for source in sources:
            for index in range(count):
                duplicate = doc.GetElement(source.Duplicate(option))
                duplicate.Name = unique_name(prefix + source.Name + suffix, names)
                created.append(duplicate.Id)
        return created
    return atomic(doc, u"Nhân bản View", action)


def duplicate_sheets(doc, sources, option, count, prefix='', suffix=u" - Bản sao", number_prefix=''):
    if any(not s.CanBeDuplicated(option) for s in sources):
        raise ValueError(u"Có Sheet không hỗ trợ kiểu nhân bản đã chọn.")
    numbers = set(s.SheetNumber for s in DB.FilteredElementCollector(doc).OfClass(DB.ViewSheet))

    def action():
        created = []
        for source in sources:
            for index in range(count):
                duplicate = doc.GetElement(source.Duplicate(option))
                # Include the API-generated number before choosing our own number.
                numbers.add(duplicate.SheetNumber)
                duplicate.SheetNumber = unique_name(number_prefix + source.SheetNumber + '-Copy', numbers)
                duplicate.Name = prefix + source.Name + suffix
                created.append(duplicate.Id)
        return created
    return atomic(doc, u"Nhân bản Sheet", action)


def model_points(doc, elements=None):
    candidates = elements if elements is not None else DB.FilteredElementCollector(doc).WhereElementIsNotElementType()
    points = []
    for element in candidates:
        if element is None or element.ViewSpecific or isinstance(element, (DB.View, DB.Level)):
            continue
        if element.Category is None or element.Category.CategoryType != DB.CategoryType.Model:
            continue
        points.extend(box_points(element.get_BoundingBox(None)))
    return points


def create_3d_views(doc, elements=None, levels=None, margin_mm=500, top_height_mm=4000, name=u"Pykhang 3D"):
    types = [t for t in DB.FilteredElementCollector(doc).OfClass(DB.ViewFamilyType)
             if t.ViewFamily == DB.ViewFamily.ThreeDimensional]
    if not types:
        raise ValueError(u"Dự án không có loại View 3D.")
    margin = mm_to_feet(margin_mm)
    ranges = []
    if levels:
        # XY comes from Revit's own model extent inside action(); scanning every
        # element's bounding box is slow on large models.
        all_levels = sorted(DB.FilteredElementCollector(doc).OfClass(DB.Level), key=lambda l: l.ProjectElevation)
        for level in levels:
            higher = [l.ProjectElevation for l in all_levels if l.ProjectElevation > level.ProjectElevation + TOLERANCE]
            top = higher[0] if higher else level.ProjectElevation + mm_to_feet(top_height_mm)
            ranges.append((name + ' - ' + level.Name, level.ProjectElevation, top))
    else:
        lo, hi = bounds(model_points(doc, elements))
        ranges.append((name, lo, hi))
    names = set(v.Name for v in DB.FilteredElementCollector(doc).OfClass(DB.View))

    def action():
        created = []
        for label, lower, upper in ranges:
            view = DB.View3D.CreateIsometric(doc, types[0].Id)
            if levels:
                view.IsSectionBoxActive = True
                extent = view.GetSectionBox()
                corners = box_points(extent)
                lower = DB.XYZ(min(p.X for p in corners), min(p.Y for p in corners), lower)
                upper = DB.XYZ(max(p.X for p in corners), max(p.Y for p in corners), upper)
            box = DB.BoundingBoxXYZ()
            # A thin selected object still needs a non-zero section box in every axis.
            box.Min = DB.XYZ(lower.X - margin, lower.Y - margin, lower.Z - margin)
            box.Max = DB.XYZ(max(upper.X + margin, box.Min.X + 0.01),
                             max(upper.Y + margin, box.Min.Y + 0.01),
                             max(upper.Z + margin, box.Min.Z + 0.01))
            view.Name = unique_name(label, names)
            view.SetSectionBox(box)
            view.IsSectionBoxActive = True
            created.append(view.Id)
        return created

    def verify(result):
        for identifier in result:
            if not doc.GetElement(identifier).IsSectionBoxActive:
                raise RuntimeError(u"Không tạo được Section Box; đã hoàn tác.")
    return atomic(doc, u"Tạo View 3D", action, verify)


def override_graphics(doc, view, elements, options):
    if view.IsTemplate or not view.AreGraphicsOverridesAllowed():
        raise ValueError(u"View hiện tại không hỗ trợ ghi đè đồ họa.")
    color = DB.Color(*parse_color(options.get('color', '#38BDF8')))
    solid = None
    if options.get('solid_fill'):
        patterns = [p for p in DB.FilteredElementCollector(doc).OfClass(DB.FillPatternElement)
                    if p.GetFillPattern().IsSolidFill]
        if not patterns:
            raise ValueError(u"Không có Solid Fill trong dự án.")
        solid = patterns[0].Id

    def action():
        changed = []
        for element in elements:
            if options.get('reset'):
                settings = DB.OverrideGraphicSettings()
            else:
                settings = view.GetElementOverrides(element.Id)
                if options.get('change_color', True):
                    settings.SetProjectionLineColor(color)
                    if options.get('cut', True):
                        settings.SetCutLineColor(color)
                if options.get('change_weight'):
                    settings.SetProjectionLineWeight(int(float(options['weight'])))
                    if options.get('cut', True):
                        settings.SetCutLineWeight(int(float(options['weight'])))
                pattern = options.get('line_pattern')
                if pattern is not None:
                    settings.SetProjectionLinePatternId(pattern)
                    if options.get('cut', True):
                        settings.SetCutLinePatternId(pattern)
                if solid is not None:
                    settings.SetSurfaceForegroundPatternId(solid)
                    settings.SetSurfaceForegroundPatternColor(color)
                    settings.SetSurfaceForegroundPatternVisible(True)
                    if options.get('cut', True):
                        settings.SetCutForegroundPatternId(solid)
                        settings.SetCutForegroundPatternColor(color)
                        settings.SetCutForegroundPatternVisible(True)
                if options.get('change_transparency'):
                    settings.SetSurfaceTransparency(int(float(options['transparency'])))
                if options.get('change_halftone'):
                    settings.SetHalftone(bool(options.get('halftone')))
            view.SetElementOverrides(element.Id, settings)
            changed.append(element.Id)
        return changed

    def verify(result):
        for identifier in result:
            settings = view.GetElementOverrides(identifier)
            if options.get('reset'):
                if settings.ProjectionLineColor.IsValid or settings.CutLineColor.IsValid:
                    raise RuntimeError(u"Không xóa được ghi đè; đã hoàn tác.")
            elif options.get('change_color', True):
                current = settings.ProjectionLineColor
                if not current.IsValid or (current.Red, current.Green, current.Blue) != (color.Red, color.Green, color.Blue):
                    raise RuntimeError(u"Không áp dụng được màu; đã hoàn tác.")
            if not options.get('reset'):
                checks = []
                if options.get('change_weight'):
                    checks.append(settings.ProjectionLineWeight == int(float(options['weight'])))
                    if options.get('cut', True):
                        checks.append(settings.CutLineWeight == int(float(options['weight'])))
                if options.get('line_pattern') is not None:
                    checks.append(settings.ProjectionLinePatternId == options['line_pattern'])
                    if options.get('cut', True):
                        checks.append(settings.CutLinePatternId == options['line_pattern'])
                if options.get('change_transparency'):
                    checks.append(settings.Transparency == int(float(options['transparency'])))
                if options.get('change_halftone'):
                    checks.append(settings.Halftone == bool(options.get('halftone')))
                if solid is not None:
                    checks.append(settings.SurfaceForegroundPatternId == solid)
                    if options.get('cut', True):
                        checks.append(settings.CutForegroundPatternId == solid)
                if not all(checks):
                    raise RuntimeError(u"Một thuộc tính màu/nét không được áp dụng; đã hoàn tác.")
    return atomic(doc, u"Ghi đè đồ họa", action, verify)
