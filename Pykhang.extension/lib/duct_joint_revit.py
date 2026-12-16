# -*- coding: utf-8 -*-
"""Explicit joint mapping, face-to-face validation and piece traceability."""
from __future__ import unicode_literals
import copy
import uuid
from pyrevit import DB, revit
from unit_converter import mm_to_feet, feet_to_mm
import duct_joint_rules as rules
import duct_joint_project as project
import duct_stock_planner
import duct_type_rules
import duct_type_revit


def type_label(symbol):
    return symbol.Family.Name + ' : ' + symbol.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM).AsString()


def symbol_for(doc, label):
    candidates = [s for s in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol)
                  if s.Category and s.Category.Id.Value == int(DB.BuiltInCategory.OST_DuctFitting)
                  and type_label(s) == label]
    if len(candidates) != 1:
        raise ValueError('Family/Type mối nối không tồn tại duy nhất: {}.'.format(label))
    return candidates[0]


def ends(element):
    manager = element.ConnectorManager if hasattr(element, 'ConnectorManager') else element.MEPModel.ConnectorManager
    return [c for c in manager.Connectors if c.ConnectorType == DB.ConnectorType.End]


def snapshot(duct):
    result = [str(duct.UniqueId), str(duct.GetTypeId().Value), bool(duct.Pinned), str(duct.GroupId.Value)]
    for c in sorted(ends(duct), key=lambda c: (c.Origin.X,c.Origin.Y,c.Origin.Z)):
        values = [round(v,9) for v in (c.Origin.X,c.Origin.Y,c.Origin.Z)]
        values += [str(c.Shape)]
        if c.Shape == DB.ConnectorProfileType.Rectangular:
            values += [round(c.Width,9),round(c.Height,9)]
        else:
            values += [round(c.Radius,9)]
        refs = []
        for ref in c.AllRefs:
            if ref.Owner.Id != duct.Id and ref.ConnectorType == DB.ConnectorType.End:
                refs.append((str(ref.Owner.UniqueId), str(ref.Owner.GetTypeId().Value),
                             round(ref.Origin.X,9),round(ref.Origin.Y,9),round(ref.Origin.Z,9)))
        result.append((values, sorted(refs)))
    return result


def endpoint_code(doc, duct, point, specs, matrix, kind, ei, group=None):
    connectors = [c for c in ends(duct) if c.Origin.DistanceTo(point) < mm_to_feet(.01)]
    if len(connectors) > 1 and len(set(str(c.Shape) for c in connectors)) == 1:
        # Families with a duplicate connector at the same face (M_Rectangular Transition
        # (TDC Flanged)): use the one that is connected to a duct or fitting.
        linked = [c for c in connectors if any(r.Owner.Id != duct.Id and isinstance(
            r.Owner, (DB.Mechanical.Duct, DB.FamilyInstance)) for r in c.AllRefs)]
        connectors = (linked or connectors)[:1]
    if len(connectors) != 1:
        raise ValueError('Không xác định duy nhất đầu ống.')
    connector = connectors[0]
    refs = [r for r in connector.AllRefs if r.Owner.Id != duct.Id and r.ConnectorType == DB.ConnectorType.End]
    mapped = []
    for ref in refs:
        owner = ref.Owner
        if isinstance(owner, DB.FamilyInstance):
            # A transition has different per-port specifications. Never assign
            # one whole-family joint code to all its unequal connectors.
            ports = ends(owner)
            if len(ports) == 2 and all(c.Shape == DB.ConnectorProfileType.Round for c in ports):
                uniform = abs(ports[0].Radius-ports[1].Radius) < 1e-7
            else:
                uniform = len(ports) == 2 and all(c.Shape == DB.ConnectorProfileType.Rectangular for c in ports)
                uniform = uniform and abs(ports[0].Width-ports[1].Width)<1e-7 and abs(ports[0].Height-ports[1].Height)<1e-7
            if uniform:
                label = type_label(owner.Symbol)
                for row in matrix['mappings']:
                    target = row.get('family_type','')
                    if row.get('duplicate_as') and ' : ' in target:
                        target = target.rsplit(' : ',1)[0]+' : '+row['duplicate_as']
                    if target == label:
                        mapped.append(row['code'])
    if mapped:
        if len(set(mapped)) != 1:
            raise ValueError('Đầu nối khớp nhiều mã Family; kiểm tra ánh xạ.')
        return mapped[0], 'Family/Type hiện hữu'
    if connector.Shape != DB.ConnectorProfileType.Rectangular:
        # Round ducts have no band table yet; leave the joint for the workshop to read.
        return '', 'Đầu tròn: chưa có quy cách ống tròn'
    size = feet_to_mm(max(connector.Width, connector.Height))
    return rules.specification(specs, size, kind, ei, group)['code'], 'Quy cách tại Connector W={:.1f}'.format(size)


