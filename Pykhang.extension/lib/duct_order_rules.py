# -*- coding: utf-8 -*-
"""Explicit project order mappings. Missing fabrication facts are never defaults."""
from __future__ import unicode_literals
import copy
import re

MODES = ('mitered', 'radius', 'neck', 'exclude', 'pending')
POLICIES = ('ask', 'per_element', 'highest', 'parameter')
EI_VALUES = ('EI30', 'EI45', 'EI60', 'EI90', 'EI120')

# Labels shown in MEP Setting and in its Excel export.
MODE_LABELS = {'mitered': 'Co vuông / Turning vanes', 'radius': 'Co cong có bán kính trong',
               'neck': 'Nối chân chữ nhật (CNNC)',
               'exclude': 'Loại riêng phụ kiện khỏi đơn', 'pending': 'Chờ bổ sung ánh xạ'}
POLICY_LABELS = {'ask': 'Hỏi khi gặp nhiều cấp EI', 'per_element': 'Chọn riêng từng phụ kiện',
                 'highest': 'Lấy EI cao hơn', 'parameter': 'Đọc parameter EI phụ kiện'}


def defaults():
    # This specific Family was inspected and confirmed by the user. It is a
    # mitered elbow, so neither Vanes Radius nor Angle is an inner radius.
    return dict(mixed_ei_policy='per_element', ei_parameter='', mitered_measure='shoulder',
                element_ei_overrides={},
                mappings=[dict(family='M_Rectangular Elbow - Mitered (Turning vanes)',
                    type_name='*', mode='mitered', code='CNC', angle_parameter='Angle',
                    shoulder_parameter='Shoulder Length', radius_parameter='', length_parameter=''),
                    dict(family='M_Rectangular Tap (TDC Flanged)',type_name='*',mode='neck',code='CNNC',
                         angle_parameter='',shoulder_parameter='',radius_parameter='',length_parameter='')])


def validate(raw):
    if raw is None:
        return defaults()
    if not isinstance(raw, dict):
        raise ValueError('Quy tắc xuất đơn phải là một bảng cấu hình.')
    result = copy.deepcopy(raw)
    result.setdefault('mixed_ei_policy', 'ask')
    result.setdefault('ei_parameter', '')
    result.setdefault('mitered_measure', 'blank')
    result.setdefault('element_ei_overrides', {})
    if result['mixed_ei_policy'] not in POLICIES:
        raise ValueError('Chọn quy tắc EI phụ kiện: hỏi, EI cao hơn hoặc parameter.')
    if result['mitered_measure'] not in ('blank', 'shoulder'):
        raise ValueError('L/R của co vuông chỉ nhận để trống hoặc Shoulder Length.')
    result['ei_parameter'] = result['ei_parameter'].strip()
    if result['mixed_ei_policy'] == 'parameter' and not result['ei_parameter']:
        raise ValueError('Hãy nhập parameter chứa EI của phụ kiện.')
    rows = result.setdefault('mappings', [])
    if not isinstance(rows, list):
        raise ValueError('Ánh xạ xuất đơn cần là danh sách Family/Type.')
    seen = set()
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('Dòng ánh xạ xuất đơn không hợp lệ.')
        for field in ('family','type_name','mode','code','angle_parameter','shoulder_parameter','radius_parameter','length_parameter'):
            row[field] = (row.get(field) or '').strip()
        row['type_name'] = row['type_name'] or '*'
        key = (row['family'],row['type_name'])
        if not row['family'] or key in seen:
            raise ValueError('Family xuất đơn bị trống hoặc trùng: {} / {}.'.format(*key))
        seen.add(key)
        if row['mode'] not in MODES:
            raise ValueError('Chưa chọn cách xử lý Family: '+row['family'])
        if row['mode'] in ('mitered','radius'):
            if row['code'] != 'CNC':
                raise ValueError('Ánh xạ co dùng mã CNC; loại khác cần chốt hình học trước.')
            if not row['angle_parameter']:
                raise ValueError('Nhập parameter góc cho co: '+row['family'])
        if row['mode'] == 'radius' and not row['radius_parameter']:
            raise ValueError('Nhập parameter bán kính trong cho co cong: '+row['family'])
        if row['mode'] == 'neck' and row['code'] != 'CNNC':
            raise ValueError('Ánh xạ nối chân chữ nhật dùng mã CNNC.')
    overrides=result['element_ei_overrides']
    if not isinstance(overrides,dict) or any(not uid or ei not in EI_VALUES for uid,ei in overrides.items()):
        raise ValueError('EI riêng cần UniqueId phụ kiện và cấp EI hợp lệ.')
    return result


def with_element_ei(raw, changes):
    """Order rules with the EI of single fittings changed; '' or None removes one."""
    result = validate(raw)
    for uid, ei in changes.items():
        if ei:
            result['element_ei_overrides'][uid] = ei
        else:
            result['element_ei_overrides'].pop(uid, None)
    return validate(result)


def resolve(options, family, type_name):
    rows = [r for r in options['mappings'] if r['family'] == family]
    exact = [r for r in rows if r['type_name'] == type_name]
    return exact[0] if exact else next((r for r in rows if r['type_name'] == '*'), None)


def choose_classification(classifications, options, explicit_ei=''):
    if explicit_ei:
        explicit_ei = explicit_ei.strip().upper()
        if explicit_ei not in EI_VALUES:
            raise ValueError('EI phụ kiện không hợp lệ: '+explicit_ei)
        return 'fire', explicit_ei
    if len(classifications) == 1:
        return classifications[0]
    if not classifications:
        raise ValueError('Chưa có ống kết nối để xác định loại/EI phụ kiện.')
    levels = [ei for kind,ei in classifications if kind == 'fire']
    if options['mixed_ei_policy'] == 'highest' and len(levels) == len(classifications) and all(ei in EI_VALUES for ei in levels):
        return 'fire', max(levels,key=lambda ei:int(ei[2:]))
    raise ValueError('Phụ kiện nối nhiều quy cách {}. Cần chọn quy tắc EI phụ kiện trong MEP Setting → Xuất đơn ống gió.'.format(
        ' / '.join(ei or kind for kind,ei in classifications)))
