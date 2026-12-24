# -*- coding: utf-8 -*-
"""Read-only Revit adapter for the first duct fabrication-order export."""
from __future__ import unicode_literals
import math
import hashlib
from pyrevit import DB
import conn_utils
import quick_takeoff as qto
import duct_order as order
import duct_joint_rules as rules
import duct_joint_project as project
import duct_joint_revit as joints
import duct_wrapping_rules as wrapping
import duct_type_rules
import duct_type_revit
import duct_order_rules
from unit_converter import feet_to_mm

text = qto.text_type
# Reducer centre offsets below this are modelling imprecision: treated as concentric.
ECCENTRIC_MIN_MM = 10.0


def _profile(connector):
    if connector.Shape == DB.ConnectorProfileType.Round:
        return ('round', round(connector.Radius, 6))
    return (text(connector.Shape), round(connector.Width, 6), round(connector.Height, 6))


def _physical(connector):
    """Connected to another duct, fitting or accessory (not only the system or insulation)."""
    for reference in connector.AllRefs:
        owner = reference.Owner
        if owner.Id != connector.Owner.Id and isinstance(owner, (DB.Mechanical.Duct, DB.Mechanical.FlexDuct,
                                                                 DB.FamilyInstance)):
            return True
    return False


def _dedupe(values):
    """Some families (e.g. M_Rectangular Transition (TDC Flanged)) carry a second connector at
    the same place and size as another; count it once, keeping the one that is connected."""
    kept = []
    for connector in values:
        twin = next((k for k in kept if k.Origin.IsAlmostEqualTo(connector.Origin) and
                     _profile(k) == _profile(connector)), None)
        if twin is None:
            kept.append(connector)
        elif not _physical(twin) and _physical(connector):
            kept[kept.index(twin)] = connector
    return kept


def ports(element):
    values = _dedupe(list(conn_utils.get_connectors(element, DB.Domain.DomainHvac, ends_only=True)))
    if isinstance(element, DB.Mechanical.Duct):
        return [c for c in values if c.ConnectorType == DB.ConnectorType.End]
    return values


def graph_ports(element):
    # Mid-body Curve connectors carry Tap connectivity, but are not duct ends.
    return _dedupe(list(conn_utils.get_connectors(element, DB.Domain.DomainHvac, ends_only=True)))


def identifier(element):
    return text(element.Id.Value)


def family_type_label(doc, element):
    item = doc.GetElement(element.GetTypeId())
    family = getattr(item, 'FamilyName', '') or ''
    return ' : '.join(v for v in (family, qto.element_name(item)) if v)


def mapping_for(doc, element, options):
    item=doc.GetElement(element.GetTypeId())
    return duct_order_rules.resolve(options,getattr(item,'FamilyName','') or '',qto.element_name(item))


def named_value(element, name, spec):
    """Read a user-mapped typed parameter; unitless values are not lengths/angles."""
    if not name:
        return None
    for owner in (element,element.Document.GetElement(element.GetTypeId())):
        if owner is None:
            continue
        parameter=owner.LookupParameter(name)
        if parameter and parameter.HasValue and parameter.StorageType==DB.StorageType.Double:
            datatype=parameter.Definition.GetDataType()
            valid=DB.UnitUtils.IsValidUnit(datatype,DB.UnitTypeId.Millimeters) if spec==DB.SpecTypeId.Length else datatype==spec
            if not valid:
                raise ValueError('Parameter {} không đúng loại đơn vị.'.format(name))
            value=parameter.AsDouble()
            if math.isnan(value) or math.isinf(value):
                raise ValueError('Parameter {} không phải số hữu hạn.'.format(name))
            return value
    return None


def _level_name(doc, element):
    level = None
    try:
        if isinstance(element, DB.Mechanical.Duct) or hasattr(element, 'ReferenceLevel'):
            level = getattr(element, 'ReferenceLevel', None)
    except Exception:
        level = None
    if level is None and doc is not None:
        try:
            level_id = getattr(element, 'LevelId', None)
            if level_id is not None:
                level = doc.GetElement(level_id)
        except Exception:
            level = None
    if level is None and doc is not None:
        for name in ('FAMILY_LEVEL_PARAM', 'RBS_START_LEVEL_PARAM'):
            try:
                bip = getattr(DB.BuiltInParameter, name, None)
                p = element.get_Parameter(bip) if bip is not None else None
                if p and getattr(p, 'HasValue', True):
                    level = doc.GetElement(p.AsElementId())
                    if level is not None:
                        break
            except Exception:
                level = None
    try:
        return qto.element_name(level) if level is not None else ''
    except Exception:
        return ''


