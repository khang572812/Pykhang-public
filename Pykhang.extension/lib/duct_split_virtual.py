# -*- coding: utf-8 -*-
"""Virtual fabrication seams: keep the duct/Tap graph physically intact.

Independent storage deliberately cannot masquerade as a physical piece record.
All mutations belong to the caller's atomic host transaction/group.
"""
from __future__ import unicode_literals
import copy
import uuid
from pyrevit import DB
from unit_converter import mm_to_feet, feet_to_mm
import duct_joint_project as storage
import duct_joint_revit as joints
import duct_split_taps as taps
from duct_joint_json import dumps_ascii

VIRTUAL_GUID = '1164e161-77d3-4bc9-b3db-b0e181cb87d4'
VIRTUAL_SCHEMA = 'PykhangVirtualDuctSeamsV1'
STYLE_NAME = 'PK_SplitDuct_Virtual'


def read(host):
    return storage._read(host, VIRTUAL_GUID, VIRTUAL_SCHEMA)


def _write(element, payload):
    storage._write(element, VIRTUAL_GUID, VIRTUAL_SCHEMA, payload)


def _curve_points(marker):
    points = [marker.GeometryCurve.Evaluate(t, True) for t in (0, .25, .5, .75, 1)]
    return [[feet_to_mm(p.X), feet_to_mm(p.Y), feet_to_mm(p.Z)] for p in points]


def _style(doc):
    lines = doc.Settings.Categories.get_Item(DB.BuiltInCategory.OST_Lines)
    matches = [c for c in lines.SubCategories if c.Name == STYLE_NAME]
    category = matches[0] if matches else doc.Settings.Categories.NewSubcategory(lines, STYLE_NAME)
    if not matches:
        category.LineColor = DB.Color(245, 158, 11)
        category.SetLineWeight(3, DB.GraphicsStyleType.Projection)
    return category.GetGraphicsStyle(DB.GraphicsStyleType.Projection)


def clear(doc, host):
    """Remove only markers owned by this exact host and recorded generation."""
    old = read(host)
    if old is None:
        return
    if old.get('host_uid') != host.UniqueId:
        raise ValueError('Hồ sơ chia ảo thuộc host khác; không tự xóa dấu của ống gốc.')
    planes = []
    for uid in old.get('marker_uids', []) + old.get('plane_uids', []):
        element = doc.GetElement(uid)
        if element is None:
            continue
        owner = read(element)
        if not owner or owner.get('host_uid') != host.UniqueId or owner.get('generation') != old.get('generation'):
            raise ValueError('Dấu chia ảo không còn đúng chủ sở hữu; chưa thể thay thế an toàn.')
        if isinstance(element, DB.SketchPlane):
            planes.append(element.Id)
        elif isinstance(element, DB.ModelCurve):
            doc.Delete(element.Id)
        else:
            raise ValueError('Dữ liệu dấu chia ảo không đúng ModelCurve/SketchPlane.')
    if planes:
        used = set(c.SketchPlane.Id.Value for c in DB.FilteredElementCollector(doc).OfClass(DB.CurveElement)
                   if isinstance(c, DB.ModelCurve))
        for identifier in planes:
            if identifier.Value not in used:
                doc.Delete(identifier)
    schema = storage._schema(VIRTUAL_GUID, VIRTUAL_SCHEMA)
    if schema:
        host.DeleteEntity(schema)


