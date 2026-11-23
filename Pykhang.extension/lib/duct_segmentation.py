# -*- coding: utf-8 -*-
"""Pure duct splitting rules and length planning; no Revit dependencies."""
from __future__ import unicode_literals

import math


def number(value, label):
    if isinstance(value, bool):
        raise ValueError('{} phải là số hữu hạn.'.format(label))
    try:
        result = float(value)
    except (ValueError, TypeError):
        raise ValueError('{} chưa cấu hình hoặc không hợp lệ.'.format(label))
    if math.isnan(result) or math.isinf(result):
        raise ValueError('{} phải là số hữu hạn.'.format(label))
    return result


def shape_key(value):
    val = (value or '').strip().lower()
    if val in ('rect', 'rectangular', 'chữ nhật', 'chu nhat', ''):
        return 'rect'
    if val in ('round', 'circular', 'tròn', 'tron'):
        return 'round'
    return None


def _present(value):
    return value is not None and str(value).strip() != ''


def resolve_rule(mep_config, shape, size_mm):
    """Use the existing MepConfig duct bands: lower exclusive, upper inclusive.

    A matched band inherits blank fields from the common duct settings. If
    bands for this shape exist, gaps/overlaps are errors, never guessed values.
    Size is max(W,H) for rectangular duct and D for round duct.
    """
    if not isinstance(mep_config, dict):
        raise ValueError('Cấu hình MepConfig không hợp lệ.')
    qs = mep_config.get('quantity_setup', {})
    if not isinstance(qs, dict) or not isinstance(qs.get('duct'), dict):
        raise ValueError('MepConfig → Ống gió → Gia công: chưa cấu hình phân đốt.')
    duct = qs['duct']
    bands = duct.get('bands', [])
    if bands is None:
        bands = []
    if not isinstance(bands, list):
        raise ValueError('Bảng phân đốt MepConfig không phải danh sách.')
    if shape not in ('rect', 'round'):
        raise ValueError('Chỉ hỗ trợ ống chữ nhật và tròn.')
    size = number(size_mm, 'Kích thước ống')
    matches, relevant = [], 0
    for index, band in enumerate(bands):
        if not isinstance(band, dict) or shape_key(band.get('shape')) is None:
            raise ValueError('Dòng {} của bảng phân đốt không hợp lệ.'.format(index + 1))
        if shape_key(band.get('shape')) != shape:
            continue
        relevant += 1
        lo = number(band['min_val'], 'Cận dưới') if _present(band.get('min_val')) else None
        hi = number(band['max_val'], 'Cận trên') if _present(band.get('max_val')) else None
        if lo is not None and (lo < 0 or (hi is not None and lo >= hi)):
            raise ValueError('Dải phân đốt {} có cận sai.'.format(index + 1))
        if hi is not None and hi <= 0:
            raise ValueError('Cận trên phân đốt phải > 0.')
        if (lo is None or size > lo + 1e-7) and (hi is None or size <= hi + 1e-7):
            matches.append((index, band))
    if relevant and len(matches) != 1:
        raise ValueError('Kích thước {:.3f} mm khớp {} dải phân đốt; cần đúng một dải.'.format(size, len(matches)))
    row = matches[0][1] if matches else {}
    def get(field):
        return row.get(field) if _present(row.get(field)) else duct.get(field)
    length = number(get('standard_length_mm'), 'Chiều dài đốt chuẩn')
    minimum = number(get('min_remainder_mm'), 'Đốt ngắn tối thiểu')
    if length <= 100 or minimum < 0 or minimum >= length:
        raise ValueError('Cần L chuẩn > 100 mm và 0 ≤ Đốt min < L chuẩn.')
    return dict(standard_length_mm=length, min_remainder_mm=minimum,
                joint_type=get('joint_type') or '',
                source='MepConfig / dòng {}'.format(matches[0][0] + 1) if matches else 'MepConfig / thông số chung')


def legacy_rule(rules, size_mm):
    if not isinstance(rules, list) or not rules:
        raise ValueError('Bảng riêng chưa có quy tắc.')
    matches = []
    for row in rules:
        if not isinstance(row, dict):
            raise ValueError('Dòng quy tắc không hợp lệ.')
        lo, hi, distance = [number(row.get(k), k) for k in ('min', 'max', 'dist')]
        if lo < 0 or hi <= lo or distance <= 100:
            raise ValueError('Bảng riêng cần 0 ≤ min < max, chiều dài > 100 mm.')
        if lo + 1e-7 < size_mm <= hi + 1e-7:
            matches.append(distance)
    if len(matches) != 1:
        raise ValueError('Kích thước ống phải khớp đúng một dòng bảng riêng.')
    return matches[0]


def plan_lengths(total_mm, standard_mm, minimum_mm, equal=False):
    """Keep every split piece <= standard; rebalance the last two if needed."""
    total, standard, minimum = [number(v, k) for v, k in
                                ((total_mm, 'L ống'), (standard_mm, 'L chuẩn'), (minimum_mm, 'Đốt min'))]
    if total <= 0 or standard <= 100 or minimum < 0 or minimum >= standard:
        raise ValueError('Chiều dài hoặc đốt min không hợp lệ.')
    if total <= standard + 1e-4:
        return [total]
    count = int(math.ceil((total - 1e-4) / standard))
    if count > 1000:
        raise ValueError('Vượt 1000 đốt trên một ống; kiểm tra chiều dài cấu hình.')
    if total / count < minimum - 1e-4:
        raise ValueError('Không thể đồng thời đáp ứng chiều dài chuẩn và đốt min.')
    if equal:
        return [total / count] * count
    pieces = [standard] * (count - 1) + [total - standard * (count - 1)]
    if pieces[-1] < minimum - 1e-4:
        pair = pieces[-2] + pieces[-1]
        # Redistribute more than two only when a large configured minimum needs it.
        start = count - 2
        while pair / (count - start) < minimum - 1e-4:
            start -= 1
            pair += pieces[start]
        pieces[start:] = [pair / (count - start)] * (count - start)
    return pieces
