# -*- coding: utf-8 -*-
"""Measure a real elbow before building (IronPython 2.7; pure part runs on CPython).

``takeoff(doc, elem, angle_deg)`` places a throw-away elbow between two copies
of ``elem`` inside a SubTransaction, reads how far the elbow reaches from the
corner point to its connectors, then rolls back. Results are cached per
(document, type, size, angle). The caller must have a Transaction open.

The pure helpers turn that reach into "needs at least X mm" messages, so a
command can refuse up front instead of failing inside Revit.
"""
import math

try:
    from Autodesk.Revit import DB
except ImportError:  # CPython tests
    try:
        from pyrevit import DB
    except ImportError:
        DB = None

FT_MM = 304.8
EPS = 0.5 / FT_MM  # 0.5 mm slack
_CACHE = {}


# ---------------------------------------------------------------- pure part
def deflection_deg(a, b, c):
    """Turn angle (0..180) at ``b`` walking a -> b -> c; points are (x, y, z)."""
    u = [b[i] - a[i] for i in range(3)]
    v = [c[i] - b[i] for i in range(3)]
    lu = math.sqrt(sum(x * x for x in u))
    lv = math.sqrt(sum(x * x for x in v))
    if lu < 1e-12 or lv < 1e-12:
        return 0.0
    cos = max(-1.0, min(1.0, sum(u[i] * v[i] for i in range(3)) / (lu * lv)))
    return math.degrees(math.acos(cos))


def two_elbow_problems(offset, angle_deg, take, side_a=None, side_b=None, mid=None, label=u"cút"):
    """Room check for an offset made of two elbows of ``angle_deg`` (feet in).

    * ``offset``: perpendicular offset between the two parallel runs.
    * ``take``: reach of one elbow from its corner point to a connector.
    * ``side_a`` / ``side_b``: straight left on each outer pipe beyond the corner.
    * ``mid``: straight run between two elbow corners at the far side (Bypass).
    Returns a list of Vietnamese messages (empty = fits).
    """
    if not take or take <= 0:
        return []
    msgs = []
    rad = math.radians(angle_deg)
    slant = abs(offset) / math.sin(rad) if rad > 1e-9 else 0.0
    if slant < 2 * take - EPS:
        msgs.append(u"Offset {:.0f} mm quá nhỏ cho 2 {} {:g}° thật (mỗi {} chiếm {:.0f} mm): cần tối thiểu {:.0f} mm.".format(
            abs(offset) * FT_MM, label, angle_deg, label, take * FT_MM, 2 * take * math.sin(rad) * FT_MM))
    for name, room in ((u"thứ nhất", side_a), (u"thứ hai", side_b)):
        if room is not None and room < take - EPS:
            msgs.append(u"Đoạn ống {} chỉ còn {:.0f} mm sau góc, {} cần tối thiểu {:.0f} mm.".format(
                name, max(room, 0.0) * FT_MM, label, take * FT_MM))
    if mid is not None and mid < 2 * take - EPS:
        msgs.append(u"Đoạn giữa dài {:.0f} mm, cần tối thiểu {:.0f} mm cho 2 {}.".format(
            max(mid, 0.0) * FT_MM, 2 * take * FT_MM, label))
    return msgs


def segment_problem(length, take_a, take_b, label=u"phụ kiện"):
    """Straight between two fittings must hold both reaches; message or None."""
    need = (take_a or 0.0) + (take_b or 0.0)
    if need > 0 and length < need - EPS:
        return u"Đoạn nối giữa 2 {} dài {:.0f} mm, cần tối thiểu {:.0f} mm (đo trên phụ kiện thật).".format(
            label, max(length, 0.0) * FT_MM, need * FT_MM)
    return None


def cache_key(doc_key, type_key, size_key, angle_deg):
    return (doc_key, type_key, size_key, round(float(angle_deg) * 2.0) / 2.0)


# ---------------------------------------------------------------- Revit part
def _id_value(eid):
    return int(eid.Value) if hasattr(eid, "Value") else int(getattr(eid, "IntegerValue"))


def _size_key(elem, perp):
    """Size, plus the side a rectangular section bends over: its elbows differ (600x100: 730 vs 980 mm)."""
    for conn in elem.ConnectorManager.Connectors:
        if conn.Shape == DB.ConnectorProfileType.Round:
            return ("r", round(conn.Radius * FT_MM, 1))
        side = "w" if abs(perp.DotProduct(conn.CoordinateSystem.BasisX)) > 0.7 else "h"
        return ("x", round(conn.Width * FT_MM, 1), round(conn.Height * FT_MM, 1), side)
    return None


def _perp(axis, hint=None):
    if hint is not None:
        p = hint - axis.Multiply(hint.DotProduct(axis))
        if p.GetLength() > 1e-6:
            return p.Normalize()
    base = DB.XYZ.BasisZ if abs(axis.Z) < 0.9 else DB.XYZ.BasisX
    return (base - axis.Multiply(base.DotProduct(axis))).Normalize()


def _end_conn(elem, pt):
    best = None
    for conn in elem.ConnectorManager.Connectors:
        if best is None or conn.Origin.DistanceTo(pt) < best.Origin.DistanceTo(pt):
            best = conn
    return best


def takeoff(doc, elem, angle_deg, plane_hint=None):
    """Reach (feet) of a real elbow of ``angle_deg`` for ``elem``'s type/size, or None.

    Needs an open Transaction on ``doc``; nothing is kept in the model.
    """
    curve = elem.Location.Curve
    axis = (curve.GetEndPoint(1) - curve.GetEndPoint(0)).Normalize()
    perp = _perp(axis, plane_hint)
    try:
        key = cache_key(doc.PathName or doc.Title, _id_value(elem.GetTypeId()), _size_key(elem, perp), angle_deg)
    except Exception:
        return None
    if key in _CACHE:
        return _CACHE[key]
    rad = math.radians(angle_deg)
    out_dir = axis.Multiply(math.cos(rad)) + perp.Multiply(math.sin(rad))
    leg = 10.0
    corner = curve.Evaluate(0.5, True) - perp.Multiply(3 * leg)
    result = None
    st = DB.SubTransaction(doc)
    try:
        st.Start()
    except Exception:  # no open Transaction: skip the probe
        return None
    try:
        ids_a = DB.ElementTransformUtils.CopyElement(doc, elem.Id, DB.XYZ.Zero)
        ids_b = DB.ElementTransformUtils.CopyElement(doc, elem.Id, DB.XYZ.Zero)
        a, b = doc.GetElement(ids_a[0]), doc.GetElement(ids_b[0])
        a.Location.Curve = DB.Line.CreateBound(corner - axis.Multiply(leg), corner)
        b.Location.Curve = DB.Line.CreateBound(corner, corner + out_dir.Multiply(leg))
        doc.Regenerate()
        fit = doc.Create.NewElbowFitting(_end_conn(a, corner), _end_conn(b, corner))
        doc.Regenerate()
        if fit is not None:
            reach = [c.Origin.DistanceTo(corner) for c in fit.MEPModel.ConnectorManager.Connectors]
            result = max(reach) if reach else None
    except Exception:
        result = None
    finally:
        st.RollBack()
    if result:
        _CACHE[key] = result  # failures are retried next time (routing preferences may change)
    return result
