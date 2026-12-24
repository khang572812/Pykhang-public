# -*- coding: utf-8 -*-
"""Soát liền: phần tính thuần, không cần Revit. Đơn vị mm. Chạy cả IronPython 2.7 và CPython 3."""
from __future__ import division

import math
import re

TOLERANCE = 1.0        # chồng tới mức này coi như hai mặt chạm nhau
GROUP_RADIUS = 900.0   # gom các va chạm sát nhau thành một chỗ
IGNORE_RADIUS = 100.0
JOINT_PAD = 30.0
MIN_STOREY = 2000.0
DEFAULT_STOREY = 6000.0
CELL = 3000.0

# nền, viền/chữ
COLOR = {"beam": ("#D81E1E", "#A80F0F"), "mep": ("#F5B800", "#8A6500")}

# Ống mềm (OST_FlexDuctCurves, OST_FlexPipeCurves) cố ý không có ở đây: không tính va chạm.
HARD = {
    "OST_DuctCurves": "duct", "OST_DuctFitting": "duct", "OST_DuctAccessory": "duct", "OST_DuctTerminal": "duct",
    "OST_PipeCurves": "pipe", "OST_PipeFitting": "pipe", "OST_PipeAccessory": "pipe", "OST_Sprinklers": "fire",
    "OST_CableTray": "tray", "OST_CableTrayFitting": "tray", "OST_Conduit": "tray", "OST_ConduitFitting": "tray",
    "OST_MechanicalEquipment": "duct",
}
KIND_TEXT = {"duct": u"Ống gió", "pipe": u"Ống nước", "fire": u"PCCC", "tray": u"Máng cáp"}


def kind_of(category_name):
    return HARD.get(category_name)


def is_clearance_style(name):
    low = (name or u"").lower()
    return any(word in low for word in (u"clearance", u"maintenance", u"access zone", u"service zone",
                                        u"thao tác", u"bảo trì"))


_SUPPORT = re.compile(u"hanger|support|u-?bolt|clamp|threaded ?rod|foam|unistrut|giá đỡ|ty treo|cùm"
                      u"|(^|[^a-z])rod([^a-z]|$)|^ree_pipe_(u|ski)$", re.UNICODE)


def is_support_name(name):
    """Giá đỡ, ty treo, cùm, gối bảo ôn: luôn ôm sát ống nên không tính là va chạm."""
    return bool(_SUPPORT.search((name or u"").lower()))


# ---------------------------------------------------------------- vector
def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(a):
    n = math.sqrt(_dot(a, a))
    return (a[0] / n, a[1] / n, a[2] / n) if n > 1e-9 else None


def _at(p, d, t):
    return (p[0] + d[0] * t, p[1] + d[1] * t, p[2] + d[2] * t)


# ---------------------------------------------------------------- khối thẳng
def _bar(a, b, side):
    u = _unit(_sub(b, a))
    if u is None:
        raise ValueError("zero length")
    v = _sub(side, tuple(x * _dot(side, u) for x in u)) if side else (0, 0, 0)
    v = _unit(v) or _unit(_cross((0, 0, 1) if abs(u[2]) < 0.9 else (1, 0, 0), u))
    return {"c": tuple((a[i] + b[i]) / 2.0 for i in range(3)), "u": u, "v": v, "w": _cross(u, v),
            "half": math.sqrt(_dot(_sub(b, a), _sub(b, a))) / 2.0, "r": None, "hv": 0.0, "hw": 0.0}


def round_bar(a, b, radius):
    return dict(_bar(a, b, None), r=float(radius))


def rect_bar(a, b, side, half_side, half_other):
    """side: hướng cạnh rộng của tiết diện (không cần vuông góc sẵn)."""
    return dict(_bar(a, b, side), hv=float(half_side), hw=float(half_other))


def _extent(s, n):
    along = abs(_dot(s["u"], n))
    if s["r"] is not None:
        return s["half"] * along + s["r"] * math.sqrt(max(0.0, 1.0 - along * along))
    return s["half"] * along + s["hv"] * abs(_dot(s["v"], n)) + s["hw"] * abs(_dot(s["w"], n))


def thickness(points, normals):
    """Bề dày nhỏ nhất của một khối theo các hướng cho trước."""
    spans = []
    for n in normals:
        along = [_dot(p, n) for p in points]
        spans.append(max(along) - min(along))
    return min(spans)


def bar_box(s):
    e = [_extent(s, n) for n in ((1, 0, 0), (0, 1, 0), (0, 0, 1))]
    return tuple(s["c"][i] - e[i] for i in range(3)), tuple(s["c"][i] + e[i] for i in range(3))


