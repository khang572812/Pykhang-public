# -*- coding: utf-8 -*-
"""catalog_xlsx.py - Xuất/nhập catalog vật tư MEP Config qua .xlsx (thuần zipfile + XML, không cần Excel).

Tương thích IronPython 2.7 và CPython 3. Không ghi model, chỉ chuyển đổi danh sách dict.
"""
from __future__ import unicode_literals
import re
import sys
import zipfile
from xml.sax.saxutils import escape
from xml.etree import ElementTree as ET

if sys.version_info[0] < 3:
    text_type = unicode  # noqa: F821
else:
    text_type = str

# (khóa dữ liệu, tiêu đề cột Excel, là số)
COLUMNS = [
    ("group", "Nhóm hiển thị", False), ("category", "Phân loại", False),
    ("dn", "DN chính", True), ("dn2", "DN giảm", True), ("angle", "Góc", True),
    ("name", "Tên hàng - Quy cách - Model", False), ("brand", "Nhãn hiệu / Xuất xứ", False),
    ("unit", "Đơn vị", False), ("code", "Mã hiệu", False), ("material", "Vật liệu", False),
    ("pipe_types", "Loại áp dụng (Type/Family/PK_MaterialKey, cách nhau dấu phẩy)", False),
]
_HEADER_TO_KEY = {}
for _k, _h, _n in COLUMNS:
    _HEADER_TO_KEY[_k.lower()] = _k
    _HEADER_TO_KEY[_h.lower()] = _k
_HEADER_TO_KEY["loại áp dụng"] = "pipe_types"
_HEADER_TO_KEY["pipe types"] = "pipe_types"
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def _s(v):
    return "" if v is None else text_type(v).strip()


def _num(v):
    s = _s(v).replace(",", ".")
    if not s:
        return None
    try:
        f = float(s)
    except ValueError:
        return False
    return int(f) if f.is_integer() else f


def _col(i):
    out = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        out = chr(65 + r) + out
    return out


def _cell_text(item, key):
    v = item.get(key, "")
    if key == "pipe_types":
        return ", ".join(text_type(x) for x in v) if isinstance(v, (list, tuple)) else _s(v)
    return _s(v)


def write_catalog_xlsx(path, items):
    """Ghi catalog ra .xlsx; số được lưu dạng số, phần còn lại dạng chuỗi."""
    rows = ['<row r="1">' + "".join(
        '<c r="{}1" t="inlineStr" s="1"><is><t>{}</t></is></c>'.format(_col(i), escape(h))
        for i, (_k, h, _n) in enumerate(COLUMNS)) + "</row>"]
    for r, item in enumerate(items, 2):
        cells = []
        for i, (key, _h, is_num) in enumerate(COLUMNS):
            t = _cell_text(item, key)
            if not t:
                continue
            ref = "{}{}".format(_col(i), r)
            n = _num(t) if is_num else False
            if is_num and n not in (None, False):
                cells.append('<c r="{}"><v>{}</v></c>'.format(ref, n))
            else:
                cells.append('<c r="{}" t="inlineStr"><is><t xml:space="preserve">{}</t></is></c>'.format(ref, escape(t)))
        rows.append('<row r="{}">{}</row>'.format(r, "".join(cells)))
    widths = [26, 14, 10, 10, 8, 48, 24, 10, 18, 16, 44]
    cols = "".join('<col min="{0}" max="{0}" width="{1}" customWidth="1"/>'.format(i + 1, w) for i, w in enumerate(widths))
    sheet = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
             '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
             '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>'
             '<cols>' + cols + '</cols><sheetData>' + "".join(rows) + '</sheetData>'
             '<autoFilter ref="A1:' + _col(len(COLUMNS) - 1) + str(max(len(items) + 1, 2)) + '"/></worksheet>')
    styles = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
              '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
              '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills>'
              '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
              '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
              '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
              '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs></styleSheet>')
    ct = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
          '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
          '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
          '<Default Extension="xml" ContentType="application/xml"/>'
          '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
          '<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
          '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>')
    rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
    wb = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
          '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
          'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
          '<sheets><sheet name="Catalog" sheetId="1" r:id="rId1"/></sheets></workbook>')
    wbrels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
              '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>'
              '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in (("[Content_Types].xml", ct), ("_rels/.rels", rels), ("xl/workbook.xml", wb),
                           ("xl/_rels/workbook.xml.rels", wbrels), ("xl/styles.xml", styles),
                           ("xl/worksheets/sheet1.xml", sheet)):
            z.writestr(name, data.encode("utf-8"))


def _ref_col(ref):
    letters = re.match(r"[A-Za-z]+", ref).group(0).upper()
    n = 0
    for ch in letters:
        n = n * 26 + ord(ch) - 64
    return n - 1


