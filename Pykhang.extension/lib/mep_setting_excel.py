# -*- coding: utf-8 -*-
"""MEP Setting <-> Excel tables (pure Python; xlsx I/O lives in xlsx_tables).

``to_tables(cfg, ctx)`` gives one table per step; ``from_tables(cfg, tables, ctx)`` applies
the sheets present in a workbook back onto a copy of ``cfg`` and returns ``(cfg, errors)``
with errors as "Sheet 'x' dòng N: ..." (N = Excel row). Sheets absent from the file are
left unchanged; a present sheet replaces that table completely. Names that do not exist
in the project (System Type, Duct Type, Family) are errors, never guessed.

``ctx`` (built by the MEP Setting window):
    duct_types         {label: {duct_type_unique_id, duct_type_name}}
    duct_type_label    callable(entry) -> label
    support_families   {label: support_family dict}
    support_label      callable(band row) -> label
    mechanical_system_types / piping_system_types   inventory lists
    step_titles        [(step_id, title)]
"""
from __future__ import unicode_literals

import copy

import catalog_xlsx
import duct_band_text
import duct_order_rules
import duct_spec_groups as spec_groups
import duct_type_rules
import mep_setup_checks
import mep_system_classification as cls
import water_material_rules as wmr

text_type = type(u"")

GENERAL = u"0 Thông số chung"
DUCT_SYS = u"1 Phân loại ống gió"
PIPE_SYS = u"1 Phân loại ống nước"
SPEC_GROUPS = u"2 Nhóm quy cách"
TYPE_GROUPS = u"2 Duct Type theo nhóm"
SPEC_HEADERS = [u"Nhóm", u"Loại", u"Cấp EI", u"Kích thước W", u"Tôn (mm)", u"Mối nối"]
UNUSED_GROUP = u"Không dùng"
JOINTS_HEADER = u"Mối nối của Type (trống = mọi)"
PAIRS = u"3 Ma trận nối"
JOINT_MAP = u"3 Mã nối - Family"
WRAP = u"4 Bọc"
SUPPORT = u"5 Giá đỡ ống gió"
ORDER = u"6 Xuất đơn"
WATER = u"7 Hệ nước"
CATALOG = u"8 Catalog vật tư"
INSULATION = u"9 Bảo ôn theo DN"
WATER_SUPPORT = u"10 Giá đỡ ống nước"
BASIS = u"11 Căn cứ & duyệt"

YES, NO = u"Có", u"Không"
WRAP_KINDS = {"ordinary": u"Thường", "fire": u"Chống cháy"}
GENERAL_ITEMS = (
    ("matrix_minimum", u"Ma trận nối: đốt ngắn tối thiểu (mm)"),
    ("order_policy", u"Xuất đơn: phụ kiện nối nhiều cấp EI"),
    ("order_parameter", u"Xuất đơn: parameter EI"),
    ("order_mitered", u"Xuất đơn: L/R co vuông"),
)
MITERED = {"shoulder": u"Shoulder Length", "blank": u"Để trống L/R"}
CATALOG_COLUMNS = catalog_xlsx.COLUMNS


# ------------------------------------------------------------------ helpers

def _text(value):
    return text_type(value if value is not None else u"").strip()


def _yes(value):
    return _text(value).lower() in (u"có", u"co", u"x", u"1", u"true", u"yes", u"đã duyệt", u"y")


def _yes_text(value):
    return YES if value else u""


def _number(value, caption, optional=True):
    text = _text(value).replace(",", ".")
    if not text:
        if optional:
            return None
        raise ValueError(caption + u" bắt buộc.")
    try:
        number = float(text)
    except ValueError:
        raise ValueError(u"{} phải là số (nhận: {}).".format(caption, text))
    return int(number) if number.is_integer() else number


def _cell(value):
    if value is None:
        return u""
    if isinstance(value, bool):
        return _yes_text(value)
    return value


def _specs(cfg):
    duct = cfg.setdefault("quantity_setup", {}).setdefault("duct", {})
    if not isinstance(duct, dict):
        raise ValueError(u"Dữ liệu ống gió hiện tại sai cấu trúc; không nhập Excel được.")
    return duct, duct.setdefault("fabrication_rules", {})


