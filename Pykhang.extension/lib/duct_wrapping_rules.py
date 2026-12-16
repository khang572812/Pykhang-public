# -*- coding: utf-8 -*-
"""Pure MEP Config wrapping-rule resolution, shared by automation and summaries."""
from __future__ import unicode_literals
import math
import re
import duct_type_rules

text_type = type(u"")


def configured_rows(config):
    quantity = config.get("quantity_setup")
    duct = quantity.get("duct") if isinstance(quantity, dict) else None
    fabrication = duct.get("fabrication_rules") if isinstance(duct, dict) else None
    if not isinstance(fabrication, dict) or "wrapping_rules" not in fabrication:
        return None  # Older settings use the legacy matrix.
    rows = fabrication["wrapping_rules"]
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError(u"Bảng kiểu bọc trong MEP Config không hợp lệ.")
    return rows


def matches(filter_text, abbreviation, system_name, system_type_name=""):
    """A rule chosen for a System Type (MEP Setting picks the exact name) matches that type;
    older free-text filters keep matching the abbreviation or a word of the system name."""
    whole = text_type(filter_text or "").strip()
    if whole and system_type_name and whole.lower() == text_type(system_type_name).strip().lower():
        return True
    words = [word.strip() for word in re.split(r"[,;\n]+", text_type(filter_text or "")) if word.strip()]
    if not words:
        return True
    for word in words:
        if word.lower() == text_type(abbreviation or "").strip().lower():
            return True
        if re.search(r"(?<!\w)" + re.escape(word) + r"(?!\w)", text_type(system_name or ""), re.I):
            return True
    return False


def resolve(rows, abbreviation, system_name, context=None, system_type_name=""):
    candidates = []
    for row in rows:
        # A fresh, completely empty editor row is an inactive draft.
        if not any(row.get(key) not in (None, "") for key in ("material", "thickness_mm", "system_filter")):
            continue
        if context is not None:
            if row.get('kind') != context['kind']:
                continue
            if duct_type_rules.has_type(row) and not duct_type_rules.type_matches(
                    row, context['duct_type_unique_id'], context['duct_type_name']):
                continue
            # A fire group with several EI levels: only rows for one of those levels apply.
            if (context['kind'] == 'fire' and not context.get('ei_override') and context.get('allowed_ei')
                    and row.get('ei') not in context['allowed_ei']):
                continue
        elif duct_type_rules.has_type(row):
            # Scoped rules require a real host identity, never a system-only guess.
            continue
        if matches(row.get("system_filter"), abbreviation, system_name, system_type_name):
            candidates.append(row)
    typed = [row for row in candidates if duct_type_rules.has_type(row)]
    candidates = typed or candidates
    specific = [row for row in candidates if text_type(row.get("system_filter") or "").strip()]
    candidates = specific or candidates
    # A row chosen for exactly this System Type beats rows that only share a word with it
    # ("Supply Air" vs "Supply Air - Kitchen").
    exact_name = text_type(system_type_name or "").strip().lower()
    exact = [row for row in candidates
             if exact_name and text_type(row.get("system_filter") or "").strip().lower() == exact_name]
    candidates = exact or candidates
    results = []
    for row in candidates:
        material = text_type(row.get("material") or "").strip()
        if not material or material.startswith("<"):
            raise ValueError(u"Dòng bọc khớp hệ thống chưa chọn vật liệu.")
        kind = row.get("kind")
        if kind not in ("ordinary", "fire"):
            raise ValueError(u"Kiểu bọc không hợp lệ.")
        try:
            thickness = float(row.get("thickness_mm"))
        except (TypeError, ValueError):
            raise ValueError(u"Độ dày bọc chưa hợp lệ.")
        if math.isnan(thickness) or math.isinf(thickness) or thickness <= 0:
            raise ValueError(u"Độ dày bọc phải lớn hơn 0 và hữu hạn.")
        ei = text_type(row.get("ei") or "") if kind == "fire" else ""
        if context is not None and context.get('ei_override'):
            ei = context['ei_override']
        if kind == "fire" and ei not in ("EI30", "EI45", "EI60", "EI90", "EI120"):
            raise ValueError(u"Cấp EI không hợp lệ.")
        layers = 2 if ei in ("EI90", "EI120") else 1
        result = dict(material=material, kind=kind, ei=ei, layers=layers,
                      layer_mm=thickness, thickness_mm=thickness * layers)
        if result not in results:
            results.append(result)
    if len(results) > 1:
        raise ValueError(u"Nhiều kiểu bọc khác nhau cùng khớp hệ thống; hãy tách bộ lọc trong MEP Config.")
    return results[0] if results else None


def exact_type_id(material, available_types):
    found = [obj.Id for name, obj in available_types if text_type(name).strip().lower() == material.strip().lower()]
    if len(found) != 1:
        raise ValueError(u"Không tìm thấy duy nhất DuctInsulationType: " + material)
    return found[0]


def insulation_type_id(rule, available_types, typed_fire=False):
    """For mapped fire ducts prefer the actual EI-named Revit Insulation Type.

    A generic board Type explicitly configured by the user remains supported if
    there is no EI-named Type. Never substitute a differently rated EI Type.
    """
    if typed_fire and rule.get('kind') == 'fire':
        ei = rule['ei']
        found = [name for name, obj in available_types if text_type(name).strip().upper() == ei]
        if found:
            return exact_type_id(ei, available_types)
        material = text_type(rule.get('material') or '').strip()
        if re.match(r'^EI\d+$', material, re.I) and material.upper() != ei:
            raise ValueError(u'Không có Type bọc {} trong dự án; không thay bằng {}.'.format(ei, material))
        try:
            return exact_type_id(material, available_types)
        except ValueError:
            raise ValueError(u'Không có Type bọc {} hoặc vật liệu đã cấu hình {} trong dự án.'.format(ei, material))
    return exact_type_id(rule['material'], available_types)
