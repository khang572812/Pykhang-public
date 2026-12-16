# -*- coding: utf-8 -*-
"""Naming Check — phần thuần (CPython + IronPython, không import Revit).

Bộ quy tắc (dict, lưu JSON trong file dự án):
  {"name", "view_codes": {ViewType: mã}, "group_codes": {"Model"|"Detail": mã},
   "targets": {kind: {"enabled", "sep", "fields": [field], "forbidden": [...], "exempt": [...], "example"}}}
field = {"key", "label", "kind": code|number|text|fixed, "codes": [...], "digits", "value",
         "case": [upper|title|sentence], "source": view_type|group_kind|"", "min_len", "max_len"}

Tên được tách theo ``sep`` thành đúng số trường (trường cuối giữ phần còn lại, nên tên view
"MB_Mặt bằng tầng 1" vẫn đúng khi trong tên có thêm "_").
Bộ mặc định theo cấu trúc ISO 19650-2 mà OneTools 1.3.9 dùng (mã bộ môn, loại tài liệu, mã view).
"""
from __future__ import unicode_literals

import copy
import re

KINDS = ("file", "view", "sheet_number", "sheet_name", "family", "type", "workset", "group")
KIND_LABELS = {
    "file": "Tên file", "view": "View", "sheet_number": "Số Sheet", "sheet_name": "Tên Sheet",
    "family": "Family", "type": "Type", "workset": "Workset", "group": "Group",
}
CASES = ("upper", "title", "sentence")
CASE_LABELS = {"upper": "IN HOA", "title": "Hoa Đầu Mỗi Từ", "sentence": "Hoa chữ đầu"}

ROLE_CODES = [
    ("A", "Kiến trúc"), ("B", "Giám định công trình"), ("C", "Hạ tầng / dân dụng"), ("D", "Thoát nước, đường"),
    ("E", "Điện"), ("F", "Quản lý vận hành"), ("G", "Khảo sát"), ("H", "Thông gió, điều hoà"),
    ("I", "Nội thất"), ("K", "Chủ đầu tư"), ("L", "Cảnh quan"), ("M", "Cơ khí (MEP)"),
    ("P", "Cấp thoát nước"), ("Q", "Dự toán, khối lượng"), ("S", "Kết cấu"), ("T", "Quy hoạch"),
    ("W", "Nhà thầu chính"), ("X", "Nhà thầu phụ"), ("Y", "Thiết kế chuyên ngành"), ("Z", "Chung"),
]
TYPE_CODES = ["M2", "M3", "CM", "CR", "DR", "MR", "VS", "AF", "BQ", "CA", "CO", "CP", "DB", "FN", "HS",
              "IE", "MI", "MS", "PP", "PR", "RD", "RI", "RP", "SA", "SH", "SN", "SP", "SU"]
VIEW_CODES = {
    "FloorPlan": "MB", "CeilingPlan": "MBT", "EngineeringPlan": "MBKC", "AreaPlan": "MBDT",
    "Elevation": "MD", "Section": "MC", "Detail": "CT", "DraftingView": "TH", "ThreeD": "3D",
    "Legend": "CG", "Schedule": "TK", "Walkthrough": "PC", "Rendering": "PC",
}
GROUP_CODES = {"Model": "NM", "Detail": "NCT"}
_TEXT_CASES = ["title", "upper", "sentence"]


def _f(key, label, kind, **kw):
    out = {"key": key, "label": label, "kind": kind, "codes": [], "digits": 0, "value": "", "case": [],
           "source": "", "min_len": 1, "max_len": 0}
    out.update(kw)
    return out


