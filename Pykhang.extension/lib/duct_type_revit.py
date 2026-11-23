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


def connected_ducts(element):
    from conn_utils import get_connectors
    from Autodesk.Revit.DB.Mechanical import Duct
    result = {}
    for connector in get_connectors(element):
        for peer in connector.AllRefs:
            owner = peer.Owner
            if isinstance(owner, Duct):
                result[owner.Id.Value] = owner
    return list(result.values())
