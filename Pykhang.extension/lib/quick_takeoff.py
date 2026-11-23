# -*- coding: utf-8 -*-
"""Read-only MEP takeoff for Pykhang. Compatible with IronPython 2.7 / CPython 3.

Quantities belong to whole host elements, never clipped at a level/scope boundary.
No VieBIM runtime, binary, account or service is used by this implementation.
"""
from __future__ import unicode_literals

import datetime
import math
import os
import re
import tempfile
import unicodedata
import zipfile
from xml.sax.saxutils import escape

from pyrevit import revit, DB, UI, forms, script
from System import Int64
from System.Collections.Generic import List
import conn_utils
import qto_insulation_formulas as insulation_formulas
from unit_converter import (mm_to_feet, feet_to_mm, feet_to_meters,
                            square_feet_to_square_meters,
                            cubic_feet_to_cubic_meters)

try:
    text_type = unicode
except NameError:
    text_type = str

DEFAULTS = dict(scope=0, levels=[], scope_box='', pipe=True, duct=True,
                tray=True, equip=True, metal=True, insulation=True,
                real_level=True, system_mode=0, keywords='',
                elbow_formula=True, elbow_joints=1,
                straight_formula=True, straight_c_cleat=False,
                fitting_formula=True, joint_style='auto')

ELBOW_INSULATION_THICKNESS_MM = 25.0
ELBOW_LAP_WIDTH_MM = 100.0
ELBOW_FIELDS = ('ins_method', 'elbow_w', 'elbow_h', 'elbow_r', 'elbow_angle', 'elbow_q')
STRAIGHT_FIELDS = ('duct_w', 'duct_h', 'duct_length', 'duct_q', 'duct_lap_area', 'duct_c_cleat')
INSULATION_FIELDS = ELBOW_FIELDS + STRAIGHT_FIELDS + ('formula_key', 'formula_values', 'formula_joint', 'formula_source', 'formula_lap')
FORMULA_PARAMETERS = ('W', 'H', 'W2', 'H2', 'L', 'D', 'R', 'M', 'Q')

# name, discipline, display name. Order is also the report sort order.
CATEGORY_SPECS = [
    ('OST_PipeCurves', 'pipe', u'Ống nước'),
    ('OST_FlexPipeCurves', 'pipe', u'Ống nước mềm'),
    ('OST_PipeFitting', 'pipe', u'Phụ kiện ống nước'),
    ('OST_PipeAccessory', 'pipe', u'Van và phụ kiện đặc biệt'),
    ('OST_DuctCurves', 'duct', u'Ống gió'),
    ('OST_FlexDuctCurves', 'duct', u'Ống gió mềm'),
    ('OST_DuctFitting', 'duct', u'Phụ kiện ống gió'),
    ('OST_DuctAccessory', 'duct', u'Van gió'),
    ('OST_DuctTerminal', 'duct', u'Miệng gió'),
    ('OST_CableTray', 'tray', u'Máng cáp'),
    ('OST_CableTrayFitting', 'tray', u'Phụ kiện máng cáp'),
    ('OST_Conduit', 'tray', u'Ống điện'),
    ('OST_ConduitFitting', 'tray', u'Phụ kiện ống điện'),
    ('OST_MechanicalEquipment', 'equip', u'Thiết bị cơ'),
    ('OST_PlumbingFixtures', 'equip', u'Thiết bị vệ sinh'),
    ('OST_Sprinklers', 'equip', u'Đầu phun chữa cháy'),
    ('OST_ElectricalEquipment', 'equip', u'Tủ và thiết bị điện'),
    ('OST_ElectricalFixtures', 'equip', u'Ổ cắm và công tắc'),
    ('OST_LightingFixtures', 'equip', u'Đèn')]
NO_SYSTEM = u'(chưa gán hệ)'
NO_LEVEL = u'(không xác định tầng)'
METRICS = ('length', 'metal', 'ins_area')
logger = script.get_logger()


def norm(value):
    value = text_type(value or '').lower().replace(u'đ', 'd')
    return ''.join(c for c in unicodedata.normalize('NFD', value)
                   if unicodedata.category(c) != 'Mn')


def key_match(value, query):
    haystack = norm(value)
    tokens = [x.strip() for x in re.split('[,;]', query or '') if x.strip()]
    positive = [norm(x) for x in tokens if not x.startswith('!')]
    negative = [norm(x[1:]) for x in tokens if x.startswith('!') and len(x) > 1]
    return not any(x in haystack for x in negative) and (
        not positive or any(x in haystack for x in positive))


def element_name(element):
    if element is None:
        return ''
    try:
        return text_type(DB.Element.Name.GetValue(element))
    except Exception:
        try:
            return text_type(element.Name)
        except Exception:
            return ''


def parameter(element, name):
    enum = getattr(DB.BuiltInParameter, name, None)
    return element.get_Parameter(enum) if enum is not None else None


def number(element, name):
    p = parameter(element, name)
    return p.AsDouble() if p and p.StorageType == DB.StorageType.Double else 0.0


def param_text(element, name):
    p = parameter(element, name)
    if p is None:
        return ''
    if p.StorageType == DB.StorageType.ElementId:
        return element_name(element.Document.GetElement(p.AsElementId()))
    if p.StorageType == DB.StorageType.String:
        return p.AsString() or ''
    return p.AsValueString() or ''


def connectors(element):
    try:
        return conn_utils.get_connectors(element, ends_only=True)
    except Exception:
        return []


def system_of(element, mode):
    if mode == 1:
        value = param_text(element, 'RBS_SYSTEM_NAME_PARAM')
        if value:
            return value
    else:
        for name in ('RBS_PIPING_SYSTEM_TYPE_PARAM', 'RBS_DUCT_SYSTEM_TYPE_PARAM'):
            value = param_text(element, name)
            if value:
                return value
    names = set()
    for conn in connectors(element):
        try:
            system = conn.MEPSystem
            if system:
                names.add(element_name(system if mode == 1 else
                                       element.Document.GetElement(system.GetTypeId())))
        except Exception:
            continue
    if names - {''}:
        return ' / '.join(sorted(names - {''}))
    for name in ('RBS_CTC_SERVICE_TYPE', 'RBS_SYSTEM_NAME_PARAM'):
        value = param_text(element, name)
        if value:
            return value
    return NO_SYSTEM


def center_of(element):
    try:
        bb = element.get_BoundingBox(None)
    except Exception:
        bb = None
    if bb:
        return bb.Transform.OfPoint((bb.Min + bb.Max) * 0.5)
    loc = element.Location
    if isinstance(loc, DB.LocationPoint):
        return loc.Point
    if isinstance(loc, DB.LocationCurve) and loc.Curve:
        return loc.Curve.Evaluate(0.5, True)
    return None


def level_elevation(level):
    # Geometry uses internal/project Z, independent of the Level Elevation Base.
    return level.ProjectElevation


def level_index(levels, element, real_level):
    if not real_level:
        for name in ('RBS_START_LEVEL_PARAM', 'FAMILY_LEVEL_PARAM', 'SCHEDULE_LEVEL_PARAM'):
            p = parameter(element, name)
            if p and p.StorageType == DB.StorageType.ElementId:
                for i, level in enumerate(levels):
                    if level.Id == p.AsElementId():
                        return i
        for i, level in enumerate(levels):
            if element.LevelId == level.Id:
                return i
    center = center_of(element)
    if center is None or not levels:
        return -1
    index = -1
    for i, level in enumerate(levels):
        if center.Z >= level_elevation(level) - mm_to_feet(10):
            index = i
    return index


