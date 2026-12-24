# -*- coding: utf-8 -*-
"""Read what the project template has loaded, for mep_setup_checks.evaluate()."""
from __future__ import unicode_literals

from pyrevit import DB
from Autodesk.Revit.DB.Plumbing import PipeType

import duct_type_revit
from unit_converter import feet_to_mm


def _name(element):
    try:
        return DB.Element.Name.__get__(element)
    except Exception:
        return ""


def duct_fitting_labels(doc):
    """'Family : Type' of every loaded duct fitting symbol."""
    labels = []
    collector = (DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol)
                 .OfCategory(DB.BuiltInCategory.OST_DuctFitting))
    for symbol in collector:
        labels.append(u"{} : {}".format(symbol.Family.Name, _name(symbol)))
    return sorted(set(labels))


def pipe_type_sizes(doc, pipe_type):
    """Nominal DN (mm) allowed by the pipe type's routing segments; [] when none."""
    sizes = set()
    try:
        rpm = pipe_type.RoutingPreferenceManager
        group = DB.RoutingPreferenceRuleGroupType.Segments
        for index in range(rpm.GetNumberOfRules(group)):
            rule = rpm.GetRule(group, index)
            segment = doc.GetElement(rule.MEPPartId) if rule else None
            if isinstance(segment, DB.Segment):
                for size in segment.GetSizes():
                    dn = round(feet_to_mm(size.NominalDiameter), 1)
                    if dn > 0:
                        sizes.add(dn)
    except Exception:
        pass
    return sorted(sizes)


def system_types(doc, cls):
    rows = [{"system_type_unique_id": item.UniqueId, "system_type_name": _name(item)}
            for item in DB.FilteredElementCollector(doc).OfClass(cls)]
    return sorted(rows, key=lambda row: row["system_type_name"])


def duct_type_shapes(doc):
    """{duct type UniqueId: 'rect' | 'round' | 'oval'}."""
    shapes = {}
    for item in DB.FilteredElementCollector(doc).OfClass(DB.Mechanical.DuctType):
        try:
            shape = item.Shape
            shapes[item.UniqueId] = ("round" if shape == DB.ConnectorProfileType.Round else
                                     "oval" if shape == DB.ConnectorProfileType.Oval else "rect")
        except Exception:
            shapes[item.UniqueId] = "rect"
    return shapes


def support_symbol_ids(doc):
    """UniqueIds the duct support bands may point to: any loaded type; Support measures the Family itself."""
    return set(s.UniqueId for s in DB.FilteredElementCollector(doc).OfClass(DB.FamilySymbol))


def collect(doc, duct=True, water=True):
    """A command that builds only ducts or only pipes leaves the other half out."""
    from Autodesk.Revit.DB.Mechanical import MechanicalSystemType
    from Autodesk.Revit.DB.Plumbing import PipingSystemType
    result = {}
    if duct:
        result.update({
            "duct_types": duct_type_revit.catalog(doc),
            "duct_type_shapes": duct_type_shapes(doc),
            "duct_fittings": duct_fitting_labels(doc),
            "support_symbol_ids": support_symbol_ids(doc),
            "mechanical_system_types": system_types(doc, MechanicalSystemType),
        })
    if water:
        pipe_sizes = {}
        for pipe_type in DB.FilteredElementCollector(doc).OfClass(PipeType):
            pipe_sizes[_name(pipe_type)] = pipe_type_sizes(doc, pipe_type)
        result.update({
            "pipe_sizes": pipe_sizes,
            "piping_system_types": system_types(doc, PipingSystemType),
        })
    return result