def default_rules():
    roles = [c for c, _ in ROLE_CODES]
    upper = ["upper"]
    targets = {
        "file": {"enabled": True, "sep": "-", "example": "PRJ-ORG-ZZ-ZZ-M3-M-0001", "forbidden": [], "exempt": [],
                 "fields": [_f("project", "Dự án", "text", case=upper, max_len=6),
                            _f("originator", "Đơn vị", "text", case=upper, max_len=6),
                            _f("volume", "Khu / hạng mục", "text", case=upper, max_len=4),
                            _f("level", "Tầng", "text", case=upper, max_len=4),
                            _f("type", "Loại tài liệu", "code", codes=list(TYPE_CODES)),
                            _f("role", "Bộ môn", "code", codes=roles),
                            _f("number", "Số", "number", digits=4)]},
        "view": {"enabled": True, "sep": "_", "example": "MB_Mặt Bằng Tầng 1", "exempt": [],
                 "forbidden": ["Copy", "Bản sao"],
                 "fields": [_f("viewcode", "Loại view", "code", codes=sorted(set(VIEW_CODES.values())),
                               source="view_type"),
                            _f("description", "Mô tả", "text", case=list(_TEXT_CASES))]},
        "sheet_number": {"enabled": True, "sep": "-", "example": "M-101", "forbidden": [], "exempt": [],
                         "fields": [_f("discipline", "Bộ môn", "code", codes=roles),
                                    _f("number", "Số tờ", "text")]},
        "sheet_name": {"enabled": True, "sep": "", "example": "Mặt Bằng Ống Gió Tầng 1", "exempt": [],
                       "forbidden": ["Unnamed", "Sheet", "Chưa đặt tên"],
                       "fields": [_f("description", "Tên bản vẽ", "text", case=list(_TEXT_CASES))]},
        "family": {"enabled": True, "sep": "_", "example": "PK_Van Bướm", "exempt": [], "forbidden": ["Family", "Copy"],
                   "fields": [_f("prefix", "Tiền tố", "text", case=upper, max_len=6),
                              _f("description", "Mô tả", "text", case=list(_TEXT_CASES))]},
        "type": {"enabled": False, "sep": "", "example": "DN100", "exempt": [],
                 "forbidden": ["Type", "Copy", "Default", "Generic", "New Type", "Loại", "Bản sao", "#"],
                 "fields": [_f("description", "Tên type", "text")]},
        "workset": {"enabled": True, "sep": "_", "example": "M_Ống Gió", "forbidden": ["Workset"],
                    "exempt": ["Shared Levels and Grids"],
                    "fields": [_f("code", "Bộ môn", "code", codes=roles),
                               _f("description", "Mô tả", "text", case=list(_TEXT_CASES))]},
        "group": {"enabled": True, "sep": "_", "example": "NM_Cụm Phòng WC", "exempt": [],
                  "forbidden": ["Group", "Model Group", "Detail Group", "Array Group", "Nhóm"],
                  "fields": [_f("groupcode", "Loại group", "code", codes=sorted(set(GROUP_CODES.values())),
                                source="group_kind"),
                             _f("description", "Mô tả", "text", case=list(_TEXT_CASES))]},
    }
    return {"name": "Kiểu ISO 19650 (mặc định Pykhang)", "view_codes": dict(VIEW_CODES),
            "group_codes": dict(GROUP_CODES), "targets": targets}


def normalize_rules(data):
    """Kiểm cấu trúc bộ quy tắc người dùng sửa; điền giá trị thiếu. ValueError nếu sai."""
    if not isinstance(data, dict) or not isinstance(data.get("targets"), dict):
        raise ValueError("Bộ quy tắc phải là JSON object có khoá \"targets\".")
    base = default_rules()
    out = {"name": data.get("name") or "Bộ quy tắc dự án",
           "view_codes": dict(data.get("view_codes") or base["view_codes"]),
           "group_codes": dict(data.get("group_codes") or base["group_codes"]), "targets": {}}
    for kind, rule in data["targets"].items():
        if kind not in KINDS:
            raise ValueError("Loại đối tượng không hợp lệ: {} (dùng: {}).".format(kind, ", ".join(KINDS)))
        fields = rule.get("fields") or []
        if not fields:
            raise ValueError("{}: cần ít nhất 1 trường.".format(kind))
        norm = []
        for f in fields:
            nf = _f(f.get("key") or "f{}".format(len(norm) + 1), f.get("label") or f.get("key") or "", f.get("kind", "text"))
            nf.update({k: f[k] for k in f if k in nf})
            if nf["kind"] not in ("code", "number", "text", "fixed"):
                raise ValueError("{}: kiểu trường \"{}\" không hợp lệ.".format(kind, nf["kind"]))
            bad = [c for c in nf["case"] if c not in CASES]
            if bad:
                raise ValueError("{}: kiểu chữ không hợp lệ {} (dùng {}).".format(kind, bad, ", ".join(CASES)))
            norm.append(nf)
        out["targets"][kind] = {"enabled": bool(rule.get("enabled", True)), "sep": rule.get("sep", ""),
                                "fields": norm, "forbidden": list(rule.get("forbidden") or []),
                                "exempt": list(rule.get("exempt") or []), "example": rule.get("example", "")}
    return out