def curve_length(element):
    length = number(element, 'CURVE_ELEM_LENGTH')
    if length > 0:
        return length
    loc = element.Location
    return loc.Curve.Length if isinstance(loc, DB.LocationCurve) and loc.Curve else 0.0


def dimensions(element):
    """Diameter, width, height in feet. Elliptical connectors are kept distinct."""
    # An oval section cannot be treated as a rectangular section for quantities.
    end_connectors = connectors(element)
    if any(c.Shape == DB.ConnectorProfileType.Oval for c in end_connectors):
        return 0.0, 0.0, 0.0
    if isinstance(element, DB.MEPCurve):
        for attr in ('Diameter',):
            try:
                d = getattr(element, attr)
                if d > 0:
                    return d, 0.0, 0.0
            except Exception:
                pass
        try:
            return 0.0, element.Width, element.Height
        except Exception:
            pass
    for c in end_connectors:
        if c.Shape == DB.ConnectorProfileType.Round:
            return c.Radius * 2, 0.0, 0.0
        if c.Shape == DB.ConnectorProfileType.Rectangular:
            return 0.0, c.Width, c.Height
    return 0.0, 0.0, 0.0


def size_of(element, type_name):
    text = param_text(element, 'RBS_CALCULATED_SIZE').strip()
    if text:
        return text
    diameter, width, height = dimensions(element)
    if diameter > 0:
        return u'Ø{:g} mm'.format(round(feet_to_mm(diameter), 1))
    if width > 0 and height > 0:
        return u'{:g} × {:g} mm'.format(round(feet_to_mm(width), 1), round(feet_to_mm(height), 1))
    return type_name or u'(không có kích thước)'


def solid_quantities(element):
    opts = DB.Options()
    opts.ComputeReferences = False
    opts.IncludeNonVisibleObjects = False
    opts.DetailLevel = DB.ViewDetailLevel.Medium
    def walk(geometry, depth=0):
        volume, area = 0.0, 0.0
        if geometry is None or depth > 12:
            return volume, area
        for obj in geometry:
            if isinstance(obj, DB.Solid) and obj.Volume > 1e-9:
                volume += obj.Volume
                area += obj.SurfaceArea
            elif isinstance(obj, DB.GeometryInstance):
                v, a = walk(obj.GetInstanceGeometry(), depth + 1)
                volume += v
                area += a
        return volume, area
    return walk(element.get_Geometry(opts))


def duct_area(element, category_name):
    if category_name not in ('OST_DuctCurves', 'OST_FlexDuctCurves',
                              'OST_DuctFitting', 'OST_DuctAccessory'):
        return 0.0, False
    area = number(element, 'RBS_CURVE_SURFACE_AREA')
    if area > 0:
        return area, False
    if isinstance(element, DB.MEPCurve):
        d, w, h = dimensions(element)
        perimeter = math.pi * d if d else 2 * (w + h)
        if perimeter > 0:
            return perimeter * curve_length(element), False
    _, area = solid_quantities(element)
    ports = 0.0
    for c in connectors(element):
        if c.ConnectorType != DB.ConnectorType.End:
            continue
        if c.Shape == DB.ConnectorProfileType.Round:
            ports += math.pi * c.Radius ** 2
        elif c.Shape == DB.ConnectorProfileType.Rectangular:
            ports += c.Width * c.Height
    return max(0.0, area - ports), True


def rectangular_straight_insulation_area(w, h, length_m, joints=0, c_cleat=False):
    """User's straight rectangular duct formula; K is metres, Q is joint count.

    S=[2*(W+H)*K*1000 + 2*(W+H+4*25)*Q*100]/10^6.
    C-cleat joints have no lap allowance. Do not multiply joint count by length.
    """
    w, h, length_m, joints = [float(x) for x in (w, h, length_m, joints)]
    if any(math.isnan(x) or math.isinf(x) for x in (w, h, length_m, joints)):
        raise ValueError(u'Thông số công thức ống thẳng phải là số hữu hạn.')
    if w <= 0 or h <= 0 or length_m < 0 or joints < 0:
        raise ValueError(u'Kích thước/chiều dài/số mối ghép ống thẳng không hợp lệ.')
    body = 2 * (w + h) * length_m * 1000.0
    laps = 0.0 if c_cleat else 2 * (w + h + 4*ELBOW_INSULATION_THICKNESS_MM) * ELBOW_LAP_WIDTH_MM * joints
    return (body + laps) / 1000000.0


def rectangular_straight_inputs(element, force_c_cleat=False):
    """Only rigid, straight, rectangular duct curves qualify for this formula."""
    if element.Category is None or element.Category.Id.Value != DB.ElementId(DB.BuiltInCategory.OST_DuctCurves).Value:
        return None
    location = element.Location
    if not isinstance(location, DB.LocationCurve) or not isinstance(location.Curve, DB.Line):
        return None
    d, w, h = dimensions(element)
    length = feet_to_meters(curve_length(element))
    if d > 0 or w <= 0 or h <= 0 or length <= 0:
        return None
    etype = element.Document.GetElement(element.GetTypeId())
    label = norm((getattr(etype, 'FamilyName', '') or '') + ' ' + element_name(etype))
    # Only explicit joint names qualify; a lone letter C in a type is ambiguous.
    named_c = re.search(r'(?<![a-z0-9])(?:nep[\s_-]*c|c[\s_-]*cleat|cleat[\s_-]*c)(?![a-z0-9])', label) is not None
    return dict(duct_w=feet_to_mm(w), duct_h=feet_to_mm(h), duct_length=length,
                duct_c_cleat=bool(force_c_cleat or named_c))


def rectangular_elbow_insulation_area(w, h, r, angle, joints=1, quantity=1):
    """User's Excel formula: dimensions in mm, angle in degrees, result in m2.

    The angle fraction applies to BOTH annular sides and curved surfaces.
    Quantity is applied once; lap strips use fixed 25 mm insulation / 100 mm width.
    """
    w, h, r, angle, joints, quantity = [float(x) for x in
                                      (w, h, r, angle, joints, quantity)]
    if any(math.isnan(x) or math.isinf(x) for x in (w, h, r, angle, joints, quantity)):
        raise ValueError(u'Thông số công thức co phải là số hữu hạn.')
    if w <= 0 or h <= 0 or r < 0 or not 0 <= angle <= 180 or joints < 0 or quantity < 0:
        raise ValueError(u'Kích thước/góc/số mối ghép của co không hợp lệ.')
    sides = 2 * math.pi * ((w + r)**2 - r**2)
    curved = 2 * math.pi * h * (w + 2*r)
    laps = 2 * (w + h + 4*ELBOW_INSULATION_THICKNESS_MM) * ELBOW_LAP_WIDTH_MM * joints
    return quantity * ((sides + curved) * angle / 360.0 + laps) / 1000000.0


