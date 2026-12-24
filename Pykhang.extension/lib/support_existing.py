# -*- coding: utf-8 -*-
"""Hangers a run already has, found by where they stand, so Support never stacks a second one.

A hanger belongs to a run when it stands under the run's axis, at the height Support would put it, or
near it (older hangers sat on the axis, insulation may have changed since). Nothing is written on the
hangers, so those placed before this check, or by hand, count too. All values are mm unless noted.
"""
from __future__ import unicode_literals

import math

import support_distribution
from support_family_profile import RISER

NEAR_MM = 50.0  # two hangers closer than this along a run are stacked
CLICK_MM = 100.0  # picking a point this close to a hanger means that hanger
SIDE_MM = 50.0  # most a hanger may stand beside the axis of its own run
SURE_MM = 30.0  # height error of a hanger that surely belongs to the run
BELOW_MM = 120.0  # deepest an older hanger may hang under the run and still be considered
NAME_HINTS = ("hanger", "support")  # Families outside the project's list: respected, never deleted


def locate(p0, p1, point, half_w, half_h, bar_half, drop=None):
    """(distance along the run, height doubt, centred) of a hanger, or None when it is not on this run.

    ``drop``: how far below the axis Support puts this Family, None = at the underside. A doubt of 0 is sure.
    """
    d = [p1[k] - p0[k] for k in range(3)]
    r = [point[k] - p0[k] for k in range(3)]
    length = math.sqrt(sum(v * v for v in d))
    if length <= 0:
        return None
    side_limit = min(SIDE_MM, half_w)
    slope = d[2] / length
    if abs(slope) > RISER:
        s = sum(a * b for a, b in zip(r, d)) / length
        side = math.sqrt(max(0.0, sum(v * v for v in r) - s * s))
        return (s, 0.0, True) if -1.0 <= s <= length + 1.0 and side <= side_limit else None
    flat = math.hypot(d[0], d[1])
    s = (r[0] * d[0] + r[1] * d[1]) / flat / flat * length
    if not -1.0 <= s <= length + 1.0:
        return None
    side = abs(r[0] * d[1] - r[1] * d[0]) / flat
    centred = side <= side_limit
    if not centred and side + half_w > bar_half + 1.0:
        return None
    under = half_h / math.sqrt(1.0 - slope * slope)
    height = r[2] - s * slope  # above the axis
    if abs(height + (under if drop is None else drop)) <= SURE_MM:
        return s, 0.0, centred
    if -(under + BELOW_MM) <= height < under:
        return s, max(1.0, -under - height, height), centred
    return None


def missing_stations(length, offset, spacing, existing, near):
    """(stations still to place, widest gap left between hangers). Consistent length units.

    No hanger yet: the fixed layout. Otherwise only real holes are filled (from 1.5 steps on), so a hanger
    someone moved to dodge a clash does not get a neighbour.
    """
    fixed = support_distribution.fixed_stations(length, offset, spacing)
    if len(fixed) > 1 and fixed[-1] - fixed[-2] < near:
        fixed.pop()  # the last short step would put two hangers on top of each other
    if not existing:
        return fixed, 0.0
    if length <= 2 * offset:
        return [], 0.0
    marks = sorted(existing)
    added = []
    if marks[0] > offset + spacing / 2.0:
        added.append(offset)
    if marks[-1] < length - offset - spacing / 2.0:
        added.append(length - offset)
    marks = sorted(marks + added)
    widest = 0.0
    for a, b in zip(marks, marks[1:]):
        gap = b - a
        if gap > 1.5 * spacing:
            count = int(math.ceil(gap / spacing - 1e-6))
            added += [a + gap * k / count for k in range(1, count)]
        else:
            widest = max(widest, gap)
    return sorted(added), widest


def stacked(rows, near=NEAR_MM):
    """Ids of hangers standing on an older one. ``rows`` = [{"s", "id", "own"}]."""
    extra, last = [], None
    for row in sorted((row for row in rows if row["own"]), key=lambda row: (row["s"], row["id"])):
        if last is not None and row["s"] - last["s"] < near:
            extra.append(max(row["id"], last["id"]))
            last = row if row["id"] < last["id"] else last
        else:
            last = row
    return extra


