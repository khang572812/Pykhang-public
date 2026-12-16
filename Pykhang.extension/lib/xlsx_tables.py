# -*- coding: utf-8 -*-
"""Write / read simple multi-sheet .xlsx tables (zipfile + XML, no Excel needed).

IronPython 2.7 and CPython 3. Each sheet is a header row plus data rows; numbers are
written as numbers, everything else as inline strings. Reading accepts files saved
by Excel (shared strings) and returns cell text.
"""
from __future__ import unicode_literals

import re
import zipfile
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

text_type = type(u"")
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
REL_NS = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PKG_REL_NS = "{http://schemas.openxmlformats.org/package/2006/relationships}"
MAX_SHEET_NAME = 31


def column(index):
    """0 -> A, 25 -> Z, 26 -> AA."""
    out, index = "", index + 1
    while index:
        index, rest = divmod(index - 1, 26)
        out = chr(65 + rest) + out
    return out


def _column_index(ref):
    letters = re.match(r"[A-Za-z]+", ref).group(0).upper()
    number = 0
    for ch in letters:
        number = number * 26 + ord(ch) - 64
    return number - 1


def _is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value \
        and value not in (float("inf"), float("-inf"))


def _cell(ref, value, style):
    attrs = ' s="1"' if style else ""
    if _is_number(value):
        number = int(value) if float(value).is_integer() else value
        return '<c r="{}"{}><v>{}</v></c>'.format(ref, attrs, repr(number))
    value = text_type(value if value is not None else u"")
    if not value:
        return ""
    return '<c r="{}"{} t="inlineStr"><is><t xml:space="preserve">{}</t></is></c>'.format(ref, attrs, escape(value))


def _sheet_xml(headers, rows, widths):
    lines = []
    for r, values in enumerate([headers] + list(rows), 1):
        cells = "".join(_cell("{}{}".format(column(c), r), v, r == 1) for c, v in enumerate(values))
        lines.append('<row r="{}">{}</row>'.format(r, cells))
    widths = list(widths or []) + [18] * max(0, len(headers) - len(widths or []))
    cols = "".join('<col min="{0}" max="{0}" width="{1}" customWidth="1"/>'.format(i + 1, w)
                   for i, w in enumerate(widths[:len(headers)]))
    last = "{}{}".format(column(max(len(headers), 1) - 1), max(len(rows) + 1, 2))
    return ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            '<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" '
            'state="frozen"/></sheetView></sheetViews>'
            + ('<cols>' + cols + '</cols>' if cols else '') +
            '<sheetData>' + "".join(lines) + '</sheetData><autoFilter ref="A1:' + last + '"/></worksheet>')


def write(path, sheets):
    """sheets: [(name, headers, rows, widths)]; names must be unique, <= 31 chars."""
    names = [name for name, _h, _r, _w in sheets]
    if len(set(names)) != len(names) or any(len(n) > MAX_SHEET_NAME or re.search(r"[\[\]:*?/\\]", n) for n in names):
        raise ValueError(u"Tên sheet trùng, quá 31 ký tự hoặc chứa ký tự không hợp lệ.")
    overrides = "".join(
        '<Override PartName="/xl/worksheets/sheet{}.xml" ContentType="application/vnd.openxmlformats-officedocument.'
        'spreadsheetml.worksheet+xml"/>'.format(i) for i in range(1, len(sheets) + 1))
    content_types = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                     '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                     '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                     '<Default Extension="xml" ContentType="application/xml"/>'
                     '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.'
                     'spreadsheetml.sheet.main+xml"/>'
                     '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.'
                     'spreadsheetml.styles+xml"/>' + overrides + '</Types>')
    root_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                 '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                 '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/'
                 'officeDocument" Target="xl/workbook.xml"/></Relationships>')
    workbook = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
                'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets>'
                + "".join('<sheet name="{}" sheetId="{}" r:id="rId{}"/>'.format(escape(n), i, i)
                          for i, n in enumerate(names, 1)) + '</sheets></workbook>')
    workbook_rels = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
                     '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                     + "".join('<Relationship Id="rId{0}" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                               'relationships/worksheet" Target="worksheets/sheet{0}.xml"/>'.format(i)
                               for i in range(1, len(sheets) + 1))
                     + '<Relationship Id="rId{}" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                       'relationships/styles" Target="styles.xml"/></Relationships>'.format(len(sheets) + 1))
    styles = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
              '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
              '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
              '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
              '<fills count="2"><fill><patternFill patternType="none"/></fill>'
              '<fill><patternFill patternType="gray125"/></fill></fills>'
              '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
              '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
              '<cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
              '<xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs></styleSheet>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for member, data in (("[Content_Types].xml", content_types), ("_rels/.rels", root_rels),
                             ("xl/workbook.xml", workbook), ("xl/_rels/workbook.xml.rels", workbook_rels),
                             ("xl/styles.xml", styles)):
            archive.writestr(member, data.encode("utf-8"))
        for i, (_name, headers, rows, widths) in enumerate(sheets, 1):
            archive.writestr("xl/worksheets/sheet{}.xml".format(i), _sheet_xml(headers, rows, widths).encode("utf-8"))


def _cell_text(cell, shared):
    kind = cell.get("t")
    if kind == "inlineStr":
        return "".join(t.text or "" for t in cell.iter(NS + "t"))
    value = cell.find(NS + "v")
    text = value.text if value is not None and value.text is not None else ""
    if kind == "s" and text != "":
        return shared[int(text)]
    if kind in (None, "n") and text:
        try:
            number = float(text)
            return text_type(int(number)) if number.is_integer() else text_type(number)
        except ValueError:
            pass
    return text


def read(path):
    """{sheet name: [row, ...]} with each row a list of cell texts (row 0 = headers)."""
    with zipfile.ZipFile(path, "r") as archive:
        names = archive.namelist()
        shared = []
        if "xl/sharedStrings.xml" in names:
            for item in ET.fromstring(archive.read("xl/sharedStrings.xml")).iter(NS + "si"):
                shared.append("".join(t.text or "" for t in item.iter(NS + "t")))
        rels = ET.fromstring(archive.read("xl/_rels/workbook.xml.rels"))
        targets = dict((r.get("Id"), r.get("Target")) for r in rels.iter(PKG_REL_NS + "Relationship"))
        workbook = ET.fromstring(archive.read("xl/workbook.xml"))
        result = {}
        for sheet in workbook.iter(NS + "sheet"):
            target = targets.get(sheet.get(REL_NS + "id"), "")
            member = target.lstrip("/") if target.startswith("/") else "xl/" + target
            if member not in names:
                continue
            grid = {}
            width = 0
            for row in ET.fromstring(archive.read(member)).iter(NS + "row"):
                cells = {}
                for cell in row.iter(NS + "c"):
                    cells[_column_index(cell.get("r"))] = _cell_text(cell, shared)
                if cells:
                    width = max(width, max(cells) + 1)
                grid[int(row.get("r"))] = cells
            rows = []
            for number in range(1, (max(grid) if grid else 0) + 1):
                cells = grid.get(number, {})
                rows.append([text_type(cells.get(i, u"")) for i in range(width)])
            result[sheet.get("name")] = rows
        return result
