# -*- coding: utf-8 -*-
"""Pure geometry for the Trim command (no Revit imports; CPython + IronPython 2.7).

Points are (x, y, z) tuples in feet. ``plan_trim`` decides how two straight
MEP curves meet:

* axes cut in 3D (gap <= tol)          -> one junction at the intersection;
* axes skew but cross in plan (XY)     -> a vertical riser between the two
  plan-intersection points, one junction at each end of the riser;
* axes miss by tol < gap <= align_tol  -> translate one free pipe so the
  axes meet (``plan['align'] = ('a'|'b', shift)``), then join as above.

Each pipe at a junction is either ``split`` (the junction lies inside its body
with at least one pipe size left on both sides -> tee) or ``trim`` (extend or
shorten to the junction, keeping the side the user clicked -> elbow). With no
riser, at most one pipe may be split; when both pass through each other both
are trimmed (elbow, like Revit Trim/Extend to Corner).
"""


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _mul(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _len(a):
    return _dot(a, a) ** 0.5


def _dist(a, b):
    return _len(_sub(a, b))


class TrimError(ValueError):
    """Geometry cannot be trimmed; message is shown to the user (Vietnamese)."""


class AlignBlocked(TrimError):
    """Axes are close enough to align, but both pipes are connected elsewhere."""

    def __init__(self, message, gap):
        TrimError.__init__(self, message)
        self.gap = gap


def closest_points(a0, a1, b0, b1, parallel_tol=1e-9):
    """Closest points of the two infinite lines -> (pa, pb, ta, tb).

    ``ta``/``tb`` are distances along each line from ``a0``/``b0``.
    Returns None when the lines are parallel.
    """
    da, db = _sub(a1, a0), _sub(b1, b0)
    la, lb = _len(da), _len(db)
    if la < 1e-12 or lb < 1e-12:
        return None
    u, v = _mul(da, 1.0 / la), _mul(db, 1.0 / lb)
    w0 = _sub(a0, b0)
    b = _dot(u, v)
    denom = 1.0 - b * b
    if denom < parallel_tol:
        return None
    d, e = _dot(u, w0), _dot(v, w0)
    ta = (b * e - d) / denom
    tb = (e - b * d) / denom
    return _add(a0, _mul(u, ta)), _add(b0, _mul(v, tb)), ta, tb


def plan_intersection(a0, a1, b0, b1, parallel_tol=1e-9):
    """Intersection of the XY projections -> (pa, pb) on each 3D line, or None.

    ``pa`` and ``pb`` share X/Y; Z is interpolated along each line.
    """
    dax, day = a1[0] - a0[0], a1[1] - a0[1]
    dbx, dby = b1[0] - b0[0], b1[1] - b0[1]
    la, lb = (dax * dax + day * day) ** 0.5, (dbx * dbx + dby * dby) ** 0.5
    if la < 1e-9 or lb < 1e-9:
        return None  # vertical line has no plan direction
    cross = dax * dby - day * dbx
    if abs(cross) / (la * lb) < parallel_tol ** 0.5:
        return None
    s = ((b0[0] - a0[0]) * dby - (b0[1] - a0[1]) * dbx) / cross
    t = ((b0[0] - a0[0]) * day - (b0[1] - a0[1]) * dax) / cross
    pa = _add(a0, _mul(_sub(a1, a0), s))
    pb = _add(b0, _mul(_sub(b1, b0), t))
    return pa, pb


def _param(p0, p1, pt):
    """Distance of the projection of ``pt`` along p0->p1 (may be <0 or >length)."""
    d = _sub(p1, p0)
    length = _len(d)
    return _dot(_sub(pt, p0), d) / length, length


def classify(p0, p1, junction, size, click=None):
    """How one pipe meets ``junction`` (a point on its axis).

    Returns a dict:
    * ``{'action': 'split', 'point': junction}``
    * ``{'action': 'trim', 'point': junction, 'keep': i, 'moved': j}`` where
      ``keep`` is the endpoint index (0/1) that stays and ``moved`` the one
      replaced by the junction.
    """
    t, length = _param(p0, p1, junction)
    through = size < t < length - size
    if click is not None:
        tc, _ = _param(p0, p1, click)
        side = tc - t
    else:
        side = 0.0
    if abs(side) < 1e-6:
        # No usable click: keep the longer side.
        side = 1.0 if (length - t) >= t else -1.0
    keep = 1 if side > 0 else 0
    kept_t = length if keep == 1 else 0.0
    return {
        'through': through,
        'point': junction,
        'keep': keep,
        'moved': 1 - keep,
        'new_length': abs(kept_t - t) if (kept_t - t) * side > 0 else 0.0,
    }


def _finish(entry, as_split, min_length, label):
    if as_split:
        return {'action': 'split', 'point': entry['point']}
    if entry['new_length'] < min_length:
        raise TrimError(u"Ống {} sau khi cắt/kéo quá ngắn hoặc phía click nằm sai bên giao điểm.".format(label))
    return {'action': 'trim', 'point': entry['point'], 'keep': entry['keep'], 'moved': entry['moved']}


def _planar(point, a0, a1, b0, b1, size_a, size_b, click_a, click_b, min_a, min_b):
    ea = classify(a0, a1, point, size_a, click_a)
    eb = classify(b0, b1, point, size_b, click_b)
    split_a = ea['through'] and not eb['through']
    split_b = eb['through'] and not ea['through']
    return {
        'riser': None,
        'a': _finish(ea, split_a, min_a, u"thứ nhất"),
        'b': _finish(eb, split_b, min_b, u"thứ hai"),
    }


def plan_trim(a0, a1, b0, b1, size_a, size_b, click_a=None, click_b=None,
              tol=1.0 / 304.8, min_length=None, align_tol=None, movable=(False, False)):
    """Plan how pipe A (a0-a1) and pipe B (b0-b1) are joined.

    ``size_*`` is the pipe's largest cross-section size in feet (diameter or
    max(width, height)); it is the tee threshold and the default minimum length.
    ``align_tol`` (feet, off when None): axes that miss each other by more than
    ``tol`` and at most ``align_tol`` are aligned by translating pipe B (or A)
    when ``movable`` says that pipe has no connection; clicks move with it.
    Returns ``{'riser': None | (pa, pb), 'a': entry, 'b': entry, 'align': None |
    ('a'|'b', shift)}``.
    Raises ``TrimError`` with a Vietnamese message when it cannot be done.
    """
    cp = closest_points(a0, a1, b0, b1)
    if cp is None:
        raise TrimError(u"Hai ống song song, không có giao điểm.")
    pa, pb, _, _ = cp
    gap = _dist(pa, pb)
    if align_tol is not None and tol < gap <= align_tol:
        return _aligned(a0, a1, b0, b1, size_a, size_b, click_a, click_b,
                        tol, min_length, movable, pa, pb, gap)
    plan = _plan(a0, a1, b0, b1, size_a, size_b, click_a, click_b, tol, min_length, pa, pb)
    plan['align'] = None
    return plan


def _aligned(a0, a1, b0, b1, size_a, size_b, click_a, click_b, tol, min_length, movable, pa, pb, gap):
    def moved(p, shift):
        return None if p is None else _add(p, shift)

    if movable[1]:
        shift = _sub(pa, pb)
        plan = plan_trim(a0, a1, moved(b0, shift), moved(b1, shift), size_a, size_b,
                         click_a, moved(click_b, shift), tol, min_length)
        plan['align'] = ('b', shift)
        return plan
    if movable[0]:
        shift = _sub(pb, pa)
        plan = plan_trim(moved(a0, shift), moved(a1, shift), b0, b1, size_a, size_b,
                         moved(click_a, shift), click_b, tol, min_length)
        plan['align'] = ('a', shift)
        return plan
    raise AlignBlocked(
        u"Trục hai ống lệch nhau {:.0f} mm. Cả hai ống đều đang nối với phần tử khác nên không tự căn được; "
        u"hãy căn thẳng trục rồi chạy lại.".format(gap * 304.8), gap)


def _plan(a0, a1, b0, b1, size_a, size_b, click_a, click_b, tol, min_length, pa, pb):
    min_a = size_a if min_length is None else min_length
    min_b = size_b if min_length is None else min_length
    if _dist(pa, pb) <= tol:
        return _planar(_mul(_add(pa, pb), 0.5), a0, a1, b0, b1, size_a, size_b,
                       click_a, click_b, min_a, min_b)

    pi = plan_intersection(a0, a1, b0, b1)
    if pi is None:
        raise TrimError(u"Hai ống chéo nhau trong không gian và không cắt nhau trên mặt bằng.")
    pa, pb = pi
    rise = abs(pa[2] - pb[2])
    if rise <= tol:
        return _planar(_mul(_add(pa, pb), 0.5), a0, a1, b0, b1, size_a, size_b,
                       click_a, click_b, min_a, min_b)
    need = size_a + size_b
    if rise < need:
        raise TrimError(
            u"Chênh cao {:.0f} mm, cần tối thiểu {:.0f} mm để đặt đoạn ống đứng và hai phụ kiện.".format(
                rise * 304.8, need * 304.8))
    ea = classify(a0, a1, pa, size_a, click_a)
    eb = classify(b0, b1, pb, size_b, click_b)
    return {
        'riser': (pa, pb),
        'a': _finish(ea, ea['through'], min_a, u"thứ nhất"),
        'b': _finish(eb, eb['through'], min_b, u"thứ hai"),
    }
