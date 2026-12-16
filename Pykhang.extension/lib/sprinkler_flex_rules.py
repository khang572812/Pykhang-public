# -*- coding: utf-8 -*-
"""Pure geometry for the three horizontal-main sprinkler layouts (feet)."""
from __future__ import division, unicode_literals

import math

from unit_converter import mm_to_feet


def positive_mm(value, label):
    try:
        number = float(value)
    except (ValueError, TypeError):
        raise ValueError("{} phải là số.".format(label))
    if math.isnan(number) or math.isinf(number) or number <= 0:
        raise ValueError("{} phải là số hữu hạn lớn hơn 0.".format(label))
    return number


def add(a, b):
    return tuple(a[i] + b[i] for i in range(3))


def sub(a, b):
    return tuple(a[i] - b[i] for i in range(3))


def mul(a, scale):
    return tuple(v * scale for v in a)


def dot(a, b):
    return sum(a[i] * b[i] for i in range(3))


def norm(a):
    return math.sqrt(dot(a, a))


def layout(p0, p1, pick, sprinkler, mode, rise_mm, branch_mm, allow_endpoint=False, open_ends=(True, True), clamp=False):
    """Return tee position, rigid corners and final nipple direction.

    The pick sets the main station; the sprinkler chooses the side of the branch.
    Only straight horizontal mains are supported, explicitly checked here.
    """
    if mode not in (1, 2, 3):
        raise ValueError("Kiểu kết nối không hợp lệ.")
    for point in (p0, p1, pick, sprinkler):
        if any(math.isnan(v) or math.isinf(v) for v in point):
            raise ValueError("Tọa độ không hữu hạn.")
    axis = sub(p1, p0)
    length = norm(axis)
    if length < mm_to_feet(200):
        raise ValueError("Chọn ống chính thẳng, nằm ngang và dài hơn 200 mm.")
    # Khang 2026-12-03: connect on any main that is not a riser (drift or real slope);
    # the branch still goes straight up. Steeper than 45° is a riser: pick its open end.
    if abs(axis[2]) > length * 0.7072:
        raise ValueError("Ống chính dốc quá 45° (gần như ống đứng); click vào đầu hở của ống đứng.")
    axis = mul(axis, 1.0 / length)
    station = dot(sub(pick, p0), axis)
    endpoint = None
    clearance = mm_to_feet(100)
    if station <= clearance or station >= length - clearance:
        end = 0 if station <= length * 0.5 else 1
        if station < -clearance or station > length + clearance:
            raise ValueError("Chọn điểm cách mỗi đầu ống chính trên 100 mm.")
        if allow_endpoint and mode == 1 and open_ends[end]:
            endpoint = end
            station = 0.0 if end == 0 else length
        elif not clamp:
            raise ValueError("Chọn điểm cách mỗi đầu ống chính trên 100 mm.")
        else:
            # Manual pick near a connected end (reducer, fitting...) or tee-only mode: slide the tee
            # back onto the pipe instead of failing.
            station = min(max(station, clearance), length - clearance)
    q = add(p0, mul(axis, station))
    up = (0.0, 0.0, 1.0)
    if mode == 1:
        return {"tee": q, "corners": [], "direction": up, "endpoint": endpoint}
    rise = mm_to_feet(positive_mm(rise_mm, "Chiều cao H"))
    if rise < mm_to_feet(100):
        raise ValueError("Chiều cao H tối thiểu 100 mm; cần đủ chỗ cho fitting.")
    delta = sub(sprinkler, q)
    side = sub(delta, mul(axis, dot(delta, axis)))
    side = (side[0], side[1], 0.0)
    side_length = norm(side)
    if side_length < mm_to_feet(50):
        raise ValueError("Đầu phun cần lệch ngang khỏi trục ống chính ít nhất 50 mm.")
    direction = mul(side, 1.0 / side_length)
    corner = add(q, mul(up, rise))
    if mode == 3:
        return {"tee": q, "corners": [corner], "direction": direction}
    branch = mm_to_feet(positive_mm(branch_mm, "Chiều dài nhánh A"))
    if branch < mm_to_feet(100) or branch >= side_length - mm_to_feet(100):
        raise ValueError("Nhánh A phải từ 100 mm và chừa ít nhất 100 mm tới đầu phun.")
    return {"tee": q, "corners": [corner, add(corner, mul(direction, branch))],
            "direction": up}


