# -*- coding: utf-8 -*-
"""Editable face-to-face limits, exact joint codes and bounded piece planning."""
from __future__ import unicode_literals
import copy
import hashlib
import json
import math
import re
from duct_segmentation import number
from duct_joint_json import dumps_ascii


def code(value):
    value = (value or '').strip().upper()
    for prefix in ('NẸP ', 'NEP ', 'BÍCH ', 'BICH '):
        if value.startswith(prefix):
            value = value[len(prefix):].strip()
    # User convention: TDF55 is the geometric Type for connection code TDF.
    return 'TDF' if value == 'TDF55' else value


def defaults():
    return dict(minimum_mm=100, pair_rules=[], mappings=[])


def validate(raw):
    if not isinstance(raw, dict):
        raise ValueError('Bảng mối nối phải là một đối tượng cấu hình.')
    result = copy.deepcopy(raw)
    result['minimum_mm'] = number(raw.get('minimum_mm', 100), 'Đốt min')
    if result['minimum_mm'] <= 0:
        raise ValueError('Đốt min phải > 0 mm.')
    for key in ('pair_rules', 'mappings'):
        if not isinstance(raw.get(key, []), list) or any(not isinstance(r, dict) for r in raw.get(key, [])):
            raise ValueError('Bảng {} cần là danh sách các dòng hợp lệ.'.format(key))
    pairs, seen = [], {}
    for row in raw.get('pair_rules', []):
        row = copy.deepcopy(row)
        a, b = code(row.get('a')), code(row.get('b'))
        if not a or not b:
            raise ValueError('Mỗi dòng chiều dài cần đủ đầu A và đầu B.')
        low = row.get('min_mm')
        inherited = low is None or str(low).strip() == ''
        low = result['minimum_mm'] if inherited else number(low, 'L min')
        high = number(row.get('max_mm'), 'L max {}–{}'.format(a, b))
        if low <= 0 or high < low:
            raise ValueError('Cần 0 < L min ≤ L max cho {}–{}.'.format(a, b))
        row.update(a=a, b=b, min_mm=None if inherited else low, max_mm=high)
        # A face-to-face length does not depend on direction: A–B and B–A are one rule.
        key = tuple(sorted((a, b)))
        if key in seen:
            if seen[key] == (row['min_mm'], high):
                continue
            raise ValueError('Trùng quy tắc {}–{} và {}–{} với L khác nhau.'.format(a, b, b, a))
        seen[key] = (row['min_mm'], high)
        pairs.append(row)
    mappings, seen = [], set()
    for row in raw.get('mappings', []):
        row = copy.deepcopy(row)
        joint = code(row.get('code'))
        if not joint or joint in seen:
            raise ValueError('Mã ánh xạ trống hoặc trùng: {}.'.format(joint))
        seen.add(joint)
        value = row.get('span_mm')
        span = None if value is None or str(value).strip() == '' else number(value, 'Chiều dài chiếm chỗ mối nối')
        if span is not None and span < 0:
            raise ValueError('Chiều dài mối nối phải ≥ 0.')
        row.update(code=joint, span_mm=span)
        for key in ('family_type','duplicate_as','dimension_parameter'):
            row[key] = (row.get(key) or '').strip()
        if row.get('duplicate_as'):
            if not row.get('dimension_parameter'):
                raise ValueError('Duplicate Type cần tên Parameter kích thước bích để kiểm chứng hình học.')
            row['dimension_mm'] = number(row.get('dimension_mm'), 'Kích thước bích')
            if row['dimension_mm'] <= 0:
                raise ValueError('Kích thước bích phải > 0.')
        else:
            row['dimension_mm'] = None
        mappings.append(row)
    # The matrix is always used for rectangular ducts and always symmetric; older
    # payloads may still carry these flags.
    result.pop('enabled', None)
    result.pop('symmetric', None)
    result.update(pair_rules=pairs, mappings=mappings)
    return result


def revision(specs, config):
    value = dict(matrix=validate(config), ordinary=specs.get('ordinary'), fire=specs.get('fire'))
    return hashlib.sha256(dumps_ascii(value, sort_keys=True,
                                    separators=(',', ':')).encode('utf-8')).hexdigest()[:16]


