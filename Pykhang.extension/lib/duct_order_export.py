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


def ports(element):
    values = conn_utils.get_connectors(element, DB.Domain.DomainHvac, ends_only=True)
    if isinstance(element, DB.Mechanical.Duct):
        return [c for c in values if c.ConnectorType == DB.ConnectorType.End]
    return values


def graph_ports(element):
    # Mid-body Curve connectors carry Tap connectivity, but are not duct ends.
    return conn_utils.get_connectors(element, DB.Domain.DomainHvac, ends_only=True)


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


def snapshot(element, doc, key, route=0):
    """Keep source identity and readable dimensions even if fabrication is pending."""
    row=dict(id=key,uid=element.UniqueId,route=route,number='',quantity=1,ids=[key],routes=[route] if route else [],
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
            area = max(c.Width*c.Height if c.Shape == DB.ConnectorProfileType.Rectangular else math.pi*c.Radius*c.Radius for c in connectors)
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
                issues.append(missing_issue(row,'Loại riêng phụ kiện theo ánh xạ đã chọn trong MEP Config.',True))
                continue
            if mapping:
                row['code']=mapping.get('code','')
                if mapping['mode']=='pending':
                    raise ValueError('Chưa chốt ánh xạ cho {}. Bổ sung Cách xử lý và parameter trong MEP Config → Xuất đơn ống gió.'.format(row['family_type']))
            if len(connectors) != 2 or any(c.Shape != DB.ConnectorProfileType.Rectangular for c in connectors):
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
            if duct_type_rules.enabled(specs):
                curves = [element] if isinstance(element, DB.Mechanical.Duct) else duct_type_revit.connected_ducts(element)
                classifications = []
                for curve in curves:
                    ctx = duct_type_revit.context(doc, curve, specs)
                    p_system = curve.get_Parameter(DB.BuiltInParameter.RBS_SYSTEM_NAME_PARAM)
                    curve_name = p_system.AsString() if p_system and p_system.HasValue else ''
                    p_type = curve.get_Parameter(DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM)
                    curve_type = doc.GetElement(p_type.AsElementId()) if p_type and p_type.HasValue else None
                    p_abbr = curve_type.get_Parameter(DB.BuiltInParameter.RBS_SYSTEM_ABBREVIATION_PARAM) if curve_type else None
                    curve_abbr = p_abbr.AsString() if p_abbr and p_abbr.HasValue else ''
                    rule = wrapping.resolve(rows or [], curve_abbr, curve_name, ctx)
                    classified = (ctx['kind'], ctx['ei_override'] or (rule['ei'] if rule else ''))
                    if classified[0] == 'fire' and not classified[1]:
                        raise ValueError('Chưa chọn EI30/45/60 cho Duct Type TDC trong bảng bọc.')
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
            else:
                rule = wrapping.resolve(rows, abbreviation, sys_name) if rows is not None else None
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
            a = rules.specification(specs, feet_to_mm(max(c0.Width,c0.Height)), kind, ei)
            b = rules.specification(specs, feet_to_mm(max(c1.Width,c1.Height)), kind, ei)
            w,h = order.dimension(feet_to_mm(c0.Width)),order.dimension(feet_to_mm(c0.Height))
            row.update(id=key, route=route[key], width=w, height=h,
                       thickness=max(a['thickness_mm'],b['thickness_mm']), joint_a=a['code'],joint_b=b['code'], ei=ei,
                       notes=qto.param_text(element, 'ALL_MODEL_INSTANCE_COMMENTS') or '',
                       family_type=family_type_label(doc, element),
                       geometry_signature='',status='BẢN THỬ' if known[key] else 'BẢN THỬ — thứ tự/hướng tạm')
            for index,c in enumerate((c0,c1)):
                if matrix.get('mappings'):
                    value,source = joints.endpoint_code(doc,element,c.Origin,specs,matrix,kind,ei)
                    row['joint_a' if index==0 else 'joint_b'] = value
            uniform = abs(c0.Width-c1.Width)<.00001 and abs(c0.Height-c1.Height)<.00001
            if isinstance(element, DB.Mechanical.Duct):
                if not isinstance(element.Location.Curve, DB.Line):
                    raise ValueError('Ống có trục cong cần bổ sung cách xuất trong MEP Config.')
                row.update(code='CN',size='{}x{}'.format(order.display(w),order.display(h)),
                           length=order.dimension(feet_to_mm(c0.Origin.DistanceTo(c1.Origin))))
                if matrix.get('enabled'):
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
                        raise ValueError('Thiếu parameter góc {}. Bổ sung ánh xạ trong MEP Config.'.format(mapping['angle_parameter']))
                    angle=math.degrees(parameter_angle)
                    if angle<=.01 or angle>=179.99 or abs(angle-values['elbow_angle'])>.5:
                        raise ValueError('Parameter góc {} không khớp góc hai mặt nối; kiểm tra ánh xạ MEP Config.'.format(mapping['angle_parameter']))
                face_a, face_b = elbow_faces(c0,c1)
                if mode=='mitered':
                    shoulder=named_value(element,mapping['shoulder_parameter'],DB.SpecTypeId.Length)
                    if shoulder is None or shoulder<0:
                        raise ValueError('Thiếu Shoulder Length hợp lệ; chọn parameter cổ co trong MEP Config.')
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
                        raise ValueError('Thiếu ánh xạ kiểu co/bán kính trong cho {}. Chọn co vuông hoặc co cong và parameter tại MEP Config → Xuất đơn ống gió.'.format(row['family_type']))
                    row.update(radius=order.dimension(radius),length='',geometry_signature='radius;A{};B{}'.format(face_a,face_b))
                else:
                    raise ValueError('Ánh xạ Family co chưa chọn đúng cách xử lý trong MEP Config.')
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
                        raise ValueError('Thiếu parameter chiều dài CNNC {}; kiểm tra ánh xạ MEP Config.'.format(mapping['length_parameter']))
                    if abs(axis.DotProduct(c1.CoordinateSystem.BasisZ.Normalize()))<.9999:
                        raise ValueError('Hai mặt CNNC không song song; cần chọn parameter chiều dài trong MEP Config.')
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
                if lateral>.1/304.8 and not uniform:
                    raise ValueError('Giảm không đồng tâm phát triển sau.')
                w1,h1=order.dimension(feet_to_mm(c1.Width)),order.dimension(feet_to_mm(c1.Height))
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
                else:
                    raise ValueError('Family Transition không đổi tiết diện/độ lệch; cần kiểm tra loại chế tạo.')
            else:
                raise ValueError('Chưa có ánh xạ {} / {}. Bổ sung Family/Type, mã và parameter trong MEP Config → Xuất đơn ống gió.'.format(part_type or 'chưa xác định',row['family_type']))
            parts.append(row)
        except Exception as ex:
            issues.append(missing_issue(row,text(ex)))
    return order.group_parts(parts), issues


def write(path, groups, issues, model, selected_count):
    """Publish a new order from the user's corporate template."""
    from duct_order_template import write as write_template
    return write_template(path, groups, issues, model, selected_count)
