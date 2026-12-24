# -*- coding: utf-8 -*-
"""Completeness checks for MEP Setting (pure Python, IronPython 2.7 + CPython).

``evaluate(cfg, inventory)`` returns ``{step_id: {"status": ..., "messages": [(level, text), ...]}}``.
This module is the single definition of "is the project setup complete enough for the
tools to run"; the MEP Setting window and the downstream tools (missing_notes) read it.

``inventory`` describes what the template has loaded (all keys optional; a missing key
skips the checks that need it):
    duct_types    list of {"duct_type_unique_id", "duct_type_name"}
    duct_fittings list of "Family : Type" labels of loaded duct fittings
    support_symbol_ids  UniqueIds of the Family types loaded in the project
    pipe_sizes    {pipe type name: [nominal DN in mm, ...]}
    mechanical_system_types / piping_system_types
                  list of {"system_type_unique_id", "system_type_name"}
"""
from __future__ import unicode_literals

import copy
import math
import re

import duct_joint_rules
import duct_spec_groups as spec_groups
import duct_type_rules
import mep_system_classification as classification

text_type = type(u"")

OK, WARN, ERROR = "ok", "warn", "error"

SYSTEMS_STEP = "systems"
DUCT_STEPS = ("duct.spec", "duct.joint", "duct.wrap", "duct.support", "duct.order")
WATER_SYSTEMS = ("chiller", "water_supply", "drainage", "fire_protection")
CATALOG_PART = "catalog"
WATER_PARTS = ("spec", "insulation", "support", CATALOG_PART)
DUCT = "duct"
SCOPE_KEY = "project_systems"
INSULATION_OPTIONAL = ("water_supply", "drainage", "fire_protection")
SLOPED_SYSTEMS = ("drainage",)
EI_LEVELS = ("EI30", "EI45", "EI60", "EI90", "EI120")
NAME_LIMIT = 6


def water_step(system_key, part):
    return "water.{}.{}".format(system_key, part)


def all_step_ids():
    return [SYSTEMS_STEP] + list(DUCT_STEPS) + [water_step(s, p) for s in WATER_SYSTEMS for p in WATER_PARTS]


# Screens of the window: (id, title, steps checked on it). Steps stay finer than screens so
# that commands and messages can tell exactly what is missing.
SCREENS = (
    ("overview", u"Tổng quan", ()),
    ("systems", u"Phân loại hệ", (SYSTEMS_STEP,)),
    ("duct.fabrication", u"Quy cách và mối nối ống gió", ("duct.spec", "duct.joint")),
    ("duct.wrap", u"Bọc ống gió", ("duct.wrap",)),
    ("duct.support", u"Giá đỡ ống gió", ("duct.support",)),
    ("duct.order", u"Xuất đơn ống gió", ("duct.order",)),
    ("water.pipes", u"Ống nước", tuple(water_step(s, p) for s in WATER_SYSTEMS
                                       for p in WATER_PARTS if p != CATALOG_PART)),
    ("water.catalog", u"Danh mục vật tư nước", tuple(water_step(s, CATALOG_PART) for s in WATER_SYSTEMS)),
)
# Commands that read this setup: (id, title, True = duct / False = every water system, needed steps or parts).
COMMANDS = (
    ("duct_cad", u"Dựng ống gió từ CAD", True, (SYSTEMS_STEP,)),
    ("split_duct", u"Split Duct", True, ("duct.spec", "duct.joint")),
    ("duct_insulation", u"Auto Insulation: ống gió", True, ("duct.spec", "duct.wrap")),
    ("duct_support", u"Support: ống gió", True, ("duct.support",)),
    ("duct_order", u"Xuất đơn, bản vẽ đặt hàng ống gió", True, ("duct.spec", "duct.joint", "duct.wrap", "duct.order")),
    ("pipe_cad", u"Dựng ống nước từ CAD", False, (SYSTEMS_STEP, "spec")),
    ("pipe_insulation", u"Auto Insulation: ống nước", False, (SYSTEMS_STEP, "insulation")),
    ("pipe_support", u"Support: ống nước", False, (SYSTEMS_STEP, "support")),
    ("material_request", u"Xuất phiếu vật tư nước", False, (SYSTEMS_STEP, CATALOG_PART)),
)
# Steps whose warnings are data the command cannot do without; other warnings are choices
# (insulation turned off) or reminders, and only MEP Setting shows them.
WARN_IS_MISSING = ("joint", "wrap", CATALOG_PART)