def _water(cfg):
    ws = cfg.setdefault("water_systems", {})
    for key in wmr.SYSTEM_KEYS:
        if not isinstance(ws.get(key), dict):
            ws[key] = wmr.default_water_system_config(key)
    return ws


def _system_label(key):
    return wmr.SYSTEM_DISPLAY_NAMES.get(key, key)


def _system_key(value):
    text = _text(value)
    for key in wmr.SYSTEM_KEYS:
        if text in (key, wmr.SYSTEM_DISPLAY_NAMES[key]):
            return key
    raise ValueError(u"Hệ '{}' không hợp lệ (dùng: {}).".format(
        text, u", ".join(wmr.SYSTEM_DISPLAY_NAMES[k] for k in wmr.SYSTEM_KEYS)))


def _type_label(ctx, entry):
    if not isinstance(entry, dict) or not entry.get("duct_type_name"):
        return u""
    return ctx["duct_type_label"](entry)


def _type_entry(ctx, label, old=None):
    """Duct Type for a label; a label left as exported keeps the old reference even if the
    type is missing from this project (the leader did not touch that cell)."""
    label = _text(label)
    if not label:
        return {}
    if isinstance(old, dict) and old.get("duct_type_name") and label == _type_label(ctx, old):
        return dict((k, old.get(k, u"")) for k in duct_type_rules.TYPE_KEYS)
    entry = ctx["duct_types"].get(label)
    if not entry or not entry.get("duct_type_unique_id"):
        raise ValueError(u"Duct Type '{}' không có trong dự án.".format(label))
    return copy.deepcopy(entry)


def _kept(error, kept):
    return u"{} — giữ nguyên dòng cũ.".format(error) if kept else u"{} — bỏ qua dòng này.".format(error)


class _Sheet(object):
    """Rows of one sheet as dicts keyed by header; collects row errors."""

    def __init__(self, name, rows, errors):
        self.name, self.errors = name, errors
        headers = [_text(h) for h in (rows[0] if rows else [])]
        self.rows = []
        for number, values in enumerate(rows[1:], 2):
            if not any(_text(v) for v in values):
                continue
            self.rows.append((number, dict((h, values[i] if i < len(values) else u"")
                                           for i, h in enumerate(headers) if h)))

    def each(self):
        for number, row in self.rows:
            yield number, row

    def error(self, number, message):
        self.errors.append(u"Sheet '{}' dòng {}: {}".format(self.name, number, message))


# ------------------------------------------------------------------ export