def limit(config, a, b):
    a, b = code(a), code(b)
    for row in config['pair_rules']:
        if (row['a'], row['b']) in ((a, b), (b, a)):
            result = copy.deepcopy(row)
            result.update(a=a,b=b)
            if result.get('min_mm') is None:
                result['min_mm'] = config['minimum_mm']
            return result
    raise ValueError('Thiếu chiều dài cho {}–{}; bổ sung trong MepConfig.'.format(a, b))


def specification(specs, size_mm, kind='ordinary', ei='', group=None):
    """The one band row for a size; ``group`` (spec group id) limits the rows to that group."""
    matches = []
    for row in specs.get(kind, []):
        if group is not None and row.get('group') != group:
            continue
        if kind == 'fire' and ei not in [s.strip().upper() for s in row.get('ei_label', '').split(',')]:
            continue
        ok = True
        for key, op_key, is_min in (('min_mm', 'min_op', True), ('max_mm', 'max_op', False)):
            if row.get(key) is None:
                continue
            bound = number(row[key], 'Cận quy cách')
            inclusive = '=' in row.get(op_key, '')
            delta = size_mm - bound if is_min else bound - size_mm
            if delta < -1e-7 or (not inclusive and delta <= 1e-7):
                ok = False
        if ok:
            matches.append(row)
    if len(matches) != 1:
        where = ''
        if group is not None:
            import duct_spec_groups
            where = ' nhóm "{}"'.format(duct_spec_groups.label(specs, group))
        raise ValueError('W={:.2f}, {} {}{} khớp {} dòng quy cách; cần đúng một.'.format(
            size_mm, kind, ei, where, len(matches)))
    row = copy.deepcopy(matches[0])
    row['code'] = code(row.get('joint_type'))
    if not row['code']:
        raise ValueError('Chưa có mối nối trong dòng quy cách.')
    row['thickness_mm'] = number(row.get('thickness_mm'), 'Độ dày tôn')
    if row['thickness_mm'] <= 0:
        raise ValueError('Độ dày tôn phải > 0.')
    return row


def plan(total, config, a, internal, b, span=0, equal=False):
    """Minimize piece count. Internal joints occupy span; lengths are face-to-face.

    First/last pairs are independent; all middle pieces use internal/internal.
    Equal mode requires one common length satisfying every applicable interval.
    """
    total, span = number(total, 'L tuyến'), number(span, 'L mối nối')
    if total <= 0 or span < 0:
        raise ValueError('Chiều dài tuyến hoặc mối nối không hợp lệ.')
    # Missing end/end does not prevent a valid multi-piece solution.
    missing = []
    try:
        single = limit(config, a, b)
        if single['min_mm']-1e-5 <= total <= single['max_mm']+1e-5:
            return [dict(single, length_mm=total)]
    except ValueError as ex:
        missing.append(str(ex))
    first, last = limit(config, a, internal), limit(config, internal, b)
    for count in range(2, 1001):
        if count == 2:
            rows = [first, last]
        else:
            middle = limit(config, internal, internal)
            rows = [first] + [middle]*(count-2) + [last]
        available = total - span*(count-1)
        lows = [r['min_mm'] for r in rows]
        highs = [r['max_mm'] for r in rows]
        if available < sum(lows)-1e-5:
            # Positive minimum and span imply every subsequent count is larger.
            break
        if available > sum(highs)+1e-5:
            continue
        if equal:
            value = available/count
            if any(value < lo-1e-5 or value > hi+1e-5 for lo, hi in zip(lows, highs)):
                continue
            lengths = [value]*count
        else:
            lengths = list(lows)
            remaining = available-sum(lengths)
            for i in range(count):
                extra = min(remaining, highs[i]-lengths[i])
                lengths[i] += extra
                remaining -= extra
        return [dict(row, length_mm=value) for row, value in zip(rows, lengths)]
    raise ValueError('Không có phương án ≤1000 đốt đáp ứng giới hạn hai đầu và L min/max.')
