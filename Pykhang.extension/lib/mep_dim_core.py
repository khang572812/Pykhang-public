# -*- coding: utf-8 -*-
"""Dim MEP, phần thuần (không import Revit): lọc hướng, gộp mốc, đi dọc tuyến, chọn mốc đo đúng.

Điểm và vector là tuple 3 số. Vị trí mốc và khoảng cách tính bằng mm.
"""
import math
import re

ANGLE_TOL = math.sin(math.radians(0.5))   # tuyến lệch quá 0,5° thì bỏ
VIEW_TOL_DEG = 1.0                        # tuyến nghiêng quá 1° so với mặt phẳng view
SAME_MM = 1.0


def dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def unit(v):
    n = math.sqrt(dot(v, v))
    return None if n < 1e-9 else (v[0] / n, v[1] / n, v[2] / n)


def tilt_deg(direction, view_dir):
    """Góc giữa một hướng và mặt phẳng view (0 = nằm trong view, 90 = vuông góc view)."""
    return math.degrees(math.asin(min(1.0, abs(dot(unit(direction), unit(view_dir))))))


def axis_along(direction, view_dir):
    """Hướng đo dọc tuyến, nằm trong mặt phẳng view; None nếu tuyến nghiêng quá VIEW_TOL_DEG."""
    if tilt_deg(direction, view_dir) > VIEW_TOL_DEG:
        return None
    d, n = unit(direction), unit(view_dir)
    k = dot(d, n)
    return unit((d[0] - k * n[0], d[1] - k * n[1], d[2] - k * n[2]))


def axis_across(direction, view_dir):
    """Hướng đo ngang tuyến trong mặt phẳng view; None khi tuyến đâm thẳng vào view."""
    if tilt_deg(direction, view_dir) > 90.0 - VIEW_TOL_DEG:
        return None
    return unit(cross(unit(direction), unit(view_dir)))


def axis_from_place(points, place, right, up):
    """Tuyến đâm thẳng vào view: đặt dim trên/dưới cụm thì đo ngang, đặt hai bên thì đo đứng."""
    us = [dot(p, right) for p in points]
    vs = [dot(p, up) for p in points]
    u, v = dot(place, right), dot(place, up)
    out_u = max(min(us) - u, u - max(us), 0.0)
    out_v = max(min(vs) - v, v - max(vs), 0.0)
    return right if out_v >= out_u else up


def split_runs(runs, axis):
    """runs: [(key, direction)] -> (đo được theo axis, bị bỏ vì lệch hướng)."""
    keep, drop = [], []
    for key, direction in runs:
        ok = abs(dot(unit(direction), axis)) <= ANGLE_TOL + 1e-9
        (keep if ok else drop).append(key)
    return keep, drop


def merge_marks(marks, tol=SAME_MM):
    """marks: [(vị trí mm, [mốc])] -> xếp tăng dần; các mốc cách nhau <= tol dồn thành một."""
    out = []
    for pos, refs in sorted(marks, key=lambda m: m[0]):
        if out and pos - out[-1][0] <= tol:
            out[-1][1].extend(refs)
        else:
            out.append((pos, list(refs)))
    return out


def spans(positions):
    return [b - a for a, b in zip(positions, positions[1:])]


def values_match(positions, values, tol=SAME_MM):
    """Số đo Revit trả về có khớp khoảng cách thật không (chuỗi có thể bị đảo chiều)."""
    want = spans(positions)
    if len(want) != len(values) or any(v is None for v in values):
        return False
    return any(all(abs(a - b) <= tol for a, b in zip(want, got)) for got in (values, values[::-1]))