def _system_abbr(doc, element):
    try:
        p = element.get_Parameter(DB.BuiltInParameter.RBS_SYSTEM_ABBREVIATION_PARAM)
        abbr = (p.AsString() or '').strip() if p and getattr(p, 'HasValue', True) else ''
        if abbr:
            return abbr
    except Exception:
        pass
    try:
        if doc is not None:
            tp = element.get_Parameter(DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM)
            system_type = doc.GetElement(tp.AsElementId()) if tp and getattr(tp, 'HasValue', True) else None
            if system_type is not None:
                sp = system_type.get_Parameter(DB.BuiltInParameter.RBS_SYSTEM_ABBREVIATION_PARAM)
                abbr = (sp.AsString() or '').strip() if sp and getattr(sp, 'HasValue', True) else ''
                return abbr or (getattr(system_type, 'Abbreviation', '') or '').strip()
    except Exception:
        pass
    return ''


def snapshot(element, doc, key, route=0):
    """Keep source identity and readable dimensions even if fabrication is pending."""
    row=dict(id=key,uid=element.UniqueId,route=route,tuyen=order.route_title(_level_name(doc,element),_system_abbr(doc,element)),
             number='',quantity=1,ids=[key],routes=[route] if route else [],
             code='',size='',length='',radius='',angle='',offset='',thickness='',
             joint_a='',joint_b='',ei='',notes='',family_type=family_type_label(doc,element),
             status='CHỜ BỔ SUNG',geometry_signature='pending:'+key,width='',height='')
    try:
        pp=ports(element)
        if pp and pp[0].Shape==DB.ConnectorProfileType.Rectangular:
            row['width'],row['height']=[order.dimension(feet_to_mm(v)) for v in (pp[0].Width,pp[0].Height)]
            row['size']='{}x{}'.format(order.display(row['width']),order.display(row['height']))
        if isinstance(element,DB.Mechanical.Duct) and len(pp)==2:
            row['code']='CN'
            row['length']=order.dimension(feet_to_mm(pp[0].Origin.DistanceTo(pp[1].Origin)))
        elif text(getattr(getattr(element,'MEPModel',None),'PartType',''))=='Elbow':
            row['code']='CNC'
    except Exception:
        pass  # Identity remains available; the actual collector error is reported.
    return row


def _extent(connector, basis):
    """Size of a connector face across a direction (mm): W/H projected, or the diameter."""
    if connector.Shape == DB.ConnectorProfileType.Round:
        return feet_to_mm(2 * connector.Radius)
    cs = connector.CoordinateSystem
    return feet_to_mm(abs(cs.BasisX.DotProduct(basis)) * connector.Width +
                      abs(cs.BasisY.DotProduct(basis)) * connector.Height)


def snap_offset(off, a0, a1):
    """Centre offset with modelling imprecision removed: under ECCENTRIC_MIN_MM is concentric,
    within ECCENTRIC_MIN_MM of (a0 - a1) / 2 is exactly flush on one side."""
    if abs(off) < ECCENTRIC_MIN_MM:
        return 0.0
    half = abs(a0 - a1) / 2.0
    if half >= ECCENTRIC_MIN_MM and abs(abs(off) - half) < ECCENTRIC_MIN_MM:
        return math.copysign(half, off)
    return off


def transition_views(inlet, outlet, rect_end):
    """Two projections of a reducer / vuông tròn for the order drawing, plan first.

    Axes are the rectangular face's W (BasisX) and H (BasisY); the more horizontal one
    is the plan (HÌNH CHIẾU BẰNG), the other the side (HÌNH CHIẾU CẠNH). off is the signed
    centre offset of the outlet from the inlet along that axis.
    """
    frame = rect_end.CoordinateSystem
    delta = outlet.Origin - inlet.Origin
    views = []
    for basis, axis in ((frame.BasisX, 'W'), (frame.BasisY, 'H')):
        a0, a1 = round(_extent(inlet, basis), 1), round(_extent(outlet, basis), 1)
        off = snap_offset(feet_to_mm(delta.DotProduct(basis)), a0, a1)
        views.append(dict(axis=axis, a0=a0, a1=a1, off=round(off, 1), tilt=round(abs(basis.Z), 4)))
    views.sort(key=lambda view: view['tilt'])
    return views