def rectangular_elbow_inputs(element):
    """Return W/H in the bend plane, M from outward port normals, and R=W/2.

    Do not infer elbows from family names. Reducing/twisted elbows cannot be
    represented by the user's one-section formula and retain the geometry method.
    """
    if element.Category is None or element.Category.Id.Value != DB.ElementId(DB.BuiltInCategory.OST_DuctFitting).Value:
        return None, None
    model = getattr(element, 'MEPModel', None)
    part = getattr(model, 'PartType', None)
    if part is None or part.ToString() != 'Elbow':
        return None, None
    ports = [c for c in connectors(element) if c.ConnectorType == DB.ConnectorType.End]
    if ports and not any(c.Shape == DB.ConnectorProfileType.Rectangular for c in ports):
        return None, None
    if len(ports) != 2 or any(c.Shape != DB.ConnectorProfileType.Rectangular for c in ports):
        return None, u'Co không có đúng hai cổng chữ nhật'
    n0, n1 = [c.CoordinateSystem.BasisZ.Normalize() for c in ports]
    normal = n0.CrossProduct(n1)
    if normal.GetLength() <= 1e-8:
        return None, u'Không xác định được mặt phẳng/góc uốn của co'
    normal = normal.Normalize()
    angle = math.degrees(math.acos(max(-1.0, min(1.0, -n0.DotProduct(n1)))))
    sections = []
    for c in ports:
        frame = c.CoordinateSystem
        # H is normal to the bend plane; vertical elbows may swap Width/Height.
        if abs(frame.BasisY.Normalize().DotProduct(normal)) >= 0.9999:
            sections.append((c.Width, c.Height))
        elif abs(frame.BasisX.Normalize().DotProduct(normal)) >= 0.9999:
            sections.append((c.Height, c.Width))
        else:
            return None, u'Tiết diện co xoắn/lệch mặt phẳng công thức'
    w, h = sections[0]
    if w <= 0 or h <= 0 or any(abs(a-b) > mm_to_feet(0.5) for a, b in zip(sections[0], sections[1])):
        return None, u'Co đổi tiết diện hoặc thiếu kích thước'
    if angle <= 0.01 or angle >= 179.99:
        return None, u'Góc co nằm ngoài phạm vi nhận dạng'
    w, h = feet_to_mm(w), feet_to_mm(h)
    return dict(elbow_w=w, elbow_h=h, elbow_r=w/2.0, elbow_angle=angle), None


def fitting_label(element):
    etype = element.Document.GetElement(element.GetTypeId())
    return norm((getattr(etype, 'FamilyName', '') or '') + ' ' + element_name(etype))


def joint_style_of(element, options):
    forced = options.get('joint_style', 'auto').upper()
    if forced in ('C', 'TDC', 'TDF', 'V'):
        return forced
    if options.get('straight_c_cleat', False):
        return 'C'
    label = fitting_label(element)
    if re.search(r'(?<![a-z0-9])(?:nep[\s_-]*c|c[\s_-]*cleats?|cleats?[\s_-]*c|c[\s_-]+flanged?)(?![a-z0-9])', label):
        return 'C'
    for name in ('tdc', 'tdf'):
        if re.search(r'\b' + name + r'\b', label):
            return name.upper()
    if re.search(r'(?<![a-z0-9])(?:nep[\s_-]*v|v[\s_-]+flanged?)(?![a-z0-9])', label):
        return 'V'
    return 'TDC/TDF/V'


def named_length_mm(element, aliases):
    """Read only length parameters, never mistake unitless numbers for feet."""
    def key(text):
        return re.sub(r'[\s_\-]', '', norm(text))
    owners = [element, element.Document.GetElement(element.GetTypeId())]
    for alias in aliases:
        wanted = key(alias)
        for owner in owners:
            if owner is None:
                continue
            for p in owner.Parameters:
                if key(p.Definition.Name) != wanted or p.StorageType != DB.StorageType.Double:
                    continue
                if p.Definition.GetDataType() != DB.SpecTypeId.Length:
                    continue
                value = feet_to_mm(p.AsDouble())
                if value > 0:
                    return value, p.Definition.Name
    return None, None


def port_section_mm(port, reference=None):
    if port.Shape != DB.ConnectorProfileType.Rectangular:
        return None
    if reference is None:
        return feet_to_mm(port.Width), feet_to_mm(port.Height)
    axis = reference.CoordinateSystem.BasisX.Normalize()
    frame = port.CoordinateSystem
    if abs(axis.DotProduct(frame.BasisX.Normalize())) > 0.999:
        return feet_to_mm(port.Width), feet_to_mm(port.Height)
    if abs(axis.DotProduct(frame.BasisY.Normalize())) > 0.999:
        return feet_to_mm(port.Height), feet_to_mm(port.Width)
    return None


def axial_length_mm(ports):
    if len(ports) != 2:
        return None
    direction = ports[0].CoordinateSystem.BasisZ.Normalize()
    value = abs((ports[1].Origin-ports[0].Origin).DotProduct(direction))
    return feet_to_mm(value) if value > mm_to_feet(0.01) else None


def workbook_formula_inputs(element):
    """Classify only workbook-supported parts and expose every required input."""
    category = element.Category.Id.Value if element.Category else None
    duct = DB.ElementId(DB.BuiltInCategory.OST_DuctCurves).Value
    fitting = DB.ElementId(DB.BuiltInCategory.OST_DuctFitting).Value
    accessory = DB.ElementId(DB.BuiltInCategory.OST_DuctAccessory).Value
    if category == duct:
        loc = element.Location
        if not isinstance(loc, DB.LocationCurve) or not isinstance(loc.Curve, DB.Line):
            return None
        d, w, h = dimensions(element)
        length = feet_to_mm(curve_length(element))
        if length <= 0:
            return None
        if d > 0:
            return 'straight_round', dict(D=feet_to_mm(d), L=length), ''
        if w > 0 and h > 0:
            return 'straight_rect', dict(W=feet_to_mm(w), H=feet_to_mm(h), L=length), ''
        return None
    if category not in (fitting, accessory):
        return None
    ports = [c for c in connectors(element) if c.ConnectorType == DB.ConnectorType.End]
    label = fitting_label(element)
    model = getattr(element, 'MEPModel', None)
    part = getattr(model, 'PartType', None)
    part = part.ToString() if part is not None else ''
    rect = [c for c in ports if c.Shape == DB.ConnectorProfileType.Rectangular]
    round_ports = [c for c in ports if c.Shape == DB.ConnectorProfileType.Round]
    if category == fitting and part == 'Elbow':
        data, reason = rectangular_elbow_inputs(element)
        if data is None:
            if reason:
                raise ValueError(reason)
            return None
        values = dict(W=data['elbow_w'], H=data['elbow_h'], R=data['elbow_r'], M=data['elbow_angle'])
        if any(text in label for text in ('square', 'mitered', 'mitred', 'co vuong')):
            if abs(values['M']-90) > 0.1:
                raise ValueError(u'Co vuông ngoài góc 90° chưa có công thức trong file mẫu.')
            radius, source = named_length_mm(element, ('R', 'Throat Length', 'Inner Radius', 'Canh vuong nho'))
            values['R'] = radius if radius is not None else 100.0
            return 'square_elbow', values, u'R: ' + (source or u'100 mm theo mẫu P14')
        return 'elbow', values, u'R=W/2; M lấy từ hướng cổng'
    if category == fitting and part == 'Cap' and len(ports) == 1 and len(rect) == 1:
        w, h = port_section_mm(rect[0])
        return 'cap', dict(W=w, H=h), ''
    if category == fitting and part == 'Transition' and len(ports) == 2:
        length = axial_length_mm(ports)
        if not length:
            length, unused = named_length_mm(element, ('L', 'Length', 'Fitting Length', 'Computed Length'))
        if not length:
            raise ValueError(u'Thiếu chiều dài L của giảm.')
        if len(rect) == 2:
            a, b = sorted(rect, key=lambda c: c.Width*c.Height, reverse=True)
            wh, wh2 = port_section_mm(a), port_section_mm(b, a)
            if wh2 is None:
                raise ValueError(u'Giảm có tiết diện xoắn, chưa áp dụng công thức mẫu.')
            return 'transition', dict(W=wh[0], H=wh[1], W2=wh2[0], H2=wh2[1], L=length), ''
        if len(rect) == 1 and len(round_ports) == 1:
            w, h = port_section_mm(rect[0])
            return 'rect_round', dict(W=w, H=h, D=feet_to_mm(round_ports[0].Radius*2), L=length), ''
        return None
    shoe = part in ('TapPerpendicular', 'TapAdjustable', 'SpudPerpendicular', 'SpudAdjustable') or any(
        text in label for text in ('got giay', 'chan re', 'shoe'))
    if category == fitting and shoe and len(rect) == 2 and len(ports) == 2:
        w, sw = named_length_mm(element, ('Duct Width 1', 'Fitting Width 1', 'w1', 'W'))
        h, sh = named_length_mm(element, ('Duct Height 1', 'Fitting Height 1', 'h1', 'Duct Height', 'H'))
        w2, sw2 = named_length_mm(element, ('Duct Width 2', 'Fitting Width 2', 'w2'))
        h2, sh2 = named_length_mm(element, ('Duct Height 2', 'Fitting Height 2', 'h2'))
        length, sl = named_length_mm(element, ('Takeoff Length', 'Shoe Length', 'L', 'Fitting Length', 'Length'))
        neck_w, neck_h = port_section_mm(rect[0])
        w2, h2, h = w2 or neck_w, h2 or neck_h, h or neck_h
        if not w or not length:
            raise ValueError(u'Gót giày thiếu W chân hoặc L; cần tham số w1/Duct Width 1 và Takeoff Length/L.')
        if w < w2:
            raise ValueError(u'W chân gót giày nhỏ hơn W cổ; công thức P12 không dùng được.')
        return 'shoe', dict(W=w, H=h, W2=w2, H2=h2, L=length), u'W chân: {}; L: {}'.format(sw, sl)
    if category == accessory and len(rect) == 2 and len(ports) == 2:
        fire = re.search(r'\b(?:mfd|fd|msd)\b', label) or any(
            text in label for text in ('fire damper', 'smoke damper', 'chan lua', 'chong chay', 'ngan chay'))
        normal = re.search(r'\b(?:nrd|vcd|md)\b', label) or 'damper' in label or 'van gio' in label
        if fire or normal:
            w, h = port_section_mm(rect[0])
            length = axial_length_mm(ports)
            if not length:
                length, unused = named_length_mm(element, ('Damper Length', 'L', 'Length', 'Fitting Length'))
            if not length:
                raise ValueError(u'Van gió thiếu chiều dài L.')
            return 'fire_damper' if fire else 'damper', dict(W=w, H=h, L=length), ''
    return None