# --------------------------------------------------------------------------- helpers

def _text(value):
    return text_type(value if value is not None else u"").strip()


def _num(value):
    if value is None or isinstance(value, bool):
        return None
    try:
        result = float(text_type(value).replace(",", ".").strip())
    except (TypeError, ValueError):
        return None
    if result != result or result in (float("inf"), float("-inf")):
        return None
    return result


def _fmt(value):
    return "{:g}".format(value)


def _names(items, limit=NAME_LIMIT):
    items = list(items)
    shown = ", ".join(items[:limit])
    return shown + (" (+{})".format(len(items) - limit) if len(items) > limit else "")


def _is_placeholder(value):
    value = _text(value)
    return not value or value.startswith("<")


def _result(messages):
    levels = set(level for level, _text_ in messages)
    status = ERROR if ERROR in levels else (WARN if WARN in levels else OK)
    return {"status": status, "messages": messages}


def _dict(value):
    return value if isinstance(value, dict) else {}


def _list(value):
    return value if isinstance(value, list) else []


def _bounds(row):
    """(lo, lo_inclusive, hi, hi_inclusive); open ends are None."""
    lo, hi = _num(row.get("min_mm")), _num(row.get("max_mm"))
    min_op = _text(row.get("min_op")).replace(u"≥", ">=")
    max_op = _text(row.get("max_op")).replace(u"≤", "<=")
    return lo, ("=" in min_op), hi, ("=" in max_op)


def _band_label(row):
    label = _text(row.get("source_label"))
    if label:
        return label
    lo, lo_inc, hi, hi_inc = _bounds(row)
    left = "" if lo is None else "{} {} ".format(_fmt(lo), "<=" if lo_inc else "<")
    right = "" if hi is None else " {} {}".format("<=" if hi_inc else "<", _fmt(hi))
    return (left + "W" + right).strip()


def _first_int_after(pos, closed):
    """Smallest whole millimetre not covered once coverage reaches ``pos``."""
    return int(math.floor(pos)) + 1 if closed else int(math.ceil(pos))


def _gap_text(pos, closed, lo, lo_inc):
    """Whole-mm widths left between coverage end and the next band; None if none.

    Duct sizes are whole millimetres, so "<=600" followed by ">=601" is complete,
    while "<400" followed by ">=401" leaves W = 400 uncovered.
    """
    first = _first_int_after(pos, closed)
    last = int(math.ceil(lo)) - 1 if lo_inc else int(math.floor(lo))
    if first > last:
        return None
    if first == last:
        return u"W = {} mm".format(first)
    return u"W {} – {} mm".format(first, last)


def width_coverage(rows):
    """Gaps and overlaps of W bands over (0, +inf), in whole millimetres.

    Returns (gaps, overlaps) as text.
    """
    bands = []
    for row in rows:
        lo, lo_inc, hi, hi_inc = _bounds(row)
        bands.append((0.0 if lo is None else lo, lo is None or lo_inc, hi, hi_inc, row))
    bands.sort(key=lambda b: (b[0], not b[1]))
    gaps, overlaps = [], []
    # Covered up to ``pos`` (None = +inf); ``closed`` tells whether pos itself is covered.
    pos, closed, previous = 0.0, True, None
    for lo, lo_inc, hi, hi_inc, row in bands:
        if previous is not None and (pos is None or lo < pos or (lo == pos and closed and lo_inc)):
            overlaps.append(u"{} chồng với {}".format(_band_label(previous), _band_label(row)))
        elif lo > pos or (lo == pos and not closed and not lo_inc):
            gap = _gap_text(pos, closed, lo, lo_inc)
            if gap:
                gaps.append(gap)
        if pos is not None:
            if hi is None:
                pos = None
            elif hi > pos or (hi == pos and hi_inc and not closed):
                pos, closed = hi, hi_inc
        previous = row
    if pos is not None:
        gaps.append(u"W >= {} mm".format(_first_int_after(pos, closed)))
    return gaps, overlaps