# ---------------------------------------------------------------- checks

def _words(text):
    return [w for w in re.split(r"\s+", text.strip()) if w]


def case_ok(text, style):
    letters = [ch for ch in text if ch.isalpha()]
    if not letters:
        return True
    if style == "upper":
        return text == text.upper()
    if style == "title":
        for w in _words(text):
            first = next((ch for ch in w if ch.isalpha()), None)
            if first is not None and not first.isupper():
                return False
        return True
    if style == "sentence":
        return letters[0].isupper()
    return True


def apply_case(text, style):
    if style == "upper":
        return text.upper()
    if style == "title":
        out = []
        for w in text.split(" "):
            idx = next((i for i, ch in enumerate(w) if ch.isalpha()), None)
            out.append(w if idx is None else w[:idx] + w[idx].upper() + w[idx + 1:])
        return " ".join(out)
    if style == "sentence":
        idx = next((i for i, ch in enumerate(text) if ch.isalpha()), None)
        return text if idx is None else text[:idx] + text[idx].upper() + text[idx + 1:]
    return text


def _forbidden_hit(name, word):
    if name.strip().lower() == word.lower():
        return True
    pattern = r"(^|[\s_\-\.(]){}($|[\s_\-\.)\d])".format(re.escape(word))
    return re.search(pattern, name, re.IGNORECASE | re.UNICODE) is not None


def split_name(name, rule):
    n = len(rule["fields"])
    sep = rule.get("sep") or ""
    if n == 1 or not sep:
        return [name]
    return name.split(sep, n - 1)


def expected_value(field, ctx):
    src = field.get("source")
    if src == "view_type":
        return ctx.get("view_code")
    if src == "group_kind":
        return ctx.get("group_code")
    return None


def check_field(value, field, ctx=None):
    """Danh sách lỗi (chuỗi) của một trường."""
    ctx = ctx or {}
    label = field.get("label") or field.get("key")
    if not value.strip():
        return ["{} để trống".format(label)]
    issues = []
    kind = field["kind"]
    expected = expected_value(field, ctx)
    if expected and value != expected:
        issues.append("{}: phải là \"{}\" (đang \"{}\")".format(label, expected, value))
    elif kind == "code" and field.get("codes") and value not in field["codes"]:
        issues.append("{}: \"{}\" không có trong danh sách mã".format(label, value))
    elif kind == "number":
        digits = field.get("digits") or 0
        if not value.isdigit() or (digits and len(value) != digits):
            issues.append("{}: phải là số {}".format(label, "{} chữ số".format(digits) if digits else ""))
    elif kind == "fixed" and value != field.get("value", ""):
        issues.append("{}: phải là \"{}\"".format(label, field.get("value", "")))
    if field.get("min_len") and len(value) < field["min_len"]:
        issues.append("{}: tối thiểu {} ký tự".format(label, field["min_len"]))
    if field.get("max_len") and len(value) > field["max_len"]:
        issues.append("{}: tối đa {} ký tự".format(label, field["max_len"]))
    styles = field.get("case") or []
    if styles and not any(case_ok(value, s) for s in styles):
        issues.append("{}: sai kiểu chữ (cần {})".format(label, " / ".join(CASE_LABELS[s] for s in styles)))
    return issues


def check_name(name, rule, ctx=None):
    """Lỗi của một tên theo quy tắc. [] = đạt (hoặc được miễn)."""
    ctx = ctx or {}
    if name in (rule.get("exempt") or []):
        return []
    issues = []
    if name != name.strip() or "  " in name:
        issues.append("thừa khoảng trắng")
    for word in rule.get("forbidden") or []:
        if _forbidden_hit(name, word):
            issues.append("chứa \"{}\"".format(word))
    parts = split_name(name, rule)
    fields = rule["fields"]
    if len(parts) < len(fields):
        sample = rule.get("example") or ""
        issues.append("thiếu trường (cần {}, có {}){}".format(
            len(fields), len(parts), " - mẫu: {}".format(sample) if sample else ""))
        if expected_value(fields[0], ctx) and parts and parts[0] != expected_value(fields[0], ctx):
            issues.append("thiếu → thêm \"{}{}\"".format(expected_value(fields[0], ctx), rule.get("sep", "")))
        return issues
    for value, field in zip(parts, fields):
        issues.extend(check_field(value.strip() if field is fields[-1] else value, field, ctx))
    return issues