def insulation_quantities(doc, element, options=None, details=None):
    options = options or DEFAULTS
    details = details if details is not None else {}
    area, volume, thickness = 0.0, 0.0, 0.0
    approximate, missing = False, False
    layers, volume_estimated = 0, False
    insulation_ids = DB.InsulationLiningBase.GetInsulationIds(doc, element.Id)
    for eid in insulation_ids:
        layer = doc.GetElement(eid)
        if not isinstance(layer, DB.InsulationLiningBase):
            continue
        t = layer.Thickness
        if t <= 0:
            continue
        layers += 1
        thickness = max(thickness, feet_to_mm(t))
        try:
            v, unused_area = solid_quantities(layer)
        except Exception as ex:
            v = 0.0
            logger.warning('Takeoff insulation geometry id={}: {}'.format(layer.Id.Value, ex))
        a = 0.0
        if isinstance(element, DB.MEPCurve):
            length = curve_length(element)
            d, w, h = dimensions(element)
            d = number(element, 'RBS_PIPE_OUTER_DIAMETER') or d
            if d > 0:
                a = math.pi * (d + 2*t) * length
                if v <= 0:
                    v = math.pi * ((d/2+t)**2 - (d/2)**2) * length
                    approximate = True
                    volume_estimated = True
            elif w > 0 and h > 0:
                a = 2 * (w + h + 4*t) * length
                if v <= 0:
                    v = ((w+2*t)*(h+2*t) - w*h) * length
                    approximate = True
                    volume_estimated = True
        if a <= 0 and v > 0:
            a = v / t
            approximate = True
        if v <= 0:
            missing = True
        area += square_feet_to_square_meters(a)
        volume += cubic_feet_to_cubic_meters(v)
    if layers:
        details['ins_method'] = u'Giải tích / thể tích ÷ bề dày'
    category = element.Category.Id.Value if element.Category else None
    straight_category = DB.ElementId(DB.BuiltInCategory.OST_DuctCurves).Value
    enabled = options.get('straight_formula', True) if category == straight_category else options.get('fitting_formula', True)
    if layers and enabled:
        try:
            candidate = workbook_formula_inputs(element)
            if candidate is not None:
                recipe, values, input_note = candidate
                style = joint_style_of(element, options)
                c_cleat = style == 'C'
                values['Q'] = insulation_formulas.RECIPES[recipe][4]
                area, lap, used_q = insulation_formulas.evaluate(recipe, values, c_cleat)
                approximate = volume_estimated
                values['Q'] = used_q
                title, cell = insulation_formulas.RECIPES[recipe][:2]
                details.update(ins_method=title, formula_key=recipe, formula_values=values,
                               formula_joint=style, formula_source=insulation_formulas.SOURCE_BOOK + ' / ' + cell,
                               formula_lap=lap, formula_applied=True)
                details['note'] = u'Công thức ô {} của file mẫu; K=1 cho mỗi phụ kiện. {}.'.format(cell, input_note)
                if recipe.startswith('straight_'):
                    details.update(straight_applied=True, duct_w=values.get('W', ''), duct_h=values.get('H', ''),
                                   duct_length=values['L']/1000.0, duct_q=used_q if used_q is not None else '',
                                   duct_lap_area=lap, duct_c_cleat=int(c_cleat))
                    details['note'] = u'Công thức ô {}; 1 đốt = 1Q, K là chiều dài m.'.format(cell)
                else:
                    details['fitting_applied'] = True
                if recipe in ('elbow', 'square_elbow'):
                    details.update(applied=True, elbow_w=values['W'], elbow_h=values['H'],
                                   elbow_r=values['R'], elbow_angle=values.get('M', 90),
                                   elbow_q=used_q if used_q is not None else '')
                if recipe in ('transition', 'shoe'):
                    details['note'] += u' Dùng đúng vị trí ngoặc của ô tính, không thay bằng phần diễn giải Q.'
                if c_cleat:
                    details['note'] += u' Nẹp C: bỏ phần Q/bọc mí.'
                elif used_q is not None:
                    details['note'] += u' Nẹp {}: Q={:g}.'.format(style, used_q)
                if layers > 1:
                    details['note'] += u' Nhiều lớp insulation: diện tích công thức tính một lần/host.'
        except Exception as ex:
            # Keep the already computed geometry/Vt area; missing dimensions are not zero quantities.
            details.update(fallback=True, note=u'Chưa áp dụng được công thức file mẫu: {}. Dùng hình học/Vt.'.format(ex))
            logger.warning('Takeoff workbook formula id={}: {}'.format(element.Id.Value, ex))
    return thickness, area, volume, approximate, missing