def measure_span(doc, duct, mapping):
    """Measure a host-sized Union on temporary isolated ducts, always roll back."""
    if doc.IsModifiable:
        return _probe_span(doc, duct, mapping, DB.SubTransaction(doc))
    with revit.TransactionGroup('[PYKHANG] Kiểm tra Family mối nối', doc=doc):
        return _probe_span(doc, duct, mapping, DB.Transaction(doc, 'Đo mối nối tạm'))


def routing_mapping(doc, duct):
    if doc.IsModifiable:
        return _probe_span(doc, duct, None, DB.SubTransaction(doc))
    with revit.TransactionGroup('[PYKHANG] Kiểm tra Union hiện hành', doc=doc):
        return _probe_span(doc, duct, None, DB.Transaction(doc, 'Đo Union hiện hành'))


def _probe_span(doc, duct, mapping, transaction):
    transaction.Start()
    try:
        symbol = mapped_symbol(doc, dict(mapping=mapping)) if mapping is not None else None
        system = duct.get_Parameter(DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM)
        if system is None or system.AsElementId() == DB.ElementId.InvalidElementId:
            raise ValueError('Không đọc được System Type để kiểm tra Family mối nối.')
        level = duct.ReferenceLevel
        if level is None:
            raise ValueError('Không đọc được Level của ống để kiểm tra mối nối.')
        curve = duct.Location.Curve
        direction = (curve.GetEndPoint(1)-curve.GetEndPoint(0)).Normalize()
        center = curve.GetEndPoint(0)+DB.XYZ(0, 0, 100)
        left = DB.Mechanical.Duct.Create(doc, system.AsElementId(), duct.GetTypeId(), level.Id,
                                        center-direction.Multiply(10), center)
        right = DB.Mechanical.Duct.Create(doc, system.AsElementId(), duct.GetTypeId(), level.Id,
                                         center, center+direction.Multiply(10))
        for temporary in (left, right):
            expected = ends(duct)[0]
            parameters = ((DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM, DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM)
                          if expected.Shape == DB.ConnectorProfileType.Rectangular else (DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM,))
            for parameter in parameters:
                temporary.get_Parameter(parameter).Set(duct.get_Parameter(parameter).AsDouble())
        doc.Regenerate()
        a = min(ends(left), key=lambda c: c.Origin.DistanceTo(center))
        b = min(ends(right), key=lambda c: c.Origin.DistanceTo(center))
        union = create_union(doc, duct.GetTypeId(), a, b, symbol) if symbol is not None else doc.Create.NewUnionFitting(a, b)
        if union is None:
            raise ValueError('Routing Preferences không tạo được Union để đo khổ thực.')
        if symbol is None:
            symbol = union.Symbol
        if union.GetTypeId() != symbol.Id:
            changed = union.ChangeTypeId(symbol.Id)
            if changed != DB.ElementId.InvalidElementId:
                union = doc.GetElement(changed)
        doc.Regenerate()
        ports = ends(union)
        if union.GetTypeId() != symbol.Id or len(ports) != 2:
            raise ValueError('Family đã chọn không tạo được mối nối hai đầu đúng Type.')
        expected = ends(duct)[0]
        if any(c.Shape != expected.Shape or
               (abs(c.Width-expected.Width) > mm_to_feet(.1) or abs(c.Height-expected.Height) > mm_to_feet(.1)
                if expected.Shape == DB.ConnectorProfileType.Rectangular else abs(c.Radius-expected.Radius) > mm_to_feet(.1)) for c in ports):
            raise ValueError('Family mối nối không giữ đúng chiều rộng/cao của ống.')
        separation = ports[1].Origin-ports[0].Origin
        if separation.CrossProduct(direction).GetLength() > mm_to_feet(.1):
            raise ValueError('Hai Connector của Family mối nối không thẳng trục ống.')
        span = feet_to_mm(separation.GetLength())
        if span < 0 or span != span or span == float('inf'):
            raise ValueError('Không đo được kích thước mối nối hợp lệ từ Family.')
        return span if mapping is not None else dict(span_mm=span, family_type=type_label(symbol), symbol_uid=symbol.UniqueId)
    finally:
        if transaction.GetStatus() == DB.TransactionStatus.Started:
            transaction.RollBack()


