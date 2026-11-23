# -*- coding: utf-8 -*-
"""Immediate equal-center distribution in the active view; see DISTRIBUTION-result.md."""
from Autodesk.Revit import DB
from Autodesk.Revit.UI.Selection import ISelectionFilter
from manage_actions import atomic, box_points, element_key
from manage_geometry import even_center_offsets
from manage_alignment import axes, measure, selectable, _motion_points

TOLERANCE = 3e-5


def center_of(element, view, directions):
    if not selectable(element, view):
        raise ValueError(u'Không hỗ trợ View/Type, file link hoặc đối tượng thuộc view khác.')
    if isinstance(element, DB.IndependentTag):
        point = element.TagHeadPosition
        return point.DotProduct(directions[0]), point.DotProduct(directions[1])
    if isinstance(element, DB.Viewport):
        point = element.GetBoxCenter()
        return point.DotProduct(directions[0]), point.DotProduct(directions[1])
    span = measure(element, view, directions)
    return (span[1] + span[3]) / 2.0, (span[2] + span[4]) / 2.0


def _tracking_points(element, view):
    points = _motion_points(element)
    return points or box_points(element.get_BoundingBox(view))


def distribute(doc, view, elements, direction):
    if direction not in ('horizontal', 'vertical'):
        raise ValueError(u'Hướng dàn đều không hợp lệ.')
    if view is None or view.IsTemplate or view.Document != doc:
        raise ValueError(u'Hãy mở view hoặc Sheet cần dàn đều.')
    unique = {}
    for element in elements:
        if element is not None:
            if element.Document != doc:
                raise ValueError(u'Nhóm chọn có đối tượng thuộc dự án khác.')
            unique[element_key(element)] = element
    if len(unique) < 3:
        raise ValueError(u'Hãy chọn ít nhất 3 đối tượng để dàn đều.')
    directions = axes(view)
    index = 0 if direction == 'horizontal' else 1
    records, errors = {}, []
    for key, element in unique.items():
        try:
            center = center_of(element, view, directions)
            points = _tracking_points(element, view)
            if not points:
                raise ValueError(u'Không đọc được vị trí để kiểm tra sau khi dàn.')
            records[key] = dict(element=element, center=center, points=points)
        except ValueError as error:
            errors.append(u'{}: {}'.format(key, error))
    if errors:
        raise ValueError(u'Nhóm có đối tượng không hỗ trợ. Hãy bỏ chọn các mục sau:\n' + '\n'.join(errors[:15]))
    offsets = even_center_offsets([(key, row['center'][index]) for key, row in records.items()])
    ordered = sorted(records, key=lambda key: (records[key]['center'][index], key))
    moved = []
    for key in ordered:
        row = records[key]
        delta = offsets[key]
        row['vector'] = directions[index].Multiply(delta)
        if abs(delta) <= TOLERANCE:
            continue
        element = row['element']
        if element.Pinned:
            errors.append(u'{} đang ghim (Pin).'.format(key))
        elif element.GroupId != DB.ElementId.InvalidElementId:
            errors.append(u'{} thuộc Group; chọn cả Group hoặc bỏ đối tượng này khỏi nhóm chọn.'.format(key))
        else:
            moved.append(key)
    if errors:
        raise ValueError(u'Chưa dàn vì có vật không thể di chuyển. Chưa thay đổi đối tượng nào.\n' + '\n'.join(errors[:15]))
    report = dict(moved=len(moved), total=len(records), already=len(records) - len(moved),
                  endpoints=[ordered[0], ordered[-1]], direction=direction,
                  step=(records[ordered[-1]]['center'][index] - records[ordered[0]]['center'][index]) / (len(ordered) - 1))
    if not moved:
        return report

    def action():
        for key in moved:
            element, vector = records[key]['element'], records[key]['vector']
            if isinstance(element, DB.IndependentTag):
                element.TagHeadPosition = element.TagHeadPosition.Add(vector)
            else:
                DB.ElementTransformUtils.MoveElement(doc, element.Id, vector)
        return report

    def verify(result):
        for key, original in records.items():
            element = doc.GetElement(DB.ElementId(key))
            vector = original['vector'] if key in moved else DB.XYZ.Zero
            current_points = _tracking_points(element, view)
            if len(current_points) != len(original['points']) or any(
                    point.Add(vector).DistanceTo(current) > TOLERANCE
                    for point, current in zip(original['points'], current_points)):
                raise RuntimeError(u'Revit kéo lệch hoặc biến dạng đối tượng {}; đã hoàn tác toàn bộ lượt dàn.'.format(key))
            current_center = center_of(element, view, directions)
            expected = list(original['center'])
            if key in moved:
                expected[index] += offsets[key]
            if any(abs(a - b) > TOLERANCE for a, b in zip(current_center, expected)):
                raise RuntimeError(u'Tim đối tượng {} không đúng vị trí sau Commit; đã hoàn tác.'.format(key))
    return atomic(doc, u'Dàn đều ngang' if index == 0 else u'Dàn đều dọc', action, verify)


class DistributionFilter(ISelectionFilter):
    def __init__(self, view):
        self.view = view

    def AllowElement(self, element):
        return selectable(element, self.view)

    def AllowReference(self, reference, point):
        return False


def run(uidoc, direction):
    """Use preselection, or one rectangle pick. No modal panel/Finish/reference pick."""
    doc, view = uidoc.Document, uidoc.Document.ActiveView
    if view is None or view.IsTemplate:
        raise ValueError(u'Hãy mở view hoặc Sheet cần dàn đều.')
    selected = [doc.GetElement(identifier) for identifier in uidoc.Selection.GetElementIds()]
    if len(selected) < 3:
        selected = list(uidoc.Selection.PickElementsByRectangle(
            DistributionFilter(view),
            u'Pykhang · Quét toàn bộ nhóm từ 3 vật để dàn đều tim; hai vật ngoài cùng đứng yên. Esc để thoát.'))
    return distribute(doc, view, selected, direction)