def _dn_in_row(dn, row):
    lo, hi = _num(row.get("min_dn")), _num(row.get("max_dn"))
    if lo is None and hi is None:
        return False  # draft row (just added), not a band for every DN
    return (lo is None or dn >= lo) and (hi is None or dn <= hi)


def dn_rows(rows, dn):
    """DN rows covering a pipe size; the window's coverage check and the tools share it."""
    return [r for r in _list(rows) if isinstance(r, dict) and _dn_in_row(dn, r)]


def dn_gaps(rows, sizes):
    """Pipe sizes not covered by any DN row."""
    return [dn for dn in sizes if not dn_rows(rows, dn)]


def _ei_tokens(row):
    found = re.findall(r"EI\d+", _text(row.get("ei_label")).upper())
    return found or [""]


def _fabrication(cfg):
    duct = _dict(_dict(_dict(cfg).get("quantity_setup")).get("duct"))
    specs = _dict(duct.get("fabrication_rules"))
    if specs and not isinstance(specs.get("spec_groups"), list):
        # Settings saved before spec groups: judge them as they will be migrated.
        specs = spec_groups.migrate(copy.deepcopy(specs))
    return specs, duct


def _type_label(row):
    return _text(row.get("duct_type_name")) or _text(row.get("duct_type_unique_id"))


def _type_group(specs, duct_type):
    """(group id or '' / NONE, group dict or None) of a Duct Type entry."""
    group_id = spec_groups.group_of(specs, _text(duct_type.get("duct_type_unique_id")),
                                    _text(duct_type.get("duct_type_name")))
    return group_id, spec_groups.find(specs, group_id)


# --------------------------------------------------------------------------- systems of the project

def project_systems(cfg):
    """{"duct" and each water system: is it in the project}; nothing stored = every system."""
    specs, _duct = _fabrication(cfg)
    stored = _dict(specs.get(SCOPE_KEY))
    return dict((key, bool(stored.get(key, True))) for key in (DUCT,) + WATER_SYSTEMS)


def system_label(key):
    if key == DUCT:
        return u"Ống gió"
    import water_material_rules
    return water_material_rules.SYSTEM_DISPLAY_NAMES.get(key, key)


# --------------------------------------------------------------------------- classification

def check_systems(cfg, inventory):
    """Every System Type classified; duct systems have Duct Types of the right group."""
    present = project_systems(cfg)
    messages = _duct_system_messages(cfg, inventory) if present[DUCT] else []
    if any(present[key] for key in WATER_SYSTEMS):
        messages = messages + _pipe_system_messages(cfg, inventory)
    water = _dict(_dict(cfg).get("water_systems"))
    for key in WATER_SYSTEMS:
        if not present[key] and _list(_dict(water.get(key)).get("system_types")):
            messages.append((WARN, u"Hệ {} đang bỏ tick ở Tổng quan nhưng vẫn có Piping System Type.".format(
                system_label(key))))
    return _result(messages)


def _duct_system_messages(cfg, inventory):
    inventory = _dict(inventory)
    specs, _duct = _fabrication(cfg)
    messages = []
    mech = inventory.get("mechanical_system_types")
    if mech is not None:
        unassigned = []
        for item in mech:
            uid, name = _text(item.get("system_type_unique_id")), _text(item.get("system_type_name"))
            row = classification.find_duct_row(specs, uid, name)
            if row is None or not row.get("system"):
                unassigned.append(name)
        if unassigned:
            messages.append((ERROR, u"System Type ống gió chưa gán hệ: " + _names(unassigned)))
    for row in classification.duct_rows(specs):
        if row.get("system") in (None, "", "NONE"):
            continue
        name = _text(row.get("system_type_name"))
        rect, rnd = _dict(row.get("rect")), _dict(row.get("round"))
        if not _text(rect.get("duct_type_name")) and not _text(rnd.get("duct_type_name")):
            messages.append((ERROR, u"{}: chưa chọn Duct Type để dựng.".format(name)))
            continue
        kind = "fire" if row.get("fire") else "ordinary"
        for duct_type in (rect, rnd):
            type_name = _text(duct_type.get("duct_type_name"))
            if not type_name:
                continue
            group_id, group = _type_group(specs, duct_type)
            if group is None:
                messages.append((ERROR, u"{}: Duct Type '{}' chưa gán nhóm quy cách.".format(name, type_name)))
            elif group.get("kind") != kind:
                messages.append((ERROR, u"{}: Duct Type '{}' thuộc nhóm {} '{}', không hợp với hệ {}.".format(
                    name, type_name, spec_groups.KIND_LABELS[group["kind"]].lower(), _text(group.get("name")),
                    spec_groups.KIND_LABELS[kind].lower())))
    return messages


