# -*- coding: utf-8 -*-
"""Project-specific Duct Type fabrication classification; no Revit dependencies."""
from __future__ import unicode_literals
import copy
import re
import duct_spec_groups

text_type = type(u'')
TYPE_KEYS = ('duct_type_unique_id', 'duct_type_name')


def fabrication(config):
    quantity = config.get('quantity_setup', {})
    duct = quantity.get('duct', {}) if isinstance(quantity, dict) else {}
    return duct.get('fabrication_rules', {}) if isinstance(duct, dict) else {}


def enabled(specs):
    return isinstance(specs, dict) and bool(specs.get('type_classification_enabled'))


def strip_project_types(config):
    """Remove project identities before writing shared machine settings."""
    specs = fabrication(config)
    if not isinstance(specs, dict):
        return
    scoped = specs.pop('type_classification_enabled', None)
    duct_spec_groups.strip_types(specs)
    if scoped:
        # New Type-based wrapping rules belong to this RVT, not every project.
        specs.pop('wrapping_rules', None)
    for key in ('ordinary', 'fire', 'wrapping_rules'):
        for row in specs.get(key, []):
            for field in TYPE_KEYS:
                row.pop(field, None)


def type_matches(row, unique_id, name):
    uid = text_type(row.get('duct_type_unique_id') or '').strip()
    label = text_type(row.get('duct_type_name') or '').strip()
    # A stale UID must never silently bind a different project/type with the same name.
    return uid == unique_id if uid else bool(label and label == name)


def has_type(row):
    return any(row.get(key) for key in TYPE_KEYS)


def in_band(row, size):
    for key, opkey, lower in (('min_mm', 'min_op', True), ('max_mm', 'max_op', False)):
        value = row.get(key)
        if value in (None, ''):
            continue
        value = float(value)
        inclusive = '=' in (row.get(opkey) or '')
        if lower and (size < value or (size == value and not inclusive)):
            return False
        if not lower and (size > value or (size == value and not inclusive)):
            return False
    return True


def classify(specs, unique_id, name, size):
    """Kind, joint and EI levels for a Duct Type at a size, from the Type's spec group."""
    if not enabled(specs):
        return None
    duct_spec_groups.migrate(specs)
    group_id = duct_spec_groups.group_of(specs, unique_id, name)
    if not group_id:
        raise ValueError('Duct Type chưa gán nhóm quy cách trong MEP Setting: ' + name)
    if group_id == duct_spec_groups.NONE:
        raise ValueError('Duct Type đang đặt "Không dùng" trong MEP Setting: ' + name)
    group = duct_spec_groups.find(specs, group_id)
    if group is None:
        raise ValueError('Nhóm quy cách của Duct Type {} không còn tồn tại.'.format(name))
    rows = [row for row in duct_spec_groups.rows(specs, group_id) if in_band(row, size)]
    if not rows:
        raise ValueError('Nhóm quy cách "{}" chưa có dải W cho {:g} mm (Duct Type {}).'.format(
            group.get('name', ''), size, name))
    if group['kind'] == 'ordinary':
        result = dict(kind='ordinary', joint='', ei_override='', allowed_ei=[])
    else:
        allowed, joints = set(), set()
        for row in rows:
            joint = text_type(row.get('joint_type') or '').upper()
            if 'TDF55' in joint:
                allowed.add('EI120')
                joints.add('TDF55')
            elif 'TDC' in joint:
                levels = [ei for ei in re.findall(r'EI\d+', text_type(row.get('ei_label') or '').upper())
                          if ei in ('EI30', 'EI45', 'EI60')]
                if not levels:
                    raise ValueError('Square TDC phải chọn EI30, EI45 hoặc EI60 trong quy cách.')
                allowed.update(levels)
                joints.add('TDC')
            else:
                raise ValueError('Nhóm chống cháy phải dùng mối nối TDC hoặc TDF55.')
        allowed = sorted(allowed, key=lambda ei: int(ei[2:]))
        result = dict(kind='fire', joint=next(iter(joints)) if len(joints) == 1 else '',
                      ei_override=allowed[0] if len(allowed) == 1 else '', allowed_ei=allowed)
    result.update(duct_type_unique_id=unique_id, duct_type_name=name, group=group_id)
    return result
