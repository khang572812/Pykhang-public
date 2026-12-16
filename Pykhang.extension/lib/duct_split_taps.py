# -*- coding: utf-8 -*-
"""Read Tap footprints and validate exact branch connections after splitting."""
from __future__ import unicode_literals
from pyrevit import DB
from unit_converter import feet_to_mm


def _port(c):
    p, z = c.Origin, c.CoordinateSystem.BasisZ
    shape = str(c.Shape)
    size = [c.Width, c.Height] if c.Shape == DB.ConnectorProfileType.Rectangular else [c.Radius] if c.Shape == DB.ConnectorProfileType.Round else []
    return [int(c.Id), [round(v, 8) for v in (p.X,p.Y,p.Z,z.X,z.Y,z.Z)], shape,
            [round(v, 8) for v in size]]


def _refs(c):
    return [r for r in c.AllRefs if r.Owner.Id != c.Owner.Id and r.ConnectorType != DB.ConnectorType.Logical
            and not isinstance(r.Owner, DB.InsulationLiningBase)
            and isinstance(r.Owner, (DB.MEPCurve, DB.FamilyInstance))]


def _physical(manager):
    mask=int(DB.ConnectorType.Physical)|int(DB.ConnectorType.End)
    return [c for c in manager.Connectors if int(c.ConnectorType)&mask]


def _geometry_points(items):
    for item in items:
        if isinstance(item, DB.GeometryInstance):
            for point in _geometry_points(item.GetInstanceGeometry()):
                yield point
        elif isinstance(item, DB.Solid) and item.Faces.Size:
            for face in item.Faces:
                mesh = face.Triangulate()
                for point in mesh.Vertices:
                    yield point


def _coatings(doc, host):
    result=[]
    for kind, identifiers in [('insulation', DB.InsulationLiningBase.GetInsulationIds(doc,host.Id)),
                              ('lining', DB.InsulationLiningBase.GetLiningIds(doc,host.Id))]:
        for identifier in identifiers:
            coating=doc.GetElement(identifier)
            result.append([kind,coating.UniqueId,doc.GetElement(coating.GetTypeId()).UniqueId,round(coating.Thickness,8)])
    return sorted(result)


def collect(doc, duct, start, end):
    direction = (end-start).Normalize()
    found = {}
    curve = duct.Location.Curve
    for connector in _physical(duct.ConnectorManager):
        at_end=min(connector.Origin.DistanceTo(curve.GetEndPoint(i)) for i in (0,1)) < 1.0/304.8
        for peer in _refs(connector):
            tap = peer.Owner
            # Duct accessories (dampers) have a plain MEPModel without PartType.
            model = tap.MEPModel if isinstance(tap, DB.FamilyInstance) else None
            if not model or str(getattr(model, 'PartType', '')) not in ('TapPerpendicular', 'TapAdjustable'):
                if at_end:
                    continue
                raise ValueError('Có nhánh giữa thân không phải Tap đã hỗ trợ; chưa thể bảo toàn khi chia.')
            if tap.Id.Value not in found:
                found[tap.Id.Value] = (tap, [])
            found[tap.Id.Value][1].append(int(peer.Id))
    result = []
    for identifier, (tap, main_ids) in sorted(found.items()):
        geometry = tap.get_Geometry(DB.Options())
        points = list(_geometry_points(geometry)) if geometry else []
        if not points:
            raise ValueError('Không đọc được Solid chân Tap {}; chưa cho phép đoán vùng cắt.'.format(identifier))
        projected = [feet_to_mm((p-start).DotProduct(direction)) for p in points]
        ports = _physical(tap.MEPModel.ConnectorManager)
        main_ports = [c for c in ports if int(c.Id) in main_ids]
        if len(main_ports) != 1:
            raise ValueError('Tap {} không có duy nhất một cổng vào host.'.format(identifier))
        branches = []
        for port in ports:
            if int(port.Id) not in main_ids:
                for ref in _refs(port):
                    owner = ref.Owner
                    line = getattr(getattr(owner, 'Location', None), 'Curve', None)
                    endpoints = [[round(v,8) for v in (line.GetEndPoint(i).X,line.GetEndPoint(i).Y,line.GetEndPoint(i).Z)] for i in (0,1)] if isinstance(line, DB.Line) else None
                    branches.append(dict(tap_port_id=int(port.Id), owner_uid=owner.UniqueId,
                                         peer_port=_port(ref), endpoints=endpoints, coatings=_coatings(doc,owner)))
        result.append(dict(id=str(identifier), start_mm=min(projected), end_mm=max(projected),
                           station_mm=feet_to_mm((main_ports[0].Origin-start).DotProduct(direction)),
                           uid=tap.UniqueId, type_uid=doc.GetElement(tap.GetTypeId()).UniqueId,
                           main_port_ids=list(set(main_ids)), ports=sorted(_port(c) for c in ports),
                           branches=branches, coatings=_coatings(doc,tap), source='Solid Family (dọc trục host)'))
    return result