def _pipe_system_messages(cfg, inventory):
    messages = []
    piping = _dict(inventory).get("piping_system_types")
    if piping is not None:
        water = _dict(_dict(cfg).get("water_systems"))
        unassigned = [_text(item.get("system_type_name")) for item in piping
                      if not classification.water_assignment(water, WATER_SYSTEMS,
                                                             _text(item.get("system_type_unique_id")),
                                                             _text(item.get("system_type_name")))]
        if unassigned:
            messages.append((ERROR, u"Piping System Type chưa gán hệ: " + _names(unassigned)))
    return messages


# --------------------------------------------------------------------------- duct steps

def _check_spec_rows(rows, prefix, messages):
    if not rows:
        messages.append((ERROR, prefix + ": chưa có dòng quy cách."))
        return
    for row in rows:
        label = _band_label(row)
        if _num(row.get("thickness_mm")) is None:
            messages.append((ERROR, u"{} {}: chưa có độ dày tôn.".format(prefix, label)))
        if not _text(row.get("joint_type")):
            messages.append((ERROR, u"{} {}: chưa có mối nối.".format(prefix, label)))
    gaps, overlaps = width_coverage(rows)
    for gap in gaps:
        messages.append((ERROR, u"{}: chưa có quy cách cho {}.".format(prefix, gap)))
    for overlap in overlaps:
        messages.append((ERROR, u"{}: {}.".format(prefix, overlap)))


def _check_fire_joints(rows, prefix, messages):
    """Agreed convention: square TDC carries EI30/45/60 only, TDF55 is EI120."""
    for row in rows:
        joint = _text(row.get("joint_type")).upper()
        levels = [t for t in _ei_tokens(row) if t]
        label = _band_label(row)
        if "TDF55" in joint:
            if levels and levels != ["EI120"]:
                messages.append((ERROR, u"{} {}: TDF55 chỉ dùng cho EI120.".format(prefix, label)))
        elif "TDC" in joint:
            if any(t not in ("EI30", "EI45", "EI60") for t in levels):
                messages.append((ERROR, u"{} {}: TDC chỉ dùng cho EI30, EI45, EI60.".format(prefix, label)))
        elif joint:
            messages.append((ERROR, u"{} {}: ống chống cháy chỉ dùng mối nối TDC hoặc TDF55.".format(prefix, label)))


def check_duct_spec(cfg, inventory):
    specs, _duct = _fabrication(cfg)
    messages = [(ERROR, text) for text in spec_groups.validate(specs)]
    groups = spec_groups.groups(specs)
    if not any(g.get("kind") == "ordinary" for g in groups):
        messages.append((ERROR, u"Chưa có nhóm quy cách ống thường."))
    for group in groups:
        prefix = u"Nhóm '{}'".format(_text(group.get("name")))
        rows = spec_groups.rows(specs, group["id"])
        if group.get("kind") != "fire":
            _check_spec_rows(rows, prefix, messages)
            continue
        if not rows:
            messages.append((ERROR, prefix + u": chưa có dòng quy cách."))
            continue
        by_ei = {}
        for row in rows:
            for token in _ei_tokens(row):
                by_ei.setdefault(token, []).append(row)
        if "" in by_ei:
            messages.append((ERROR, prefix + u": có dòng chưa ghi cấp EI."))
            by_ei.pop("")
        for token in sorted(by_ei, key=lambda t: int(t[2:])):
            _check_spec_rows(by_ei[token], u"{} {}".format(prefix, token), messages)
        _check_fire_joints(rows, prefix, messages)
    duct_types = _dict(inventory).get("duct_types")
    if duct_types is not None:
        unassigned = [_type_label(t) for t in duct_types if isinstance(t, dict) and not _type_group(specs, t)[0]]
        if unassigned:
            messages.append((ERROR, u"Duct Type chưa gán nhóm quy cách (hoặc 'Không dùng'): " + _names(unassigned)))
    used = set(_text(e.get("group")) for e in spec_groups.type_entries(specs))
    empty = [_text(g.get("name")) for g in groups if g["id"] not in used]
    if empty:
        messages.append((WARN, u"Nhóm chưa có Duct Type nào: " + _names(empty)))
    return _result(messages)


