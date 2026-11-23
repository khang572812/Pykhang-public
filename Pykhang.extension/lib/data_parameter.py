# -*- coding: utf-8 -*-
"""Validated instance-parameter plans; one verified Undo per batch."""
from __future__ import division, unicode_literals
from Autodesk.Revit import DB
from manage_actions import atomic
from manage_geometry import finite_number


def parameter(element, name, writable=False):
    if element is None or isinstance(element, DB.ElementType):
        raise ValueError('Chỉ nhận instance trong model hiện hành.')
    matches = list(element.GetParameters(name))
    if len(matches) != 1:
        raise ValueError('ID {}: tham số {} thiếu hoặc trùng tên.'.format(element.Id.Value, name))
    result = matches[0]
    if result.StorageType == getattr(DB.StorageType, 'None') or (writable and result.IsReadOnly):
        raise ValueError('ID {}: không ghi được {}.'.format(element.Id.Value, name))
    return result


def value(p):
    if p.StorageType == DB.StorageType.String:
        return p.AsString() or ''
    if p.StorageType == DB.StorageType.Double:
        return p.AsDouble()
    if p.StorageType == DB.StorageType.Integer:
        return p.AsInteger()
    if p.StorageType == DB.StorageType.ElementId:
        return int(p.AsElementId().Value)
    raise ValueError('Kiểu dữ liệu không hỗ trợ.')


def signature(p):
    return (str(p.StorageType), p.Definition.GetDataType().TypeId, int(p.Id.Value))


def compatible(source, target):
    if source.StorageType != target.StorageType:
        raise ValueError('Tham số nguồn và đích khác kiểu lưu trữ.')
    if source.StorageType != DB.StorageType.String and not source.Definition.GetDataType().Equals(target.Definition.GetDataType()):
        raise ValueError('Tham số nguồn và đích khác loại dữ liệu/đơn vị.')


def common_names(elements, writable=False, text_only=False):
    sets = []
    for element in elements:
        names = set()
        for p in element.Parameters:
            if p.StorageType == getattr(DB.StorageType, 'None') or (writable and p.IsReadOnly):
                continue
            if text_only and p.StorageType != DB.StorageType.String:
                continue
            if len(list(element.GetParameters(p.Definition.Name))) == 1:
                names.add(p.Definition.Name)
        sets.append(names)
    return sorted(set.intersection(*sets)) if sets else []


def _entry(element, target_name, after, source=None, source_name=None):
    p = parameter(element, target_name, True)
    result = dict(uid=element.UniqueId, id=int(element.Id.Value), name=target_name,
                  signature=signature(p), before=value(p), after=after)
    if source is not None:
        src = parameter(source, source_name)
        result['source'] = dict(uid=source.UniqueId, name=source_name, signature=signature(src), value=value(src))
    return result


def _unique(elements):
    if not elements or len(set(e.UniqueId for e in elements)) != len(elements):
        raise ValueError('Chọn các instance khác nhau để xử lý.')


def _integer(v, minimum, maximum):
    n = finite_number(v, minimum, maximum)
    if int(n) != n:
        raise ValueError('Cần số nguyên trong khoảng {}–{}.'.format(minimum, maximum))
    return int(n)


def number_plan(elements, name, axis=0, reverse=False, start=1, step=1, digits=3, prefix='', suffix=''):
    _unique(elements)
    start, step, digits = _integer(start, 0, 2147483647), _integer(step, 1, 1000000), _integer(digits, 1, 12)
    if axis not in (0,1,2):
        raise ValueError('Phương đánh số không hợp lệ.')
    def location(element):
        loc = element.Location
        if isinstance(loc, DB.LocationPoint):
            p = loc.Point
        elif isinstance(loc, DB.LocationCurve):
            p = loc.Curve.Evaluate(.5, True)
        else:
            box = element.get_BoundingBox(None)
            if box is None:
                raise ValueError('ID {}: không xác định được vị trí.'.format(element.Id.Value))
            p = box.Transform.OfPoint((box.Min+box.Max)*.5)
        return ((p.X,p.Y,p.Z)[axis]*(-1 if reverse else 1), int(element.Id.Value))
    result = []
    for i,e in enumerate(sorted(elements,key=location)):
        if parameter(e,name,True).StorageType != DB.StorageType.String:
            raise ValueError('Đánh số cần tham số Text instance.')
        result.append(_entry(e,name,'{}{}{}'.format(prefix,str(start+i*step).zfill(digits),suffix)))
    return result


def transfer_plan(elements, source_name, target_name, reference=None):
    _unique(elements)
    result = []
    for element in elements:
        source = reference if reference is not None else element
        src, dst = parameter(source,source_name), parameter(element,target_name,True)
        compatible(src,dst)
        if not src.HasValue:
            raise ValueError('ID {}: nguồn {} chưa có giá trị.'.format(source.Id.Value,source_name))
        result.append(_entry(element,target_name,value(src),source,source_name))
    return result


def _same(a,b):
    if isinstance(a,float) or isinstance(b,float):
        return abs(a-b) <= 1e-9
    return a == b


def execute(doc, plan):
    if not plan:
        raise ValueError('Chưa có phương án ghi dữ liệu.')
    if len(set((r['uid'],r['name']) for r in plan)) != len(plan):
        raise ValueError('Phương án có đích ghi trùng.')
    for row in plan:
        p = parameter(doc.GetElement(row['uid']),row['name'],True)
        if signature(p) != row['signature'] or not _same(value(p),row['before']):
            raise ValueError('Dữ liệu đích đã thay đổi sau xem trước; tính lại phương án.')
        if 'source' in row:
            s = row['source']
            src = parameter(doc.GetElement(s['uid']),s['name'])
            if signature(src) != s['signature'] or not _same(value(src),s['value']):
                raise ValueError('Dữ liệu nguồn đã thay đổi sau xem trước; tính lại phương án.')
    def apply():
        for row in plan:
            p = parameter(doc.GetElement(row['uid']),row['name'],True)
            v = DB.ElementId(row['after']) if p.StorageType == DB.StorageType.ElementId else row['after']
            p.Set(v)
        return len(plan)
    def verify(count):
        for row in plan:
            p = parameter(doc.GetElement(row['uid']),row['name'])
            if not _same(value(p),row['after']):
                raise ValueError('Giá trị sau Commit không đúng; đã hoàn tác cả lượt.')
    return atomic(doc,'Data / Parameter',apply,verify)