def build(doc, duct, item, options, specs):
    matrix = rules.validate(specs['connection_matrix'])
    if item['shape'] != 'rect':
        raise ValueError('Ma trận bích hiện áp dụng ống chữ nhật; cấu hình cũ vẫn dùng được cho ống tròn.')
    kind = options.get('fabrication_kind','ordinary')
    ei = options.get('fabrication_ei','') if kind == 'fire' else ''
    group = None
    if duct_type_rules.enabled(specs):
        # The Duct Type's spec group decides the kind and the bands, whatever the dialog says.
        context = duct_type_revit.context(doc, duct, specs)
        group = context['group']
        kind = context['kind']
        if kind == 'ordinary':
            ei = ''
        else:
            # Same EI as Auto Insulation and the order: the group's only level or the fire
            # wrapping rule of the System Type; the dialog choice is the last resort.
            ei = duct_type_revit.fire_ei(doc, duct, specs, context) or ei
            if ei not in context['allowed_ei']:
                raise ValueError('Ống chống cháy {}: chưa xác định được EI ({}). Thêm dòng bọc chống cháy cho '
                                 'System Type này ở MEP Setting → Bọc, hoặc chọn EI đúng trong hộp thoại.'.format(
                                     context['duct_type_name'], ', '.join(context['allowed_ei'])))
    spec = rules.specification(specs, item['size_mm'], kind, ei, group)
    internal = spec['code']
    type_warning = ''
    if group is not None:
        import duct_spec_groups
        type_warning = duct_spec_groups.joint_warning(specs, context['duct_type_unique_id'],
                                                      context['duct_type_name'], internal)
    mappings = [r for r in matrix['mappings'] if r['code'] == internal]
    if len(mappings) != 1:
        raise ValueError('Thiếu ánh xạ Family/Type cho {}.'.format(internal))
    mapping = copy.deepcopy(mappings[0])
    symbol = symbol_for(doc, mapping.get('family_type',''))
    if mapping.get('auto_span') or mapping.get('span_mm') is None:
        mapping['span_mm'] = measure_span(doc, duct, mapping)
    a, a_source = endpoint_code(doc,duct,item['start'],specs,matrix,kind,ei,group)
    b, b_source = endpoint_code(doc,duct,item['end'],specs,matrix,kind,ei,group)
    if options.get('stock', True):
        mapping['symbol_uid'] = symbol.UniqueId
        stock = duct_stock_planner.plan(item['total_mm'], matrix, a, b, internal,
                                        {internal: mapping}, item.get('tap_zones'))
        pieces = stock['pieces']
        item.update(stock_plan=True, joint_sequence=stock['joints'], tap_zones=stock['tap_zones'],
                    full_count=stock['full_count'], partial_count=stock['partial_count'])
    else:
        pieces = rules.plan(item['total_mm'],matrix,a,internal,b,mapping['span_mm'],options.get('equal',False))
    version = rules.revision(specs,matrix)
    project_rules = project.read_project(doc)
    item.update(joint_matrix=True, matrix=matrix, mapping=copy.deepcopy(mapping),
                mapping_symbol_uid=symbol.UniqueId, revision=version, snapshot=snapshot(duct),
                project_version=project_rules.get('version') if project_rules else None,
                pieces=pieces, lengths_mm=[p['length_mm'] for p in pieces], cuts=len(pieces)-1,
                standard_length_mm=max(p['max_mm'] for p in pieces), min_remainder_mm=min(p['min_mm'] for p in pieces),
                joint_type='{} → {} → {}'.format(a,internal,b), source='Dự án / '+version,
                endpoint_sources=[a_source,b_source], fabrication_kind=kind, fabrication_ei=ei,
                sheet_mm=spec['thickness_mm'], warning=type_warning)
    return item