def _read_grid(path):
    """Trả về list các dict {chỉ số cột: chuỗi} theo từng hàng (số hàng Excel, dữ liệu) của sheet đầu tiên."""
    with zipfile.ZipFile(path, "r") as z:
        names = z.namelist()
        shared = []
        if "xl/sharedStrings.xml" in names:
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root.iter(NS + "si"):
                shared.append("".join(t.text or "" for t in si.iter(NS + "t")))
        sheets = sorted(n for n in names if re.match(r"xl/worksheets/sheet\d+\.xml$", n))
        if not sheets:
            raise ValueError("File Excel không có worksheet.")
        root = ET.fromstring(z.read(sheets[0]))
    grid = []
    for row in root.iter(NS + "row"):
        cells = {}
        for c in row.iter(NS + "c"):
            t = c.get("t")
            if t == "inlineStr":
                val = "".join(x.text or "" for x in c.iter(NS + "t"))
            else:
                v = c.find(NS + "v")
                val = v.text if v is not None and v.text is not None else ""
                if t == "s" and val != "":
                    val = shared[int(val)]
            cells[_ref_col(c.get("r"))] = val
        grid.append((int(row.get("r")), cells))
    return grid


def read_catalog_xlsx(path):
    """Đọc file; trả về (rows, errors). Cột nhận theo tiêu đề (tiếng Việt hoặc khóa), thứ tự cột tùy ý."""
    grid = _read_grid(path)
    if not grid:
        raise ValueError("File Excel trống.")
    colmap = {}
    for idx, h in grid[0][1].items():
        key = _HEADER_TO_KEY.get(_s(h).lower())
        if key:
            colmap[idx] = key
    missing = [k for k in ("category", "dn", "name") if k not in colmap.values()]
    if missing:
        raise ValueError("Thiếu cột bắt buộc: " + ", ".join(missing))
    rows, errors = [], []
    for rnum, cells in grid[1:]:
        raw = dict((colmap[i], _s(v)) for i, v in cells.items() if i in colmap)
        if not any(raw.values()):
            continue
        row = {"__xlsx_row__": rnum}
        bad = None
        for key, _h, is_num in COLUMNS:
            val = raw.get(key)
            if val is None:
                continue
            if key == "pipe_types":
                row[key] = [x.strip() for x in val.split(",") if x.strip()]
            elif is_num:
                n = _num(val)
                if n is False or (n is not None and n <= 0):
                    bad = "{} '{}' không hợp lệ".format(key, val)
                    break
                row[key] = "" if n is None else n
            else:
                row[key] = val
        if bad is None:
            if not row.get("category"):
                bad = "thiếu Phân loại"
            elif not row.get("name"):
                bad = "thiếu Tên hàng"
        if bad:
            errors.append("Dòng {}: {}".format(rnum, bad))
        else:
            rows.append(row)
    return rows, errors


def _key(item):
    code = _s(item.get("code")).lower()
    if code:
        return ("code", code)
    return ("geo", _s(item.get("group")).lower(), _s(item.get("category")).lower(), _s(item.get("dn")),
            _s(item.get("dn2")), _s(item.get("angle")))


def merge_catalog(existing, imported, replace=False):
    """Gộp dòng nhập vào catalog. Trả về (kết quả, báo cáo dict, lỗi list).

    Khóa dòng: Mã hiệu nếu có, ngược lại Nhóm+Phân loại+DN+DN giảm+Góc. Trường ẩn của dòng cũ
    (bound_type_*, ...) luôn được giữ. Ô trống trong file không xóa dữ liệu cũ khi gộp.
    replace=True: kết quả theo đúng thứ tự file, dòng cũ không có trong file bị bỏ.
    """
    errors, seen, rows = [], {}, []
    for row in imported:
        k = _key(row)
        if k in seen:
            errors.append("Dòng {}: trùng khóa với dòng {}".format(row["__xlsx_row__"], seen[k]))
            continue
        seen[k] = row["__xlsx_row__"]
        rows.append(row)
    old_by_key = {}
    for item in existing:
        old_by_key.setdefault(_key(item), item)
    report = {"added": 0, "updated": 0, "unchanged": 0, "removed": 0}

    def _apply(base, row):
        new = dict(base)
        for k, v in row.items():
            if k == "__xlsx_row__":
                continue
            if v in ("", []) and k in base and not replace:
                continue
            new[k] = v
        return new

    out = [] if replace else [dict(i) for i in existing]
    index = {} if replace else {}
    if not replace:
        for pos, item in enumerate(out):
            index.setdefault(_key(item), pos)
    for row in rows:
        k = _key(row)
        if replace:
            base = old_by_key.get(k)
            merged = _apply(base or {}, row)
            for field in COLUMNS:  # trong chế độ thay thế, ô trống = trống
                merged.setdefault(field[0], "")
            if base is None:
                report["added"] += 1
            elif _comparable(merged) == _comparable(base):
                report["unchanged"] += 1
            else:
                report["updated"] += 1
            out.append(merged)
        elif k in index:
            base = out[index[k]]
            merged = _apply(base, row)
            if _comparable(merged) == _comparable(base):
                report["unchanged"] += 1
            else:
                report["updated"] += 1
            out[index[k]] = merged
        else:
            out.append(_apply({}, row))
            index[k] = len(out) - 1
            report["added"] += 1
    if replace:
        report["removed"] = len([k for k in old_by_key if k not in seen])
    return out, report, errors


def _comparable(item):
    return dict((k, _cell_text(item, k)) for k, _h, _n in COLUMNS)

