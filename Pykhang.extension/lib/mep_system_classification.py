# -*- coding: utf-8 -*-
"""System Type classification set by the leader in MEP Setting (pure Python).

Duct: ``quantity_setup.duct.fabrication_rules.system_types`` = list of
    {system_type_unique_id, system_type_name, system, fire, rect: {duct_type_*}, round: {duct_type_*}}
Water: ``water_systems.<key>.system_types`` = list of {system_type_unique_id, system_type_name},
    plus ``water_systems.excluded_system_types`` for types marked "Không thuộc".
Both are stored with the project (RVT), never in machine settings.
"""
from __future__ import unicode_literals

# Khang 2026-11-25: classify by the Revit System Type itself, no SA/RA/... categories.
# Older data may still hold SA, RA, SEA...: any code other than NONE counts as used.
USED = "USE"
DUCT_SYSTEMS = (
    (USED, u"Dùng"),
    ("NONE", u"Không thuộc"),
)
UNASSIGNED = ""


def duct_system_label(code):
    """Label for a stored duct code; legacy category codes read as 'Dùng'."""
    if code in (None, UNASSIGNED):
        return u""
    return u"Không thuộc" if code == "NONE" else u"Dùng"
WATER_NONE = "none"
EXCLUDED_KEY = "excluded_system_types"

text_type = type(u"")


def _text(value):
    return text_type(value if value is not None else u"").strip()


def _same(row, unique_id, name):
    uid = _text(row.get("system_type_unique_id"))
    return uid == unique_id if uid else bool(name) and _text(row.get("system_type_name")) == name


def duct_rows(specs):
    rows = specs.get("system_types") if isinstance(specs, dict) else None
    return [r for r in rows or [] if isinstance(r, dict)]


def find_duct_row(specs, unique_id="", name=""):
    for row in duct_rows(specs):
        if _same(row, unique_id, name):
            return row
    return None


def duct_build_types(specs, unique_id="", name=""):
    """(rect, round, fire) for a Mechanical System Type; (None, None, False) if not classified."""
    row = find_duct_row(specs, unique_id, name)
    if row is None or row.get("system") in (UNASSIGNED, "NONE", None):
        return None, None, False
    rect = row.get("rect") if isinstance(row.get("rect"), dict) and row["rect"].get("duct_type_name") else None
    rnd = row.get("round") if isinstance(row.get("round"), dict) and row["round"].get("duct_type_name") else None
    return rect, rnd, bool(row.get("fire"))


def merge_duct_rows(stored_rows, inventory_types):
    """Every Mechanical System Type of the project, keeping stored assignments.

    New types start unassigned (no guessing from the name); stored rows whose type
    is no longer in the project are dropped.
    """
    result = []
    for item in inventory_types or []:
        uid, name = _text(item.get("system_type_unique_id")), _text(item.get("system_type_name"))
        match = next((r for r in stored_rows or [] if isinstance(r, dict) and _same(r, uid, name)), None)
        row = dict(match) if match else {"system": UNASSIGNED, "fire": False}
        row.update(system_type_unique_id=uid, system_type_name=name)
        result.append(row)
    return result


def water_assignment(water_systems, system_keys, unique_id="", name=""):
    """Water system key, WATER_NONE, or UNASSIGNED for a Piping System Type."""
    water_systems = water_systems if isinstance(water_systems, dict) else {}
    for key in system_keys:
        system = water_systems.get(key)
        for row in (system or {}).get("system_types") or [] if isinstance(system, dict) else []:
            if isinstance(row, dict) and _same(row, unique_id, name):
                return key
    for row in water_systems.get(EXCLUDED_KEY) or []:
        if isinstance(row, dict) and _same(row, unique_id, name):
            return WATER_NONE
    return UNASSIGNED


def apply_water_assignments(water_systems, system_keys, assignments):
    """Write [(uid, name, key)] back into each system's list and the excluded list."""
    for key in system_keys:
        if isinstance(water_systems.get(key), dict):
            water_systems[key]["system_types"] = []
    water_systems[EXCLUDED_KEY] = []
    for uid, name, key in assignments:
        entry = {"system_type_unique_id": uid, "system_type_name": name}
        if key == WATER_NONE:
            water_systems[EXCLUDED_KEY].append(entry)
        elif key in system_keys and isinstance(water_systems.get(key), dict):
            water_systems[key]["system_types"].append(entry)
    return water_systems