def focus_elements_in_plan(doc, uidoc, element_ids):
    """Select a report row and zoom its visible members on a suitable plan.

    Called from an ExternalEvent while the result window remains modeless/open.
    Prefer the current plan; otherwise prefer the first member's reference level
    and an already-open plan. Never change model visibility/view range to find it.
    """
    ids, seen = List[DB.ElementId](), set()
    for value in element_ids:
        eid = value if isinstance(value, DB.ElementId) else DB.ElementId(Int64(value))
        if eid.Value not in seen and doc.GetElement(eid) is not None:
            seen.add(eid.Value)
            ids.Add(eid)
    if not ids.Count:
        raise ValueError(u'Các phần tử của dòng này không còn trong model.')
    uidoc.Selection.SetElementIds(ids)
    target_filter = DB.ElementIdSetFilter(ids)
    plan_types = (DB.ViewType.FloorPlan, DB.ViewType.EngineeringPlan, DB.ViewType.CeilingPlan)

    def visible_in(view):
        if view is None or view.IsTemplate or view.ViewType not in plan_types:
            return None
        try:
            if not DB.FilteredElementCollector.IsViewValidForElementIteration(doc, view.Id):
                return None
            found = DB.FilteredElementCollector(doc, view.Id).WherePasses(target_filter).ToElementIds()
            return found if found.Count else None
        except Exception as ex:
            logger.debug('Takeoff focus view {}: {}'.format(view.Id.Value, ex))
            return None

    current = uidoc.ActiveView
    target, visible = current, visible_in(current)
    if visible is None:
        levels = sorted(DB.FilteredElementCollector(doc).OfClass(DB.Level), key=level_elevation)
        primary = level_index(levels, doc.GetElement(ids[0]), False)
        level_id = levels[primary].Id.Value if primary >= 0 else None
        opened = set(v.ViewId.Value for v in uidoc.GetOpenUIViews())
        plans = [v for v in DB.FilteredElementCollector(doc).OfClass(DB.ViewPlan)
                 if not v.IsTemplate and v.ViewType in plan_types and v.Id != current.Id
                 and ((v.GenLevel and v.GenLevel.Id.Value == level_id) or v.Id.Value in opened)]
        plans.sort(key=lambda v: (
            0 if v.GenLevel and v.GenLevel.Id.Value == level_id else 1,
            0 if v.Id.Value in opened else 1,
            0 if v.ViewType in (DB.ViewType.FloorPlan, DB.ViewType.EngineeringPlan) else 1,
            element_name(v)))
        for view in plans:
            found = visible_in(view)
            if found is not None:
                target, visible = view, found
                break
    if visible is None:
        raise ValueError(u'Đã chọn phần tử nhưng không tìm thấy mặt bằng đang hiển thị chúng. '
                         u'Hãy kiểm tra tầng, bộ lọc ẩn và View Range của mặt bằng.')
    if target.Id != current.Id:
        uidoc.ActiveView = target
    # Zoom the plan directly; ShowElements can open Revit's Find View dialog.
    viewport = next((v for v in uidoc.GetOpenUIViews() if v.ViewId == target.Id), None)
    if viewport is None:
        raise ValueError(u'Chưa mở được khung nhìn mặt bằng để zoom. Hãy bấm Show vị trí lại.')
    right, up, origin = target.RightDirection.Normalize(), target.UpDirection.Normalize(), target.Origin
    projected = []
    for eid in visible:
        element = doc.GetElement(eid)
        box = element.get_BoundingBox(target) or element.get_BoundingBox(None)
        if box is None:
            continue
        for x in (box.Min.X, box.Max.X):
            for y in (box.Min.Y, box.Max.Y):
                for z in (box.Min.Z, box.Max.Z):
                    delta = box.Transform.OfPoint(DB.XYZ(x, y, z)) - origin
                    projected.append((delta.DotProduct(right), delta.DotProduct(up)))
    if not projected:
        raise ValueError(u'Không đọc được vùng bao của các phần tử đã chọn để zoom.')
    xmin, xmax = min(p[0] for p in projected), max(p[0] for p in projected)
    ymin, ymax = min(p[1] for p in projected), max(p[1] for p in projected)
    padx, pady = max((xmax-xmin)*0.15, mm_to_feet(300)), max((ymax-ymin)*0.15, mm_to_feet(300))
    corner1 = origin + right.Multiply(xmin-padx) + up.Multiply(ymin-pady)
    corner2 = origin + right.Multiply(xmax+padx) + up.Multiply(ymax+pady)
    viewport.ZoomAndCenterRectangle(corner1, corner2)
    # Changing ActiveView can clear selection; apply the complete set afterwards.
    uidoc.Selection.SetElementIds(ids)
    uidoc.RefreshActiveView()
    return dict(view_id=target.Id.Value, view_name=element_name(target),
                selected_count=ids.Count, zoomed_count=visible.Count)


class CategoryFilter(UI.Selection.ISelectionFilter):
    def __init__(self, ids):
        self.ids = set(ids)

    def AllowElement(self, element):
        return element.Category is not None and element.Category.Id.Value in self.ids

    def AllowReference(self, reference, position):
        return False


def collect(doc, uidoc, levels, boxes, options, preselected):
    cats = List[DB.BuiltInCategory]()
    mapping = {}
    for order, (name, discipline, label) in enumerate(CATEGORY_SPECS):
        if options[discipline]:
            cat = getattr(DB.BuiltInCategory, name)
            cats.Add(cat)
            mapping[DB.ElementId(cat).Value] = (name, label, order)
    if not cats.Count:
        raise ValueError(u'Chọn ít nhất một bộ môn.')
    scope = options['scope']
    if scope == 1:
        selection_filter = CategoryFilter(mapping.keys())
        if preselected:
            elements = [doc.GetElement(eid) for eid in preselected]
            elements = [e for e in elements if e and selection_filter.AllowElement(e)]
            description = u'Vùng chọn sẵn'
        else:
            elements = list(uidoc.Selection.PickElementsByRectangle(
                selection_filter, u'Quét vùng cần bóc khối lượng; ESC để hủy'))
            description = u'Quét chọn trên màn hình'
    else:
        elements = list(DB.FilteredElementCollector(doc).WherePasses(
            DB.ElementMulticategoryFilter(cats)).WhereElementIsNotElementType())
        if scope == 0:
            selected = set(options.get('levels', []))
            if selected:
                kept = []
                for e in elements:
                    index = level_index(levels, e, options['real_level'])
                    if index >= 0 and text_type(levels[index].Id.Value) in selected:
                        kept.append(e)
                elements = kept
            description = u'Tầng: ' + (', '.join(element_name(l) for l in levels
                if text_type(l.Id.Value) in selected) if selected else u'Tất cả')
        else:
            box = next((b for b in boxes if text_type(b.Id.Value) == options['scope_box']), None)
            if box is None:
                raise ValueError(u'Chọn một Scope Box hợp lệ.')
            bb = box.get_BoundingBox(None)
            if bb is None:
                raise ValueError(u'Không đọc được BoundingBox của Scope Box.')
            inverse = bb.Transform.Inverse
            tolerance = mm_to_feet(10)
            kept = []
            for e in elements:
                point = center_of(e)
                if point is None:
                    continue
                point = inverse.OfPoint(point)
                if all(getattr(bb.Min, axis)-tolerance <= getattr(point, axis) <=
                       getattr(bb.Max, axis)+tolerance for axis in ('X', 'Y', 'Z')):
                    kept.append(e)
            elements = kept
            description = u'Scope Box (tâm BoundingBox): ' + element_name(box)
    return elements, mapping, description