_NUMBERING = re.compile(r"^\s*\d+(?:\.\d+)*[.)]?\s+(?=\S)", re.UNICODE)
# Từ khoá -> mã bộ môn (chỉ dùng khi danh sách mã là mã bộ môn A..Z). Từ mơ hồ (FF, FA, Fire) không đoán.
ROLE_KEYWORDS = [
    ("M", ("DUCT", "DUCTING", "HVAC", "ACMV", "AIR", "MECH", "MECHANICAL", "ONG GIO", "DIEU HOA", "THONG GIO")),
    ("P", ("PIPING", "PIPE", "PLUMBING", "WATER", "SANITARY", "DRAIN", "DRAINAGE", "CAP NUOC", "THOAT NUOC",
           "ONG NUOC")),
    ("E", ("ELEC", "ELECTRICAL", "ELV", "LV", "LIGHTING", "POWER", "CABLE", "TRAY", "DIEN")),
    ("A", ("ARC", "ARCH", "ARCHITECTURE", "FACADE", "KIEN TRUC")),
    ("S", ("STR", "STRUCT", "STRUCTURE", "STRUCTURAL", "STEEL", "KET CAU")),
]


def _plain(text):
    """Bỏ dấu tiếng Việt, IN HOA."""
    import unicodedata
    text = text.replace("đ", "d").replace("Đ", "D")
    text = "".join(ch for ch in unicodedata.normalize("NFD", text) if unicodedata.category(ch) != "Mn")
    return text.upper()


def guess_role_code(name, field):
    """Mã bộ môn đoán theo từ khoá trong tên (DUCTING -> M, PIPING -> P ...); None nếu không chắc."""
    codes = field.get("codes") or []
    if field.get("kind") != "code" or not set("MPEAS").issubset(set(codes)):
        return None
    tokens = [w for w in re.split(r"[^A-Z0-9]+", _plain(name)) if w]
    spaced = " " + " ".join(tokens) + " "
    for code, keys in ROLE_KEYWORDS:
        for key in keys:
            if " {} ".format(key) in spaced:
                return code
    return None


def _head_ok(parts, fields):
    if len(parts) != len(fields):
        return False
    f0 = fields[0]
    if f0["kind"] == "code" and f0.get("codes"):
        return parts[0] in f0["codes"]
    return not check_field(parts[0], f0)


def _head_rule(rule):
    fields = rule["fields"]
    f0 = fields[0]
    return (len(fields) > 1 and bool(rule.get("sep")) and not f0.get("source")
            and f0["kind"] in ("code", "text"))


def _clean_head(new, rule):
    """Bỏ số thứ tự đầu tên ("11. DUCTING"), tách mã dính số ("E101" -> "E-101")."""
    if not _head_rule(rule):
        return new
    f0 = rule["fields"][0]
    new = _NUMBERING.sub("", new)
    if f0["kind"] == "code":
        for code in sorted(f0.get("codes") or [], key=len, reverse=True):
            rest = new[len(code):]
            if new.startswith(code) and rest[:1].isdigit():
                return code + rule["sep"] + rest
    return new


def needs_head(name, rule, ctx=None):
    """Trường đầu (không tự lấy) mà tên thiếu / sai và không đoán được -> field; ngược lại None."""
    if not _head_rule(rule):
        return None
    new = _clean_head(name.strip(), rule)
    f0 = rule["fields"][0]
    parts = split_name(new, rule)
    if _head_ok(parts, rule["fields"]) or guess_role_code(new, f0):
        return None
    if len(parts) < len(rule["fields"]) - 1:
        return None  # thiếu nhiều trường: thêm trường đầu cũng chưa đủ
    return f0