# ------------------------------------------------------------------ Revit side

class Finder(object):
    """Existing hangers of a run. The callbacks come from the command:

    size_of(elem) -> (width, height) outside, with insulation; drop_of(elem, symbol) -> mm or None;
    is_single(family name) -> True for a Family that carries one run and may be replaced.
    """

    def __init__(self, doc, curve_types, size_of, drop_of, is_single, clearance_mm):
        self.doc = doc
        self.curve_types = curve_types
        self.size_of = size_of
        self.drop_of = drop_of
        self.is_single = is_single
        self.clearance_mm = clearance_mm
        self.kinds = {}  # type id -> (symbol, single) or None

    def _around(self, lo, hi, kinds):
        """Elements of the given classes whose box touches the box lo-hi (mm)."""
        from pyrevit import DB
        from System import Type
        from System.Collections.Generic import List
        from unit_converter import mm_to_feet
        import clr
        outline = DB.Outline(DB.XYZ(*[mm_to_feet(v) for v in lo]), DB.XYZ(*[mm_to_feet(v) for v in hi]))
        classes = DB.ElementMulticlassFilter(List[Type]([clr.GetClrType(kind) for kind in kinds]))
        return list(DB.FilteredElementCollector(self.doc).WherePasses(classes)
                    .WherePasses(DB.BoundingBoxIntersectsFilter(outline)))

    def _kind(self, instance):
        key = instance.GetTypeId().Value
        if key not in self.kinds:
            symbol = instance.Symbol
            name = symbol.Family.Name
            single = self.is_single(name)
            known = single or any(hint in name.lower() for hint in NAME_HINTS)
            self.kinds[key] = (symbol, single) if known else None
        return self.kinds[key]

    def _place(self, elem, point, bar_half, symbol, single):
        ends = [_mm(elem.Location.Curve.GetEndPoint(k)) for k in (0, 1)]
        width, height = self.size_of(elem)
        drop = self.drop_of(elem, symbol) if single else None
        return locate(ends[0], ends[1], point, width / 2.0, height / 2.0, bar_half, drop)

    def of(self, elem):
        """[{"s": mm from the run's start, "id": ElementId, "own": may be replaced}], sorted along the run."""
        from pyrevit import DB
        ends = [_mm(elem.Location.Curve.GetEndPoint(k)) for k in (0, 1)]
        width, height = self.size_of(elem)
        reach = max(width, height) / 2.0 + BELOW_MM
        lo = [min(ends[0][k], ends[1][k]) - reach for k in range(3)]
        hi = [max(ends[0][k], ends[1][k]) + reach for k in range(3)]
        rows = []
        for instance in self._around(lo, hi, (DB.FamilyInstance,)):
            if instance.SuperComponent is not None or not isinstance(instance.Location, DB.LocationPoint):
                continue
            kind = self._kind(instance)
            box = instance.get_BoundingBox(None) if kind else None
            if box is None:
                continue
            symbol, single = kind
            point = _mm(instance.Location.Point)
            low, high = _mm(box.Min), _mm(box.Max)
            bar_half = math.hypot(high[0] - low[0], high[1] - low[1]) / 2.0
            found = self._place(elem, point, bar_half, symbol, single)
            if found is None:
                continue
            s, doubt, centred = found
            own = single and centred
            wide = bar_half > (width + self.clearance_mm) / 2.0 + SURE_MM
            if doubt or (own and wide):
                others = [self._place(other, point, bar_half, symbol, single) for other in self._around(
                    [point[0] - bar_half, point[1] - bar_half, point[2] - BELOW_MM],
                    [point[0] + bar_half, point[1] + bar_half, point[2] + BELOW_MM], self.curve_types)
                    if other.Id != elem.Id]
                others = [other for other in others if other]
                if doubt and any(other[1] < doubt for other in others):
                    continue  # it carries the run above or below this one
                own = own and not any(other[1] == 0 for other in others)  # one bar under several runs
            rows.append({"s": s, "id": instance.Id.Value, "own": own})
        return sorted(rows, key=lambda row: (row["s"], row["id"]))


def _mm(point):
    from unit_converter import feet_to_mm
    return [feet_to_mm(point.X), feet_to_mm(point.Y), feet_to_mm(point.Z)]
