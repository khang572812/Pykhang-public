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


# ----------------------------------------------------------------------- pipe rules (pure)
#
# Support and Auto Insulation look a pipe up here: its Piping System Type decides the water
# system (step "Phân loại hệ"), then the DN decides the row of that system's own table.

FALLBACK_SYSTEM = "chiller"
CONDENSATE_SYSTEMS = ("", "chiller", "drainage")
FILTERED_SYSTEMS = ("water_supply", "drainage", "fire_protection")


def _water_systems(cfg):
    systems = cfg.get("water_systems") if isinstance(cfg, dict) else None
    return systems if isinstance(systems, dict) else {}


def _section(cfg, key, name):
    system = _water_systems(cfg).get(key)
    section = system.get(name) if isinstance(system, dict) else None
    return section if isinstance(section, dict) else {}


def system_label(key):
    import water_material_rules
    return text_type(water_material_rules.SYSTEM_DISPLAY_NAMES.get(key, key))


def _number(value):
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result == result and abs(result) != float("inf") else None


def _show(value):
    number = _number(value)
    return text_type(int(number)) if number is not None and number == int(number) else text_type(value)


def chosen_name(value):
    """A picked Type/Family name; placeholders such as "<Không / Mặc định>" are blank."""
    value = _text(value)
    return u"" if value.startswith(u"<") else value


def matches_keywords(filter_text, labels):
    """True when a comma-separated keyword is part of a label; a blank filter matches nothing."""
    words = [w.strip().lower() for w in _text(filter_text).replace(u";", u",").split(u",") if w.strip()]
    combined = u" ".join(_text(label) for label in labels).lower()
    return any(word in combined for word in words)


def pipe_system(cfg, unique_id="", name="", labels=()):
    """(water system key or "", how) of a Piping System Type.

    how: "assigned" by the leader, "excluded" ("Không thuộc"), "guessed" from the keyword
    filter of exactly one system, or "unknown".
    """
    import water_material_rules
    systems = _water_systems(cfg)
    key = cls.water_assignment(systems, water_material_rules.SYSTEM_KEYS, _text(unique_id), _text(name))
    if key == cls.WATER_NONE:
        return "", "excluded"
    if key in water_material_rules.SYSTEM_KEYS:
        return key, "assigned"
    guesses = []
    for candidate in water_material_rules.SYSTEM_KEYS:
        system = systems.get(candidate)
        if not isinstance(system, dict):
            continue
        words = system.get("system_filter")
        if candidate == FALLBACK_SYSTEM:
            words = _section(cfg, candidate, "insulation").get("system_filter") or words
        if matches_keywords(words, (name,) + tuple(labels)):
            guesses.append(candidate)
    return (guesses[0], "guessed") if len(guesses) == 1 else ("", "unknown")


def dn_band(rows, dn_mm):
    """(row, error): the only DN row covering the pipe; never a default for an uncovered DN."""
    import mep_setup_checks
    dn = _number(dn_mm)
    if dn is None or dn <= 0:
        return None, u"không đọc được DN của ống"
    dn = round(dn, 2)  # feet -> mm noise
    found = mep_setup_checks.dn_rows(rows, dn)
    if len(found) == 1:
        return found[0], None
    return None, u"DN{} {}".format(_show(dn), u"khớp nhiều dải DN" if found else u"không thuộc dải DN nào")


def support_system(cfg, unique_id="", name="", labels=()):
    """(system key, note) for hangers. Key "" = leave the pipe out; note = why, or a warning.

    A type nobody classified still gets hangers (setup gaps warn, they do not block).
    """
    key, how = pipe_system(cfg, unique_id, name, labels)
    shown = _text(name) or u"(ống chưa có hệ)"
    if how == "assigned":
        return key, u""
    if how == "excluded":
        return "", u"System Type '{}' được đánh dấu \"Không thuộc\" trong MEP Setting".format(shown)
    key = key or FALLBACK_SYSTEM
    return key, u"System Type '{}' chưa phân loại trong MEP Setting: tạm dùng bảng {}".format(shown, system_label(key))


def pipe_support(cfg, system_key, dn_mm, plastic=False):
    """({spacing_mm, rod, hanger, fitting_offset_mm, min_length_mm}, error) of a system and DN."""
    supports = _section(cfg, system_key, "supports")
    where = u"Giá đỡ {}: ".format(system_label(system_key))
    row, error = dn_band(supports.get("spacing_matrix"), dn_mm)
    if error:
        return None, where + error
    spacing = _number(row.get("spacing_plastic_mm" if plastic else "spacing_steel_mm"))
    if spacing is None or spacing <= 0:
        return None, where + u"dải DN{} chưa có khoảng cách ống {}".format(
            _show(row.get("min_dn") or 0), u"nhựa" if plastic else u"thép")
    offset, shortest = _number(supports.get("fitting_offset_mm")), _number(supports.get("min_pipe_length_mm"))
    return {
        "spacing_mm": spacing,
        "rod": _text(row.get("rod")),
        "hanger": chosen_name(supports.get("hanger_symbol")),
        "fitting_offset_mm": 300.0 if offset is None else offset,
        "min_length_mm": 400.0 if shortest is None else shortest,
    }, None


