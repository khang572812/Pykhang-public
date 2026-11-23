# -*- coding: utf-8 -*-
"""Pure geometry for parallel, horizontal multi-service support assemblies (mm)."""
from __future__ import division, unicode_literals
import math
from support_distribution import fixed_stations


def number(value, label, minimum=0.0, allow_zero=False):
    if isinstance(value, bool):
        raise ValueError('{} không hợp lệ.'.format(label))
    value = float(value)
    if math.isnan(value) or math.isinf(value) or value < minimum or (not allow_zero and value == 0):
        raise ValueError('{} không hợp lệ.'.format(label))
    return value


def normalize_options(values):
    result = dict(values)
    for key, label, minimum, zero in [
        ('spacing_mm', 'Bước giá đỡ', 0, False),
        ('end_mm', 'Lùi hai đầu', 0, True),
        ('overhang_mm', 'Dư mỗi đầu xà', 50, False),
        ('tier_mm', 'Dung sai chia tầng', 0, False),
        ('section_mm', 'Cao tiết diện U', 30, False),
        ('rod_mm', 'Đường kính ty', 4, False),
        ('rod_height_mm', 'Chiều cao neo thủ công', 0, False)]:
        result[key] = number(values.get(key), label, minimum, zero)
    if result['tier_mm'] > 10:
        raise ValueError('Dung sai đáy cùng tầng chỉ được từ lớn hơn 0 đến 10 mm.')
    if result['spacing_mm'] < 50:
        raise ValueError('Bước giá đỡ phải từ 50 mm để tránh bố trí trùng.')
    if result['overhang_mm'] <= 30 + result['rod_mm'] / 2:
        raise ValueError('Dư đầu xà không đủ chỗ cho ty ngoài bao tuyến.')
    return result


def dot(point, axis):
    return sum(a * b for a, b in zip(point, axis))


def make_plan(records, values):
    options = normalize_options(values)
    if len(records) < 2 or len(set(r['uid'] for r in records)) != len(records):
        raise ValueError('Chọn ít nhất hai tuyến khác nhau cho một cụm giá đỡ.')
    records = sorted(records, key=lambda r: r['uid'])
    first = records[0]
    dx, dy = first['end'][0]-first['start'][0], first['end'][1]-first['start'][1]
    norm = math.hypot(dx, dy)
    if norm < 1:
        raise ValueError('Tuyến tham chiếu không có phương ngang hợp lệ.')
    axis = [dx/norm, dy/norm, 0.0]
    if axis[0] < -1e-8 or (abs(axis[0]) <= 1e-8 and axis[1] < 0):
        axis = [-v for v in axis]
    across = [-axis[1], axis[0], 0.0]
    lanes = []
    for record in records:
        p, q = record['start'], record['end']
        if len(p) != 3 or len(q) != 3:
            raise ValueError('Tọa độ tuyến không đủ ba chiều.')
        for v in list(p)+list(q):
            number(v, 'Tọa độ', -1e12, True)
        if abs(p[2]-q[2]) > .1:
            raise ValueError('ID {}: chế độ nhiều tuyến hiện cần đoạn thẳng nằm ngang.'.format(record['id']))
        length = math.hypot(q[0]-p[0], q[1]-p[1])
        if length < 1 or abs(((q[0]-p[0])*across[0]+(q[1]-p[1])*across[1])) > .1:
            raise ValueError('ID {}: các tuyến phải song song để dùng chung xà.'.format(record['id']))
        width = number(record['width_mm'], 'Chiều rộng tuyến')
        height = number(record['height_mm'], 'Chiều cao tuyến')
        insulation = number(record.get('insulation_mm', 0), 'Bảo ôn', 0, True) if options.get('insulation', True) else 0.0
        lateral = (dot(p, across)+dot(q, across))*.5
        center_z = (p[2]+q[2])*.5
        lanes.append(dict(uid=record['uid'], id=record['id'], kind=record['kind'],
                          lo=min(dot(p,axis), dot(q,axis)), hi=max(dot(p,axis),dot(q,axis)),
                          lateral=lateral, left=lateral-width*.5-insulation,
                          right=lateral+width*.5+insulation,
                          bottom=center_z-height*.5-insulation,
                          top=center_z+height*.5+insulation,
                          diameter=width+2*insulation))
    start, end = max(r['lo'] for r in lanes), min(r['hi'] for r in lanes)
    if end-start < 1:
        raise ValueError('Các tuyến không có đoạn chiều dài chung để đặt giá.')
    for i, a in enumerate(lanes):
        for b in lanes[i+1:]:
            if min(a['right'],b['right'])-max(a['left'],b['left']) > .1 and min(a['top'],b['top'])-max(a['bottom'],b['bottom']) > .1:
                raise ValueError('Bao ngoài hai tuyến {} và {} đang chồng nhau; xử lý va chạm trước khi gom giá.'.format(a['id'],b['id']))
    stations = [start+s for s in fixed_stations(end-start, options['end_mm'], options['spacing_mm'])]
    left, right = min(r['left'] for r in lanes), max(r['right'] for r in lanes)
    tiers = []
    for lane in sorted(lanes, key=lambda r: (r['bottom'], r['uid'])):
        if not tiers or lane['bottom']-tiers[-1]['bottom'] > options['tier_mm']:
            tiers.append(dict(bottom=lane['bottom'], lanes=[]))
        tiers[-1]['lanes'].append(lane)
    for lower, upper in zip(tiers, tiers[1:]):
        if upper['bottom']-options['section_mm']-30 < max(l['top'] for l in lower['lanes'])-.1:
            raise ValueError('Hai tầng không đủ khoảng trống cho tiết diện xà U đã chọn; cần đổi cao độ hoặc chọn cụm khác.')
    span = right-left+2*options['overhang_mm']
    center = (left+right)*.5
    if len(stations)*len(tiers) > 2000:
        raise ValueError('Một lượt tối đa 2.000 xà; giảm vùng chọn hoặc tăng bước.')
    clamps = sum(1 for l in lanes if l['kind'] == 'Pipe')*len(stations) if options.get('clamps') else 0
    return dict(axis=axis, across=across, center=center, span_mm=span,
                common_start=start, common_end=end, stations=stations, tiers=tiers,
                bar_count=len(stations)*len(tiers), clamp_count=clamps,
                rod_lateral=[center-span*.5+30, center+span*.5-30], options=options)


def world_point(plan, station, lateral, z):
    return [plan['axis'][i]*station+plan['across'][i]*lateral if i < 2 else z for i in range(3)]
