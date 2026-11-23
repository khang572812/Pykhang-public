# -*- coding: utf-8 -*-
"""Reference-driven alignment. Behavior provenance is recorded in ALIGN-REFERENCE-result.md."""
import traceback
from Autodesk.Revit import DB
from manage_actions import atomic, box_points, element_key
from manage_geometry import reference_offset

EPSILON = 3e-5
MODES = ('left', 'right', 'top', 'bottom', 'middle', 'center', 'origin_row', 'origin_column')
NAMES = (u'Căn trái', u'Căn phải', u'Căn trên', u'Căn dưới',
         u'Giữa ngang', u'Giữa dọc', u'Gốc ngang', u'Gốc dọc')
TIPS = (u'Mép trái theo mép trái vật mốc.', u'Mép phải theo mép phải vật mốc.',
        u'Mép trên theo mép trên vật mốc.', u'Mép dưới theo mép dưới vật mốc.',
        u'Tim khung bao cùng hàng ngang với vật mốc; chỉ dịch lên/xuống.',
        u'Tim khung bao cùng cột dọc với vật mốc; chỉ dịch trái/phải.',
        u'Điểm đặt Family hoặc tim đoạn ống cùng hàng ngang với vật mốc.',
        u'Điểm đặt Family hoặc tim đoạn ống cùng cột dọc với vật mốc.')


def axes(view):
    right, up = view.RightDirection.Normalize(), view.UpDirection.Normalize()
    if isinstance(view, DB.View3D):
        basis = (DB.XYZ.BasisX, DB.XYZ.BasisY, DB.XYZ.BasisZ)
        # Match the reference's 3D behavior: orthogonal world axes nearest the screen.
        # Equal components choose X, then Y, then Z, matching the reference loop.
        up_index = max(range(3), key=lambda i: (abs(up.DotProduct(basis[i])), -i))
        up = basis[up_index].Multiply(-1 if up.DotProduct(basis[up_index]) < 0 else 1)
        right_index = max([i for i in range(3) if i != up_index],
                          key=lambda i: (abs(right.DotProduct(basis[i])), -i))
        right = basis[right_index].Multiply(-1 if right.DotProduct(basis[right_index]) < 0 else 1)
    return right, up


def origin_of(element):
    location = element.Location
    if isinstance(location, DB.LocationPoint):
        return location.Point
    if isinstance(location, DB.LocationCurve) and location.Curve is not None:
        curve = location.Curve
        return curve.Evaluate(0.5, True) if curve.IsBound else curve.Evaluate(0.0, False)
    return None


def selectable(element, view):
    if element is None or isinstance(element, (DB.ElementType, DB.View, DB.RevitLinkInstance)):
        return False
    if element.Document != view.Document:
        return False
    if element.ViewSpecific and element.OwnerViewId != view.Id:
        return False
    return True


def measure(element, view, directions=None):
    if not selectable(element, view):
        raise ValueError(u'Không hỗ trợ vật trong file link, View/Type hoặc đối tượng của view khác.')
    right, up = directions or axes(view)
    box = element.get_BoundingBox(view)
    if box is None:
        box = element.get_BoundingBox(None)
    origin = origin_of(element)
    points = box_points(box)
    if not points and origin is None:
        raise ValueError(u'Không đo được khung bao hoặc điểm đặt.')
    if not points:
        points = [origin]
    x = [p.DotProduct(right) for p in points]
    y = [p.DotProduct(up) for p in points]
    ox = origin.DotProduct(right) if origin is not None else (min(x) + max(x)) / 2.0
    oy = origin.DotProduct(up) if origin is not None else (min(y) + max(y)) / 2.0
    return (element_key(element), min(x), min(y), max(x), max(y), ox, oy)


def _motion_points(element):
    if isinstance(element, DB.IndependentTag):
        return [element.TagHeadPosition]
    if isinstance(element, DB.Viewport):
        return [element.GetBoxCenter()]
    location = element.Location
    if isinstance(location, DB.LocationPoint):
        return [location.Point]
    if isinstance(location, DB.LocationCurve) and location.Curve is not None:
        curve = location.Curve
        if curve.IsBound:
            return [curve.GetEndPoint(0), curve.Evaluate(0.5, True), curve.GetEndPoint(1)]
    return box_points(element.get_BoundingBox(None))


def _translation_ok(element, original, vector):
    current = _motion_points(element)
    return len(current) == len(original) and all(
        old.Add(vector).DistanceTo(new) <= EPSILON for old, new in zip(original, current))


def align_to_reference(doc, view, reference, targets, mode):
    if mode not in MODES:
        raise ValueError(u'Chế độ căn lề không hợp lệ.')
    if view.IsTemplate:
        raise ValueError(u'Không căn lề trong View Template.')
    directions = axes(view)
    reference_id = reference.Id
    initial_reference = measure(reference, view, directions)
    report = dict(moved=0, already=0, skipped=[], traces=[])
    plans, seen = [], set()
    for target in targets:
        if target is None or target.Id == reference_id or element_key(target) in seen:
            continue
        key = element_key(target)
        seen.add(key)
        try:
            if target.Pinned:
                raise ValueError(u'Đang ghim (Pin).')
            if target.GroupId != DB.ElementId.InvalidElementId:
                raise ValueError(u'Thuộc Group; hãy chọn cả Group hoặc bỏ Group trước.')
            current = measure(target, view, directions)
            dx, dy = reference_offset(initial_reference, current, mode)
            if abs(dx) < EPSILON and abs(dy) < EPSILON:
                report['already'] += 1
                continue
            vector = directions[0].Multiply(dx).Add(directions[1].Multiply(dy))
            plans.append((target.Id, _motion_points(target), vector))
        except Exception as error:
            report['skipped'].append(u'{}: {}'.format(key, error))
            if not isinstance(error, ValueError):
                report['traces'].append(traceback.format_exc())
    if not plans:
        return report

    def action():
        completed = []
        for identifier, original, vector in plans:
            sub = DB.SubTransaction(doc)
            try:
                sub.Start()
                target = doc.GetElement(identifier)
                DB.ElementTransformUtils.MoveElement(doc, identifier, vector)
                doc.Regenerate()
                if not _translation_ok(target, original, vector):
                    raise ValueError(u'Revit không cho dịch nguyên đối tượng theo hướng đã chọn.')
                if sub.Commit() != DB.TransactionStatus.Committed:
                    raise RuntimeError(u'Không hoàn tất thay đổi đối tượng.')
                completed.append((identifier, original, vector))
            except Exception as error:
                if sub.GetStatus() == DB.TransactionStatus.Started:
                    sub.RollBack()
                report['skipped'].append(u'{}: {}'.format(int(identifier.Value), error))
                if not isinstance(error, ValueError):
                    report['traces'].append(traceback.format_exc())
            finally:
                sub.Dispose()
        return completed

    def verify(completed):
        current = measure(doc.GetElement(reference_id), view, directions)
        if any(abs(x - y) > EPSILON for x, y in zip(initial_reference[1:], current[1:])):
            raise RuntimeError(u'Vật mốc bị Revit kéo theo; đã hoàn tác toàn bộ lượt căn.')
        for identifier, original, vector in completed:
            if not _translation_ok(doc.GetElement(identifier), original, vector):
                raise RuntimeError(u'Đối tượng {} không giữ đúng vị trí sau Commit; đã hoàn tác.'.format(int(identifier.Value)))
    completed = atomic(doc, NAMES[MODES.index(mode)], action, verify)
    report['moved'] = len(completed)
    return report