def measure(doc, elements, levels, options, mapping, progress=None):
    rows, warnings = [], []
    counts = dict(no_system=0, no_level=0, ins_approx=0, ins_missing=0,
                  ins_elbow_formula=0, ins_elbow_fallback=0,
                  ins_straight_formula=0, ins_straight_c=0, ins_straight_fallback=0, ins_other_fittings=0,
                  metal_approx=0, metal_missing=0, missing_length=0, failed=0, quantity_errors=0)
    for index, element in enumerate(elements):
        if progress:
            if progress.cancelled:
                return None, []
            progress.update_progress(index + 1, len(elements))
        try:
            spec = mapping[element.Category.Id.Value]
            etype = doc.GetElement(element.GetTypeId())
            type_name = element_name(etype)
            family = getattr(etype, 'FamilyName', '') or '' if etype else ''
            system = system_of(element, options['system_mode'])
            if not key_match(system + ' ' + family + ' ' + type_name, options['keywords']):
                continue
            idx = level_index(levels, element, options['real_level'])
            row = dict(id=element.Id.Value, system=system,
                       level=element_name(levels[idx]) if idx >= 0 else NO_LEVEL,
                       level_order=idx if idx >= 0 else 9999,
                       kind=spec[1], kind_order=spec[2], family=family,
                       type=type_name, size=size_of(element, type_name),
                       length=0.0, metal=0.0, thickness=0.0,
                       ins_area=0.0, note='')
            row.update((key, '') for key in INSULATION_FIELDS)
            notes = []
            if isinstance(element, DB.MEPCurve):
                row['length'] = feet_to_meters(curve_length(element))
                if row['length'] <= 0:
                    counts['missing_length'] += 1
                    notes.append(u'Không đọc được chiều dài')
            if options['metal']:
                try:
                    area, approximate = duct_area(element, spec[0])
                    row['metal'] = square_feet_to_square_meters(area)
                    if approximate:
                        counts['metal_approx'] += 1
                        notes.append(u'Tôn: diện tích Solid trừ miệng nối (ước tính)')
                    if spec[0] in ('OST_DuctCurves', 'OST_FlexDuctCurves',
                                   'OST_DuctFitting', 'OST_DuctAccessory') and area <= 0:
                        counts['metal_missing'] += 1
                        notes.append(u'Không đọc được diện tích tôn')
                except Exception as ex:
                    counts['quantity_errors'] += 1
                    notes.append(u'Không đọc được diện tích tôn')
                    logger.warning('Takeoff metal id={}: {}'.format(row['id'], ex))
            if options['insulation'] and spec[0] in (
                    'OST_PipeCurves', 'OST_FlexPipeCurves', 'OST_PipeFitting',
                    'OST_PipeAccessory', 'OST_DuctCurves', 'OST_FlexDuctCurves',
                    'OST_DuctFitting', 'OST_DuctAccessory'):
                try:
                    detail = {}
                    t, a, v, approximate, missing = insulation_quantities(doc, element, options, detail)
                    row.update(thickness=round(t, 3), ins_area=a)
                    row.update((key, detail.get(key, '')) for key in INSULATION_FIELDS)
                    if detail.get('note'):
                        notes.append(detail['note'])
                    counts['ins_elbow_formula'] += int(bool(detail.get('applied')))
                    counts['ins_elbow_fallback'] += int(bool(detail.get('fallback')))
                    counts['ins_other_fittings'] += int(bool(detail.get('fitting_applied')) and not bool(detail.get('applied')))
                    counts['ins_straight_formula'] += int(bool(detail.get('straight_applied')))
                    counts['ins_straight_c'] += int(bool(detail.get('duct_c_cleat')))
                    counts['ins_straight_fallback'] += int(bool(detail.get('straight_fallback')))
                    if approximate:
                        counts['ins_approx'] += 1
                        notes.append(u'Cách nhiệt có số tính xấp xỉ/giải tích')
                    if missing and t > 0 and a <= 0:
                        counts['ins_missing'] += 1
                        notes.append(u'Không tính được diện tích cách nhiệt từ dữ liệu lớp insulation')
                except Exception as ex:
                    counts['quantity_errors'] += 1
                    notes.append(u'Không đọc được cách nhiệt')
                    logger.warning('Takeoff insulation id={}: {}'.format(row['id'], ex))
            row['note'] = '; '.join(notes)
            counts['no_system'] += int(system == NO_SYSTEM)
            counts['no_level'] += int(idx < 0)
            rows.append(row)
        except Exception:
            counts['failed'] += 1
            logger.exception('Takeoff: cannot read element {}'.format(element.Id.Value))
    messages = [
        ('no_system', u'{} phần tử chưa gán hệ.'),
        ('no_level', u'{} phần tử không xác định được tầng.'),
        ('ins_approx', u'{} phần tử có cách nhiệt tính giải tích hoặc diện tích mặt giữa V/t.'),
        ('ins_elbow_formula', u'{} co tính theo công thức ô P13/P14; thông số ở sheet Chi tiết.'),
        ('ins_other_fittings', u'{} phụ kiện/van áp dụng công thức bổ sung từ file Excel mẫu.'),
        ('ins_elbow_fallback', u'{} phần tử thiếu thông số hoặc ngoài miền công thức, dùng hình học/Vt; xem sheet Chi tiết.'),
        ('ins_straight_formula', u'{} đốt ống thẳng tính theo công thức file mẫu; 1 đốt = 1Q, nẹp C không dùng Q.'),
        ('ins_straight_c', u'{} đốt ống nẹp C không cộng phần bọc mí.'),
        ('ins_straight_fallback', u'{} đốt không đọc được thông số công thức mới, dùng cách tính cũ; xem sheet Chi tiết.'),
        ('ins_missing', u'{} phần tử chưa tính được diện tích cách nhiệt; xem sheet Chi tiết.'),
        ('metal_approx', u'{} phụ kiện có diện tích tôn ước tính từ Solid trừ miệng nối.'),
        ('metal_missing', u'{} phần tử thiếu diện tích tôn; xem sheet Chi tiết.'),
        ('missing_length', u'{} đoạn tuyến chưa đọc được chiều dài.'),
        ('quantity_errors', u'{} lượt đọc tôn/cách nhiệt bị lỗi; xem Output và sheet Chi tiết.'),
        ('failed', u'{} phần tử không đọc được, đã bỏ qua; xem Output.')]
    for key, message in messages:
        if counts[key]:
            warnings.append(message.format(counts[key]))
    if counts['ins_straight_c'] and options.get('straight_c_cleat', False):
        warnings.insert(0, u'ĐANG ÁP DỤNG NẸP C TOÀN BỘ PHẠM VI: bỏ bọc mí cho {} đốt; m² cách nhiệt có thể bằng m² tôn. Đây là lựa chọn riêng của lần bóc này.'.format(counts['ins_straight_c']))
    return sorted(rows, key=row_sort), warnings


def size_sort(value):
    match = re.search(r'\d+(?:[.,]\d+)?', value or '')
    return float(match.group().replace(',', '.')) if match else float('inf')


def row_sort(row):
    return (norm(row['system']), row['level_order'], row['kind_order'],
            size_sort(row['size']), norm(row['size']), norm(row['family']),
            norm(row['type']), row['thickness'])


def totals(rows):
    result = dict(count=len(rows))
    result.update((key, sum(r[key] for r in rows)) for key in METRICS)
    return result


def straight_totals(rows):
    return [sum(r.get('duct_q') or 0 for r in rows),
            sum(r.get('duct_lap_area') or 0.0 for r in rows)]


