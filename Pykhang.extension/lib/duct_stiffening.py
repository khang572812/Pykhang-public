# -*- coding: utf-8 -*-
"""Stiffening lookup sheet for the duct order workbook (pure Python).

The rules live in an editable sheet of the order workbook, not in MEP Setting: every
straight rectangular duct piece (TYPE "CN") gets its stiffening looked up by group
(ordinary / fire-rated), width W and face-to-face length L with an Excel formula, and
the result is appended to "Ghi chú chế tạo". Bounds are whole millimetres and
inclusive; an empty "đến" bound means no upper limit.
"""
from __future__ import unicode_literals

SHEET = u"Tra cứu tăng cứng"
GROUP_ORDINARY = u"Thường"
GROUP_FIRE = u"Chống cháy"
FIRST_ROW, LAST_ROW = 5, 60
HEADERS = [u"Nhóm ống", u"W từ (mm)", u"W đến (mm)", u"L từ (mm)", u"L đến (mm)",
           u"Tăng cứng", u"Căn cứ / ghi chú"]
WIDTHS = [14, 12, 12, 12, 12, 26, 60]
STRAIGHT_CODE = "CN"

# Sample from a project material submittal (E: ống gió trơn / tiêu âm; F: ống gió chống cháy,
# tiêu âm, hai chế độ). Edit to the project documents; the export only reads this sheet.
DEFAULT_RULES = [
    (GROUP_ORDINARY, 1001, 1600, 900, None, u"V30x30x2.0mm", u"1000 < W ≤ 1600, L ≥ 900"),
    (GROUP_ORDINARY, 1601, 2130, 900, None, u"V30x30x2.5mm", u"1600 < W ≤ 2130, L ≥ 900"),
    (GROUP_ORDINARY, 2131, None, 600, None, u"V40x40x3.0mm", u"W > 2130, L ≥ 600"),
    (GROUP_FIRE, 600, 950, 601, 1199, u"1 ty ren M10", u"600 ≤ W ≤ 950, 600 < L < 1200"),
    (GROUP_FIRE, 600, 950, 1200, 1800, u"2 ty ren M10", u"600 ≤ W ≤ 950, 1200 ≤ L ≤ 1800"),
    (GROUP_FIRE, 951, 1350, 601, 1199, u"2 ty ren M10", u"951 ≤ W ≤ 1350, 600 < L < 1200"),
    (GROUP_FIRE, 951, 1350, 1200, 1800, u"4 ty ren M10", u"951 ≤ W ≤ 1350, 1200 ≤ L ≤ 1800"),
    (GROUP_FIRE, 1351, 1750, 601, 1199, u"3 ty ren M12", u"1351 ≤ W ≤ 1750, 600 < L < 1200"),
    (GROUP_FIRE, 1351, 1750, 1200, 1800, u"6 ty ren M12", u"1351 ≤ W ≤ 1750, 1200 ≤ L ≤ 1800"),
    (GROUP_FIRE, 1751, 2200, 601, 1199, u"5 ty ren M12", u"1751 ≤ W ≤ 2200, 600 < L < 1200"),
    (GROUP_FIRE, 1751, 2200, 1200, 1800, u"8 ty ren M12", u"1751 ≤ W ≤ 2200, 1200 ≤ L ≤ 1800"),
]


def _round(value):
    import math
    value = float(value)
    return int(math.copysign(math.floor(abs(value) + .5), value))


def group_of(ei):
    return GROUP_FIRE if (ei or u"").strip() else GROUP_ORDINARY


def lookup(rules, code, ei, width, length):
    """Python mirror of the sheet formula (cached value); last matching row wins like LOOKUP."""
    if code != STRAIGHT_CODE or width in ("", None) or length in ("", None):
        return u""
    w, l, group = _round(width), _round(length), group_of(ei)
    found = u""
    for row_group, w_from, w_to, l_from, l_to, spec, _basis in rules:
        if (row_group == group and spec and w >= (w_from or 0) and (w_to is None or w <= w_to)
                and l >= (l_from or 0) and (l_to is None or l <= l_to)):
            found = spec
    return found


def lookup_formula(row):
    """Excel formula (no '=') for Data_Revit row ``row``: C = TYPE, I = EI, Q = L, S = W."""
    ref = u"'{}'!${{0}}${}:${{0}}${}".format(SHEET, FIRST_ROW, LAST_ROW)
    col = lambda letter: ref.format(letter)
    w = u"ROUND($S{},0)".format(row)
    l = u"ROUND($Q{},0)".format(row)
    group = u'IF($I{0}="","{1}","{2}")'.format(row, GROUP_ORDINARY, GROUP_FIRE)
    test = (u"({A}={g})*({F}<>\"\")*({w}>={B})*((({C}=\"\")+({w}<={C}))>0)"
            u"*({l}>={D})*((({E}=\"\")+({l}<={E}))>0)").format(
        A=col("A"), B=col("B"), C=col("C"), D=col("D"), E=col("E"), F=col("F"), g=group, w=w, l=l)
    return u'IF($C{0}<>"{1}","",IFERROR(LOOKUP(2,1/({2}),{3}),""))'.format(row, STRAIGHT_CODE, test, col("F"))


def notes_formula(base, lookup_cell):
    """Fabrication note = existing note + '; Tăng cứng: …' when the lookup cell is filled."""
    literal = u'"{}"'.format((base or u"").replace(u'"', u'""'))
    if not base:
        return u'IF({0}="","","Tăng cứng: "&{0})'.format(lookup_cell)
    return u'{1}&IF({0}="","","; Tăng cứng: "&{0})'.format(lookup_cell, literal)


def notes_value(base, spec):
    if not spec:
        return base or u""
    return u"{}; Tăng cứng: {}".format(base, spec) if base else u"Tăng cứng: " + spec