def _ring(doc, host, point, direction, style, owner):
    plane = DB.SketchPlane.Create(doc, DB.Plane.CreateByNormalAndOrigin(direction, point))
    _write(plane, owner)
    port = joints.ends(host)[0]
    x, y = port.CoordinateSystem.BasisX, port.CoordinateSystem.BasisY
    curves = []
    if port.Shape == DB.ConnectorProfileType.Rectangular:
        dx, dy = x.Multiply(port.Width/2), y.Multiply(port.Height/2)
        corners = [point+dx+dy, point-dx+dy, point-dx-dy, point+dx-dy]
        curves = [DB.Line.CreateBound(corners[i], corners[(i+1)%4]) for i in range(4)]
    elif port.Shape == DB.ConnectorProfileType.Round:
        import math
        curves = [DB.Arc.Create(point, port.Radius, 0, math.pi, x, y),
                  DB.Arc.Create(point, port.Radius, math.pi, 2*math.pi, x, y)]
    else:
        raise ValueError('Chưa hỗ trợ dấu chia ảo cho tiết diện này.')
    markers = []
    for curve in curves:
        marker = doc.Create.NewModelCurve(curve, plane)
        marker.LineStyle = style
        _write(marker, owner)
        markers.append(marker.UniqueId)
    return markers, plane.UniqueId


def apply(doc, item):
    host = doc.GetElement(DB.ElementId(item['element_id']))
    clear(doc, host)
    direction = (item['end']-item['start']).Normalize()
    generation = str(uuid.uuid4())
    owner = dict(kind='virtual_seam_marker', host_uid=host.UniqueId, generation=generation)
    record = dict(schema_version=1, kind='virtual_fabrication', physical_split=False,
                  host_uid=host.UniqueId, generation=generation,
                  host_snapshot_json=dumps_ascii(joints.snapshot(host)), coatings=taps._coatings(doc, host),
                  total_mm=item['total_mm'], revision=item.get('revision'),
                  fabrication_kind=item.get('fabrication_kind'), fabrication_ei=item.get('fabrication_ei'),
                  sheet_mm=item.get('sheet_mm'), pieces=copy.deepcopy(item['pieces']),
                  joints=copy.deepcopy(item['joint_sequence']),
                  tap_zones=copy.deepcopy(item['tap_zones']), marker_uids=[], plane_uids=[], marker_geometry={},
                  note='Gia công ảo; host Revit liền. Khoảng mối nối là dự kiến, chưa có Union vật lý.')
    style = _style(doc)
    for joint in item['joint_sequence']:
        point = item['start']+direction.Multiply(mm_to_feet(joint['station_mm']))
        marker_uids, plane_uid = _ring(doc, host, point, direction, style,
                                     dict(owner, station_mm=joint['station_mm']))
        record['marker_uids'].extend(marker_uids)
        record['plane_uids'].append(plane_uid)
    doc.Regenerate()
    for uid in record['marker_uids']:
        record['marker_geometry'][uid] = _curve_points(doc.GetElement(uid))
    _write(host, record)
    return dict(element_id=item['element_id'], segment_ids=[host.Id.Value], union_ids=[], cuts=0,
                virtual=True, virtual_cuts=len(item['joint_sequence']), virtual_record=record)


def validate(doc, item, result):
    host = doc.GetElement(DB.ElementId(item['element_id']))
    record = result['virtual_record']
    if read(host) != record or dumps_ascii(joints.snapshot(host)) != record['host_snapshot_json']:
        raise ValueError('Hồ sơ chia ảo hoặc hình học/kết nối host không được bảo toàn.')
    if taps._coatings(doc, host) != record['coatings']:
        raise ValueError('Lớp bọc/lót host đã đổi khi ghi chia ảo.')
    if host.get_Parameter(DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM).AsElementId() != item['system_type_id']:
        raise ValueError('System Type đã đổi khi ghi chia ảo.')
    taps.unchanged(doc, item)
    taps.validate(doc, item, [host.Id.Value])
    for uid in record['marker_uids']+record['plane_uids']:
        marker = doc.GetElement(uid)
        owner = read(marker) if marker else None
        if not owner or owner.get('generation') != record['generation'] or owner.get('host_uid') != host.UniqueId:
            raise ValueError('Thiếu dấu chia ảo sau Commit; hoàn tác host.')
        if uid in record['marker_geometry']:
            actual = _curve_points(marker)
            if any(abs(a-b) > .1 for p,q in zip(actual,record['marker_geometry'][uid]) for a,b in zip(p,q)):
                raise ValueError('Dấu chia ảo sai vị trí sau Commit; hoàn tác host.')