def _used_codes(specs):
    codes = []
    for key in ("ordinary", "fire"):
        for row in _list(specs.get(key)):
            if isinstance(row, dict):
                code = duct_joint_rules.code(row.get("joint_type"))
                if code and code not in codes:
                    codes.append(code)
    return codes


def check_duct_joint(cfg, inventory):
    specs, _duct = _fabrication(cfg)
    matrix = _dict(specs.get("connection_matrix"))
    messages = []
    if not _list(matrix.get("pair_rules")):
        messages.append((ERROR, u"Chưa có dòng L max nào: Split Duct không chia được ống chữ nhật."))
    mappings = dict((duct_joint_rules.code(r.get("code")), r) for r in _list(matrix.get("mappings"))
                    if isinstance(r, dict))
    fittings = _dict(inventory).get("duct_fittings")
    pair_codes = set()
    for row in _list(matrix.get("pair_rules")):
        if isinstance(row, dict):
            pair_codes.add(duct_joint_rules.code(row.get("a")))
            pair_codes.add(duct_joint_rules.code(row.get("b")))
    for code in _used_codes(specs):
        family_type = _text(_dict(mappings.get(code)).get("family_type"))
        if not family_type:
            messages.append((ERROR, u"Mã nối {}: chưa chọn Family/Type.".format(code)))
        elif fittings is not None and family_type not in fittings:
            messages.append((ERROR, u"Mã nối {}: Family/Type '{}' không có trong dự án.".format(code, family_type)))
        if code not in pair_codes:
            messages.append((WARN, u"Mã nối {}: chưa có dòng chiều dài L max nào.".format(code)))
    return _result(messages)


def check_duct_wrap(cfg, inventory):
    specs, _duct = _fabrication(cfg)
    rules = [r for r in _list(specs.get("wrapping_rules")) if isinstance(r, dict)]
    fire_rules = [r for r in rules if r.get("kind") == "fire"]
    messages = []
    fire_types = [e for e in spec_groups.type_entries(specs)
                  if _dict(spec_groups.find(specs, _text(e.get("group")))).get("kind") == "fire"]
    if fire_types and not fire_rules:
        messages.append((ERROR, u"Chưa có quy tắc bọc chống cháy cho ống gió chống cháy."))
    elif fire_rules:
        group_rule = any(not duct_type_rules.has_type(r) for r in fire_rules)
        for row in fire_types:
            uid, name = _text(row.get("duct_type_unique_id")), _text(row.get("duct_type_name"))
            if not group_rule and not any(duct_type_rules.type_matches(r, uid, name) for r in fire_rules):
                messages.append((ERROR, u"Duct Type chống cháy '{}' chưa có quy tắc bọc EI.".format(_type_label(row))))
    if not any(r.get("kind") != "fire" for r in rules):
        messages.append((WARN, u"Chưa có quy tắc bọc ống gió thường."))
    for index, rule in enumerate(rules, 1):
        if not _text(rule.get("material")):
            messages.append((WARN, u"Dòng bọc {}: chưa chọn vật liệu.".format(index)))
        elif _num(rule.get("thickness_mm")) is None:
            messages.append((ERROR, u"Dòng bọc {}: chưa có độ dày.".format(index)))
    return _result(messages)


def _is_draft_band(row):
    return (row.get("min_mm") in (None, "") and row.get("max_mm") in (None, "")
            and not _text(row.get("source_label")) and not row.get("support_family"))