def missing_issue(row, message, excluded=False):
    row['geometry_signature']='pending:'+row['id']+':'+row.get('geometry_signature','')
    row['status']=('NGOÀI PHẠM VI' if excluded else 'CHỜ BỔ SUNG')+' — '+message
    row['notes']=message
    return dict(id=row['id'],message=message,data=row,pending=not excluded)


def pending_rows(issues):
    return [item['data'] for item in issues if item.get('pending') and item.get('data')]


def elbow_faces(c0, c1):
    """Face-to-axis-intersection distances distinguish unequal elbow necks.

    These are measured port geometry, not an assumed circular radius or neck.
    """
    a, b = c0.CoordinateSystem.BasisZ.Normalize(), c1.CoordinateSystem.BasisZ.Normalize()
    delta = c1.Origin-c0.Origin
    dot = a.DotProduct(b)
    denominator = 1-dot*dot
    if denominator < 1e-8:
        raise ValueError('Không xác định được giao trục hai đầu co.')
    t0 = (delta.DotProduct(a)-dot*delta.DotProduct(b))/denominator
    t1 = (dot*delta.DotProduct(a)-delta.DotProduct(b))/denominator
    if (c0.Origin+a.Multiply(t0)).DistanceTo(c1.Origin+b.Multiply(t1)) > .5/304.8:
        raise ValueError('Hai trục đầu co không đồng phẳng; cần chi tiết riêng.')
    return order.dimension(feet_to_mm(abs(t0))), order.dimension(feet_to_mm(abs(t1)))


def offset_direction(c0, c1):
    """Signed offsets viewed downstream, with projected world-up as reference."""
    forward = c0.CoordinateSystem.BasisZ.Normalize().Negate()
    up = DB.XYZ.BasisZ-forward.Multiply(DB.XYZ.BasisZ.DotProduct(forward))
    if up.GetLength() < 1e-6:
        return None  # A vertical axis has no unique upstream-view up direction.
    up = up.Normalize()
    right = forward.CrossProduct(up).Normalize()
    delta = c1.Origin-c0.Origin
    side, rise = round(feet_to_mm(delta.DotProduct(right)),2), round(feet_to_mm(delta.DotProduct(up)),2)
    labels = []
    if abs(side) > .1:
        labels.append('Lệch {} {} mm'.format('phải' if side>0 else 'trái',order.display(abs(side))))
    if abs(rise) > .1:
        labels.append('Lệch {} {} mm'.format('lên' if rise>0 else 'xuống',order.display(abs(rise))))
    return '{}/{}'.format(side,rise), '; '.join(labels)


