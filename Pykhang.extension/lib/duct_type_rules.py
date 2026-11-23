# -*- coding: utf-8 -*-
"""Project-specific Duct Type fabrication classification; no Revit dependencies."""
from __future__ import unicode_literals
import copy
import re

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
    if not enabled(specs):
        return None
    candidates = []
    for key in ('ordinary', 'fire'):
        for row in specs.get(key, []):
            if not type_matches(row, unique_id, name) or not in_band(row, size):
                continue
            joint = text_type(row.get('joint_type') or '').upper()
            if key == 'ordinary':
                result = dict(kind='ordinary', joint='', ei_override='', allowed_ei=[])
            elif 'TDF55' in joint:
                result = dict(kind='fire', joint='TDF55', ei_override='EI120', allowed_ei=['EI120'])
            elif 'TDC' in joint:
                allowed = re.findall(r'EI\d+', text_type(row.get('ei_label') or '').upper())
                allowed = [ei for ei in allowed if ei in ('EI30', 'EI45', 'EI60')]
                if not allowed:
                    raise ValueError('Square TDC phải chọn EI30, EI45 hoặc EI60 trong quy cách.')
                allowed = sorted(set(allowed))
                result = dict(kind='fire', joint='TDC',
                              ei_override=allowed[0] if len(allowed) == 1 else '', allowed_ei=allowed)
            else:
                raise ValueError('Type chống cháy phải gán mối nối TDC hoặc TDF55.')
            if result not in candidates:
                candidates.append(result)
    if not candidates:
        raise ValueError('Duct Type chưa được gán trong dải W của MEP Config: ' + name)
    if len(candidates) != 1:
        raise ValueError('Duct Type khớp nhiều loại/cấp EI trong cùng dải W: ' + name)
    result = copy.deepcopy(candidates[0])
    result.update(duct_type_unique_id=unique_id, duct_type_name=name)
    return result