def check_duct_support(cfg, inventory):
    _specs, duct = _fabrication(cfg)
    rows = [r for r in _list(duct.get("support_bands")) if isinstance(r, dict) and not _is_draft_band(r)]
    if not rows:
        return _result([(ERROR, u"Chưa có dải giá đỡ ống gió.")])
    messages = []
    if _dict(inventory).get("duct_supports_seeded"):
        messages.append((WARN, u"Dải giá đỡ đang lấy từ máy này, chưa lưu vào dự án; kiểm tra rồi bấm Lưu."))
    loaded = _dict(inventory).get("support_symbol_ids")
    if loaded is not None:
        # Support finds the family by UniqueId: one picked in another project never matches.
        absent = [_band_label(row) for row in rows if row.get("support_family")
                  and _dict(row.get("support_family")).get("symbol_unique_id") not in loaded]
        if absent:
            messages.append((ERROR, u"Family giá đỡ đã chọn không có trong dự án, cần chọn lại cho dải: "
                             + _names(absent)))
    for row in rows:
        label = _band_label(row)
        if not row.get("support_family"):
            messages.append((ERROR, u"Dải {}: chưa chọn Family giá đỡ.".format(label)))
        spacing = _num(row.get("spacing_h_mm"))
        if spacing is None or spacing <= 0:
            messages.append((ERROR, u"Dải {}: chưa có khoảng cách giá đỡ.".format(label)))
    gaps, overlaps = width_coverage(rows)
    messages.extend((ERROR, u"Giá đỡ: chưa có dải cho {}.".format(gap)) for gap in gaps)
    messages.extend((ERROR, u"Giá đỡ: {}.".format(overlap)) for overlap in overlaps)
    return _result(messages)


def _fitting_mapped(label, mappings):
    family, _sep, type_name = label.partition(" : ")
    for row in mappings:
        if _text(row.get("family")) == family and _text(row.get("type_name")) in ("*", type_name):
            return True
    return False


def check_duct_order(cfg, inventory):
    specs, _duct = _fabrication(cfg)
    order = _dict(specs.get("order_rules"))
    mappings = [r for r in _list(order.get("mappings")) if isinstance(r, dict)]
    messages = []
    pending = [_text(row.get("family")) if _text(row.get("type_name")) == "*" else
               u"{} : {}".format(_text(row.get("family")), _text(row.get("type_name")))
               for row in mappings if _text(row.get("mode")) in ("", "pending")]
    if pending:
        messages.append((ERROR, u"{} phụ kiện chưa chọn cách xử lý khi xuất đơn: {}".format(
            len(pending), _names(pending))))
    fittings = _dict(inventory).get("duct_fittings")
    if fittings is not None:
        missing = [label for label in fittings if not _fitting_mapped(label, mappings)]
        if missing:
            messages.append((WARN, u"Phụ kiện ống gió chưa có ánh xạ xuất đơn: " + _names(missing)))
    return _result(messages)


# --------------------------------------------------------------------------- water steps

def _water_sizes(system, inventory):
    sizes = _dict(_dict(inventory).get("pipe_sizes"))
    return sizes.get(_text(system.get("pipe_type")))


def check_water_spec(system, inventory, system_key=""):
    messages = []
    if not _list(system.get("system_types")):
        messages.append((WARN, u"Chưa có Piping System Type nào gán vào hệ này. "
                               u"Gán ở Phân loại hệ, hoặc bỏ tick hệ ở Tổng quan nếu dự án không có."))
    if system_key in SLOPED_SYSTEMS:
        slope = _num(_dict(system.get("build")).get("slope_pct"))
        if slope is None or slope <= 0:
            messages.append((WARN, u"Hệ thoát nước chưa có độ dốc dựng ống."))
    pipe_type = _text(system.get("pipe_type"))
    if _is_placeholder(pipe_type):
        messages.append((ERROR, u"Chưa chọn Pipe Type cho hệ."))
    else:
        known = _dict(inventory).get("pipe_sizes")
        if known is not None and pipe_type not in known:
            messages.append((ERROR, u"Pipe Type '{}' không có trong dự án.".format(pipe_type)))
    return _result(messages)


def check_water_catalog(system, inventory):
    messages = []
    sizes = _water_sizes(system, inventory)
    if sizes:
        catalog_dn = set(_num(item.get("dn")) for item in _list(system.get("catalog_items")) if isinstance(item, dict))
        missing = [_fmt(dn) for dn in sizes if dn not in catalog_dn]
        if missing:
            messages.append((WARN, u"Danh mục chưa có vật tư cho DN: " + _names(missing, 10)))
    return _result(messages)


