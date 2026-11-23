# -*- coding: utf-8 -*-
"""Fixed-stock, mapped-joint planning with protected Tap footprints (pure Python)."""
from __future__ import unicode_literals
import bisect
from collections import deque
from duct_segmentation import number
import duct_joint_rules as rules

EPS = 0.00001
CLEARANCE = 1.0  # API connection-point safety, not a fabrication allowance.


def plan(total_mm, matrix, a, b, preferred, mappings, taps=None,
         max_states=40000, max_edges=10000000):
    """Use configured pair maxima as full stock lengths, never equalize pieces.

    Internal joint stations are centers; each adjacent half-span is subtracted
    to obtain face-to-face piece length. Critical positions propagate through
    full/minimum lengths in either direction. A bounded DAG search minimizes
    partial pieces, discarded stock, long-Tap cuts, pieces and flange changes.
    Search-budget exhaustion is explicit; no approximate plan is applied.
    """
    total = number(total_mm, 'L tuyến')
    if total <= 0:
        raise ValueError('L tuyến phải lớn hơn 0.')
    matrix = rules.validate(matrix)
    preferred, a, b = rules.code(preferred), rules.code(a), rules.code(b)
    maps = dict((rules.code(key), value) for key, value in mappings.items())
    if not maps:
        raise ValueError('Chưa có Family bích đã kiểm tra để xếp khổ tôn.')
    codes = sorted(maps)
    spans = dict((key, number(maps[key].get('span_mm'), 'Span bích ' + key)) for key in codes)
    if any(value < 0 for value in spans.values()):
        raise ValueError('Span bích phải không âm.')
    labels = dict((key, key) for key in codes)
    labels.update({'@start': a, '@end': b})
    spans.update({'@start': 0.0, '@end': 0.0})
    pair = {}
    for left in ['@start'] + codes:
        for right in codes + ['@end']:
            try:
                pair[left, right] = rules.limit(matrix, labels[left], labels[right])
            except ValueError:
                continue
    if not pair:
        raise ValueError('Thiếu các cặp chiều dài mặt nối trong MEP Config.')
    stock_max = max(row['max_mm'] for row in pair.values())
    zones = []
    for raw in taps or []:
        zone = dict(raw)
        lo, hi = sorted([number(raw['start_mm'], 'Đầu chân Tap'), number(raw['end_mm'], 'Cuối chân Tap')])
        zone.update(start_mm=max(0.0, lo), end_mm=min(total, hi),
                    raw_start_mm=lo, raw_end_mm=hi,
                    long_tap=hi-lo > stock_max+EPS)
        zone['station_mm'] = number(raw['station_mm'], 'Connector Tap')
        if zone['start_mm'] > zone['end_mm'] or not 0 <= zone['station_mm'] <= total:
            raise ValueError('Chân Tap nằm ngoài trục host.')
        zones.append(zone)

    def allowed(x, key):
        half = spans[key]/2.0
        if x-half <= EPS or x+half >= total-EPS:
            return False
        for zone in zones:
            # Even the long-foot exception must preserve its actual host port.
            if x-half-CLEARANCE < zone['station_mm'] < x+half+CLEARANCE:
                return False
            if not zone['long_tap'] and x+half > zone['start_mm']+EPS and x-half < zone['end_mm']-EPS:
                return False
        return True

    def cost(previous, left, x, right, y, row):
        length = y-x-(spans[left]+spans[right])/2.0
        waste = max(0.0, row['max_mm']-length)
        partial = int(waste > 0.001)
        long_hits = 0
        if right != '@end':
            for zone in zones:
                if zone['long_tap'] and y+spans[right]/2 > zone['start_mm']+EPS and y-spans[right]/2 < zone['end_mm']-EPS:
                    long_hits += 1
        return (previous[0]+partial, round(previous[1]+waste, 6), previous[2]+long_hits,
                previous[3]+1, previous[4]+int(right not in ('@end', preferred)),
                round(previous[5]+waste*(total-x), 6))

    def materialize(terminal, back, scores, count):
        pieces, joints = [], []
        state = terminal
        while state != (0.0, '@start'):
            previous, row = back[state]
            x, left = previous
            y, right = state
            length = y-x-(spans[left]+spans[right])/2.0
            piece = dict(row, length_mm=length, full_stock=abs(length-row['max_mm']) <= .001,
                         start_mm=x+spans[left]/2.0, end_mm=y-spans[right]/2.0)
            pieces.append(piece)
            if right != '@end':
                joints.append(dict(code=right, station_mm=y, mapping=dict(maps[right])))
            state = previous
        pieces.reverse(); joints.reverse()
        return dict(pieces=pieces, joints=joints, tap_zones=zones,
                    score=list(scores[terminal]), states=count,
                    full_count=sum(1 for p in pieces if p['full_stock']),
                    partial_count=sum(1 for p in pieces if not p['full_stock']))

    # Exact full-stock solutions need no partial-station expansion.
    start, terminal = (0.0, '@start'), (round(total, 6), '@end')
    scores, back = {start: (0, 0.0, 0, 0, 0, 0.0)}, {}
    queue = deque([start])
    while queue:
        state = queue.popleft()
        x, left = state
        if left == '@end' or scores[state][3] >= 1000:
            continue
        for right in codes + ['@end']:
            row = pair.get((left, right))
            if row is None:
                continue
            y = round(x+row['max_mm']+(spans[left]+spans[right])/2.0, 6)
            if right == '@end':
                if abs(y-total) > EPS:
                    continue
                y = terminal[0]
            elif not allowed(y, right):
                continue
            target = (y, right)
            rank = cost(scores[state], left, x, right, y, row)
            if target not in scores or rank < scores[target]:
                scores[target], back[target] = rank, (state, row)
                queue.append(target)
            if len(scores) > max_states:
                raise ValueError('Vượt giới hạn tìm tổ hợp khổ tôn; kiểm tra số mã bích/chiều dài cấu hình.')
    if terminal in scores:
        return materialize(terminal, back, scores, len(scores))

    # A full-stock prefix plus a valid final remainder bounds the exact search.
    # Only partial-count/waste bounds are used; all tie-breakers remain in cost().
    bound = None
    for state, previous in scores.items():
        x, left = state
        row = pair.get((left, '@end'))
        if row is None or previous[3] >= 1000:
            continue
        length = terminal[0]-x-spans[left]/2.0
        if row['min_mm']-EPS <= length <= row['max_mm']+EPS:
            candidate = cost(previous, left, x, '@end', terminal[0], row)[:2]
            if bound is None or candidate < bound:
                bound = candidate

    nodes = set([start, terminal])
    queue, seen = deque(), set()
    def seed(x, key, directions=(1, -1)):
        x = round(x, 6)
        if key not in ('@start', '@end') and not allowed(x, key):
            return
        nodes.add((x, key))
        for direction in directions:
            marker = (x, key, direction)
            if marker not in seen:
                seen.add(marker); queue.append(marker)
        if len(nodes) > max_states:
            raise ValueError('Vượt giới hạn vị trí xếp khổ tôn; chưa áp dụng phương án gần đúng.')
    seed(0.0, '@start', (1,)); seed(total, '@end', (-1,))
    for key in codes:
        half = spans[key]/2.0
        for zone in zones:
            for point in (zone['start_mm']-half, zone['end_mm']+half,
                          zone['station_mm']-half-CLEARANCE, zone['station_mm']+half+CLEARANCE):
                seed(point, key)
    while queue:
        x, key, direction = queue.popleft()
        others = codes + (['@end'] if direction == 1 else ['@start'])
        for other in others:
            left, right = (key, other) if direction == 1 else (other, key)
            row = pair.get((left, right))
            if row is None:
                continue
            for length in set([row['min_mm'], row['max_mm']]):
                y = x+direction*(length+(spans[left]+spans[right])/2.0)
                if other == '@start' or other == '@end':
                    continue
                seed(y, other, (direction,))

    by_code = dict((key, []) for key in codes + ['@end'])
    for x, key in nodes:
        if key in by_code:
            by_code[key].append(x)
    for values in by_code.values():
        values.sort()
    scores, back, edges = {start: (0, 0.0, 0, 0, 0, 0.0)}, {}, 0
    for state in sorted(nodes):
        if state not in scores or state[1] == '@end' or scores[state][3] >= 1000:
            continue
        previous = scores[state]
        if bound is not None and previous[:2] > bound:
            continue
        x, left = state
        for right in codes + ['@end']:
            row = pair.get((left, right))
            if row is None:
                continue
            half = (spans[left]+spans[right])/2.0
            values = by_code[right]
            minimum = row['min_mm']
            if bound is not None:
                if previous[0] == bound[0]:
                    minimum = max(minimum, row['max_mm']-.001)
                elif previous[0]+1 == bound[0]:
                    # One rounding step in cost() must not prune a tied plan.
                    waste = max(.001, bound[1]-previous[1]+.000001)
                    minimum = max(minimum, row['max_mm']-waste)
            lo = bisect.bisect_left(values, x+minimum+half-EPS)
            hi = bisect.bisect_right(values, x+row['max_mm']+half+EPS)
            for index in range(lo, hi):
                edges += 1
                if edges > max_edges:
                    raise ValueError('Vượt giới hạn tổ hợp bích/khổ tôn; chưa áp dụng phương án gần đúng.')
                y = values[index]
                target = (y, right)
                rank = cost(scores[state], left, x, right, y, row)
                if bound is not None and rank[:2] > bound:
                    continue
                if target not in scores or rank < scores[target]:
                    scores[target], back[target] = rank, (state, row)
                    if target == terminal:
                        bound = rank[:2]
    if terminal not in scores:
        raise ValueError('Không có phương án đủ khổ/đoạn bù đáp ứng bích, đốt min và vùng tránh chân Tap.')
    return materialize(terminal, back, scores, len(nodes))