def leaf_key(row):
    return (row['size'], row['family'], row['type'], row['thickness'])


class TakeoffNode(object):
    def __init__(self, key, label, depth):
        self.key, self.label, self.depth = key, label, depth
        self.children, self.ids = [], []
        self.open = depth < 2
        self.values = dict((key, 0.0) for key in METRICS)
        self.count = 0
        self.thickness = set()

    def add(self, row):
        self.ids.append(row['id'])
        self.count += 1
        self.thickness.add(row['thickness'])
        for metric in METRICS:
            self.values[metric] += row[metric]


def build_tree(rows):
    roots, lookup = [], {}
    for row in sorted(rows, key=row_sort):
        label = row['size'] + ' | ' + row['family'] + ' : ' + row['type']
        if row['thickness']:
            label += u' | cách nhiệt {:g} mm'.format(row['thickness'])
        keys = (row['system'], row['level'], row['kind'], leaf_key(row))
        labels = (row['system'], row['level'], row['kind'], label)
        parent = None
        for depth in range(4):
            path = keys[:depth + 1]
            node = lookup.get(path)
            if node is None:
                node = TakeoffNode(path, labels[depth], depth)
                lookup[path] = node
                (roots if parent is None else parent.children).append(node)
            node.add(row)
            parent = node
    return roots


def flatten(nodes, all_nodes=False):
    result = []
    for node in nodes:
        result.append(node)
        if node.open or all_nodes:
            result.extend(flatten(node.children, all_nodes))
    return result


class ExcelFormula(object):
    def __init__(self, formula, cached):
        self.formula, self.cached = formula.lstrip('='), float(cached)


def report_sheets(rows, options, scope, warnings, model_title):
    ordered = sorted(rows, key=row_sort)
    positions = dict((r['id'], i+2) for i, r in enumerate(ordered))
    detail = [[u'ElementId', u'Hệ thống', u'Tầng', u'Loại', 'Family', 'Type',
               'Size', u'Dài (m)', u'Tôn (m²)', u'Cách nhiệt dày (mm)', u'Cách nhiệt (m²)', u'Ghi chú',
               u'Cách tính', u'Kiểu nẹp', 'W (mm)', 'H (mm)', "W' (mm)", "H' (mm)",
               'L (mm)', 'D (mm)', 'R (mm)', u'M (độ)', 'Q', u'Bọc mí (m²)', u'Ô công thức nguồn']]
    for index, r in enumerate(ordered, 2):
        recipe, values = r.get('formula_key'), r.get('formula_values')
        area, lap = r['ins_area'], ''
        params = ['']*9
        if recipe and isinstance(values, dict):
            references = dict((key, column_name(col)+str(index)) for key, col in zip(FORMULA_PARAMETERS, range(15,24)))
            is_c = r.get('formula_joint') == 'C'
            area = ExcelFormula(insulation_formulas.excel_expression(recipe, references, is_c), r['ins_area'])
            params = [values.get(key) if values.get(key) is not None else '' for key in FORMULA_PARAMETERS]
            if recipe.startswith('straight_'):
                params[4] = ExcelFormula('H{}*1000'.format(index), values['L'])
            full = insulation_formulas.excel_expression(recipe, references, is_c)
            body = insulation_formulas.excel_expression(recipe, references, True)
            lap = ExcelFormula('({})-({})'.format(full, body), r.get('formula_lap', 0))
        detail.append([text_type(r['id'])] + [r[k] for k in (
            'system','level','kind','family','type','size','length','metal','thickness')] +
            [area, r['note'], r.get('ins_method',''), r.get('formula_joint','')] + params +
            [lap, r.get('formula_source','')])

    def aggregate(members, col, cached):
        indices = sorted(positions[r['id']] for r in members)
        if not indices:
            return 0
        blocks, start, previous = [], indices[0], indices[0]
        for value in indices[1:]:
            if value == previous+1:
                previous = value
            else:
                blocks.append((start,previous));start=previous=value
        blocks.append((start,previous))
        refs = ["'Chi tiết'!{0}{1}".format(col,start) +
                (':{0}{1}'.format(col,end) if end!=start else '') for start,end in blocks]
        return ExcelFormula('SUM('+','.join(refs)+')', cached)

    def rollup(members):
        t=totals(members)
        qvals=[r.get('formula_values',{}).get('Q') for r in members if isinstance(r.get('formula_values'),dict)]
        used=[v for v in qvals if v is not None]
        qsum=sum(used) if used else None
        lap=sum(r.get('formula_lap') or 0.0 for r in members)
        return [t['length'],t['metal'],aggregate(members,'K',t['ins_area']),
                aggregate(members,'W',qsum) if qsum is not None else '',aggregate(members,'X',lap)]

    header=[u'Hệ thống',u'Tầng',u'Loại cấu kiện','Size','Family','Type',u'Cách nhiệt dày (mm)',
            u'Số lượng tổng',u'Dài (m)',u'Tôn (m²)',u'Cách nhiệt (m²)',u'Q tổng',u'Bọc mí (m²)']
    groups={}
    for r in ordered:
        groups.setdefault((r['system'],r['level'],r['kind'])+leaf_key(r),[]).append(r)
    summary=[header]
    for group in sorted(groups.values(),key=lambda g:row_sort(g[0])):
        r=group[0]
        summary.append([r['system'],r['level'],r['kind'],r['size'],r['family'],r['type'],r['thickness'],len(group)]+rollup(group))
    summary.append([u'TỔNG','','','','','','',len(rows)]+rollup(ordered))
    sheets=[(u'Tổng hợp',summary)]
    for field,title in (('system',u'Theo hệ'),('level',u'Theo tầng')):
        grouped={}
        for r in ordered:grouped.setdefault(r[field],[]).append(r)
        data=[[u'Hệ thống' if field=='system' else u'Tầng',u'Số lượng tổng',u'Dài (m)',u'Tôn (m²)',u'Cách nhiệt (m²)',u'Q tổng',u'Bọc mí (m²)']]
        keys=sorted(grouped,key=lambda v:norm(v) if field=='system' else grouped[v][0]['level_order'])
        for value in keys:data.append([value,len(grouped[value])]+rollup(grouped[value]))
        data.append([u'TỔNG',len(rows)]+rollup(ordered));sheets.append((title,data))
    notes=[[u'Thông tin',u'Nội dung'],[u'Công cụ',u'Pykhang - Bóc nhanh khối lượng'],['Model',model_title],
           [u'Thời điểm',datetime.datetime.now().isoformat(' ')],[u'Phạm vi',scope],
           [u'Nguồn công thức',insulation_formulas.SOURCE_BOOK+' / '+insulation_formulas.SOURCE_SHEET],
           [u'Ưu tiên nguồn',u'Dùng công thức thật trong ô P6:P16. Cột Q của file mẫu là diễn giải ngoài, R là cách nhiệt trong; không coi R là công thức nẹp C.'],
           [u'Kiểu nẹp',options.get('joint_style','auto')],
           [u'Quy ước Q',u'TDC/TDF/V: co Q=1, gót giày Q=0.5; mỗi đốt ống 1Q; các công thức còn lại theo ô nguồn. Nẹp C bỏ hạng tử Q. Bít đầu P9 không có Q.'],
           [u'Số lượng',u'Mỗi phụ kiện K=1; cộng kết quả từng instance, không nhân K hai lần. Q tổng là tổng Q các instance, không phải Q của một phụ kiện.'],
           [u'Kiểm tra công thức',u'Chi tiết chứa công thức Excel tham chiếu các cột kích thước. Các sheet tổng hợp cộng từ Chi tiết. Sửa kích thước hoặc Q trong Excel sẽ cập nhật các kết quả phụ thuộc.'],
           [u'Lưu ý P10 và P12',u'Vị trí ngoặc của ô tính khác phần diễn giải; giữ nguyên công thức ô. Không tự thay bằng công thức hình học khác.'],
           [u'Thông số thiếu',u'Phụ kiện chưa có trong mẫu hoặc thiếu kích thước giữ cách hình học/Vt và ghi lý do ở Chi tiết. Không coi lỗi đọc là khối lượng bằng 0.'],
           [u'Co',u'Co cong R=W/2; co vuông dùng tham số R/Throat Length/Inner Radius nếu có, thiếu thì R=100 mm theo mẫu P14. Co vuông ngoài 90 độ dùng hình học/Vt.'],
           [u'Nguồn chiều dài',u'L của giảm/van ưu tiên khoảng cách dọc trục hai cổng; chân rẽ cần W chân và Takeoff Length/L của Family. L ống thẳng liên kết Dài (m) nhân 1000.'],
           [u'Phạm vi',u'Chỉ host có insulation thật trong model hiện tại, không gồm Revit Link. Nhiều lớp insulation vẫn tính công thức một lần/host.'],
           [u'Chọn vị trí',u'Show vị trí dùng ExternalEvent; bảng modeless vẫn mở và giữ lựa chọn.']]
    for key,recipe in insulation_formulas.RECIPES.items():
        notes.append([recipe[0]+' / '+recipe[1],insulation_formulas.excel_expression(key,dict((v,v) for v in FORMULA_PARAMETERS))])
    notes.extend([[u'Cảnh báo',v] for v in warnings])
    sheets.extend([(u'Chi tiết',detail),(u'Ghi chú',notes)])
    return sheets


