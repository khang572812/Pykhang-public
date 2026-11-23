# -*- coding: utf-8 -*-
"""Explicit REE V parameter contract. Section dimensions come from the matrix."""
from __future__ import unicode_literals
import re
import mep_quantity_setup

FAMILY_V = 'REE_Duct_Hanger_V_ThreadedRod'
HEIGHT = 'Chiều cao'
WIDTH = 'Chiều rộng'
THICKNESS = 'REE_Thickness'


def parameterize_family(family_doc):
    """Label only the two beam-profile thickness dimensions; keep defaults at 5 mm."""
    from pyrevit import revit, DB
    from unit_converter import mm_to_feet, feet_to_mm
    manager = family_doc.FamilyManager
    if any(p.Definition.Name == THICKNESS for p in manager.Parameters):
        return False
    dimensions = []
    for dimension in DB.FilteredElementCollector(family_doc).OfClass(DB.Dimension):
        try:
            if dimension.FamilyLabel is not None or abs(feet_to_mm(dimension.Value)-5) > 0.01:
                continue
            refs = list(dimension.References)
            if len(refs) == 2 and all(isinstance(family_doc.GetElement(r.ElementId), DB.CurveElement) for r in refs):
                dimensions.append(dimension)
        except Exception:
            continue
    if len(dimensions) != 2:
        raise ValueError('Không nhận diện duy nhất hai kích thước chiều dày của REE V; không chỉnh Family này.')
    with revit.TransactionGroup('REE V thickness parameter', doc=family_doc):
        with revit.Transaction('Bind beam thickness dimensions', doc=family_doc):
            parameter = manager.AddParameter(THICKNESS, DB.GroupTypeId.Geometry, DB.SpecTypeId.Length, True)
            original_type = manager.CurrentType
            for family_type in manager.Types:
                manager.CurrentType = family_type
                manager.Set(parameter, mm_to_feet(5))
            manager.CurrentType = original_type
            for dimension in dimensions:
                dimension.FamilyLabel = parameter
            family_doc.Regenerate()
    return True


def upgrade_loaded_family(doc):
    """Add the contract without replacing project type names or instance overrides."""
    from pyrevit import revit, DB
    symbols = [s for s in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol) if is_v(s)]
    if not symbols:
        return False
    if any(p.Definition.Name == THICKNESS for p in symbols[0].Family.Parameters):
        return False
    # New instance parameters are absent from Family.Parameters in projects;
    # existing instances provide a cheap check, otherwise inspect the definition.
    existing = next((e for e in DB.FilteredElementCollector(doc).OfClass(DB.FamilyInstance) if is_v(e.Symbol)), None)
    if existing is not None and existing.LookupParameter(THICKNESS) is not None:
        return False
    class PreserveOverrides(DB.IFamilyLoadOptions):
        def OnFamilyFound(self, familyInUse, overwriteParameterValues):
            overwriteParameterValues.Value = False
            return True

        def OnSharedFamilyFound(self, sharedFamily, familyInUse, source, overwriteParameterValues):
            return False
    family_doc = doc.EditFamily(symbols[0].Family)
    try:
        changed = parameterize_family(family_doc)
        if changed:
            with revit.TransactionGroup('[PYKHANG] Bổ sung chiều dày REE V', doc=doc):
                family_doc.LoadFamily(doc, PreserveOverrides())
        return changed
    finally:
        family_doc.Close(False)


def parse_angle(value):
    text = mep_quantity_setup._clean_str(value).replace(',', '.')
    match = re.match(r'^\s*[VvLl]?\s*(\d+(?:\.\d+)?)\s*[xX×*]\s*(\d+(?:\.\d+)?)\s*[xX×*]\s*(\d+(?:\.\d+)?)\s*$', text)
    if not match:
        raise ValueError('Thép V cần quy cách a×b×t, ví dụ 25×25×3 mm.')
    a, b, t = [float(v) for v in match.groups()]
    if not all(mep_quantity_setup._is_finite_number(n) for n in (a, b, t)) or min(a, b, t) <= 0 or t >= min(a, b):
        raise ValueError('Cạnh và chiều dày thép V không hợp lệ.')
    if abs(a-b) > 1e-6:
        raise ValueError('Family REE V hiện có hai cạnh bằng nhau; chọn Family phù hợp cho V lệch cạnh.')
    return a, b, t