def suggest(name, rule, ctx=None, head=None):
    """Tên gợi ý sửa tự động. None nếu không đổi được.

    Bỏ từ cấm và số thứ tự đầu tên, thêm mã tự động (loại view / group) hoặc mã đoán theo từ khoá
    (DUCTING -> M), sửa kiểu chữ. ``head``: giá trị người dùng chọn cho trường đầu khi tên thiếu
    (vd mã bộ môn của workset).
    """
    ctx = ctx or {}
    new = name
    for word in rule.get("forbidden") or []:
        if word.isalpha() and new.strip().lower() != word.lower():
            new = re.sub(r"[\s\-_]*\b{}\b(\s*\d+)?".format(re.escape(word)), "", new,
                         flags=re.IGNORECASE | re.UNICODE)
    new = re.sub(r"\s+", " ", new).strip()
    fields = rule["fields"]
    sep = rule.get("sep") or ""
    if _head_rule(rule):
        new = _clean_head(new, rule)
        if not _head_ok(split_name(new, rule), fields):
            fill = guess_role_code(new, fields[0]) or head
            if not fill:
                return None  # trường đầu chưa biết: giao diện hỏi người dùng (needs_head)
            new = fill + sep + new
    first_expected = expected_value(fields[0], ctx)
    parts = split_name(new, rule)
    if first_expected and len(fields) > 1:
        if len(parts) == len(fields) and parts[0] != first_expected and \
                (parts[0].upper() == parts[0] and len(parts[0]) <= 6):
            parts[0] = first_expected
        elif parts[0] != first_expected:
            head = re.match(r"{}[\s\-_.]+(.+)$".format(re.escape(first_expected)), new, re.IGNORECASE | re.UNICODE)
            rest = head.group(1) if head else new  # "3D Elec" -> "3D_Elec", không thành "3D_3D Elec"
            parts = split_name(first_expected + sep + rest, rule)
    if len(parts) == len(fields):
        fixed = []
        for value, field in zip(parts, fields):
            styles = field.get("case") or []
            if styles and not any(case_ok(value, s) for s in styles):
                value = apply_case(value, styles[0])
            fixed.append(value)
        new = sep.join(fixed) if sep else fixed[0]
        if any(not v.strip() for v in fixed):
            return None  # vd "Group 1" bỏ từ cấm còn "NM_": không đoán được mô tả
    return new if new and new != name else None


def suggest_with_reason(name, rule, ctx=None, head=None):
    """(tên gợi ý, "") hoặc (None, lý do không gợi ý được) để báo cho người dùng."""
    new = suggest(name, rule, ctx, head)
    if new:
        return new, ""
    issues = check_name(name, rule, ctx)
    if not issues:
        return None, "Tên đã đạt quy tắc, không cần đổi"
    fields = rule["fields"]
    parts = split_name(name, rule)
    sample = rule.get("example") or ""
    hint = "Bấm đúp ô Tên mới để gõ tay" + (" theo mẫu {}".format(sample) if sample else "")
    head_field = needs_head(name, rule, ctx)
    if head_field is not None and not head:
        label = head_field.get("label") or head_field.get("key")
        return None, "Chưa biết {} (không đoán được từ tên). Bấm Gợi ý để chọn {}, hoặc {}".format(
            label, label, hint[0].lower() + hint[1:])
    if len(parts) < len(fields):
        missing = [f.get("label") or f.get("key") for f in fields[len(parts):]]
        return None, "Không tự đoán được {} trường còn thiếu ({}). {}".format(
            len(missing), ", ".join(missing), hint)
    return None, "Không tự sửa được: {}. {}".format("; ".join(issues[:2]), hint)


def summarize(rows):
    """rows: [{'kind', 'issues'}] -> {kind: (sai, tổng)}."""
    out = {}
    for row in rows:
        bad, total = out.get(row["kind"], (0, 0))
        out[row["kind"]] = (bad + (1 if row["issues"] else 0), total + 1)
    return out


def duplicate_names(rows):
    """Tên mới trùng nhau trong cùng loại -> set id dòng bị trùng."""
    seen, dup = {}, set()
    for row in rows:
        new = row.get("new_name")
        if not new:
            continue
        key = (row["kind"], new.lower())
        if key in seen:
            dup.add(seen[key])
            dup.add(row["id"])
        else:
            seen[key] = row["id"]
    return dup


def clone(rules):
    return copy.deepcopy(rules)


# ---------------------------------------------------------------- table editor (chuỗi hiển thị <-> quy tắc)

FIELD_KIND_TEXT = [("code", "Danh sách mã"), ("number", "Số"), ("text", "Chữ tự do"), ("fixed", "Giá trị cố định")]
SOURCE_TEXT = [("", "(không)"), ("view_type", "Theo loại view"), ("group_kind", "Theo loại group")]
ANY_CASE = "(bất kỳ)"
CASE_CHOICES = [ANY_CASE, "IN HOA", "Hoa Đầu Mỗi Từ", "Hoa chữ đầu",
                "Hoa Đầu Mỗi Từ / IN HOA / Hoa chữ đầu"]