def _closest_on(s, p):
    """Điểm của lõi s gần p nhất: đoạn tim nếu tròn, cả hộp nếu chữ nhật."""
    d, q = _sub(p, s["c"]), s["c"]
    for axis, half in ((s["u"], s["half"]), (s["v"], s["hv"]), (s["w"], s["hw"])):
        q = _at(q, axis, max(-half, min(half, _dot(d, axis))))
    return q


def overlap(a, b):
    """Đoạn chồng nhỏ nhất trên các trục thử. Âm: chắc chắn rời nhau. Dương: có thể va, cần giao khối thật."""
    d = _sub(b["c"], a["c"])
    axes = []
    for s in (a, b):
        axes.append(s["u"])
        if s["r"] is None:
            axes += [s["v"], s["w"]]
    edges_a = (a["u"],) if a["r"] is not None else (a["u"], a["v"], a["w"])
    edges_b = (b["u"],) if b["r"] is not None else (b["u"], b["v"], b["w"])
    axes += [_unit(_cross(x, y)) for x in edges_a for y in edges_b]
    best = None
    for n in axes:
        if n is None:
            continue
        gap = _extent(a, n) + _extent(b, n) - abs(_dot(d, n))
        if gap <= 0:
            return gap
        best = gap if best is None else min(best, gap)
    if a["r"] is not None or b["r"] is not None:
        # Mặt trụ không có số trục hữu hạn: thử thêm hướng nối hai điểm gần nhất của hai lõi.
        p = a["c"]
        for _ in range(12):
            q = _closest_on(b, p)
            p = _closest_on(a, q)
        n = _unit(_sub(q, p))
        if n is not None:
            best = min(best, _extent(a, n) + _extent(b, n) - abs(_dot(d, n)))
    return best


def may_clash(a, b):
    return overlap(a, b) > TOLERANCE


# ---------------------------------------------------------------- tìm cặp ở gần
def boxes_touch(a, b):
    return all(a[0][i] < b[1][i] and b[0][i] < a[1][i] for i in range(3))


def _cells(box):
    lo, hi = box
    for i in range(int(math.floor(lo[0] / CELL)), int(math.floor(hi[0] / CELL)) + 1):
        for j in range(int(math.floor(lo[1] / CELL)), int(math.floor(hi[1] / CELL)) + 1):
            yield i, j


def candidate_pairs(boxes, subject=None):
    """Cặp (i, j), i < j, có hộp bao chồng nhau. subject: ít nhất một phần tử thuộc tập này."""
    return [(min(p), max(p)) for p in cross_pairs(boxes, boxes, subject) if p[0] != p[1]]


def cross_pairs(boxes_a, boxes_b, subject=None):
    same = boxes_a is boxes_b
    grid = {}
    for key in boxes_b:
        for cell in _cells(boxes_b[key]):
            grid.setdefault(cell, []).append(key)
    for a in boxes_a:
        if subject is not None and a not in subject:
            continue
        seen = set()
        box = boxes_a[a]
        for cell in _cells(box):
            for b in grid.get(cell, ()):
                if b in seen:
                    continue
                seen.add(b)
                # Cùng một tập: cặp hai phía đều được duyệt chỉ lấy một lần.
                if same and (a == b or (b < a and (subject is None or b in subject))):
                    continue
                if boxes_touch(box, boxes_b[b]):
                    yield a, b


# ---------------------------------------------------------------- kết quả
def at_joint(point, joint_boxes, pad=JOINT_PAD):
    return any(all(lo[i] - pad <= point[i] <= hi[i] + pad for i in range(3)) for lo, hi in joint_boxes)


def pair_key(a, b):
    return u"|".join(sorted((u"{}".format(a), u"{}".format(b))))


def _append_new(target, items):
    for item in items:
        if item not in target:
            target.append(item)


def group(clashes, radius=GROUP_RADIUS):
    """Gom va chạm cùng màu ở gần nhau; dầm trước, rồi theo phần chồng lớn trước."""
    groups = []
    for c in sorted(clashes, key=lambda c: (c["k"] != "beam", -c["height"])):
        for g in groups:
            x, y = g["items"][0]["xy"]
            if g["k"] == c["k"] and math.hypot(c["xy"][0] - x, c["xy"][1] - y) <= radius:
                break
        else:
            g = {"k": c["k"], "items": [], "ids": [], "beams": []}
            groups.append(g)
        g["items"].append(c)
        _append_new(g["ids"], c["ids"])
        if c["beam"] is not None:
            _append_new(g["beams"], [c["beam"]])
    for g in groups:
        n = float(len(g["items"]))
        g["xy"] = tuple(sum(c["xy"][i] for c in g["items"]) / n for i in (0, 1))
        g["pt"] = tuple(sum(c["pt"][i] for c in g["items"]) / n for i in (0, 1, 2))
        g["r"] = 150.0 + max(math.hypot(c["xy"][0] - g["xy"][0], c["xy"][1] - g["xy"][1]) for c in g["items"])
        g["height"] = g["items"][0]["height"]
    return groups