def _check_dn_matrix(rows, sizes, title, messages):
    rows = [r for r in _list(rows) if isinstance(r, dict)]
    if not rows:
        messages.append((ERROR, u"Chưa có bảng {} theo DN.".format(title)))
        return
    if sizes:
        missing = dn_gaps(rows, sizes)
        if missing:
            messages.append((ERROR, u"Bảng {} chưa phủ DN: {}".format(title, _names([_fmt(d) for d in missing], 10))))


def check_water_insulation(system_key, system, inventory):
    insulation = _dict(system.get("insulation"))
    if not insulation.get("enabled", True):
        if system_key in INSULATION_OPTIONAL:
            return _result([])
        return _result([(WARN, u"Bảo ôn đang tắt cho hệ này.")])
    messages = []
    if _is_placeholder(insulation.get("insulation_type")):
        messages.append((ERROR, u"Chưa chọn loại bảo ôn."))
    _check_dn_matrix(insulation.get("thickness_matrix"), _water_sizes(system, inventory), u"độ dày bảo ôn", messages)
    return _result(messages)


def check_water_support(system, inventory):
    supports = _dict(system.get("supports"))
    messages = []
    if _is_placeholder(supports.get("hanger_symbol")):
        messages.append((ERROR, u"Chưa chọn Family giá đỡ."))
    _check_dn_matrix(supports.get("spacing_matrix"), _water_sizes(system, inventory), u"khoảng cách giá đỡ", messages)
    return _result(messages)


# --------------------------------------------------------------------------- basis / approval

BASIS_KEY = "setup_basis"
PROJECT_BASIS = "project"  # one approval for the whole setup


def setup_basis(cfg):
    """{screen or old step id: {"note": text, "approved": bool}} stored with the project fabrication rules."""
    specs, _duct = _fabrication(cfg)
    basis = specs.get(BASIS_KEY)
    return basis if isinstance(basis, dict) else {}


def screen_note(basis, screen_id):
    """Optional source note of a screen; notes of the old, finer steps are shown joined."""
    entry = _dict(basis).get(screen_id)
    if isinstance(entry, dict):
        return _text(entry.get("note"))
    notes = []
    for step_id in dict((s, ids) for s, _title, ids in SCREENS).get(screen_id, ()):
        note = _text(_dict(_dict(basis).get(step_id)).get("note"))
        if note and note not in notes:
            notes.append(note)
    return u"; ".join(notes)


def is_approved(basis):
    """The project tick; a setup whose old steps were all approved counts as approved."""
    basis = _dict(basis)
    if isinstance(basis.get(PROJECT_BASIS), dict):
        return bool(basis[PROJECT_BASIS].get("approved"))
    old_steps = [s for s in all_step_ids() if not s.endswith("." + CATALOG_PART)]
    return all(_dict(basis.get(step_id)).get("approved") for step_id in old_steps)


# --------------------------------------------------------------------------- entry points

def evaluate(cfg, inventory=None):
    """Results of the steps of every system the project has; other systems are left out."""
    inventory = _dict(inventory)
    present = project_systems(cfg)
    results = {SYSTEMS_STEP: check_systems(cfg, inventory)}
    if present[DUCT]:
        results.update({
            "duct.spec": check_duct_spec(cfg, inventory),
            "duct.joint": check_duct_joint(cfg, inventory),
            "duct.wrap": check_duct_wrap(cfg, inventory),
            "duct.support": check_duct_support(cfg, inventory),
            "duct.order": check_duct_order(cfg, inventory),
        })
    systems = _dict(_dict(cfg).get("water_systems"))
    for key in WATER_SYSTEMS:
        if not present[key]:
            continue
        system = _dict(systems.get(key))
        results[water_step(key, "spec")] = check_water_spec(system, inventory, key)
        results[water_step(key, "insulation")] = check_water_insulation(key, system, inventory)
        results[water_step(key, "support")] = check_water_support(system, inventory)
        results[water_step(key, CATALOG_PART)] = check_water_catalog(system, inventory)
    return results


def _merged(results, step_ids):
    """One result of several steps; water messages carry the name of their system."""
    messages = []
    for step_id in step_ids:
        prefix = u""
        if step_id.startswith("water."):
            prefix = system_label(step_id.split(".")[1]) + u": "
        for level, text in _dict(results.get(step_id)).get("messages") or []:
            messages.append((level, prefix + text))
    return _result(messages)


