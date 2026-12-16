# -*- coding: utf-8 -*-
"""Duct spec groups ("nhóm quy cách"): pure data rules, no Revit.

fabrication_rules keeps the band rows in ``ordinary`` / ``fire``; every row carries
``group`` (a group id). ``spec_groups`` lists the groups ({id, name, kind}) and
``duct_type_groups`` maps each Duct Type ({duct_type_unique_id, duct_type_name, group})
to one group, or to NONE ("Không dùng"). A row never names a Duct Type: every Duct
Type of a group shares the group's bands.
"""
from __future__ import unicode_literals
import copy

from duct_joint_json import dumps_ascii

text_type = type(u"")
TYPE_KEYS = ("duct_type_unique_id", "duct_type_name")
KINDS = ("ordinary", "fire")
NONE = "none"
KIND_LABELS = {"ordinary": u"Thường", "fire": u"Chống cháy"}
DEFAULT_NAMES = {"ordinary": u"Ống thường", "fire": u"Ống chống cháy"}


def _text(value):
    return text_type(value or u"").strip()


def _same_type(entry, unique_id, name):
    # Same rule as duct_type_rules.type_matches: a stale UID never binds by name.
    uid = _text(entry.get("duct_type_unique_id"))
    label = _text(entry.get("duct_type_name"))
    return uid == unique_id if uid else bool(label and label == name)


def groups(specs):
    rows = specs.get("spec_groups") if isinstance(specs, dict) else None
    return [g for g in rows or [] if isinstance(g, dict) and _text(g.get("id"))]


def find(specs, group_id):
    for group in groups(specs):
        if group["id"] == group_id:
            return group
    return None


def label(specs, group_id):
    if group_id == NONE:
        return u"Không dùng"
    group = find(specs, group_id)
    return _text(group.get("name")) if group else u""


def rows(specs, group_id):
    group = find(specs, group_id)
    if group is None:
        return []
    return [r for r in specs.get(group["kind"]) or [] if isinstance(r, dict) and r.get("group") == group_id]


def type_entries(specs):
    rows_ = specs.get("duct_type_groups") if isinstance(specs, dict) else None
    return [r for r in rows_ or [] if isinstance(r, dict)]


def group_of(specs, unique_id, name):
    """Group id of a Duct Type: an id, NONE, or '' when not assigned."""
    for entry in type_entries(specs):
        if _same_type(entry, unique_id, name):
            return _text(entry.get("group"))
    return u""


def type_joints(specs, unique_id, name):
    """Joint codes a Duct Type is meant for (empty = any)."""
    for entry in type_entries(specs):
        if _same_type(entry, unique_id, name):
            return [_text(c).upper() for c in entry.get("joints") or [] if _text(c)]
    return []


def parse_joints(value):
    """'C, TDC' -> ['C', 'TDC'] as joint codes (prefixes such as 'Nẹp' / 'Bích' are dropped)."""
    import duct_joint_rules
    codes = []
    for part in _text(value).replace(u";", u",").split(u","):
        code = duct_joint_rules.code(part)
        if code and code not in codes:
            codes.append(code)
    return codes


def joint_warning(specs, unique_id, name, code):
    """Warning text when the band's joint is not one the Duct Type is meant for; '' if fine."""
    joints = type_joints(specs, unique_id, name)
    if not joints or not code or code.upper() in joints:
        return u""
    return u"Duct Type '{}' dành cho mối nối {}, nhưng dải W này là {}; vẫn chia/xuất theo {}.".format(
        name, u"/".join(joints), code, code)


def new_id(specs):
    used = set(g["id"] for g in groups(specs))
    number = 1
    while "g{}".format(number) in used:
        number += 1
    return "g{}".format(number)


def _signature(rows_):
    clean = []
    for row in rows_:
        item = dict((k, v) for k, v in row.items() if k not in TYPE_KEYS and k != "group")
        # Not json.dumps: IronPython's ASCII encoder fails on Vietnamese text (byte 0xED).
        clean.append(dumps_ascii(item, sort_keys=True))
    return tuple(clean)


def _bound(value):
    if value is None or _text(value) == u"":
        return None
    return float(value)


def _overlaps(a, b):
    """Do the W bands of two rows share a width?"""
    a_lo, b_lo = _bound(a.get("min_mm")), _bound(b.get("min_mm"))
    a_hi, b_hi = _bound(a.get("max_mm")), _bound(b.get("max_mm"))
    a_lo_in, b_lo_in = "=" in _text(a.get("min_op")), "=" in _text(b.get("min_op"))
    a_hi_in, b_hi_in = "=" in _text(a.get("max_op")), "=" in _text(b.get("max_op"))
    if a_lo is None or (b_lo is not None and b_lo > a_lo):
        lo, lo_in = b_lo, b_lo_in
    elif b_lo is None or a_lo > b_lo:
        lo, lo_in = a_lo, a_lo_in
    else:
        lo, lo_in = a_lo, a_lo_in and b_lo_in
    if a_hi is None or (b_hi is not None and b_hi < a_hi):
        hi, hi_in = b_hi, b_hi_in
    elif b_hi is None or a_hi < b_hi:
        hi, hi_in = a_hi, a_hi_in
    else:
        hi, hi_in = a_hi, a_hi_in and b_hi_in
    if lo is None or hi is None:
        return True
    return lo < hi or (lo == hi and lo_in and hi_in)