def matrix_rule(config, width_mm):
    qs = config.get('quantity_setup', {})
    duct = qs.get('duct', {}) if isinstance(qs, dict) else {}
    reference, error = mep_quantity_setup.select_support_family(duct, width_mm)
    if error:
        raise ValueError(error)
    # Reuse the established exact-bound matcher rather than guessing a row by
    # Symbol UID: several width rows may deliberately share the same Symbol.
    for row in duct['support_bands']:
        _, error = mep_quantity_setup.select_support_family({'support_bands': [row]}, width_mm)
        if not error:
            a, b, thickness = parse_angle(row.get('steel_v_text'))
            rod = mep_quantity_setup._clean_num(row.get('rod_mm'))
            if isinstance(rod, bool) or not mep_quantity_setup._is_finite_number(rod) or rod <= 0:
                raise ValueError('Dải giá đỡ chưa cấu hình Ty Ø hợp lệ.')
            return dict(a_mm=a, b_mm=b, thickness_mm=thickness, rod_mm=rod,
                        reference=reference, band=row.get('source_label', ''))
    raise ValueError('Không tìm được dải quy cách REE V.')


def is_v(symbol):
    return symbol.Family.Name == FAMILY_V


def apply_dimensions(hanger, rule, span_ft):
    from pyrevit import DB
    from unit_converter import mm_to_feet
    for key, value in [('Length', span_ft), (HEIGHT, mm_to_feet(rule['b_mm'])), (THICKNESS, mm_to_feet(rule['thickness_mm'])),
                       ('M(ty)', mm_to_feet(rule['rod_mm']))]:
        parameter = hanger.LookupParameter(key)
        if parameter is None or parameter.IsReadOnly or parameter.StorageType != DB.StorageType.Double:
            raise ValueError('Family REE thiếu tham số Length/Chiều cao/M(ty) ghi được: {}'.format(key))
        units = DB.UnitUtils.GetValidUnits(parameter.Definition.GetDataType())
        if not any(u.Equals(DB.UnitTypeId.Millimeters) for u in units):
            raise ValueError('Tham số REE {} không phải kiểu chiều dài.'.format(key))
        parameter.Set(value)


def verify_geometry(hanger, direction, rule, span_ft):
    from pyrevit import DB
    from unit_converter import feet_to_mm
    def close(a, b):
        return abs(a-b) < 0.1
    for key, wanted in [(HEIGHT, rule['b_mm']), (WIDTH, rule['a_mm']), (THICKNESS, rule['thickness_mm']), ('M(ty)', rule['rod_mm'])]:
        p = hanger.LookupParameter(key)
        if p is None or not close(feet_to_mm(p.AsDouble()), wanted):
            raise ValueError('Tham số REE {} không đạt quy cách ma trận.'.format(key))
    if not close(feet_to_mm(hanger.LookupParameter('Length').AsDouble()), feet_to_mm(span_ft)):
        raise ValueError('Thanh REE không đạt chiều dài yêu cầu.')
    along = DB.XYZ(direction.X, direction.Y, 0).Normalize()
    across = DB.XYZ(-along.Y, along.X, 0)
    beams = []
    def read(items):
        for g in items:
            if isinstance(g, DB.GeometryInstance):
                read(g.GetInstanceGeometry())
            elif isinstance(g, DB.Solid) and g.Volume > 1e-12:
                points = [v for f in g.Faces for v in f.Triangulate().Vertices]
                if not points:
                    continue
                x = [p.DotProduct(across) for p in points]
                y = [p.DotProduct(along) for p in points]
                z = [p.Z for p in points]
                length = feet_to_mm(max(x)-min(x))
                if abs(length-feet_to_mm(span_ft)) < 0.5:
                    a, b = feet_to_mm(max(y)-min(y)), feet_to_mm(max(z)-min(z))
                    # Actual parallel faces measure thickness correctly even
                    # with bevels/holes; area-derived equivalent thickness does not.
                    z_planes, y_planes = [], []
                    for face in g.Faces:
                        if not isinstance(face, DB.PlanarFace):
                            continue
                        if abs(face.FaceNormal.Z) > 0.99999:
                            z_planes.append(round(feet_to_mm(face.Origin.Z), 4))
                        if abs(face.FaceNormal.DotProduct(along)) > 0.99999:
                            y_planes.append(round(feet_to_mm(face.Origin.DotProduct(along)), 4))
                    def gap(planes):
                        values = sorted(set(planes))
                        return min([v-u for u, v in zip(values, values[1:]) if v-u > 0.01] or [0])
                    th, tv = gap(z_planes), gap(y_planes)
                    beams.append(dict(a_mm=a, b_mm=b, thickness_mm=th, thickness_vertical_mm=tv,
                                      top_z_mm=feet_to_mm(max(z)), span_mm=length))
    read(hanger.get_Geometry(DB.Options()))
    matching = [v for v in beams if abs(v['a_mm']-rule['a_mm']) < 0.25 and
                abs(v['b_mm']-rule['b_mm']) < 0.25 and abs(v['thickness_mm']-rule['thickness_mm']) < 0.1
                and abs(v['thickness_vertical_mm']-rule['thickness_mm']) < 0.1]
    if not matching:
        raise ValueError('Hình học Family REE không đạt V{}×{}×{}; mặt cắt đo {}.'.format(
            rule['a_mm'], rule['b_mm'], rule['thickness_mm'], beams))
    return matching[0]