def to_tables(cfg, ctx):
    """[(sheet name, headers, rows, widths)] describing the whole setup."""
    cfg = cfg if isinstance(cfg, dict) else {}
    duct = ((cfg.get("quantity_setup") or {}).get("duct") or {}) if isinstance(cfg.get("quantity_setup"), dict) else {}
    duct = duct if isinstance(duct, dict) else {}
    specs = duct.get("fabrication_rules") if isinstance(duct.get("fabrication_rules"), dict) else {}
    matrix = specs.get("connection_matrix") or {}
    order = duct_order_rules.validate(specs.get("order_rules"))
    ws = cfg.get("water_systems") if isinstance(cfg.get("water_systems"), dict) else {}
    tables = []

    tables.append((GENERAL, [u"Mục", u"Giá trị"], [
        [GENERAL_ITEMS[0][1], _cell(matrix.get("minimum_mm", 100))],
        [GENERAL_ITEMS[1][1], duct_order_rules.POLICY_LABELS.get(order.get("mixed_ei_policy"), u"")],
        [GENERAL_ITEMS[2][1], order.get("ei_parameter", u"")],
        [GENERAL_ITEMS[3][1], MITERED.get(order.get("mitered_measure"), MITERED["blank"])],
    ], [48, 40]))

    rows = cls.merge_duct_rows(cls.duct_rows(specs), ctx.get("mechanical_system_types") or [])
    tables.append((DUCT_SYS, [u"System Type", u"Sử dụng", u"Chống cháy", u"Duct Type chữ nhật", u"Duct Type tròn"],
                   [[r["system_type_name"], cls.duct_system_label(r.get("system")), _yes_text(r.get("fire")),
                     _type_label(ctx, r.get("rect")), _type_label(ctx, r.get("round"))] for r in rows],
                   [34, 18, 12, 36, 36]))
    water_labels = dict((k, _system_label(k)) for k in wmr.SYSTEM_KEYS)
    water_labels[cls.WATER_NONE] = u"Không thuộc"
    tables.append((PIPE_SYS, [u"Piping System Type", u"Hệ nước"],
                   [[p["system_type_name"], water_labels.get(cls.water_assignment(
                       ws, wmr.SYSTEM_KEYS, p["system_type_unique_id"], p["system_type_name"]), u"")]
                    for p in ctx.get("piping_system_types") or []], [40, 18]))

    if not isinstance(specs.get("spec_groups"), list):
        specs = spec_groups.migrate(copy.deepcopy(specs))
    group_rows = []
    for group in spec_groups.groups(specs):
        head = [group.get("name", u""), spec_groups.KIND_LABELS.get(group.get("kind"), u"")]
        bands = spec_groups.rows(specs, group["id"])
        for entry in bands:
            group_rows.append(head + [entry.get("ei_label", u"") if group.get("kind") == "fire" else u"",
                                      entry.get("source_label", u""), _cell(entry.get("thickness_mm")),
                                      entry.get("joint_type", u"")])
        if not bands:
            group_rows.append(head + [u"", u"", u"", u""])
    tables.append((SPEC_GROUPS, SPEC_HEADERS, group_rows, [26, 12, 20, 22, 10, 16]))
    type_rows, listed = [], set()
    for label, entry in sorted((ctx.get("duct_types") or {}).items()):
        listed.add(label)
        group_id = spec_groups.group_of(specs, entry.get("duct_type_unique_id", u""), entry.get("duct_type_name", u""))
        joints = spec_groups.type_joints(specs, entry.get("duct_type_unique_id", u""), entry.get("duct_type_name", u""))
        type_rows.append([label, spec_groups.label(specs, group_id), u", ".join(joints)])
    for entry in spec_groups.type_entries(specs):
        label = _type_label(ctx, entry)
        if label and label not in listed:
            type_rows.append([label, spec_groups.label(specs, entry.get("group")), u", ".join(entry.get("joints") or [])])
    tables.append((TYPE_GROUPS, [u"Duct Type", u"Nhóm quy cách", JOINTS_HEADER], type_rows, [40, 26, 30]))

    tables.append((PAIRS, [u"Đầu A", u"Đầu B", u"L min (trống = chung)", u"L max"],
                   [[r.get("a", u""), r.get("b", u""), _cell(r.get("min_mm")), _cell(r.get("max_mm"))]
                    for r in matrix.get("pair_rules") or []], [10, 10, 20, 12]))
    tables.append((JOINT_MAP, [u"Mã nối", u"Family / Type"],
                   [[r.get("code", u""), r.get("family_type", u"")] for r in matrix.get("mappings") or []], [12, 50]))

    tables.append((WRAP, [u"Kiểu bọc", u"Duct Type", u"Vật liệu", u"EI", u"Dày mỗi lớp (mm)", u"System Type áp dụng (trống = tất cả)"],
                   [[WRAP_KINDS.get(r.get("kind"), WRAP_KINDS["ordinary"]), _type_label(ctx, r), r.get("material", u""),
                     r.get("ei", u""), _cell(r.get("thickness_mm")), r.get("system_filter", u"")]
                    for r in specs.get("wrapping_rules") or [] if isinstance(r, dict)], [14, 36, 30, 8, 16, 20]))

    tables.append((SUPPORT, [u"Nhãn kích cỡ", u"Cận dưới", u"Từ (mm)", u"Cận trên", u"Đến (mm)", u"Family/Type",
                             u"Khoảng cách (mm)"],
                   [[b.get("source_label", u""), b.get("min_op", u""), _cell(b.get("min_mm")), b.get("max_op", u""),
                     _cell(b.get("max_mm")), ctx["support_label"](b) if b.get("support_family") else u"",
                     _cell(b.get("spacing_h_mm"))]
                    for b in duct.get("support_bands") or [] if isinstance(b, dict)], [16, 10, 10, 10, 10, 44, 16]))

    tables.append((ORDER, [u"Family", u"Type (* = mọi Type)", u"Cách xử lý", u"Mã chi tiết", u"Parameter góc",
                           u"Parameter cổ co", u"Parameter bán kính trong", u"Parameter dài CNNC"],
                   [[m.get("family", u""), m.get("type_name", u"*"), duct_order_rules.MODE_LABELS.get(m.get("mode"), u""),
                     m.get("code", u""), m.get("angle_parameter", u""), m.get("shoulder_parameter", u""),
                     m.get("radius_parameter", u""), m.get("length_parameter", u"")] for m in order.get("mappings") or []],
                   [44, 16, 30, 12, 16, 18, 22, 22]))

    water_rows, catalog_rows, insulation_rows, support_rows = [], [], [], []
    for key in wmr.SYSTEM_KEYS:
        system = ws.get(key) if isinstance(ws.get(key), dict) else {}
        build = wmr.build_conventions(system, key)
        insulation = system.get("insulation") or {}
        supports = system.get("supports") or {}
        label = _system_label(key)
        water_rows.append([label, system.get("pipe_type", u""), system.get("standard", u""), system.get("joint_type", u""),
                           _cell(system.get("standard_length_mm")), _cell(system.get("min_remainder_mm")),
                           system.get("unit", u""), _cell(build["slope_pct"]), YES if build["use_wye"] else NO,
                           YES if insulation.get("enabled", True) else NO, insulation.get("insulation_type", u""),
                           supports.get("hanger_symbol", u"")])
        for item in system.get("catalog_items") or []:
            if isinstance(item, dict):
                catalog_rows.append([label] + [catalog_xlsx._cell_text(item, k) for k, _h, _n in CATALOG_COLUMNS])
        for row in insulation.get("thickness_matrix") or []:
            if isinstance(row, dict):
                insulation_rows.append([label, _cell(row.get("min_dn")), _cell(row.get("max_dn")),
                                        _cell(row.get("indoor_mm")), _cell(row.get("outdoor_mm"))])
        for row in supports.get("spacing_matrix") or []:
            if isinstance(row, dict):
                support_rows.append([label, _cell(row.get("min_dn")), _cell(row.get("max_dn")),
                                     _cell(row.get("spacing_steel_mm")), _cell(row.get("spacing_plastic_mm")),
                                     row.get("rod", u"")])
    tables.append((WATER, [u"Hệ", u"Pipe Type", u"Tiêu chuẩn", u"Kiểu nối", u"Dài cây chuẩn (mm)", u"Đoạn min (mm)",
                           u"Đơn vị", u"Độ dốc (%)", u"Rẽ nhánh bằng Y", u"Bảo ôn", u"Loại bảo ôn", u"Family giá đỡ"],
                   water_rows, [14, 36, 22, 18, 12, 12, 8, 10, 12, 8, 30, 40]))
    tables.append((CATALOG, [u"Hệ"] + [h for _k, h, _n in CATALOG_COLUMNS], catalog_rows,
                   [14, 26, 14, 10, 10, 8, 48, 24, 10, 18, 16, 44]))
    tables.append((INSULATION, [u"Hệ", u"DN từ", u"DN đến", u"Dày trong nhà (mm)", u"Dày ngoài trời (mm)"],
                   insulation_rows, [14, 10, 10, 18, 18]))
    tables.append((WATER_SUPPORT, [u"Hệ", u"DN từ", u"DN đến", u"KC ống thép (mm)", u"KC ống nhựa (mm)", u"Ty"],
                   support_rows, [14, 10, 10, 16, 16, 8]))

    basis = mep_setup_checks.setup_basis(cfg)
    tables.append((BASIS, [u"Bước", u"Căn cứ", u"Đã duyệt"],
                   [[title, _text((basis.get(step_id) or {}).get("note")),
                     _yes_text((basis.get(step_id) or {}).get("approved"))] for step_id, title in ctx.get("step_titles") or []],
                   [40, 70, 10]))
    return tables