def _fits(rows_, group_rows):
    """Rows can join a group when each is already there or overlaps none of its bands."""
    group_signatures = set(_signature([r]) for r in group_rows)
    for row in rows_:
        if _signature([row]) in group_signatures:
            continue
        if any(_overlaps(row, other) for other in group_rows):
            return False
    return True


def _joint_codes(rows_):
    import duct_joint_rules
    codes = []
    for row in rows_:
        code = duct_joint_rules.code(_text(row.get("joint_type")))
        if code and code not in codes:
            codes.append(code)
    return codes


def migrate(specs):
    """Turn per-row Duct Types into groups, in place. Idempotent.

    Fire: each distinct set of bands is a group (the Type decides the EI, e.g. TDC = EI60).
    Ordinary: Types whose bands do not overlap share one table, as projects that pick a
    Type per W range (C under 600, TDC to 1600, V above) did; each Type keeps the joint
    codes it had (``joints``) so a duct drawn with the wrong Type can be warned about.
    """
    if not isinstance(specs, dict) or isinstance(specs.get("spec_groups"), list):
        return specs
    new_groups, mapping, seen_types = [], [], set()
    for kind in KINDS:
        source = [r for r in specs.get(kind) or [] if isinstance(r, dict)]
        by_type, order = {}, []
        for row in source:
            key = (_text(row.get("duct_type_unique_id")), _text(row.get("duct_type_name")))
            if key not in by_type:
                by_type[key] = []
                order.append(key)
            by_type[key].append(row)
        by_signature, kept, group_rows = {}, [], {}
        for key in order:
            signature = _signature(by_type[key])
            group_id = by_signature.get(signature)
            if group_id is None and kind == "ordinary":
                group_id = next((gid for gid, rows_ in group_rows.items() if _fits(by_type[key], rows_)), None)
            if group_id is None:
                group_id = "g{}".format(len(new_groups) + 1)
                count = sum(1 for g in new_groups if g["kind"] == kind)
                name = DEFAULT_NAMES[kind] + (u" {}".format(count + 1) if count else u"")
                new_groups.append(dict(id=group_id, name=name, kind=kind))
                group_rows[group_id] = []
            by_signature.setdefault(signature, group_id)
            existing = set(_signature([r]) for r in group_rows[group_id])
            for row in by_type[key]:
                if _signature([row]) in existing:
                    continue
                item = dict((k, copy.deepcopy(v)) for k, v in row.items() if k not in TYPE_KEYS)
                item["group"] = group_id
                kept.append(item)
                group_rows[group_id].append(row)
            if any(key) and key not in seen_types:
                seen_types.add(key)
                entry = dict(duct_type_unique_id=key[0], duct_type_name=key[1], group=group_id)
                if kind == "ordinary":
                    entry["joints"] = _joint_codes(by_type[key])
                mapping.append(entry)
        specs[kind] = kept
    if not any(g["kind"] == "ordinary" for g in new_groups):
        new_groups.insert(0, dict(id="g{}".format(len(new_groups) + 1), name=DEFAULT_NAMES["ordinary"],
                                  kind="ordinary"))
    specs["spec_groups"] = new_groups
    specs["duct_type_groups"] = mapping
    return specs


def strip_types(specs):
    """Machine settings keep the groups and bands, never this project's Duct Types."""
    if isinstance(specs, dict):
        specs.pop("duct_type_groups", None)


def validate(specs):
    """Structural errors of the groups (list of messages)."""
    errors, names = [], set()
    ids = set()
    for group in groups(specs):
        name = _text(group.get("name"))
        if not name:
            errors.append(u"Có nhóm quy cách chưa đặt tên.")
        elif name.lower() in names:
            errors.append(u"Tên nhóm quy cách bị trùng: {}.".format(name))
        names.add(name.lower())
        ids.add(group["id"])
        if group.get("kind") not in KINDS:
            errors.append(u"Nhóm '{}' chưa chọn loại thường / chống cháy.".format(name))
    for kind in KINDS:
        for row in specs.get(kind) or []:
            if isinstance(row, dict) and row.get("group") not in ids:
                errors.append(u"Có dòng quy cách không thuộc nhóm nào ({}).".format(_text(row.get("source_label"))))
                break
    for entry in type_entries(specs):
        group_id = _text(entry.get("group"))
        if group_id and group_id != NONE and group_id not in ids:
            errors.append(u"Duct Type '{}' gán vào nhóm không còn tồn tại.".format(_text(entry.get("duct_type_name"))))
    return errors