def merge(old, new, subject, alive):
    """Soát lại một phần: bỏ kết quả cũ có phần tử vừa soát hoặc đã bị xóa, thêm kết quả mới."""
    return [c for c in old if not (set(c["ids"]) & subject) and all(alive(i) for i in c["ids"])] + list(new)


def ignore(saved, clashes):
    result = dict(saved)
    for c in clashes:
        result[c["key"]] = list(c["pt"])
    return result


def is_ignored(saved, c):
    pt = saved.get(c["key"])
    return bool(pt) and sum((pt[i] - c["pt"][i]) ** 2 for i in range(3)) <= IGNORE_RADIUS ** 2


def verdict(clashes, unsure, missing, structure, ignored):
    """(sạch?, câu kết luận). Chỉ ghi Sạch khi đã soát đủ."""
    notes = []
    if unsure:
        notes.append(u"{} cặp Revit không tính được, cần xem tay".format(unsure))
    if not structure:
        notes.append(u"chưa soát dầm vì chưa có nguồn kết cấu nào được tick")
    notes += list(missing)
    if ignored:
        notes.append(u"{} va chạm đang được bỏ qua".format(ignored))
    if not clashes and not notes:
        return True, u"Sạch: không có chỗ đâm nhau."
    head = u"" if clashes else u"Chưa thấy chỗ đâm nhau, nhưng "
    text = head + u"; ".join(notes)
    return False, (text[:1].upper() + text[1:] + u".") if text else u""


def top_level(base, elevations):
    """Level kế tiếp cách base ít nhất MIN_STOREY (bỏ qua level phụ sát nhau)."""
    above = [z for z in elevations if z - base >= MIN_STOREY]
    return min(above) if above else base + DEFAULT_STOREY


# ---------------------------------------------------------------- vẽ
def to_view(p, right, up):
    return _dot(p, right), _dot(p, up)


def hull(points):
    pts = sorted(set((round(p[0], 3), round(p[1], 3)) for p in points))
    if len(pts) < 3:
        return pts

    def half(seq):
        out = []
        for p in seq:
            while len(out) > 1 and ((out[-1][0] - out[-2][0]) * (p[1] - out[-2][1]) -
                                    (out[-1][1] - out[-2][1]) * (p[0] - out[-2][0])) <= 0:
                out.pop()
            out.append(p)
        return out[:-1]
    return half(pts) + half(reversed(pts))


def box_corners(lo, hi):
    return [(x, y, z) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]


def bar_outline(s, right, up):
    if s["r"] is not None:
        # Ống nằm: hai cạnh song song; ống đứng: hình tròn 16 cạnh.
        steps = 16 if abs(_dot(_cross(right, up), s["u"])) > 0.2 else 4
        ring = [(s["r"] * math.cos(2 * math.pi * i / steps), s["r"] * math.sin(2 * math.pi * i / steps))
                for i in range(steps)]
        if steps == 4:
            n = _unit(_cross(_cross(right, up), s["u"]))
            ends = [_at(s["c"], s["u"], k * s["half"]) for k in (-1, 1)]
            return hull([to_view(_at(e, n, k * s["r"]), right, up) for e in ends for k in (-1, 1)])
    else:
        ring = [(i * s["hv"], j * s["hw"]) for i in (-1, 1) for j in (-1, 1)]
    points = []
    for k in (-1, 1):
        end = _at(s["c"], s["u"], k * s["half"])
        points += [to_view(_at(_at(end, s["v"], x), s["w"], y), right, up) for x, y in ring]
    return hull(points)


def place_labels(marks, widths, height):
    """Chỗ đặt nhãn cho từng chấm (x, y, bán kính) theo điểm ảnh; None nếu hết chỗ trống."""
    used, spots = [], []
    for (x, y, r), w in zip(marks, widths):
        spot = None
        for dx, dy in ((r + 4, -height / 2), (-r - 4 - w, -height / 2), (-w / 2, -r - 4 - height), (-w / 2, r + 4),
                       (r + 4, -height * 1.7), (r + 4, height * 0.7), (-r - 4 - w, -height * 1.7),
                       (-r - 4 - w, height * 0.7)):
            left, top = x + dx, y + dy
            if not any(left < u[0] + u[2] and left + w > u[0] and top < u[1] + height and top + height > u[1]
                       for u in used):
                spot = (left, top)
                used.append((left, top, w))
                break
        spots.append(spot)
    return spots
