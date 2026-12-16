# -*- coding: utf-8 -*-
"""Read-only Revit adapter for Duct Type selectors and insulation classification."""
from __future__ import unicode_literals
from pyrevit import DB
from Autodesk.Revit.DB.Mechanical import DuctType
from unit_converter import feet_to_mm
import duct_type_rules


def name_of(element):
    return DB.Element.Name.__get__(element)


def catalog(doc):
    result = []
    if doc is not None:
        for item in DB.FilteredElementCollector(doc).OfClass(DuctType):
            result.append(dict(duct_type_unique_id=item.UniqueId, duct_type_name=name_of(item)))
    return sorted(result, key=lambda row: row['duct_type_name'])


def context(doc, duct, specs):
    if not duct_type_rules.enabled(specs):
        return None
    item = doc.GetElement(duct.GetTypeId())
    size = 0.0
    for bip in (DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM, DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM,
                DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM):
        p = duct.get_Parameter(bip)
        if p and p.HasValue:
            size = max(size, feet_to_mm(p.AsDouble()))
    if item is None or size <= 0:
        raise ValueError('Không đọc được Duct Type/kích thước để tra điều kiện bọc.')
    return duct_type_rules.classify(specs, item.UniqueId, name_of(item), round(size, 6))


def system_names(doc, curve):
    """(System Type abbreviation, system name, System Type name) of a duct."""
    p_system = curve.get_Parameter(DB.BuiltInParameter.RBS_SYSTEM_NAME_PARAM)
    system_name = p_system.AsString() if p_system and p_system.HasValue else ''
    p_type = curve.get_Parameter(DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM)
    system_type = doc.GetElement(p_type.AsElementId()) if p_type and p_type.HasValue else None
    p_abbr = system_type.get_Parameter(DB.BuiltInParameter.RBS_SYSTEM_ABBREVIATION_PARAM) if system_type else None
    abbreviation = p_abbr.AsString() if p_abbr and p_abbr.HasValue else ''
    return abbreviation, system_name, name_of(system_type) if system_type else ''


def fire_ei(doc, curve, specs, context):
    """EI of a fire duct: the group's only level, else the fire wrapping rule of its System Type.

    The same answer Auto Insulation uses, so Split Duct and the order agree with the wrap.
    """
    if context is None or context['kind'] != 'fire':
        return ''
    if context['ei_override']:
        return context['ei_override']
    import duct_wrapping_rules
    rows = specs.get('wrapping_rules') if isinstance(specs.get('wrapping_rules'), list) else []
    abbreviation, system_name, type_name = system_names(doc, curve)
    rule = duct_wrapping_rules.resolve(rows, abbreviation, system_name, context, type_name)
    return rule['ei'] if rule else ''


def connected_ducts(element, max_depth=4):
    """Nearest ducts of a fitting. A fitting between other fittings (elbow → transition →
    duct) looks through them, level by level, and stops at the first level with ducts."""
    from conn_utils import get_connectors
    from Autodesk.Revit.DB.Mechanical import Duct
    seen = set([element.Id.Value])
    frontier = [element]
    for _depth in range(max_depth):
        result, next_frontier = {}, []
        for item in frontier:
            for connector in get_connectors(item):
                for peer in connector.AllRefs:
                    owner = peer.Owner
                    if owner.Id.Value in seen:
                        continue
                    if isinstance(owner, Duct):
                        result[owner.Id.Value] = owner
                    elif (isinstance(owner, DB.FamilyInstance) and owner.Category is not None and
                          owner.Category.Id.Value == int(DB.BuiltInCategory.OST_DuctFitting)):
                        seen.add(owner.Id.Value)
                        next_frontier.append(owner)
        if result:
            return list(result.values())
        frontier = next_frontier
        if not frontier:
            break
    return []
