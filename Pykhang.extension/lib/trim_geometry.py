# -*- coding: utf-8 -*-
"""Pure geometry for the Trim command (no Revit imports; CPython + IronPython 2.7).

Points are (x, y, z) tuples in feet. ``plan_trim`` decides how two straight
MEP curves meet:

* axes cut in 3D (gap <= tol)          -> one junction at the intersection;
* axes skew but cross in plan (XY)     -> a vertical riser between the two
  plan-intersection points, one junction at each end of the riser;
* axes miss by tol < gap <= align_tol  -> translate one free pipe so the
  axes meet (``plan['align'] = ('a'|'b', shift)``), then join as above;
* parallel axes, ``straight=True``     -> translate pipe B onto A's axis and join
  the two in line at the end of A that faces B (A keeps its length).

Each pipe at a junction is either ``split`` (the junction lies inside its body
with at least one pipe size left on both sides -> tee; a duct stays whole and
gets a tap there) or ``trim`` (extend or shorten to the junction, keeping the
side the user clicked -> elbow). With no riser, at most one pipe may be split;
when both pass through each other both are trimmed (elbow, like Revit
Trim/Extend to Corner). ``plan_cross`` handles a tray aimed at an existing tee.
"""
import math

SMALL_ANGLE_MAX_DEG = 5.0
STRAIGHT_MAX_DEG = 0.5  # below this the axes meet too far away: join in line at A's end
IN_LINE_MAX_DEG = 0.1  # no elbow exists for such a bend: union or transition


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


def elbow_deflection_deg(keep_a, junction, keep_b):
    a, b = _sub(keep_a, junction), _sub(keep_b, junction)
    la, lb = _len(a), _len(b)
    if min(la, lb) < 1e-12:
        return None
    ua, ub = _mul(a, 1.0 / la), _mul(b, 1.0 / lb)
    dot = max(-1.0, min(1.0, _dot(ua, ub)))
    return 180.0 - math.degrees(math.acos(dot))


def choose_join_strategies(is_tee, angle_deg, small_angle_max=SMALL_ANGLE_MAX_DEG, same_profile=True):
    if is_tee:
        return ('tee',)
    if angle_deg is not None and angle_deg <= IN_LINE_MAX_DEG:
        return ('union', 'direct') if same_profile else ('transition',)
    if angle_deg is not None and angle_deg <= small_angle_max:
        return ('elbow', 'manual_elbow', 'alt_elbow', 'union', 'direct')
    return ('elbow',)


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