# ------------------------------------------------------------------ import

def _import_spec_groups(specs, sheet):
    """The sheet replaces every group and band; a group keeps its id when its name is kept."""
    old_groups = dict((g.get("name"), g) for g in spec_groups.groups(specs))
    old_rows = {}
    for group in spec_groups.groups(specs):
        for entry in spec_groups.rows(specs, group["id"]):
            old_rows[(group.get("name"), entry.get("source_label"), entry.get("ei_label", u""))] = entry
    kinds = dict((label, kind) for kind, label in spec_groups.KIND_LABELS.items())
    groups, rows = [], {"ordinary": [], "fire": []}
    by_name = {}
    for number, row in sheet.each():
        name, kind_label = _text(row.get(u"Nhóm")), _text(row.get(u"Loại"))
        label = _text(row.get(u"Kích thước W"))
        ei = _text(row.get(u"Cấp EI"))
        key = (name, label, ei)
        try:
            if not name:
                raise ValueError(u"chưa ghi tên nhóm")
            kind = kinds.get(kind_label)
            if kind is None:
                raise ValueError(u"Loại '{}' không hợp lệ (dùng: Thường, Chống cháy)".format(kind_label))
            group = by_name.get(name)
            if group is None:
                old = old_groups.get(name)
                group_id = old["id"] if old and old.get("kind") == kind else None
                if group_id is None or any(g["id"] == group_id for g in groups):
                    group_id = spec_groups.new_id(dict(spec_groups=groups + list(old_groups.values())))
                group = dict(id=group_id, name=name, kind=kind)
                groups.append(group)
                by_name[name] = group
            elif group["kind"] != kind:
                raise ValueError(u"nhóm '{}' đã ghi loại {} ở dòng trước".format(
                    name, spec_groups.KIND_LABELS[group["kind"]]))
            if not any(_text(row.get(h)) for h in (u"Kích thước W", u"Tôn (mm)", u"Mối nối", u"Cấp EI")):
                continue  # A group without bands yet.
            entry = copy.deepcopy(old_rows.get(key, {}))
            for field in duct_type_rules.TYPE_KEYS:
                entry.pop(field, None)
            entry.update(duct_band_text.interval(label))
            entry.update(source_label=label, joint_type=_text(row.get(u"Mối nối")), group=group["id"],
                         thickness_mm=duct_band_text.positive(row.get(u"Tôn (mm)") or u"", u"Tôn (mm)", optional=True))
            if kind == "fire":
                entry["ei_label"] = ei
            else:
                entry.pop("ei_label", None)
            rows[kind].append(entry)
        except ValueError as ex:
            keep = key in old_rows and name in by_name
            sheet.error(number, _kept(ex, keep))
            if keep:
                kept = copy.deepcopy(old_rows[key])
                kept["group"] = by_name[name]["id"]
                rows[by_name[name]["kind"]].append(kept)
    specs["spec_groups"] = groups
    specs["ordinary"], specs["fire"] = rows["ordinary"], rows["fire"]