def collect(doc, elements, cfg, element_ei=None):
    """Snapshot selected geometry only; preserve unsupported nodes for traversal."""
    cfg = project.overlay(doc, cfg)
    specs = cfg.get('quantity_setup', {}).get('duct', {}).get('fabrication_rules', {})
    options=duct_order_rules.validate(specs.get('order_rules'))
    matrix = specs.get('connection_matrix', {})
    # overlay stores the project matrix alongside ordinary/fire in fabrication_rules.
    rows = wrapping.configured_rows(cfg)
    selected = {identifier(e): e for e in elements}
    nodes, adjacency, raw, issues = {}, {}, {}, []
    for key, element in selected.items():
        category = element.Category.Id.Value if element.Category else 0
        if category not in (int(DB.BuiltInCategory.OST_DuctCurves), int(DB.BuiltInCategory.OST_DuctFitting)):
            issues.append(missing_issue(snapshot(element,doc,key),'Ngoài ống gió/phụ kiện gia công.',True))
            continue
        try:
            connectors = ports(element)
            if not connectors:
                raise ValueError('Không có Connector HVAC đọc được.')
            area = max(math.pi*c.Radius*c.Radius if c.Shape == DB.ConnectorProfileType.Round else c.Width*c.Height
                       for c in connectors)
            nodes[key] = dict(area=area, center=qto.center_of(element))
            raw[key] = connectors
        except Exception as ex:
            issues.append(missing_issue(snapshot(element,doc,key),text(ex)))
    def peers(element, seen):
        found = set()
        for connector in graph_ports(element):
            for reference in connector.AllRefs:
                owner = reference.Owner
                other = identifier(owner)
                if other in seen or owner.Id == element.Id:
                    continue
                if other in nodes:
                    found.add(other)
                elif isinstance(owner, DB.FamilyInstance) and text(getattr(owner.MEPModel, 'PartType', '')) == 'Union' and len(seen)<16:
                    found.update(peers(owner, seen | {other}))
        return found
    for key in nodes:
        adjacency[key] = peers(selected[key], {key}) & set(nodes)
    for key in nodes:
        for other in list(adjacency[key]):
            adjacency.setdefault(other, set()).add(key)
    sequence, parents, route, known, warnings = order.traverse(nodes, adjacency)
    issues.extend(warnings)
    parts = []
    for key in sequence:
        element = selected[key]
        row=snapshot(element,doc,key,route[key])
        try:
            connectors = raw[key]
            part_type = text(getattr(getattr(element, 'MEPModel', None), 'PartType', ''))
            if part_type == 'Union':
                issues.append(missing_issue(row,'Mối nối Union đã được biểu diễn bằng đầu nối của ống.',True))
                continue  # Represented by the duct's end connection, not another duct piece.
            mapping=mapping_for(doc,element,options)
            if mapping and mapping['mode']=='exclude':
                issues.append(missing_issue(row,'Loại riêng phụ kiện theo ánh xạ đã chọn trong MEP Setting.',True))
                continue
            if mapping:
                row['code']=mapping.get('code','')
                if mapping['mode']=='pending':
                    raise ValueError('Chưa chốt ánh xạ cho {}. Bổ sung Cách xử lý và parameter trong MEP Setting → Xuất đơn ống gió.'.format(row['family_type']))
            rect_shape = DB.ConnectorProfileType.Rectangular
            # CNVT (vuông tròn): a Transition with one rectangular and one round end.
            round_transition = (part_type == 'Transition' and len(connectors) == 2 and
                                sorted([c.Shape == rect_shape for c in connectors]) == [False, True] and
                                any(c.Shape == DB.ConnectorProfileType.Round for c in connectors))
            if len(connectors) != 2 or (not round_transition and any(c.Shape != rect_shape for c in connectors)):
                raise ValueError('Chờ phát triển: nhiều nhánh, đầu tròn hoặc hình học ngoài bản đầu.')
            if DB.InsulationLiningBase.GetLiningIds(doc, element.Id).Count:
                raise ValueError('Cách âm/cách nhiệt trong phát triển sau.')
            parent = parents[key]
            adjacent = sorted(adjacency[key], key=lambda k: int(k))
            direction = None
            if parent:
                direction = nodes[key]['center']-nodes[parent]['center']
            elif adjacent:
                direction = nodes[adjacent[0]]['center']-nodes[key]['center']
            if direction is not None and direction.GetLength()>.000001:
                connectors = sorted(connectors, key=lambda c: c.Origin.DotProduct(direction))
            else:
                connectors = sorted(connectors, key=lambda c: (c.Origin.X,c.Origin.Y,c.Origin.Z))
            c0,c1 = connectors
            system = element.get_Parameter(DB.BuiltInParameter.RBS_SYSTEM_NAME_PARAM)
            sys_name = system.AsString() if system and system.HasValue else ''
            type_param = element.get_Parameter(DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM)
            system_type = doc.GetElement(type_param.AsElementId()) if type_param else None
            abbreviation = ''
            if system_type:
                p = system_type.get_Parameter(DB.BuiltInParameter.RBS_SYSTEM_ABBREVIATION_PARAM)
                abbreviation = p.AsString() if p else ''
            group = None
            if duct_type_rules.enabled(specs):
                curves = [element] if isinstance(element, DB.Mechanical.Duct) else duct_type_revit.connected_ducts(element)
                if round_transition:
                    # Round ducts have no spec yet: the rectangular side decides group, kind and EI.
                    curves = [curve for curve in curves
                              if any(c.Shape == rect_shape for c in ports(curve))]
                classifications, spec_groups = [], []
                for curve in curves:
                    ctx = duct_type_revit.context(doc, curve, specs)
                    if ctx['group'] not in spec_groups:
                        spec_groups.append(ctx['group'])
                    classified = (ctx['kind'], duct_type_revit.fire_ei(doc, curve, specs, ctx))
                    if classified[0] == 'fire' and not classified[1]:
                        raise ValueError('Ống chống cháy {} chưa xác định được cấp EI: nhóm quy cách có nhiều cấp EI, '
                                         'hãy chọn EI trong bảng bọc.'.format(ctx['duct_type_name']))
                    if classified not in classifications:
                        classifications.append(classified)
                explicit_ei=''
                if not isinstance(element,DB.Mechanical.Duct):
                    explicit_ei=(element_ei or {}).get(element.UniqueId,options['element_ei_overrides'].get(element.UniqueId,''))
                    if options['mixed_ei_policy']=='parameter' and not explicit_ei:
                        p=element.LookupParameter(options['ei_parameter'])
                        explicit_ei=p.AsString() if p and p.StorageType==DB.StorageType.String and p.HasValue else ''
                    if len(classifications)>1 and not explicit_ei:
                        row['ei_choices']=sorted(set(ei for kind,ei in classifications if ei in duct_order_rules.EI_VALUES),key=lambda ei:int(ei[2:]))
                kind, ei = duct_order_rules.choose_classification(classifications,options,explicit_ei)
                rule = dict(kind=kind, ei=ei)
                if len(spec_groups) > 1:
                    import duct_spec_groups
                    raise ValueError('Phụ kiện nối hai nhóm quy cách khác nhau: {}.'.format(
                        ' / '.join(duct_spec_groups.label(specs, g) for g in spec_groups)))
                group = spec_groups[0] if spec_groups else None
            else:
                type_name = DB.Element.Name.__get__(system_type) if system_type else ''
                rule = wrapping.resolve(rows, abbreviation, sys_name, None, type_name) if rows is not None else None
                if not isinstance(element,DB.Mechanical.Duct):
                    explicit_ei=(element_ei or {}).get(element.UniqueId,options['element_ei_overrides'].get(element.UniqueId,''))
                    if explicit_ei:
                        kind,ei=duct_order_rules.choose_classification([],options,explicit_ei)
                        rule=dict(kind=kind,ei=ei)
            kind,ei = ('fire', rule['ei']) if rule and rule['kind']=='fire' else ('ordinary','')
            row['ei']=ei
            record = project.read_record(element)
            if record is not None:
                # Export recomputes specifications and joints below; old matrix
                # versions must not bypass the host/geometry checks or block them.
                status = project.record_status(element, check_revision=False)
                if status != 'Đã kiểm tra mặt–mặt':
                    raise ValueError(status)
                if record.get('kind') == 'fire':
                    if duct_type_rules.enabled(specs) and (kind, ei) != ('fire', record.get('ei', '')):
                        raise ValueError('Hồ sơ gia công khác phân loại/EI theo Duct Type; kiểm tra lại đốt.')
                    kind,ei = 'fire',record.get('ei','')
            if round_transition:
                rect_end = c0 if c0.Shape == rect_shape else c1
                rect_spec = rules.specification(specs, feet_to_mm(max(rect_end.Width, rect_end.Height)), kind, ei, group)
                # The round end has no band table yet: no joint code unless a mapped Family sits there.
                round_spec = dict(rect_spec, code='')
                a, b = (rect_spec, round_spec) if rect_end is c0 else (round_spec, rect_spec)
            else:
                rect_end = c0
                a = rules.specification(specs, feet_to_mm(max(c0.Width,c0.Height)), kind, ei, group)
                b = rules.specification(specs, feet_to_mm(max(c1.Width,c1.Height)), kind, ei, group)
            if group is not None and isinstance(element, DB.Mechanical.Duct):
                import duct_spec_groups
                warning = duct_spec_groups.joint_warning(specs, ctx['duct_type_unique_id'], ctx['duct_type_name'],
                                                         a['code'])
                if warning:
                    issues.append(dict(id=key, message=warning))
            w,h = order.dimension(feet_to_mm(rect_end.Width)),order.dimension(feet_to_mm(rect_end.Height))
            row.update(id=key, route=route[key], width=w, height=h,
                       thickness=max(a['thickness_mm'],b['thickness_mm']), joint_a=a['code'],joint_b=b['code'], ei=ei,
                       notes=qto.param_text(element, 'ALL_MODEL_INSTANCE_COMMENTS') or '',
                       family_type=family_type_label(doc, element),
                       geometry_signature='',status='BẢN THỬ' if known[key] else 'BẢN THỬ — thứ tự/hướng tạm')
            for index,c in enumerate((c0,c1)):
                if matrix.get('mappings'):
                    value,source = joints.endpoint_code(doc,element,c.Origin,specs,matrix,kind,ei,group)
                    row['joint_a' if index==0 else 'joint_b'] = value
            uniform = not round_transition and abs(c0.Width-c1.Width)<.00001 and abs(c0.Height-c1.Height)<.00001
            if round_transition:
                if c0.CoordinateSystem.BasisZ.Normalize().DotProduct(c1.CoordinateSystem.BasisZ.Normalize()) > -.9999:
                    raise ValueError('Vuông tròn có hai trục đầu không song song; cần chi tiết riêng.')
                round_end = c1 if rect_end is c0 else c0
                diameter = order.dimension(feet_to_mm(2*round_end.Radius))
                frame = rect_end.CoordinateSystem
                delta = round_end.Origin-rect_end.Origin
                axial = frame.BasisZ.Normalize()
                # Centre offset along the rectangle's W (BasisX) and H (BasisY) sides; a common
                # vuông tròn is flat on one side, offset (D - H) / 2.
                offsets = [(abs(snap_offset(feet_to_mm(delta.DotProduct(basis)), side, diameter)), side)
                           for basis, side in ((frame.BasisX, w), (frame.BasisY, h))]
                offsets = [(order.dimension(value), side) for value, side in offsets if value >= ECCENTRIC_MIN_MM]
                row['views'] = transition_views(c0, c1, rect_end)
                row.update(code='CNVT', size='{}x{}/Ø{}'.format(order.display(w), order.display(h), order.display(diameter)),
                           length=order.dimension(feet_to_mm(abs(delta.DotProduct(axial)))),
                           offset='/'.join(order.display(value) for value, _side in offsets),
                           geometry_signature='cnvt:' + ';'.join('{}@{}'.format(order.display(value), order.display(side))
                                                                 for value, side in offsets))
                label = 'Vuông tròn; L đo dọc trục giữa hai mặt nối'
                for value, side in offsets:
                    flat = abs(value - abs(diameter - side) / 2.0) < 1
                    label += '; lệch tâm {} mm theo cạnh {}{}'.format(order.display(value), order.display(side),
                                                                    ' (bằng một mặt)' if flat else '')
                row['notes'] = '; '.join(v for v in (row['notes'], label) if v)
            elif isinstance(element, DB.Mechanical.Duct):
                if not isinstance(element.Location.Curve, DB.Line):
                    raise ValueError('Ống có trục cong cần bổ sung cách xuất trong MEP Setting.')
                row.update(code='CN',size='{}x{}'.format(order.display(w),order.display(h)),
                           length=order.dimension(feet_to_mm(c0.Origin.DistanceTo(c1.Origin))))
                if matrix.get('pair_rules'):
                    try:
                        limit = rules.limit(rules.validate(matrix),row['joint_a'],row['joint_b'])
                        if row['length']<limit['min_mm']-.1 or row['length']>limit['max_mm']+.1:
                            issues.append(dict(id=key,message='Ống {} mm ngoài giới hạn chia đốt {}–{}; vẫn xuất nguyên chiều dài theo yêu cầu.'.format(row['length'],limit['min_mm'],limit['max_mm'])))
                    except ValueError as ex:
                        issues.append(dict(id=key,message='Vẫn xuất nguyên chiều dài; quy tắc chia đốt cần bổ sung: '+text(ex)))
            elif part_type == 'Elbow' and uniform:
                values,error = qto.rectangular_elbow_inputs(element)
                if not values:
                    raise ValueError(error or 'Không xác định được mặt phẳng co.')
                mode=mapping['mode'] if mapping else 'radius'
                angle=values['elbow_angle']
                if mapping:
                    parameter_angle=named_value(element,mapping['angle_parameter'],DB.SpecTypeId.Angle)
                    if parameter_angle is None:
                        raise ValueError('Thiếu parameter góc {}. Bổ sung ánh xạ trong MEP Setting.'.format(mapping['angle_parameter']))
                    angle=math.degrees(parameter_angle)
                    if angle<=.01 or angle>=179.99 or abs(angle-values['elbow_angle'])>.5:
                        raise ValueError('Parameter góc {} không khớp góc hai mặt nối; kiểm tra ánh xạ MEP Setting.'.format(mapping['angle_parameter']))
                face_a, face_b = elbow_faces(c0,c1)
                if mode=='mitered':
                    shoulder=named_value(element,mapping['shoulder_parameter'],DB.SpecTypeId.Length)
                    if shoulder is None or shoulder<0:
                        raise ValueError('Thiếu Shoulder Length hợp lệ; chọn parameter cổ co trong MEP Setting.')
                    shoulder=round(feet_to_mm(shoulder),2)
                    row.update(radius='',length=shoulder if options['mitered_measure']=='shoulder' else '',
                               geometry_signature='mitered;A{};B{};S{}'.format(face_a,face_b,shoulder))
                    row['notes']='; '.join(v for v in (row['notes'],'Co vuông Turning vanes; Shoulder Length: {} mm'.format(order.display(shoulder))) if v)
                elif mode=='radius':
                    aliases=(mapping['radius_parameter'],) if mapping else ('Inner Radius','Inside Radius','Throat Radius','Bán kính trong')
                    radius=None
                    for alias in aliases:
                        value=named_value(element,alias,DB.SpecTypeId.Length)
                        if value is not None and value>0:
                            radius=feet_to_mm(value)
                            break
                    if radius is None:
                        raise ValueError('Thiếu ánh xạ kiểu co/bán kính trong cho {}. Chọn co vuông hoặc co cong và parameter tại MEP Setting → Xuất đơn ống gió.'.format(row['family_type']))
                    row.update(radius=order.dimension(radius),length='',geometry_signature='radius;A{};B{}'.format(face_a,face_b))
                else:
                    raise ValueError('Ánh xạ Family co chưa chọn đúng cách xử lý trong MEP Setting.')
                row.update(code='CNC',angle=round(angle,2),
                           width=round(values['elbow_w'],2),height=round(values['elbow_h'],2),
                           size='{}-{}x{}'.format(order.display(round(angle,2)),order.display(round(values['elbow_w'],2)),order.display(round(values['elbow_h'],2))))
                row['notes'] = '; '.join(v for v in (row['notes'],'GẮN CÁNH HD' if ei else '',
                    'Giao trục A/B: {} / {} mm'.format(order.display(face_a),order.display(face_b))) if v)
            elif mapping and mapping['mode']=='neck':
                delta=c1.Origin-c0.Origin
                axis=c0.CoordinateSystem.BasisZ.Normalize()
                length=named_value(element,mapping['length_parameter'],DB.SpecTypeId.Length)
                if length is None:
                    if mapping['length_parameter']:
                        raise ValueError('Thiếu parameter chiều dài CNNC {}; kiểm tra ánh xạ MEP Setting.'.format(mapping['length_parameter']))
                    if abs(axis.DotProduct(c1.CoordinateSystem.BasisZ.Normalize()))<.9999:
                        raise ValueError('Hai mặt CNNC không song song; cần chọn parameter chiều dài trong MEP Setting.')
                    length=abs(delta.DotProduct(axis))
                w1,h1=order.dimension(feet_to_mm(c1.Width)),order.dimension(feet_to_mm(c1.Height))
                # Preserve geometry identity internally without displaying the
                # lateral offset, which the user explicitly does not want shown.
                frame=c0.CoordinateSystem
                signature=';'.join(order.display(round(feet_to_mm(delta.DotProduct(basis)),2))
                                   for basis in (frame.BasisX,frame.BasisY,frame.BasisZ))
                row.update(code='CNNC',size='{}x{}/{}x{}'.format(order.display(w),order.display(h),order.display(w1),order.display(h1)),
                           length=order.dimension(feet_to_mm(length)),offset='',
                           geometry_signature='neck:'+hashlib.sha256(signature.encode('ascii')).hexdigest()[:20])
                row['notes']='; '.join(v for v in (row['notes'],'Nối chân chữ nhật; L đo dọc trục giữa hai mặt nối') if v)
            elif part_type in ('Transition', 'Offset'):
                if c0.CoordinateSystem.BasisZ.Normalize().DotProduct(c1.CoordinateSystem.BasisZ.Normalize()) > -.9999:
                    raise ValueError('Giảm/lượn có hai trục đầu không song song; cần chi tiết riêng.')
                delta=c1.Origin-c0.Origin
                axial=c0.CoordinateSystem.BasisZ.Normalize()
                lateral=delta.CrossProduct(axial).GetLength()
                w1,h1=order.dimension(feet_to_mm(c1.Width)),order.dimension(feet_to_mm(c1.Height))
                eccentric=[]
                if lateral>.1/304.8 and not uniform:
                    # Côn giảm lệch tâm: centre offset along the inlet's W (BasisX) and H (BasisY);
                    # usually flat on one side, offset = (inlet - outlet) / 2 on that side.
                    frame=c0.CoordinateSystem
                    for basis,axis,a,b in ((frame.BasisX,'W',w,w1),(frame.BasisY,'H',h,h1)):
                        # A few mm is drawing imprecision, not a fabricated eccentric piece.
                        value=abs(snap_offset(feet_to_mm(delta.DotProduct(basis)),a,b))
                        if value>=ECCENTRIC_MIN_MM:
                            eccentric.append((int(math.floor(value+.5)),axis,a,b))
                length=order.dimension(feet_to_mm(abs(delta.DotProduct(axial))))
                if uniform and lateral>.1/304.8:
                    offset=order.dimension(feet_to_mm(lateral))
                    row.update(code='CNL',size='{}-{}x{}'.format(order.display(offset),order.display(w),order.display(h)),length=length,offset=offset)
                    orientation = offset_direction(c0,c1) if known[key] else None
                    if orientation:
                        row['fabrication_direction'],label = orientation
                    else:
                        row['geometry_signature']='Chưa rõ hướng: '+key
                        label='Cần duyệt hướng lệch theo chiều gió; chưa gom với cấu kiện khác'
                        issues.append(dict(id=key,message=label))
                    row['notes']='; '.join(v for v in (row['notes'],label) if v)
                elif not uniform:
                    row.update(code='CNG',size='{}x{}/{}x{}'.format(order.display(w),order.display(h),order.display(w1),order.display(h1)),length=length)
                    row['views']=transition_views(c0,c1,c0)
                    if eccentric:
                        # Text offset ("H75") keeps the plan schematic away: the drawing shows the real Family.
                        row.update(offset='/'.join('{}{}'.format(axis,order.display(value)) for value,axis,_a,_b in eccentric),
                                   geometry_signature='cng-ecc:'+';'.join('{}{}'.format(axis,order.display(value))
                                                                          for value,axis,_a,_b in eccentric))
                        label='Côn giảm lệch tâm'
                        for value,axis,a,b in eccentric:
                            half=abs(a-b)/2.0
                            if abs(value-half)<1:
                                shape=' (bằng một mặt)'
                            elif value>half:
                                shape=' (đầu ra lệch ra ngoài mép: côn giảm kèm lượn, xưởng kiểm tra theo hình chi tiết)'
                            else:
                                shape=''
                            label+='; lệch {} mm theo cạnh {} ({}→{}){}'.format(value,axis,order.display(a),
                                                                            order.display(b),shape)
                        row['notes']='; '.join(v for v in (row['notes'],label) if v)
                    else:
                        # Concentric reducers need no drawing detail (Khang 2026-11-28): the note is enough.
                        row['notes']='; '.join(v for v in (row['notes'],'Côn giảm đều') if v)
                else:
                    raise ValueError('Family Transition không đổi tiết diện/độ lệch; cần kiểm tra loại chế tạo.')
            else:
                raise ValueError('Chưa có ánh xạ {} / {}. Bổ sung Family/Type, mã và parameter trong MEP Setting → Xuất đơn ống gió.'.format(part_type or 'chưa xác định',row['family_type']))
            parts.append(row)
        except Exception as ex:
            issues.append(missing_issue(row,text(ex)))
    return order.group_parts(parts), issues


def write(path, groups, issues, model, selected_count):
    """Publish a new order from the user's corporate template."""
    from duct_order_template import write as write_template
    return write_template(path, groups, issues, model, selected_count)