def pipe_insulation(cfg, unique_id="", name="", labels=(), dn_mm=None, outdoor=False, wrap_unmatched=False):
    """What to wrap a pipe with: {status, kind, system, type, thickness_mm, message}.

    status "ok" | "skip" (not to be wrapped) | "error" (should be wrapped, setup is missing).
    kind "pipe" | "condensate". ``dn_mm`` None (loose fitting) uses the system's "Fallback (mm)".
    """
    chiller = _section(cfg, FALLBACK_SYSTEM, "insulation")
    chiller_on = bool(chiller.get("enabled", True))
    key, how = pipe_system(cfg, unique_id, name, labels)
    result = {"status": "skip", "kind": "pipe", "system": key, "type": u"", "thickness_mm": None, "message": u"",
              "fallback": False}  # True: no system matched, wrapped by the Chiller table on request
    all_labels = (name,) + tuple(labels)
    if how == "excluded":
        return result
    if key in CONDENSATE_SYSTEMS and chiller_on and matches_keywords(chiller.get("cond_sys_filter"), all_labels):
        thickness = _number(chiller.get("condensate_thickness_mm"))
        result.update(kind="condensate", system=FALLBACK_SYSTEM, thickness_mm=thickness,
                      type=chosen_name(chiller.get("condensate_type")) or chosen_name(chiller.get("insulation_type")))
        if thickness is None:
            result.update(status="error", message=u"Bảo ôn nước ngưng: chưa có độ dày")
        elif thickness > 0:
            result["status"] = "ok"
        return result
    if not key:
        if not (wrap_unmatched and chiller.get("use_fallback", True)):
            return result
        key = result["system"] = FALLBACK_SYSTEM
        result["fallback"] = True
    insulation = _section(cfg, key, "insulation")
    if not insulation.get("enabled", True):
        return result
    # Outside Chiller the filter narrows the system, e.g. only hot water of "Cấp nước".
    if (key in FILTERED_SYSTEMS and _text(insulation.get("system_filter"))
            and not matches_keywords(insulation.get("system_filter"), all_labels)):
        return result
    result["type"] = chosen_name(insulation.get("insulation_type"))
    where = u"Bảo ôn {}: ".format(system_label(key))
    if dn_mm is None:
        thickness = _number(insulation.get("default_thickness_mm"))
        missing = u"chưa có độ dày Fallback cho phụ kiện rời"
    else:
        row, error = dn_band(insulation.get("thickness_matrix"), dn_mm)
        if error:
            result.update(status="error", message=where + error)
            return result
        thickness = _number(row.get("outdoor_mm" if outdoor else "indoor_mm"))
        missing = u"dải DN{} chưa có độ dày {}".format(
            _show(row.get("min_dn") or 0), u"ngoài trời" if outdoor else u"trong nhà")
    result["thickness_mm"] = thickness
    if thickness is None:
        result.update(status="error", message=where + missing)
    elif thickness > 0:
        result["status"] = "ok"
    return result


def source_notes(cfg, water=False, duct_supports=False):
    """Warnings when a section is not stored in the RVT yet and comes from this machine."""
    cfg = cfg if isinstance(cfg, dict) else {}
    parts = []
    if water and cfg.get("_water_from_project") is False:
        parts.append(u"hệ nước")
    if duct_supports and cfg.get("_supports_from_project") is False:
        parts.append(u"giá đỡ ống gió")
    if not parts:
        return []
    return [u"Dự án chưa lưu thiết lập {}: đang dùng giá trị lưu gần nhất trên máy này. "
            u"Mở MEP Setting, kiểm tra rồi bấm Lưu để ghi vào dự án.".format(u" và ".join(parts))]


# ----------------------------------------------------------------------- Revit side

def setup_notes(doc, cfg, command_ids, systems=None, limit=3):
    """What MEP Setting still misses for these commands (mep_setup_checks.COMMANDS ids).

    ``cfg`` None reads it here. Only informs: a failed check gives one line and never
    stops the command.
    """
    try:
        cfg = load(doc) if cfg is None else cfg
        import mep_setup_checks
        import mep_setup_inventory
        duct = any(is_duct for name, _title, is_duct, _needs in mep_setup_checks.COMMANDS if name in command_ids)
        water = any(not is_duct for name, _title, is_duct, _needs in mep_setup_checks.COMMANDS if name in command_ids)
        inventory = mep_setup_inventory.collect(doc, duct=duct, water=water)
        return mep_setup_checks.missing_notes(cfg, inventory, command_ids, systems, limit)
    except Exception as ex:
        return [u"Chưa kiểm tra được MEP Setting: {}".format(ex)]


def load(doc):
    """MEP Setting of the open project: machine settings overlaid with the RVT data."""
    import settings_manager
    import duct_joint_project
    import water_material_rules
    has_project_water = has_project_supports = False
    if doc is not None and not getattr(doc, "IsFamilyDocument", False):
        has_project_water = water_material_rules.read_project(doc) is not None
        has_project_supports = duct_joint_project.has_support_bands(doc)
    cfg = settings_manager.load_settings("MepConfig", {})
    cfg = duct_joint_project.overlay(doc, cfg)
    cfg = water_material_rules.overlay(doc, cfg)
    if isinstance(cfg, dict):
        cfg["_water_from_project"] = has_project_water
        cfg["_supports_from_project"] = has_project_supports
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


def save_layer_map(doc, key, mapping, tx_name=u"[PYKHANG] Lưu bảng layer CAD của dự án"):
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
        t = Transaction(doc, tx_name)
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