def repair_plan(doc, hanger, config, fit_insulation=True, clearance_mm=100, ducts=None):
    from pyrevit import DB
    from Autodesk.Revit.DB.Mechanical import Duct, DuctInsulation
    from unit_converter import feet_to_mm, mm_to_feet
    if not is_v(hanger.Symbol) or hanger.Pinned or hanger.GroupId != DB.ElementId.InvalidElementId:
        raise ValueError('Chỉ sửa REE V không khóa và không thuộc Group.')
    point = hanger.Location.Point
    matches = []
    candidates = ducts if ducts is not None else DB.FilteredElementCollector(doc).OfClass(Duct)
    for host in candidates:
        curve = host.Location.Curve
        if not isinstance(curve, DB.Line):
            continue
        direction = (curve.GetEndPoint(1)-curve.GetEndPoint(0)).Normalize()
        if abs(direction.Z) > 0.001:
            continue
        projection = curve.Project(point)
        if projection is None:
            continue
        q = projection.XYZPoint
        if abs(q.DistanceTo(curve.GetEndPoint(0))+q.DistanceTo(curve.GetEndPoint(1))-curve.Length) > mm_to_feet(0.1):
            continue
        if DB.XYZ(q.X, q.Y, point.Z).DistanceTo(point) > mm_to_feet(2):
            continue
        pw = host.get_Parameter(DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM)
        ph = host.get_Parameter(DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM)
        if pw is None or ph is None or not pw.HasValue or not ph.HasValue or pw.AsDouble() <= 0 or ph.AsDouble() <= 0:
            continue
        ids = DuctInsulation.GetInsulationIds(doc, host.Id)
        insulation = doc.GetElement(ids[0]).Thickness if ids else 0.0
        bottom = q.Z-ph.AsDouble()/2
        if min(abs(point.Z-bottom), abs(point.Z-(bottom-insulation))) > mm_to_feet(2):
            continue
        matches.append((host, direction, bottom, insulation, pw.AsDouble()))
    if len(matches) != 1:
        raise ValueError('Tìm thấy {} ống phù hợp dưới giá; cần đúng một ống để sửa an toàn.'.format(len(matches)))
    host, direction, bottom, insulation, width = matches[0]
    rule = matrix_rule(config, feet_to_mm(width))
    symbol = doc.GetElement(rule['reference']['symbol_unique_id'])
    if symbol is None or not is_v(symbol):
        raise ValueError('Dải chiều rộng này không chọn Family REE V.')
    t = insulation if fit_insulation else 0.0
    return dict(instance_id=hanger.Id.Value, host_id=host.Id.Value, symbol=symbol, rule=rule,
                direction=direction, span_ft=width+2*t+mm_to_feet(clearance_mm),
                target=DB.XYZ(point.X, point.Y, bottom-t))


def apply_repair(doc, plan):
    from pyrevit import DB
    from unit_converter import feet_to_mm
    hanger = doc.GetElement(DB.ElementId(plan['instance_id']))
    if hanger is None or hanger.Pinned or hanger.GroupId != DB.ElementId.InvalidElementId:
        raise ValueError('Giá đã thay đổi hoặc không chỉnh sửa được.')
    hanger.Symbol = plan['symbol']
    apply_dimensions(hanger, plan['rule'], plan['span_ft'])
    DB.ElementTransformUtils.MoveElement(doc, hanger.Id, plan['target']-hanger.Location.Point)
    doc.Regenerate()
    measured = verify_geometry(hanger, plan['direction'], plan['rule'], plan['span_ft'])
    if abs(measured['top_z_mm']-feet_to_mm(plan['target'].Z)) > 0.1:
        raise ValueError('Thanh V không tiếp xúc đúng đáy ngoài ống/cách nhiệt.')
    return measured