def _text_of(pairs, key):
    return dict(pairs).get(key, key)


def _key_of(pairs, text):
    for k, t in pairs:
        if t == text or k == text:
            return k
    raise ValueError("Giá trị không hợp lệ: \"{}\".".format(text))


def case_to_text(cases):
    return " / ".join(CASE_LABELS[c] for c in cases) if cases else ANY_CASE


def text_to_case(text):
    text = (text or "").strip()
    if not text or text == ANY_CASE:
        return []
    by_label = dict((v, k) for k, v in CASE_LABELS.items())
    out = []
    for part in text.split("/"):
        part = part.strip()
        if part not in by_label:
            raise ValueError("Kiểu chữ không hợp lệ: \"{}\".".format(part))
        out.append(by_label[part])
    return out


def split_list(text, seps=",;"):
    """'A, B; C' -> ['A', 'B', 'C'] (bỏ rỗng, giữ thứ tự, bỏ trùng)."""
    pattern = "[" + re.escape(seps) + "\n]"
    out = []
    for part in re.split(pattern, text or ""):
        part = part.strip()
        if part and part not in out:
            out.append(part)
    return out


def _int_text(value):
    return str(value) if value else ""


def _to_int(text, label):
    text = (text or "").strip()
    if not text:
        return 0
    if not text.isdigit():
        raise ValueError("{}: \"{}\" phải là số nguyên.".format(label, text))
    return int(text)


def field_to_edit(field):
    """Trường quy tắc -> dict chuỗi cho một dòng bảng."""
    return {"key": field.get("key", ""), "label": field.get("label", ""),
            "kind": _text_of(FIELD_KIND_TEXT, field.get("kind", "text")),
            "codes": ", ".join(field.get("codes") or []), "digits": _int_text(field.get("digits")),
            "value": field.get("value", ""), "case": case_to_text(field.get("case") or []),
            "source": _text_of(SOURCE_TEXT, field.get("source", "")),
            "min_len": _int_text(field.get("min_len")), "max_len": _int_text(field.get("max_len"))}


def edit_to_field(edit, index=0):
    """Dòng bảng -> trường quy tắc. ValueError (kèm tên trường) nếu sai."""
    label = (edit.get("label") or "").strip() or "Trường {}".format(index + 1)
    kind = _key_of(FIELD_KIND_TEXT, edit.get("kind") or "Chữ tự do")
    field = _f(edit.get("key") or "f{}".format(index + 1), label, kind,
               codes=split_list(edit.get("codes")), digits=_to_int(edit.get("digits"), label),
               value=(edit.get("value") or "").strip(), case=text_to_case(edit.get("case")),
               source=_key_of(SOURCE_TEXT, edit.get("source") or "(không)"),
               min_len=_to_int(edit.get("min_len"), label), max_len=_to_int(edit.get("max_len"), label))
    if kind == "code" and not field["codes"] and not field["source"]:
        raise ValueError("{}: kiểu Danh sách mã cần nhập mã (cách nhau dấu phẩy).".format(label))
    if kind == "fixed" and not field["value"]:
        raise ValueError("{}: kiểu Giá trị cố định cần nhập giá trị.".format(label))
    if field["max_len"] and field["min_len"] > field["max_len"]:
        raise ValueError("{}: tối thiểu lớn hơn tối đa.".format(label))
    return field


def code_rows(rules):
    """Bảng mã tự động: [(nhóm, loại, mã)]."""
    rows = [("view", k, v) for k, v in sorted((rules.get("view_codes") or {}).items())]
    rows += [("group", k, v) for k, v in sorted((rules.get("group_codes") or {}).items())]
    return rows


def apply_code_rows(rules, rows):
    out = clone(rules)
    out["view_codes"] = dict((k, v.strip()) for g, k, v in rows if g == "view" and v.strip())
    out["group_codes"] = dict((k, v.strip()) for g, k, v in rows if g == "group" and v.strip())
    # danh sách mã của trường lấy mã tự động phải gồm các mã trong bảng
    for kind, src, table in (("view", "view_type", out["view_codes"]), ("group", "group_kind", out["group_codes"])):
        for field in (out["targets"].get(kind) or {}).get("fields", []):
            if field.get("source") == src:
                field["codes"] = sorted(set(table.values()))
    return out