def _import_type_groups(specs, sheet, ctx):
    old = dict((_type_label(ctx, e), e) for e in spec_groups.type_entries(specs))
    names = dict((g.get("name"), g["id"]) for g in spec_groups.groups(specs))
    names[UNUSED_GROUP] = spec_groups.NONE
    entries = []
    for number, row in sheet.each():
        label, group_name = _text(row.get(u"Duct Type")), _text(row.get(u"Nhóm quy cách"))
        try:
            chosen = _type_entry(ctx, label, old.get(label))
            if not chosen:
                raise ValueError(u"chưa ghi Duct Type")
            if not group_name:
                continue  # Left blank: not assigned yet.
            if group_name not in names:
                raise ValueError(u"Nhóm quy cách '{}' không có trong sheet '{}'".format(group_name, SPEC_GROUPS))
            entry = dict(chosen, group=names[group_name])
            joints = spec_groups.parse_joints(row.get(JOINTS_HEADER))
            if joints:
                entry["joints"] = joints
            entries.append(entry)
        except ValueError as ex:
            keep = label in old
            sheet.error(number, _kept(ex, keep))
            if keep:
                entries.append(copy.deepcopy(old[label]))
    specs["duct_type_groups"] = entries


def from_tables(cfg, tables, ctx):
    """Apply the sheets in ``tables`` ({name: rows}) onto a copy of cfg -> (cfg, errors)."""
    cfg = copy.deepcopy(cfg) if isinstance(cfg, dict) else {}
    errors = []
    duct, specs = _specs(cfg)
    spec_groups.migrate(specs)
    sheets = dict((name, _Sheet(name, rows, errors)) for name, rows in (tables or {}).items())

    if GENERAL in sheets:
        values = dict((_text(row.get(u"Mục")), row.get(u"Giá trị")) for _n, row in sheets[GENERAL].each())
        matrix = specs.setdefault("connection_matrix", {})
        order = specs.setdefault("order_rules", duct_order_rules.defaults())
        caption = dict(GENERAL_ITEMS)
        if caption["matrix_minimum"] in values:
            try:
                matrix["minimum_mm"] = _number(values[caption["matrix_minimum"]], caption["matrix_minimum"], False)
            except ValueError as ex:
                errors.append(u"Sheet '{}': {}".format(GENERAL, ex))
        if caption["order_policy"] in values:
            policy = next((k for k, v in duct_order_rules.POLICY_LABELS.items()
                           if v == _text(values[caption["order_policy"]])), None)
            if policy is None:
                errors.append(u"Sheet '{}': cách xử lý EI '{}' không hợp lệ.".format(GENERAL, values[caption["order_policy"]]))
            else:
                order["mixed_ei_policy"] = policy
        if caption["order_parameter"] in values:
            order["ei_parameter"] = _text(values[caption["order_parameter"]])
        if caption["order_mitered"] in values:
            order["mitered_measure"] = "shoulder" if _text(values[caption["order_mitered"]]) == MITERED["shoulder"] else "blank"

    if DUCT_SYS in sheets:
        sheet = sheets[DUCT_SYS]
        by_name = dict((m["system_type_name"], m) for m in ctx.get("mechanical_system_types") or [])
        codes = dict((label, code) for code, label in cls.DUCT_SYSTEMS)
        codes.update((code, code) for code, _l in cls.DUCT_SYSTEMS)
        codes.update((code, cls.USED) for code in ("SA", "RA", "EA", "FA", "SEA", "PA", "OTHER"))  # older files
        previous = dict((r.get("system_type_name"), r) for r in cls.duct_rows(specs))
        rows = []
        for number, row in sheet.each():
            name = _text(row.get(u"System Type"))
            item = by_name.get(name)
            if item is None:
                sheet.error(number, u"System Type '{}' không có trong dự án.".format(name))
                continue
            system = _text(row.get(u"Sử dụng") or row.get(u"Hệ"))
            if system and system not in codes:
                sheet.error(number, u"Sử dụng '{}' không hợp lệ (dùng: Dùng / Không thuộc).".format(system))
                continue
            try:
                before = previous.get(name) or {}
                rows.append(dict(system_type_unique_id=item["system_type_unique_id"], system_type_name=name,
                                 system=codes.get(system, cls.UNASSIGNED), fire=_yes(row.get(u"Chống cháy")),
                                 rect=_type_entry(ctx, row.get(u"Duct Type chữ nhật"), before.get("rect")),
                                 round=_type_entry(ctx, row.get(u"Duct Type tròn"), before.get("round"))))
            except ValueError as ex:
                sheet.error(number, _kept(ex, name in previous))
                if name in previous:
                    rows.append(copy.deepcopy(previous[name]))
        specs["system_types"] = rows

    if PIPE_SYS in sheets:
        sheet = sheets[PIPE_SYS]
        by_name = dict((p["system_type_name"], p) for p in ctx.get("piping_system_types") or [])
        keys = dict((_system_label(k), k) for k in wmr.SYSTEM_KEYS)
        keys.update((k, k) for k in wmr.SYSTEM_KEYS)
        keys[u"Không thuộc"] = cls.WATER_NONE
        assignments = []
        for number, row in sheet.each():
            name = _text(row.get(u"Piping System Type"))
            item = by_name.get(name)
            if item is None:
                sheet.error(number, u"Piping System Type '{}' không có trong dự án.".format(name))
                continue
            label = _text(row.get(u"Hệ nước"))
            if label and label not in keys:
                sheet.error(number, u"Hệ nước '{}' không hợp lệ.".format(label))
                continue
            assignments.append((item["system_type_unique_id"], name, keys.get(label, cls.UNASSIGNED)))
        cls.apply_water_assignments(_water(cfg), wmr.SYSTEM_KEYS, assignments)

    if SPEC_GROUPS in sheets:
        _import_spec_groups(specs, sheets[SPEC_GROUPS])
    if TYPE_GROUPS in sheets:
        _import_type_groups(specs, sheets[TYPE_GROUPS], ctx)

    if PAIRS in sheets or JOINT_MAP in sheets:
        matrix = specs.setdefault("connection_matrix", {})
        if PAIRS in sheets:
            pairs = []
            for number, row in sheets[PAIRS].each():
                try:
                    pairs.append(dict(a=_text(row.get(u"Đầu A")), b=_text(row.get(u"Đầu B")),
                                      min_mm=_number(row.get(u"L min (trống = chung)"), u"L min"),
                                      max_mm=_number(row.get(u"L max"), u"L max", False)))
                except ValueError as ex:
                    sheets[PAIRS].error(number, ex)
            matrix["pair_rules"] = pairs
        if JOINT_MAP in sheets:
            old = dict((m.get("code"), m) for m in matrix.get("mappings") or [] if isinstance(m, dict))
            mappings = []
            for _line, row in sheets[JOINT_MAP].each():
                code = _text(row.get(u"Mã nối"))
                entry = copy.deepcopy(old.get(code, {}))
                entry.update(code=code, family_type=_text(row.get(u"Family / Type")))
                mappings.append(entry)
            matrix["mappings"] = mappings

    if WRAP in sheets:
        kinds = dict((v, k) for k, v in WRAP_KINDS.items())
        rows = []
        for number, row in sheets[WRAP].each():
            try:
                kind = kinds.get(_text(row.get(u"Kiểu bọc")))
                if kind is None:
                    raise ValueError(u"Kiểu bọc phải là 'Thường' hoặc 'Chống cháy'.")
                entry = dict(kind=kind, material=_text(row.get(u"Vật liệu")), system_filter=_text(row.get(u"System Type áp dụng (trống = tất cả)") or row.get(u"Lọc hệ thống")),
                             thickness_mm=duct_band_text.positive(row.get(u"Dày mỗi lớp (mm)") or u"", u"Độ dày lớp bọc",
                                                                   optional=True))
                entry.update(_type_entry(ctx, row.get(u"Duct Type")))
                if kind == "fire":
                    entry["ei"] = _text(row.get(u"EI"))
                rows.append(entry)
            except ValueError as ex:
                sheets[WRAP].error(number, ex)
        specs["wrapping_rules"] = rows

    if SUPPORT in sheets:
        old = dict((b.get("source_label"), b) for b in duct.get("support_bands") or [] if isinstance(b, dict))
        families = ctx.get("support_families") or {}
        rows = []
        for number, row in sheets[SUPPORT].each():
            try:
                label = _text(row.get(u"Nhãn kích cỡ"))
                entry = copy.deepcopy(old.get(label, {}))
                family = _text(row.get(u"Family/Type"))
                unchanged = bool(entry.get("support_family")) and family == ctx["support_label"](entry)
                if family and not unchanged and family not in families:
                    raise ValueError(u"Family giá đỡ '{}' không có trong dự án.".format(family))
                entry.update(source_label=label, min_op=_text(row.get(u"Cận dưới")),
                             min_mm=_number(row.get(u"Từ (mm)"), u"Từ (mm)"), max_op=_text(row.get(u"Cận trên")),
                             max_mm=_number(row.get(u"Đến (mm)"), u"Đến (mm)"),
                             spacing_h_mm=_number(row.get(u"Khoảng cách (mm)"), u"Khoảng cách (mm)"))
                if family and not unchanged:
                    entry["support_family"] = copy.deepcopy(families[family])
                elif not family:
                    entry.pop("support_family", None)
                rows.append(entry)
            except ValueError as ex:
                sheets[SUPPORT].error(number, _kept(ex, label in old))
                if label in old:
                    rows.append(copy.deepcopy(old[label]))
        duct["support_bands"] = rows

    if ORDER in sheets:
        order = specs.setdefault("order_rules", duct_order_rules.defaults())
        modes = dict((v, k) for k, v in duct_order_rules.MODE_LABELS.items())
        rows = []
        for number, row in sheets[ORDER].each():
            mode = modes.get(_text(row.get(u"Cách xử lý")))
            if mode is None:
                sheets[ORDER].error(number, u"Cách xử lý '{}' không hợp lệ.".format(_text(row.get(u"Cách xử lý"))))
                continue
            rows.append(dict(family=_text(row.get(u"Family")), type_name=_text(row.get(u"Type (* = mọi Type)")) or u"*",
                             mode=mode, code=_text(row.get(u"Mã chi tiết")).upper(),
                             angle_parameter=_text(row.get(u"Parameter góc")),
                             shoulder_parameter=_text(row.get(u"Parameter cổ co")),
                             radius_parameter=_text(row.get(u"Parameter bán kính trong")),
                             length_parameter=_text(row.get(u"Parameter dài CNNC"))))
        order["mappings"] = rows

    ws = _water(cfg)
    if WATER in sheets:
        for number, row in sheets[WATER].each():
            try:
                system = ws[_system_key(row.get(u"Hệ"))]
                system.update(pipe_type=_text(row.get(u"Pipe Type")), standard=_text(row.get(u"Tiêu chuẩn")),
                              joint_type=_text(row.get(u"Kiểu nối")), unit=_text(row.get(u"Đơn vị")),
                              standard_length_mm=_number(row.get(u"Dài cây chuẩn (mm)"), u"Dài cây chuẩn") or u"",
                              min_remainder_mm=_number(row.get(u"Đoạn min (mm)"), u"Đoạn min") or u"")
                slope = _number(row.get(u"Độ dốc (%)"), u"Độ dốc") or 0.0
                if slope < 0:
                    raise ValueError(u"Độ dốc phải ≥ 0.")
                system["build"] = {"slope_pct": slope, "use_wye": _yes(row.get(u"Rẽ nhánh bằng Y"))}
                insulation = system.setdefault("insulation", {})
                insulation["enabled"] = _yes(row.get(u"Bảo ôn"))
                insulation["insulation_type"] = _text(row.get(u"Loại bảo ôn"))
                system.setdefault("supports", {})["hanger_symbol"] = _text(row.get(u"Family giá đỡ"))
            except ValueError as ex:
                sheets[WATER].error(number, ex)

    def grouped(name, build):
        if name not in sheets:
            return None
        result = dict((k, []) for k in wmr.SYSTEM_KEYS)
        for number, row in sheets[name].each():
            try:
                result[_system_key(row.get(u"Hệ"))].append(build(row))
            except ValueError as ex:
                sheets[name].error(number, ex)
        return result

    def catalog_item(row):
        item = {}
        for key, header, is_number in CATALOG_COLUMNS:
            value = row.get(header, u"")
            if key == "pipe_types":
                item[key] = [x.strip() for x in _text(value).split(",") if x.strip()]
            elif is_number:
                item[key] = _number(value, header)
            else:
                item[key] = _text(value)
        return item

    def dn_row(fields):
        def build(row):
            return dict((key, _number(row.get(header), header) if numeric else _text(row.get(header)))
                        for key, header, numeric in fields)
        return build

    catalogs = grouped(CATALOG, catalog_item)
    insulation = grouped(INSULATION, dn_row((("min_dn", u"DN từ", True), ("max_dn", u"DN đến", True),
                                              ("indoor_mm", u"Dày trong nhà (mm)", True),
                                              ("outdoor_mm", u"Dày ngoài trời (mm)", True))))
    supports = grouped(WATER_SUPPORT, dn_row((("min_dn", u"DN từ", True), ("max_dn", u"DN đến", True),
                                               ("spacing_steel_mm", u"KC ống thép (mm)", True),
                                               ("spacing_plastic_mm", u"KC ống nhựa (mm)", True), ("rod", u"Ty", False))))
    for key in wmr.SYSTEM_KEYS:
        if catalogs is not None:
            ws[key]["catalog_items"] = catalogs[key]
        if insulation is not None:
            ws[key].setdefault("insulation", {})["thickness_matrix"] = insulation[key]
        if supports is not None:
            ws[key].setdefault("supports", {})["spacing_matrix"] = supports[key]

    if BASIS in sheets:
        ids = dict((title, step_id) for step_id, title in ctx.get("step_titles") or [])
        basis = dict(mep_setup_checks.setup_basis(cfg))
        for number, row in sheets[BASIS].each():
            step_id = ids.get(_text(row.get(u"Bước")))
            if step_id is None:
                sheets[BASIS].error(number, u"Bước '{}' không có trong MEP Setting.".format(_text(row.get(u"Bước"))))
                continue
            basis[step_id] = {"note": _text(row.get(u"Căn cứ")), "approved": _yes(row.get(u"Đã duyệt"))}
        specs[mep_setup_checks.BASIS_KEY] = basis

    return cfg, errors