def validate_snapshot(doc, item):
    duct = doc.GetElement(DB.ElementId(item['element_id']))
    if duct is None or snapshot(duct) != item['snapshot']:
        raise ValueError('Ống/kết nối đã thay đổi sau xem trước; hãy lập lại kế hoạch.')
    stored = project.read_project(doc)
    if (stored.get('version') if stored else None) != item['project_version']:
        raise ValueError('Ma trận dự án đã thay đổi sau xem trước.')
    symbol = symbol_for(doc,item['mapping']['family_type'])
    if symbol.UniqueId != item['mapping_symbol_uid']:
        raise ValueError('Family mối nối đã được thay thế sau xem trước.')
    for joint in item.get('joint_sequence', []):
        mapping = joint['mapping']
        if symbol_for(doc, mapping['family_type']).UniqueId != mapping.get('symbol_uid'):
            raise ValueError('Family bích trong tổ hợp đã thay đổi sau xem trước.')


def mapped_symbol(doc, item):
    mapping = item['mapping']
    symbol = symbol_for(doc,mapping['family_type'])
    if mapping.get('duplicate_as'):
        name = mapping['duplicate_as']
        matches = [s for s in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol)
                   if s.Family.Id == symbol.Family.Id and s.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM).AsString() == name]
        created = not matches
        symbol = symbol.Duplicate(name) if created else matches[0]
        p = symbol.LookupParameter(mapping['dimension_parameter'])
        if p is None or p.StorageType != DB.StorageType.Double or p.Definition.GetDataType() not in (DB.SpecTypeId.Length, DB.SpecTypeId.DuctSize):
            raise ValueError('Parameter kích thước bích phải là Length/DuctSize của Type; cần kiểm tra Family gốc.')
        expected = mm_to_feet(mapping['dimension_mm'])
        if created:
            if p.IsReadOnly:
                raise ValueError('Parameter kích thước bích bị khóa/công thức.')
            p.Set(expected)
        if abs(p.AsDouble()-expected)>mm_to_feet(.01):
            raise ValueError('Type đã tồn tại nhưng kích thước bích khác cấu hình; không ghi đè.')
    if not symbol.IsActive:
        symbol.Activate()
        doc.Regenerate()
    return symbol


def convert_union(doc, fitting, symbol, point, direction, span):
    if fitting.GetTypeId() != symbol.Id:
        new_id = fitting.ChangeTypeId(symbol.Id)
        if new_id != DB.ElementId.InvalidElementId:
            fitting = doc.GetElement(new_id)
    doc.Regenerate()
    connectors = ends(fitting)
    if fitting.GetTypeId() != symbol.Id or len(connectors)!=2:
        raise ValueError('Không chèn được đúng Family/Type mối nối đã chọn.')
    # Some routing Families anchor one face at the insertion station instead
    # of centering their faces there. Normalize only an already axial Union
    # with the measured span; never move malformed/off-axis geometry to fit.
    separation = connectors[1].Origin-connectors[0].Origin
    center = (connectors[0].Origin+connectors[1].Origin).Multiply(.5)
    delta = point-center
    if (abs(feet_to_mm(separation.GetLength())-span) < .1
            and separation.CrossProduct(direction).GetLength() < mm_to_feet(.1)
            and delta.CrossProduct(direction).GetLength() < mm_to_feet(.1)
            and delta.GetLength() > mm_to_feet(.001)):
        DB.ElementTransformUtils.MoveElement(doc, fitting.Id, delta)
        doc.Regenerate()
        fitting = doc.GetElement(fitting.Id)
        connectors = ends(fitting)
    expected = [point-direction.Multiply(mm_to_feet(span/2)),point+direction.Multiply(mm_to_feet(span/2))]
    if any(not any(c.Origin.DistanceTo(p)<mm_to_feet(.1) for c in connectors) for p in expected):
        offsets = [feet_to_mm((c.Origin-point).DotProduct(direction)) for c in connectors]
        raise ValueError('Mối nối có vị trí hai mặt {} mm quanh vết chia; cần ±{} mm. Kiểm tra vị trí Connector trong Family đã chọn.'.format(offsets, span/2))
    if any(not c.IsConnected for c in connectors):
        raise ValueError('Mối nối chưa kết nối đủ hai phía.')
    return fitting