def flex_points(start, end, direction, arch_mm):
    arch = mm_to_feet(positive_mm(arch_mm, "Độ vồng ống mềm"))
    if arch < mm_to_feet(100):
        raise ValueError("Độ vồng tối thiểu 100 mm.")
    horizontal = (end[0] - start[0], end[1] - start[1], 0.0)
    lead = mm_to_feet(100)
    p1 = add(start, mul(direction, lead))
    p3 = add(end, (0.0, 0.0, lead))
    if direction[2] < 0.5:
        # Horizontal outlet: no crown vertex. A head close to (or slightly behind)
        # the nipple is fine; the flex just bends back down to it.
        if norm(sub(p3, p1)) < mm_to_feet(50):
            raise ValueError("Đầu phun quá sát đầu ra kép ngang.")
        return [start, p1, p3, end]
    if norm(horizontal) < mm_to_feet(100):
        raise ValueError("Khoảng ngang từ kép tới đầu phun phải trên 100 mm.")
    crown = ((p1[0] + p3[0]) / 2.0, (p1[1] + p3[1]) / 2.0,
             max(p1[2], p3[2]) + arch)
    return [start, p1, crown, p3, end]


def batch_target(sprinkler, pipes, mode, rise_mm, branch_mm, radius_mm):
    """Match only explicit selected hosts, grouping split pieces by original pipe.

    Distance is measured in 3D to the perpendicular main station, not to a pipe
    endpoint. Near ties between different original pipes require a manual pick.
    """
    radius = mm_to_feet(positive_mm(radius_mm, "Bán kính tìm tuyến"))
    by_source = {}
    for pipe in pipes:
        axis = sub(pipe["end"], pipe["start"])
        length = norm(axis)
        if length < 1e-6:
            continue
        axis = mul(axis, 1.0 / length)
        point = add(pipe["start"], mul(axis, dot(sub(sprinkler, pipe["start"]), axis)))
        distance = norm(sub(sprinkler, point))
        if distance > radius:
            continue
        try:
            layout(pipe["start"], pipe["end"], point, sprinkler, mode, rise_mm, branch_mm)
        except ValueError:
            continue
        candidate = {"pipe": pipe, "point": point, "distance": distance}
        root = pipe["root"]
        if root not in by_source or distance < by_source[root]["distance"]:
            by_source[root] = candidate
    ranked = sorted(by_source.values(), key=lambda c: (c["distance"], c["pipe"]["id"]))
    if not ranked:
        return {"match": None, "candidates": [],
                "reason": "Không có tuyến hợp lệ trong bán kính (hoặc điểm lấy nhánh quá sát đầu ống)."}
    near = [c for c in ranked if c["distance"] - ranked[0]["distance"] <= mm_to_feet(100)]
    if len(near) > 1:
        return {"match": None, "candidates": [c["pipe"]["id"] for c in near],
                "reason": "Nhiều tuyến gần nhau (chênh khoảng cách ≤ 100 mm); cần chọn tuyến thủ công."}
    return {"match": ranked[0], "candidates": [], "reason": ""}


def nut_end_index(end0, end1, vertices):
    """Return the wider body end, independent of connector enumeration/rotation."""
    delta = sub(end1, end0)
    length = norm(delta)
    if length < 1e-6:
        raise ValueError("Hai connector kép trùng vị trí.")
    axis = mul(delta, 1.0 / length)
    radii = [0.0, 0.0]
    for point in vertices:
        offset = sub(point, end0)
        station = dot(offset, axis)
        if 0.45 * length < station < 0.55 * length:
            continue
        radial = norm(sub(offset, mul(axis, station)))
        index = 0 if station <= length * 0.5 else 1
        radii[index] = max(radii[index], radial)
    # shortcut: this nipple has one wider nut end; symmetric fittings need explicit port mapping.
    if min(radii) < 1e-6 or abs(radii[0] - radii[1]) <= max(mm_to_feet(0.5), max(radii) * 0.05):
        raise ValueError("Không phân biệt rõ đầu đai ốc của kép từ hình học. Không tự đoán chiều.")
    return 0 if radii[0] > radii[1] else 1
