# -*- coding: utf-8 -*-
"""Workset Check - luật "đối tượng nào thuộc workset nào" (pure Python).

Luật lưu trong RVT (ProjectInformation, cùng schema bảng layer CAD, key RULES_KEY):
    {"version": 1,
     "system_types": {<UniqueId System Type>: {"name", "workset_id", "workset_name"} | {"name", "ignore": True}},
     "categories":   {<CATEGORY_GROUPS key>:  {"workset_id", "workset_name"} | {"ignore": True}}}
Workset lưu theo Id (đổi tên vẫn khớp) kèm tên để dự phòng khi Id không còn.
"""
from __future__ import unicode_literals

RULES_KEY = "WorksetRules"
VERSION = 1

# Nhóm theo category: máng cáp/ống luồn luôn theo nhóm; thiết bị dùng nhóm nếu đã gán,
# chưa gán thì theo hệ nối vào (AHU nối gió + nước lạnh khác workset -> cần xem).
CATEGORY_GROUPS = (
    ("cable_tray", u"Máng cáp + phụ kiện"),
    ("conduit", u"Ống luồn dây + phụ kiện"),
    ("elec_equipment", u"Thiết bị điện, ổ cắm, công tắc"),
    ("lighting", u"Đèn chiếu sáng"),
    ("mech_equipment", u"Thiết bị cơ khí (AHU, FCU, bơm, quạt...)"),
    ("plumbing_fixtures", u"Thiết bị vệ sinh"),
)
GROUP_LABELS = dict(CATEGORY_GROUPS)

OK = "ok"
WRONG = "wrong"
REVIEW = "review"
IGNORED = "ignored"
UNMAPPED = "unmapped"
STATUS_TEXT = {WRONG: u"Sai workset", REVIEW: u"Cần xem", OK: u"Đúng", IGNORED: u"Không kiểm",
               UNMAPPED: u"Chưa gán luật"}

UNSET = u"(Chưa gán)"
IGNORE = u"(Không kiểm)"

text_type = type(u"")


def _text(value):
    return text_type(value if value is not None else u"").strip()


def normalize(data):
    data = data if isinstance(data, dict) else {}
    out = {"version": VERSION, "system_types": {}, "categories": {}}
    for part in ("system_types", "categories"):
        src = data.get(part)
        for key, entry in (src.items() if isinstance(src, dict) else []):
            if isinstance(entry, dict) and (entry.get("ignore") or entry.get("workset_id") is not None
                                            or _text(entry.get("workset_name"))):
                out[part][_text(key)] = dict(entry)
    return out


def is_empty(rules):
    rules = normalize(rules)
    return not rules["system_types"] and not rules["categories"]


def choice_of(entry, worksets):
    """Chuỗi hiện trong ô Workset của bảng luật cho 1 entry."""
    if not isinstance(entry, dict):
        return UNSET
    if entry.get("ignore"):
        return IGNORE
    ws_id = resolve(entry, worksets)
    return worksets[ws_id] if ws_id is not None else UNSET


def entry_from_choice(choice, worksets, name=u""):
    """Entry lưu trữ cho lựa chọn trong bảng luật; None = chưa gán."""
    choice = _text(choice)
    if choice == IGNORE:
        entry = {"ignore": True}
    else:
        ws_id = next((i for i, n in worksets.items() if n == choice), None)
        if ws_id is None:
            return None
        entry = {"workset_id": ws_id, "workset_name": choice}
    if name:
        entry["name"] = name
    return entry


def resolve(entry, worksets):
    """Id workset (int) của entry trong bảng worksets {id: name}; None nếu không còn."""
    ws_id = entry.get("workset_id")
    if ws_id is not None:
        try:
            ws_id = int(ws_id)
        except (TypeError, ValueError):
            ws_id = None
    if ws_id is not None and ws_id in worksets:
        return ws_id
    name = _text(entry.get("workset_name"))
    return next((i for i, n in worksets.items() if name and n == name), None)


def _target(entry, worksets, label):
    """(status, workset_id, reason) cho 1 entry luật."""
    if entry is None:
        return UNMAPPED, None, u"{} chưa gán workset".format(label)
    if entry.get("ignore"):
        return IGNORED, None, u""
    ws_id = resolve(entry, worksets)
    if ws_id is None:
        return REVIEW, None, u"Workset trong luật không còn: {}".format(_text(entry.get("workset_name")))
    return OK, ws_id, u""


def classify(info, rules, worksets):
    """Workset đúng của 1 đối tượng.

    info: {"current": int workset id, "group": key CATEGORY_GROUPS hoặc "",
           "systems": [(uid, name)] các System Type nối vào (không trùng), "blocked": lý do không sửa được}
    -> {"status", "expected": int|None, "reason"}
    """
    rules = rules if isinstance(rules, dict) else {}
    cats = rules.get("categories") or {}
    types = rules.get("system_types") or {}
    group = info.get("group") or u""
    status, expected, reason = UNMAPPED, None, u""
    if group and (group in cats or group in ("cable_tray", "conduit")):
        status, expected, reason = _target(cats.get(group), worksets, GROUP_LABELS.get(group, group))
    else:
        systems = info.get("systems") or []
        if not systems:
            return {"status": REVIEW, "expected": None, "reason": u"Chưa thuộc hệ nào"}
        targets = [_target(types.get(uid), worksets, u"Hệ {}".format(name)) for uid, name in systems]
        fixed = set(t[1] for t in targets if t[0] == OK)
        if len(fixed) > 1:
            return {"status": REVIEW, "expected": None,
                    "reason": u"Nối nhiều hệ khác workset: {}".format(u", ".join(n for _u, n in systems))}
        if any(t[0] == REVIEW for t in targets):
            status, expected, reason = next(t for t in targets if t[0] == REVIEW)
        elif fixed:
            status, expected, reason = OK, fixed.pop(), u""
        elif all(t[0] == IGNORED for t in targets):
            status, reason = IGNORED, u""
        else:
            status, reason = UNMAPPED, next(t[2] for t in targets if t[0] == UNMAPPED)
    if status != OK:
        return {"status": status, "expected": None, "reason": reason}
    if info.get("current") == expected:
        return {"status": OK, "expected": expected, "reason": u""}
    blocked = _text(info.get("blocked"))
    if blocked:
        return {"status": REVIEW, "expected": expected, "reason": blocked}
    return {"status": WRONG, "expected": expected, "reason": u""}


def summary(results):
    """Đếm theo trạng thái: {status: n}."""
    counts = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return counts