def water_status(results):
    """{water system: status of its row in screen "Ống nước"}."""
    return dict((key, _merged(results, [water_step(key, part) for part in WATER_PARTS if part != CATALOG_PART])["status"])
                for key in WATER_SYSTEMS if water_step(key, "spec") in results)


def screen_results(results):
    """{screen id: result} of the screens the project needs (a screen without steps is left out)."""
    screens = {}
    for screen_id, _title, step_ids in SCREENS:
        present = [step_id for step_id in step_ids if step_id in results]
        if present:
            screens[screen_id] = _merged(results, present)
    return screens


def visible_screens(present):
    """Ids of the screens to show for the systems of the project."""
    def shown(step_id):
        system = DUCT if step_id.startswith("duct.") else step_id.split(".")[1] if "." in step_id else ""
        return not system or present.get(system)
    return [screen_id for screen_id, _title, ids in SCREENS if not ids or any(shown(s) for s in ids)]


def screen_of(step_id):
    return next((screen_id for screen_id, _title, ids in SCREENS if step_id in ids), "")


def command_results(cfg, inventory, results, systems=None):
    """What each command still misses: [{id, title, status, messages, missing, target}], in work order.

    ``target`` is the (screen id, water system key or "") to open first. ``missing`` is
    [(screen id, text)] of what the command itself reports: errors and WARN_IS_MISSING. ``systems`` narrows the water commands to these systems.
    """
    present = project_systems(cfg)
    duct_types = _result(_duct_system_messages(cfg, inventory))
    pipe_types = _result(_pipe_system_messages(cfg, inventory))
    rows = []
    for command_id, title, duct_command, needs in COMMANDS:
        keys = [DUCT] if duct_command else [key for key in WATER_SYSTEMS
                                            if present[key] and (systems is None or key in systems)]
        if not keys or (duct_command and not present[DUCT]):
            continue
        parts = []  # (step id, result)
        for need in needs:
            if need == SYSTEMS_STEP:
                parts.append((SYSTEMS_STEP, duct_types if duct_command else pipe_types))
            elif duct_command:
                parts.append((need, _merged(results, [need])))
            else:
                parts.extend((water_step(key, need), _merged(results, [water_step(key, need)])) for key in keys)
        merged = _result([message for _step, result in parts for message in result["messages"]])
        first = next((step for step, result in parts if result["status"] == ERROR), None)
        if first is None:
            first = next((step for step, result in parts if result["status"] != OK), parts[0][0])
        missing = [(screen_of(step), text) for step, result in parts for level, text in result["messages"]
                   if level == ERROR or step.split(".")[-1] in WARN_IS_MISSING]
        merged.update(id=command_id, title=title, missing=missing,
                      target=(screen_of(first), first.split(".")[1] if first.startswith("water.") else ""))
        rows.append(merged)
    return rows


def missing_notes(cfg, inventory, command_ids, systems=None, limit=3):
    """Lines a command shows before it runs; [] when its setup is complete.

    Up to ``limit`` lines per command id, then how many more there are.
    """
    titles = dict((screen_id, title) for screen_id, title, _ids in SCREENS)
    lines, seen = [], set()
    for row in command_results(cfg, inventory, evaluate(cfg, inventory), systems):
        if row["id"] not in command_ids:
            continue
        items = [item for item in row["missing"] if item not in seen]
        seen.update(items)
        lines.extend(u"• {}: {}".format(titles[screen_id], text) for screen_id, text in items[:limit])
        if len(items) > limit:
            lines.append(u"• +{} mục khác ({})".format(len(items) - limit, row["title"]))
    if not lines:
        return []
    return ([u"MEP Setting còn thiếu cho lệnh này (lệnh vẫn chạy):"] + lines
            + [u"Bổ sung ở GEN › MEP Setting › Tổng quan."])


def summary_lines(results, titles):
    """One line per step that is not OK, in ``titles`` order ({step_id: title})."""
    lines = []
    for step_id, title in titles:
        result = results.get(step_id)
        if result and result["status"] != OK:
            mark = u"✗" if result["status"] == ERROR else u"⚠"
            lines.append(u"{} {} ({} mục)".format(mark, title, len(result["messages"])))
    return lines
