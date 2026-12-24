# -*- coding: utf-8 -*-
"""Đặt tuyến cách mốc một khoảng cho trước (hàm thuần, không Revit).

Mọi phép đo nằm trên một trục: ngang (vuông góc tuyến, trên mặt bằng) hoặc đứng (Z). Gốc 0 là tim tuyến tại
chỗ đo. Mốc là khoảng [lo, hi] trên trục đó; trục, line và tim ống có lo = hi. Cùng đơn vị (feet trong Revit,
mm trong test).
"""
from __future__ import unicode_literals

import math

# Mốc lệch hơn góc này là cắt ngang tuyến, không còn khoảng cách để đo.
MAX_SKEW_DEG = 15.0


def line_hit(point, axis, origin, direction, limit=MAX_SKEW_DEG):
    """(khoảng từ point tới đường thẳng theo axis, góc lệch độ) trên mặt bằng; None khi lệch quá limit."""
    length = math.hypot(direction[0], direction[1])
    if length <= 1e-9:
        return None
    dx, dy = direction[0] / length, direction[1] / length
    skew = math.degrees(math.asin(min(1.0, abs(axis[0] * dx + axis[1] * dy))))
    if skew > limit:
        return None
    t = (origin[0] - point[0]) * dy - (origin[1] - point[1]) * dx
    return t / (axis[0] * dy - axis[1] * dx), skew


def circle_hit(point, axis, center, radius):
    """Như line_hit với mốc cong; lấy giao điểm gần point nhất, góc lệch tính với tiếp tuyến tại đó."""
    px, py = point[0] - center[0], point[1] - center[1]
    b = px * axis[0] + py * axis[1]
    disc = b * b - (px * px + py * py - radius * radius)
    if disc < 0:
        return None
    root = math.sqrt(disc)
    t = min(-b - root, -b + root, key=abs)
    skew = math.degrees(math.acos(min(1.0, abs(b + t) / radius)))
    return (t, skew) if skew <= MAX_SKEW_DEG else None


def covers(loops, half):
    """Mặt có phủ lên đoạn ngang [-half, half] tại chỗ đo không. loops: các vòng biên, điểm = (dọc tuyến, ngang)."""
    cuts = []
    for loop in loops:
        for (a, b), (c, d) in zip(loop, loop[1:] + loop[:1]):
            if (a > 0) != (c > 0):
                cuts.append(b + (d - b) * a / (a - c))
    cuts.sort()
    return any(lo <= half and hi >= -half for lo, hi in zip(cuts[::2], cuts[1::2]))


def span(hits):
    """(lo, hi, góc lệch lớn nhất) của các mặt chạy dọc tuyến; None khi không có mặt nào."""
    hits = [h for h in hits if h is not None]
    if not hits:
        return None
    places = [h[0] for h in hits]
    return min(places), max(places), max(h[1] for h in hits)


def side_of(lo, hi, under=False):
    """+1 khi tuyến ở phía dương của mốc, -1 khi ở phía âm.

    Tim tuyến nằm trong mốc thì theo nửa gần hơn; under=True (dầm, sàn) thì luôn coi là ở dưới.
    """
    if lo > 0:
        return -1
    if hi < 0:
        return 1
    return -1 if under or lo + hi > 0 else 1


def gap(lo, hi, half, side):
    """Khe từ mốc tới tuyến có nửa cỡ half; âm là đang đè lên mốc."""
    return (-hi if side > 0 else lo) - half


def shift(lo, hi, half, distance, side):
    """Quãng dời tim tuyến để khe bằng distance. distance âm: sang phía kia của mốc."""
    if distance < 0:
        side, distance = -side, -distance
    return hi + distance + half if side > 0 else lo - distance - half


def parse_mm(text):
    """Số mm người dùng gõ, nhận dấu phẩy hoặc dấu chấm thập phân, nhận số âm."""
    text = text.strip().replace(" ", "")
    try:
        if "," in text and "." in text:
            raise ValueError()
        value = float(text.replace(",", "."))
    except ValueError:
        raise ValueError("Nhập khoảng cách bằng số mm, ví dụ 200 hoặc 187,5.")
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError("Khoảng cách phải là số hữu hạn.")
    return value


def format_mm(value):
    """187.44 → "187,4"; 200.0 → "200"."""
    text = "{:.1f}".format(value)
    if text.endswith(".0"):
        text = text[:-2]
    return "0" if text == "-0" else text.replace(".", ",")