def plan_cross(run1, run2, branch, branch_dir, n0, n1, size, click=None, align_tol=None,
               tol=1.0 / 304.8, side_tol=30.0 / 304.8, angle_tol=1.0):
    """Plan how tray N (n0-n1) turns an existing tee into a cross.

    ``run1``/``run2``/``branch``: the tee's port origins; ``branch_dir`` points out of the
    branch port. Returns None when N does not aim at the tee, else ``{'center', 'keep',
    'moved', 'shift'}`` (``shift``: translation of N onto the branch axis, or None).
    Raises ``TrimError`` when N aims at the tee but is not opposite its branch.
    """
    axis = closest_points(run1, run2, branch, _add(branch, branch_dir))
    meet = closest_points(run1, run2, n0, n1)
    if axis is None or meet is None:
        return None
    center = axis[0]
    if _dist(meet[0], center) > max(_dist(center, run1), _dist(center, run2)):
        return None
    t, length = _param(n0, n1, center)
    foot = _add(n0, _mul(_sub(n1, n0), t / length))
    entry = classify(n0, n1, foot, 0.0, click)
    if entry['new_length'] < size:
        raise TrimError(u"Máng mới sau khi cắt/kéo quá ngắn hoặc phía click nằm sai bên Tê.")
    kept = n1 if entry['keep'] == 1 else n0
    # 0 = kept side runs exactly opposite the old branch, 180 = same side.
    angle = elbow_deflection_deg(kept, foot, _add(foot, branch_dir))
    if angle > 90.0:
        raise TrimError(u"Máng mới nằm cùng phía với nhánh cũ của Tê. Hãy click phía đối diện nhánh.")
    if angle > angle_tol:
        raise TrimError(u"Máng mới lệch {:.1f}° so với nhánh đối diện của Tê, không tạo được chữ thập.".format(angle))
    shift = _sub(center, foot)
    run_axis = _sub(run2, run1)
    along = abs(_dot(shift, run_axis)) / _len(run_axis)
    across = max(0.0, _dot(shift, shift) - along * along) ** 0.5
    if along > side_tol:
        raise TrimError(u"Máng mới lệch {:.0f} mm so với nhánh đối diện của Tê (tối đa {:.0f} mm).".format(
            along * 304.8, side_tol * 304.8))
    if across > max(align_tol or 0.0, tol):
        raise TrimError(u"Máng mới lệch cao độ {:.0f} mm so với Tê. Hãy dùng Align + Trim, chọn máng có Tê trước.".format(
            across * 304.8))
    return {'center': center, 'keep': entry['keep'], 'moved': entry['moved'],
            'shift': shift if _len(shift) > tol else None}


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
              tol=1.0 / 304.8, min_length=None, align_tol=None, movable=(False, False), straight=False):
    """Plan how pipe A (a0-a1) and pipe B (b0-b1) are joined.

    ``size_*`` is the pipe's largest cross-section size in feet (diameter or
    max(width, height)); it is the tee threshold and the default minimum length.
    ``align_tol`` (feet, off when None): axes that miss each other by more than
    ``tol`` and at most ``align_tol`` are aligned by translating pipe B (or A)
    when ``movable`` says that pipe has no connection; clicks move with it.
    ``straight``: (nearly) parallel pipes are joined in line by moving pipe B.
    Returns ``{'riser': None | (pa, pb), 'a': entry, 'b': entry, 'align': None |
    ('a'|'b', shift)}``.
    Raises ``TrimError`` with a Vietnamese message when it cannot be done.
    """
    if straight and _is_parallel(a0, a1, b0, b1):
        return _in_line(a0, a1, b0, b1, max(size_a, size_b), click_b, tol,
                        size_b if min_length is None else min_length)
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


def _is_parallel(a0, a1, b0, b1):
    da, db = _sub(a1, a0), _sub(b1, b0)
    return abs(_dot(da, db)) >= math.cos(math.radians(STRAIGHT_MAX_DEG)) * _len(da) * _len(db)


def _in_line(a0, a1, b0, b1, side_max, click_b, tol, min_length):
    """Move pipe B onto A's axis and join it to the end of A that B runs past."""
    tb = [_param(a0, a1, p)[0] for p in (b0, b1)]
    length = _len(_sub(a1, a0))
    # Length of B left beyond each end of A.
    beyond = (-min(tb), max(tb) - length)
    ends = [i for i in (0, 1) if beyond[i] >= min_length]
    if not ends:
        raise TrimError(u"Hai ống song song và nằm chồng nhau theo chiều dài, không còn đoạn nào để nối đuôi.")
    end = ends[0]
    if len(ends) == 2:
        if click_b is not None:
            end = 1 if _param(a0, a1, click_b)[0] > length / 2.0 else 0
        else:
            end = 1 if beyond[1] >= beyond[0] else 0
    junction = (a0, a1)[end]
    keep_b = tb.index(min(tb) if end == 0 else max(tb))
    along, len_b = _param(b0, b1, junction)
    shift = _sub(junction, _add(b0, _mul(_sub(b1, b0), along / len_b)))
    # Parallel runs side by side are separate runs: only a small sideways miss is aligned.
    axis = _sub(a1, a0)
    flat = (axis[0] ** 2 + axis[1] ** 2) ** 0.5
    side = _len(shift) if flat < 1e-6 * length else abs(shift[0] * axis[1] - shift[1] * axis[0]) / flat
    if side > side_max:
        raise TrimError(u"Hai ống song song, lệch ngang {:.0f} mm (tối đa {:.0f} mm) nên không nối thẳng hàng được.".format(
            side * 304.8, side_max * 304.8))
    return {
        'riser': None,
        'a': {'action': 'trim', 'point': junction, 'keep': 1 - end, 'moved': end},
        'b': {'action': 'trim', 'point': junction, 'keep': keep_b, 'moved': 1 - keep_b},
        'align': ('b', shift) if _len(shift) > tol else None,
    }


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
