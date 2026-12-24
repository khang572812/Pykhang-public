# -*- coding: utf-8 -*-
"""Pure view-plane layout and input helpers for Pykhang Manage."""
import math
from bisect import bisect_right


def finite_number(value, minimum=None, maximum=None):
    number = float(value)
    if math.isnan(number) or math.isinf(number):
        raise ValueError(u"Giá trị phải là số hữu hạn.")
    if minimum is not None and number < minimum:
        raise ValueError(u"Giá trị nhỏ nhất: {}".format(minimum))
    if maximum is not None and number > maximum:
        raise ValueError(u"Giá trị lớn nhất: {}".format(maximum))
    return number


def positive_count(value):
    number = finite_number(value, 1, 100)
    if number != int(number):
        raise ValueError(u"Số bản sao phải là số nguyên từ 1 đến 100.")
    return int(number)


def unique_name(base, used):
    """Reserve a unique name; Revit names compare case-insensitively."""
    base = base.strip()
    if not base:
        raise ValueError(u"Tên không được để trống.")
    occupied = set(x.lower() for x in used)
    candidate, suffix = base, 1
    while candidate.lower() in occupied:
        candidate = u"{} ({})".format(base, suffix)
        suffix += 1
    used.add(candidate)
    return candidate


def storey_index(elevations, start, end, tolerance=0.003):
    """Index of the storey holding a run from start to end (x, y, z), feet.

    A run hanging under a floor belongs to the storey below it. A run of 30 degrees
    or steeper that passes through a level has no single storey: returns None.
    ``elevations`` must be sorted ascending.
    """
    def storey(z):
        return max(0, bisect_right(elevations, z) - 1)

    low, high = sorted((start[2], end[2]))
    length = sum((a - b) ** 2 for a, b in zip(start, end)) ** 0.5
    if length and (high - low) >= 0.5 * length:
        bottom, top = storey(low + tolerance), storey(high - tolerance)
        return bottom if bottom == top else None
    return storey((low + high) / 2.0 + tolerance)


def parse_color(value):
    value = value.strip().lstrip('#')
    if len(value) != 6:
        raise ValueError(u"Màu phải có dạng #38BDF8.")
    try:
        return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        raise ValueError(u"Màu phải có dạng #38BDF8.")


def reference_offset(reference, current, mode):
    """Spans: (id,xmin,ymin,xmax,ymax,origin_x,origin_y). Reference stays fixed."""
    if len(reference) != 7 or len(current) != 7:
        raise ValueError(u"Không đo được vật mốc/đối tượng.")
    if mode == 'left':
        return reference[1] - current[1], 0.0
    if mode == 'right':
        return reference[3] - current[3], 0.0
    if mode == 'top':
        return 0.0, reference[4] - current[4]
    if mode == 'bottom':
        return 0.0, reference[2] - current[2]
    if mode == 'middle':
        return 0.0, (reference[2] + reference[4] - current[2] - current[4]) / 2.0
    if mode == 'center':
        return (reference[1] + reference[3] - current[1] - current[3]) / 2.0, 0.0
    if mode == 'origin_row':
        return 0.0, reference[6] - current[6]
    if mode == 'origin_column':
        return reference[5] - current[5], 0.0
    raise ValueError(u"Chế độ căn lề không hợp lệ.")


def even_center_offsets(items):
    """Equal center spacing, preserving both extremes; items are (id, center)."""
    if len(items) < 3:
        raise ValueError(u'Hãy chọn ít nhất 3 đối tượng để dàn đều.')
    if len(set(item[0] for item in items)) != len(items):
        raise ValueError(u'Danh sách dàn đều có đối tượng trùng.')
    ordered = sorted([(key, finite_number(center)) for key, center in items], key=lambda x: (x[1], x[0]))
    first, last = ordered[0][1], ordered[-1][1]
    if last - first < 1e-8:
        raise ValueError(u'Các tim đang trùng nhau theo hướng dàn. Hãy kéo giãn hai vật ngoài cùng trước.')
    step = (last - first) / (len(ordered) - 1)
    return dict((key, 0.0 if index in (0, len(ordered) - 1) else first + index * step - current)
                for index, (key, current) in enumerate(ordered))


def layout_offsets(boxes, mode):
    """Return {key: (dx,dy)} from view-space (key,xmin,ymin,xmax,ymax).

    Edge alignment uses selection extrema. Center alignment uses the center of
    the selection's envelope. Distribution preserves both outer items and
    equalizes clear gaps, accounting for different item widths/heights.
    """
    modes = ('left', 'right', 'top', 'bottom', 'center', 'middle',
             'horizontal', 'vertical')
    if mode not in modes:
        raise ValueError(u"Chế độ căn chỉnh không hợp lệ.")
    if len(boxes) < (3 if mode in ('horizontal', 'vertical') else 2):
        raise ValueError(u"Cần ít nhất {} đối tượng.".format(
            3 if mode in ('horizontal', 'vertical') else 2))
    for box in boxes:
        coords = [finite_number(x) for x in box[1:]]
        if len(coords) != 4 or coords[0] > coords[2] or coords[1] > coords[3]:
            raise ValueError(u"Phạm vi đối tượng không hợp lệ.")
    horizontal = mode in ('left', 'right', 'center', 'horizontal')
    low, high = (1, 3) if horizontal else (2, 4)
    result = {}
    if mode in ('horizontal', 'vertical'):
        ordered = sorted(boxes, key=lambda b: ((b[low] + b[high]) / 2.0, b[0]))
        span = ordered[-1][high] - ordered[0][low]
        gap = (span - sum(b[high] - b[low] for b in ordered)) / (len(boxes) - 1)
        if gap < -1e-8:
            raise ValueError(u"Không đủ khoảng trống để phân bố đều; hãy kéo giãn hai đối tượng ngoài cùng.")
        position = ordered[0][low]
        for box in ordered:
            delta = position - box[low]
            result[box[0]] = (delta, 0.0) if horizontal else (0.0, delta)
            position += box[high] - box[low] + gap
    else:
        lo = min(b[low] for b in boxes)
        hi = max(b[high] for b in boxes)
        target = lo if mode in ('left', 'bottom') else hi
        if mode in ('center', 'middle'):
            target = (lo + hi) / 2.0
        for box in boxes:
            anchor = box[low] if mode in ('left', 'bottom') else box[high]
            if mode in ('center', 'middle'):
                anchor = (box[low] + box[high]) / 2.0
            delta = target - anchor
            result[box[0]] = (delta, 0.0) if horizontal else (0.0, delta)
    return result
