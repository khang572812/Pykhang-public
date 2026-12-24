# -*- coding: utf-8 -*-
"""Copy khoảng cách của một cụm tuyến mẫu sang cụm tuyến khác (hàm thuần, không Revit).

Mỗi tuyến là dict trong mặt cắt ngang tuyến: id, u (ngang), v (đứng), hu, hv (nửa
kích thước theo u, v). Cùng đơn vị (feet trong Revit, mm trong test).

- Cụm nằm hàng ngang (trải theo u nhiều hơn v): chép khe mép–mép theo u và chênh đáy theo v.
- Cụm xếp chồng (trải theo v nhiều hơn): chép khe mép–mép theo v và chênh tim theo u.
Ghép cặp theo thứ tự dọc phương chính; lấy chiều xuôi hoặc ngược sao cho cỡ khớp nhất.
"""
import math


def _main_cross(row):
    return ("u", "hu", "v", "hv") if row else ("v", "hv", "u", "hu")


def _cross_ref(item, row):
    # Hàng ngang: canh theo đáy (cùng giá treo). Xếp chồng: canh theo tim.
    return item["v"] - item["hv"] if row else item["u"]


def source_pattern(items):
    """Đọc mẫu khoảng cách từ cụm mẫu. Trả dict dùng cho plan_copy."""
    if len(items) < 2:
        raise ValueError("Cụm mẫu cần ít nhất 2 tuyến.")
    spread_u = max(i["u"] for i in items) - min(i["u"] for i in items)
    spread_v = max(i["v"] for i in items) - min(i["v"] for i in items)
    row = spread_u >= spread_v
    main, hmain, _, _ = _main_cross(row)
    ordered = sorted(items, key=lambda i: i[main])
    steps = []
    for a, b in zip(ordered, ordered[1:]):
        steps.append((b[main] - a[main] - a[hmain] - b[hmain],
                      _cross_ref(b, row) - _cross_ref(a, row)))
    return {"row": row, "sizes": [(i["hu"], i["hv"]) for i in ordered], "steps": steps}


def _mismatch(sizes, ordered):
    return sum(abs(s[0] - t["hu"]) + abs(s[1] - t["hv"]) for s, t in zip(sizes, ordered))


def plan_copy(pattern, targets, anchor_id):
    """Trả {id: (du, dv)} để dời cụm đích theo mẫu; tuyến anchor_id đứng yên."""
    if len(targets) != len(pattern["sizes"]):
        raise ValueError("Cụm mẫu có {} tuyến, cụm cần dàn có {} tuyến.".format(
            len(pattern["sizes"]), len(targets)))
    row = pattern["row"]
    main, hmain, cross, hcross = _main_cross(row)
    ordered = sorted(targets, key=lambda i: i[main])
    sizes, steps = pattern["sizes"], pattern["steps"]
    reversed_sizes = list(reversed(sizes))
    if _mismatch(reversed_sizes, ordered) < _mismatch(sizes, ordered):
        # Cụm đích quay ngược so với mẫu: đi mẫu từ cuối về đầu.
        steps = [(gap, -offset) for gap, offset in reversed(steps)]

    layout = [(0.0, 0.0)]  # (main tim, cross ref) theo cỡ thật của cụm đích
    for (gap, offset), a, b in zip(steps, ordered, ordered[1:]):
        prev_main, prev_ref = layout[-1]
        layout.append((prev_main + a[hmain] + gap + b[hmain], prev_ref + offset))

    anchor_index = next((n for n, i in enumerate(ordered) if i["id"] == anchor_id), None)
    if anchor_index is None:
        raise ValueError("Tuyến mốc không nằm trong cụm cần dàn.")
    anchor = ordered[anchor_index]
    shift_main = anchor[main] - layout[anchor_index][0]
    shift_ref = _cross_ref(anchor, row) - layout[anchor_index][1]

    moves = {}
    for item, (pos_main, pos_ref) in zip(ordered, layout):
        new_main = pos_main + shift_main
        new_cross = pos_ref + shift_ref + (item[hcross] if row else 0.0)
        d_main = new_main - item[main]
        d_cross = new_cross - item[cross]
        moves[item["id"]] = (d_main, d_cross) if row else (d_cross, d_main)
    return moves


def align_segment(start, end, direction):
    """Nắn đoạn (start, end) song song với hướng mốc `direction` (vector đơn vị).

    Giữ trung điểm và độ dài chiếu lên hướng mốc (các đầu giữ nguyên station dọc tuyến),
    giữ chiều start→end. Trả (start mới, end mới, góc lệch ban đầu theo độ). Tuple 3 số.
    """
    delta = [e - s for s, e in zip(start, end)]
    length = math.sqrt(sum(c * c for c in delta))
    if length <= 0:
        raise ValueError("Đoạn tuyến có độ dài 0.")
    along = sum(c * d for c, d in zip(delta, direction))
    cos_angle = min(1.0, abs(along) / length)
    angle = math.degrees(math.acos(cos_angle))
    middle = [(s + e) * 0.5 for s, e in zip(start, end)]
    half = [d * along * 0.5 for d in direction]  # along mang dấu: giữ chiều start→end
    new_start = tuple(m - h for m, h in zip(middle, half))
    new_end = tuple(m + h for m, h in zip(middle, half))
    return new_start, new_end, angle