def validate(doc, item, segment_ids):
    for expected in item.get('tap_zones', []):
        tap = doc.GetElement(expected['uid'])
        if tap is None or doc.GetElement(tap.GetTypeId()).UniqueId != expected['type_uid']:
            raise ValueError('Tap {} bị mất/đổi Type khi chia; hoàn tác cả host.'.format(expected['id']))
        ports = _physical(tap.MEPModel.ConnectorManager)
        if sorted(_port(c) for c in ports) != expected['ports']:
            raise ValueError('Vị trí/kích thước/hướng cổng Tap {} đã thay đổi.'.format(expected['id']))
        if _coatings(doc,tap) != expected['coatings']:
            raise ValueError('Lớp bọc của Tap {} đã thay đổi.'.format(expected['id']))
        for main_id in expected['main_port_ids']:
            port = next(c for c in ports if int(c.Id) == main_id)
            refs = _refs(port)
            if len(refs) != 1 or refs[0].Owner.Id.Value not in segment_ids or not port.IsConnectedTo(refs[0]):
                raise ValueError('Chân Tap {} không còn nối đúng một đốt host.'.format(expected['id']))
        for branch in expected['branches']:
            port = next(c for c in ports if int(c.Id) == branch['tap_port_id'])
            refs = _refs(port)
            matching = [r for r in refs if r.Owner.UniqueId == branch['owner_uid'] and _port(r) == branch['peer_port']]
            if len(matching) != 1 or not port.IsConnectedTo(matching[0]):
                raise ValueError('Nhánh Tap {} không giữ đúng cổng kết nối.'.format(expected['id']))
            owner = matching[0].Owner
            if _coatings(doc,owner) != branch['coatings']:
                raise ValueError('Lớp bọc ống nhánh Tap {} đã thay đổi.'.format(expected['id']))
            if branch['endpoints'] is not None:
                line = owner.Location.Curve
                actual = [[round(v,8) for v in (line.GetEndPoint(i).X,line.GetEndPoint(i).Y,line.GetEndPoint(i).Z)] for i in (0,1)]
                if actual != branch['endpoints']:
                    raise ValueError('Ống nhánh Tap {} bị dịch chuyển.'.format(expected['id']))


def unchanged(doc, item):
    current = collect(doc, doc.GetElement(DB.ElementId(item['element_id'])), item['start'], item['end'])
    expected = []
    for zone in item.get('tap_zones', []):
        copy = dict(zone); copy.pop('long_tap', None)
        # Pure planner clips a footprint to the host; the snapshot remains raw.
        copy['start_mm'] = zone.get('raw_start_mm', copy['start_mm'])
        copy['end_mm'] = zone.get('raw_end_mm', copy['end_mm'])
        copy.pop('raw_start_mm', None); copy.pop('raw_end_mm', None)
        expected.append(copy)
    if current != expected:
        raise ValueError('Chân Tap/ống nhánh đã thay đổi sau xem trước; hãy lập lại kế hoạch.')
