# -*- coding: utf-8 -*-
"""MEP Setting as seen by the build tools (tab Automation).

Prefill only: the tools fill their dialogs from MEP Setting, the modeler may change a
value, and the dialog warns when it differs. Unconfigured systems warn and the tools
fall back to their keyword guessing. The CAD layer -> system table is stored with the
project (RVT) so every machine shares it.

The prefill helpers are pure (testable in CPython); load() and the layer-map storage
need Revit and import it lazily.
"""
from __future__ import unicode_literals

import copy
import json

import mep_system_classification as cls

DISCIPLINE_SYSTEM = {
    "hvac_piping": "chiller",
    "pl_supply": "water_supply",
    "pl_sanitary": "drainage",
    "pccc": "fire_protection",
}
LAYER_MAP_GUID = "3f0c6a52-8d3e-4b0f-9a57-1c2e6b7d4a91"
LAYER_MAP_SCHEMA = "PykhangCadLayerMapV1"

text_type = type(u"")


def _text(value):
    return text_type(value if value is not None else u"").strip()


# ----------------------------------------------------------------------- prefill (pure)

def water_prefill(cfg, system_key):
    """What MEP Setting says for one water system; ``configured`` False = nothing set."""
    import water_material_rules
    if isinstance(cfg, dict) and cfg.get("_water_from_project") is False:
        build = water_material_rules.build_conventions({}, system_key)
        return {
            "label": water_material_rules.SYSTEM_DISPLAY_NAMES.get(system_key, system_key),
            "pipe_type": "",
            "system_types": [],
            "slope_pct": build["slope_pct"],
            "use_wye": build["use_wye"],
            "configured": False,
        }
    systems = (cfg or {}).get("water_systems") if isinstance(cfg, dict) else None
    system = systems.get(system_key) if isinstance(systems, dict) else None
    system = system if isinstance(system, dict) else {}
    pipe_type = _text(system.get("pipe_type"))
    names = water_material_rules.system_type_names(system)
    default_pt = _text(water_material_rules.default_water_system_config(system_key).get("pipe_type"))
    if pipe_type.startswith("<"):
        pipe_type = ""
    elif pipe_type == default_pt and not names and not isinstance(system.get("build"), dict):
        pipe_type = ""
    build = water_material_rules.build_conventions(system, system_key)
    return {
        "label": water_material_rules.SYSTEM_DISPLAY_NAMES.get(system_key, system_key),
        "pipe_type": pipe_type,
        "system_types": names,
        "slope_pct": build["slope_pct"],
        "use_wye": build["use_wye"],
        "configured": bool(pipe_type or names),
    }


def _specs(cfg):
    duct = (((cfg or {}).get("quantity_setup") or {}).get("duct") or {}) if isinstance(cfg, dict) else {}
    return duct.get("fabrication_rules") or {} if isinstance(duct, dict) else {}


def duct_system_names(cfg):
    """Mechanical System Types the leader assigned to a duct system (not 'Không thuộc')."""
    return [_text(r.get("system_type_name")) for r in cls.duct_rows(_specs(cfg))
            if r.get("system") not in (None, "", "NONE")]


def duct_prefill(cfg, unique_id="", name=""):
    """Duct Types MEP Setting assigns to a Mechanical System Type."""
    rect, rnd, fire = cls.duct_build_types(_specs(cfg), unique_id, name)
    return {
        "rect": _text((rect or {}).get("duct_type_name")),
        "round": _text((rnd or {}).get("duct_type_name")),
        "fire": fire,
        "configured": bool(rect or rnd),
    }


def difference_notes(pairs):
    """Warnings for [(field label, MEP Setting value, chosen value)] that differ."""
    notes = []
    for label, want, got in pairs:
        if want not in (None, "") and want != got:
            notes.append(u"{}: MEP Setting là '{}', đang chọn '{}'".format(label, want, got))
    return notes


# ----------------------------------------------------------------------- Revit side

def load(doc):
    """MEP Setting of the open project: machine settings overlaid with the RVT data."""
    import settings_manager
    import duct_joint_project
    import water_material_rules
    has_project_water = False
    if doc is not None and not getattr(doc, "IsFamilyDocument", False):
        has_project_water = water_material_rules.read_project(doc) is not None
    cfg = settings_manager.load_settings("MepConfig", {})
    cfg = duct_joint_project.overlay(doc, cfg)
    cfg = water_material_rules.overlay(doc, cfg)
    if isinstance(cfg, dict):
        cfg["_water_from_project"] = has_project_water
    return cfg


def _layer_schema(create=False):
    from System import Guid, String
    from Autodesk.Revit.DB.ExtensibleStorage import Schema, SchemaBuilder, AccessLevel
    schema = Schema.Lookup(Guid(LAYER_MAP_GUID))
    if schema is None and create:
        builder = SchemaBuilder(Guid(LAYER_MAP_GUID))
        builder.SetSchemaName(LAYER_MAP_SCHEMA)
        builder.SetReadAccessLevel(AccessLevel.Public)
        builder.SetWriteAccessLevel(AccessLevel.Public)
        builder.AddSimpleField("Payload", String)
        schema = builder.Finish()
    return schema


def _read_all_layer_maps(doc):
    from System import String
    schema = _layer_schema()
    if schema is None or doc is None or doc.IsFamilyDocument:
        return {}
    entity = doc.ProjectInformation.GetEntity(schema)
    if not entity.IsValid():
        return {}
    data = json.loads(entity.Get[String]("Payload"))
    return data if isinstance(data, dict) else {}


def load_layer_map(doc, key):
    """Project layer map for ``key``; first use starts from this machine's old map."""
    try:
        stored = _read_all_layer_maps(doc).get(key)
        if isinstance(stored, dict):
            return copy.deepcopy(stored)
    except Exception:
        pass
    import settings_manager
    return settings_manager.load_settings(key, {}) or {}


def save_layer_map(doc, key, mapping):
    """Store the layer map in the RVT. Returns None, or the error text when it could not."""
    from System import String
    from Autodesk.Revit.DB import Transaction, TransactionStatus
    from Autodesk.Revit.DB.ExtensibleStorage import Entity
    from duct_joint_json import dumps_ascii
    try:
        data = _read_all_layer_maps(doc)
        if data.get(key) == mapping:
            return None
        data[key] = mapping
        if getattr(doc, "IsModifiable", False):
            entity = Entity(_layer_schema(True))
            entity.Set[String]("Payload", dumps_ascii(data, sort_keys=True))
            doc.ProjectInformation.SetEntity(entity)
            return None
        t = Transaction(doc, "[PYKHANG] Lưu bảng layer CAD của dự án")
        t.Start()
        try:
            entity = Entity(_layer_schema(True))
            entity.Set[String]("Payload", dumps_ascii(data, sort_keys=True))
            doc.ProjectInformation.SetEntity(entity)
            if t.Commit() != TransactionStatus.Committed:
                return u"Revit không ghi được bảng layer."
        except Exception:
            if t.HasStarted() and not t.HasEnded():
                t.RollBack()
            raise
        return None
    except Exception as ex:
        return _text(ex)