def xml_text(value):
    # XML 1.0 illegal control characters can occur in imported family parameters.
    value = re.sub(u'[\x00-\x08\x0B\x0C\x0E-\x1F\uFFFE\uFFFF]', '', text_type(value))
    return escape(value, {'"': '&quot;'})


def column_name(index):
    result = ''
    while index:
        index, remainder = divmod(index - 1, 26)
        result = chr(65 + remainder) + result
    return result


def write_xlsx(path, sheets):
    """Minimal typed OpenXML workbook. No Excel install or external DLL required."""
    ns = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
    rel = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
    package_rel = 'http://schemas.openxmlformats.org/package/2006/relationships'
    content_ns = 'http://schemas.openxmlformats.org/package/2006/content-types'
    declaration = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    for name, data in sheets:
        if len(data) > 1048576:
            raise ValueError(u'Sheet {} vượt giới hạn dòng Excel.'.format(name))
    folder = os.path.dirname(os.path.abspath(path))
    handle, temporary = tempfile.mkstemp(prefix='.pykhang-qto-', suffix='.xlsx', dir=folder)
    os.close(handle)
    try:
        with zipfile.ZipFile(temporary, 'w', zipfile.ZIP_DEFLATED) as book:
            def put(name, body):
                book.writestr(name, (declaration + body).encode('utf-8'))
            overrides = ''.join('<Override PartName="/xl/worksheets/sheet{}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'.format(i)
                                for i in range(1, len(sheets)+1))
            put('[Content_Types].xml', '<Types xmlns="{}"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>{}</Types>'.format(content_ns, overrides))
            put('_rels/.rels', '<Relationships xmlns="{}"><Relationship Id="rId1" Type="{}/officeDocument" Target="xl/workbook.xml"/></Relationships>'.format(package_rel, rel))
            sheet_refs = ''.join('<sheet name="{}" sheetId="{}" r:id="rId{}"/>'.format(xml_text(name), i, i)
                                 for i, (name, _) in enumerate(sheets, 1))
            put('xl/workbook.xml', '<workbook xmlns="{}" xmlns:r="{}"><sheets>{}</sheets><calcPr calcMode="auto" fullCalcOnLoad="1"/></workbook>'.format(ns, rel, sheet_refs))
            rels = ''.join('<Relationship Id="rId{}" Type="{}/worksheet" Target="worksheets/sheet{}.xml"/>'.format(i, rel, i)
                           for i in range(1, len(sheets)+1))
            put('xl/_rels/workbook.xml.rels', '<Relationships xmlns="{}">{}<Relationship Id="styles" Type="{}/styles" Target="styles.xml"/></Relationships>'.format(package_rel, rels, rel))
            put('xl/styles.xml', '<styleSheet xmlns="{}"><numFmts count="1"><numFmt numFmtId="164" formatCode="#,##0.###"/></numFmts><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><color rgb="FFFFFFFF"/><sz val="11"/><name val="Calibri"/></font></fonts><fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF2563EB"/><bgColor indexed="64"/></patternFill></fill></fills><borders count="1"><border/></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="4"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0" applyAlignment="1"><alignment wrapText="1"/></xf><xf numFmtId="164" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0" applyAlignment="1"><alignment wrapText="1" vertical="top"/></xf></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'.format(ns))
            for sheet_index, (name, data) in enumerate(sheets, 1):
                max_col = max(len(row) for row in data)
                body = []
                for row_index, row in enumerate(data, 1):
                    cells = []
                    for col, value in enumerate(row, 1):
                        address = column_name(col) + text_type(row_index)
                        if isinstance(value, ExcelFormula):
                            cells.append('<c r="{}" s="2"><f>{}</f><v>{}</v></c>'.format(address, xml_text(value.formula), repr(value.cached)))
                        elif isinstance(value, (int, float)) and not isinstance(value, bool):
                            if not math.isnan(float(value)) and not math.isinf(float(value)):
                                cells.append('<c r="{}" s="2"><v>{}</v></c>'.format(address, repr(value)))
                        else:
                            style = 1 if row_index == 1 else 3
                            cells.append('<c r="{}" s="{}" t="inlineStr"><is><t xml:space="preserve">{}</t></is></c>'.format(address, style, xml_text(value)))
                    height = ' ht="30" customHeight="1"' if row_index == 1 else (
                        ' ht="60" customHeight="1"' if name == u'Ghi chú' else '')
                    body.append('<row r="{}"{}>{}</row>'.format(row_index, height, ''.join(cells)))
                widths = ''.join('<col min="{0}" max="{0}" width="{1}" customWidth="1"/>'.format(
                    col, 90 if name == u'Ghi chú' and col == 2 else (
                        60 if name == u'Chi tiết' and col == 12 else (
                        34 if name == u'Chi tiết' and col == 13 else (32 if col <= 7 else 20))))
                    for col in range(1, max_col+1))
                last = column_name(max_col) + text_type(len(data))
                autofilter = '' if name == u'Ghi chú' else '<autoFilter ref="A1:{}"/>'.format(
                    column_name(max_col)+text_type(len(data)-(0 if name == u'Chi tiết' else 1)))
                put('xl/worksheets/sheet{}.xml'.format(sheet_index), '<worksheet xmlns="{}"><dimension ref="A1:{}"/><sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews><cols>{}</cols><sheetData>{}</sheetData>{}</worksheet>'.format(ns, last, widths, ''.join(body), autofilter))
        # Build completely before replacing any existing report.
        if os.path.exists(path):
            if hasattr(os, 'replace'):
                os.replace(temporary, path)
            else:
                from System.IO import File
                File.Replace(temporary, os.path.abspath(path), None)
        else:
            os.rename(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.remove(temporary)