def create_union(doc, duct_type_id, a, b, symbol):
    """Temporarily prefer the exact mapped symbol; restore routing immediately.

    The owning host Transaction rolls back even the rule edit on any failure.
    """
    manager = doc.GetElement(duct_type_id).RoutingPreferenceManager
    group = DB.RoutingPreferenceRuleGroupType.Unions
    original = [manager.GetRule(group,i).MEPPartId for i in range(manager.GetNumberOfRules(group))]
    rule = DB.RoutingPreferenceRule(symbol.Id, 'Pykhang temporary mapped Union')
    rule.AddCriterion(DB.PrimarySizeCriterion(0, 1e6))
    manager.AddRule(group,rule,0)
    try:
        return doc.Create.NewUnionFitting(a,b)
    finally:
        manager.RemoveRule(group,0)
        restored = [manager.GetRule(group,i).MEPPartId for i in range(manager.GetNumberOfRules(group))]
        if original != restored:
            raise ValueError('Routing Preferences không phục hồi đúng; hoàn tác cả ống.')


def finish(doc,item,result):
    direction = (item['end']-item['start']).Normalize()
    hosts = [doc.GetElement(DB.ElementId(i)) for i in result['segment_ids']]
    hosts.sort(key=lambda e: min((e.Location.Curve.GetEndPoint(i)-item['start']).DotProduct(direction) for i in (0,1)))
    span = item['mapping']['span_mm']
    start = 0.0
    records = []
    for index,(host,piece) in enumerate(zip(hosts,item['pieces'])):
        c = host.Location.Curve
        positions = sorted(feet_to_mm((c.GetEndPoint(i)-item['start']).DotProduct(direction)) for i in (0,1))
        length = positions[1]-positions[0]
        expected_start = piece.get('start_mm', start)
        if abs(positions[0]-expected_start)>.1 or abs(length-piece['length_mm'])>.1:
            raise ValueError('Chiều dài mặt–mặt thực tế khác phương án đã xem; hoàn tác ống.')
        if length<piece['min_mm']-.1 or length>piece['max_mm']+.1:
            raise ValueError('Đốt thực tế ngoài giới hạn cặp mối nối.')
        record = dict(piece_id=str(uuid.uuid4()), host_unique_id=host.UniqueId,
                      a=piece['a'],b=piece['b'],length_mm=length,sheet_mm=item['sheet_mm'],
                      revision=item['revision'],kind=item['fabrication_kind'],ei=item['fabrication_ei'],
                      min_mm=piece['min_mm'],max_mm=piece['max_mm'],
                      world_endpoints_mm=sorted([[feet_to_mm(c.GetEndPoint(i).X),feet_to_mm(c.GetEndPoint(i).Y),feet_to_mm(c.GetEndPoint(i).Z)] for i in (0,1)]),
                      section_mm=[feet_to_mm(v) for v in item['dimensions'][:2]],
                      joint_mapping=(dict(left=item['joint_sequence'][index-1]['mapping'] if index else None,
                                          right=item['joint_sequence'][index]['mapping'] if index<len(item['joint_sequence']) else None)
                                     if item.get('stock_plan') else item['mapping']),
                      full_stock=piece.get('full_stock'), endpoints=[positions[0],positions[1]])
        project.write_record(host,record)
        records.append((host.Id.Value,record))
        start += length+span
    result['records'] = records
    result['final_snapshots'] = [(h.Id.Value,snapshot(h)) for h in hosts]


def postcommit(doc,item,result):
    # Re-measure after Commit: solver failures are only final at this point.
    for identifier,record in result.get('records',[]):
        host = doc.GetElement(DB.ElementId(identifier))
        if abs(feet_to_mm(host.Location.Curve.Length)-record['length_mm'])>.1:
            raise ValueError('Chiều dài thay đổi sau Commit; hoàn tác cả ống.')
        if project.read_record(host) != record:
            raise ValueError('Hồ sơ gia công sau Commit không khớp.')
    for identifier,expected in result.get('final_snapshots',[]):
        if snapshot(doc.GetElement(DB.ElementId(identifier))) != expected:
            raise ValueError('Hình học/kết nối thay đổi sau Commit; hoàn tác cả ống.')