def resolve(marks, measure, tol=SAME_MM, anchors=4):
    """Chọn cho mỗi vị trí một mốc mà Revit đo đúng.

    marks: kết quả merge_marks. measure(ref_a, ref_b) -> mm, hoặc None nếu Revit từ chối.
    Trả [(vị trí, mốc)]; vị trí không có mốc nào đo đúng thì vắng mặt.
    """
    best = []
    tried = 0
    for i, (pos_a, refs_a) in enumerate(marks):
        for ref_a in refs_a:
            good = {i: ref_a}
            for j, (pos_b, refs_b) in enumerate(marks):
                if j == i:
                    continue
                for ref_b in refs_b:
                    got = measure(ref_a, ref_b)
                    if got is not None and abs(got - abs(pos_b - pos_a)) <= tol:
                        good[j] = ref_b
                        break
            if len(good) > max(1, len(best)):
                best = [(marks[k][0], good[k]) for k in sorted(good)]
            if len(best) == len(marks):
                return best
        tried += 1
        if best and tried >= anchors:
            break
    return best


# ------------------------------------------------------------ đi dọc tuyến
class Port(object):
    """Một connector: pos, out (hướng ra), peer = (id phần tử, chỉ số port) hoặc None.

    body = True với đầu nối Tap trên thân ống.
    """

    def __init__(self, pos, out, peer=None, body=False):
        self.pos, self.out, self.peer, self.body = pos, out, peer, body


def run_axis(ports):
    """Hướng tuyến của một phần tử: hai port ngược hướng nhau. None với co, bít đầu..."""
    ends = [p for p in ports if not p.body and unit(p.out)]
    for i, a in enumerate(ends):
        for b in ends[i + 1:]:
            if dot(unit(a.out), unit(b.out)) <= -math.sqrt(1 - ANGLE_TOL ** 2):
                return unit(a.out)
    return None


def _onward(ports, entry, heading):
    for i, port in enumerate(ports):
        if i != entry and not port.body and unit(port.out) \
                and dot(unit(port.out), heading) >= math.sqrt(1 - ANGLE_TOL ** 2):
            return i
    return None


def walk_run(seed, ports_of, limit=400):
    """Đi hết tuyến thẳng chứa seed, qua măng xông/van/tê, dừng ở chỗ đổi hướng.

    ports_of(id) -> [Port]. Trả (axis, ids, joints, branches):
    joints = [(điểm, [id hai bên])]; branches = [(id phần tử trong tuyến, port rẽ)].
    """
    axis = run_axis(ports_of(seed))
    if axis is None:
        return None, [], [], []
    ids, joints = [seed], []
    for sign in (1.0, -1.0):
        heading = tuple(sign * c for c in axis)
        here, index = seed, _onward(ports_of(seed), None, heading)
        while index is not None and len(ids) < limit:
            port = ports_of(here)[index]
            joints.append((port.pos, [here] + ([port.peer[0]] if port.peer else [])))
            if port.peer is None:
                break
            there, entry = port.peer
            if there in ids:
                break
            index = _onward(ports_of(there), entry, heading)
            if index is not None:
                ids.append(there)
                here = there
    branches = []
    for eid in ids:
        for port in ports_of(eid):
            if port.peer and (port.body or abs(dot(unit(port.out) or axis, axis)) < math.sqrt(1 - ANGLE_TOL ** 2)):
                branches.append((eid, port))
    return axis, ids, joints, branches


def branch_curve(port, ports_of, is_curve, hops=4):
    """Ống/ống gió của nhánh: đi thẳng qua Tap, côn... từ port rẽ. None nếu nhánh không có ống."""
    peer = port.peer
    for _ in range(hops):
        if peer is None:
            return None
        eid, entry = peer
        if is_curve(eid):
            return eid
        ports = ports_of(eid)
        into = unit(ports[entry].out)
        index = _onward(ports, entry, tuple(-c for c in into)) if into else None
        if index is None:
            return None
        peer = ports[index].peer
    return None


def link_reference_forms(text):
    """Các cách viết lại stable representation của mốc trong link để NewDimension nhận."""
    forms = [re.sub(r"RVTLINK/[^:]+", "RVTLINK", text), text.replace("RVTLINK/", "RVTLINK:"),
             text.replace(":RVTLINK", ":0:RVTLINK")]
    return [f for i, f in enumerate(forms) if f != text and f not in forms[:i]]
