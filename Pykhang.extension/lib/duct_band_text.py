# -*- coding: utf-8 -*-
"""W band conditions as typed in MEP Setting ("600 <= W < 1000", "W > 2130"); pure Python."""
from __future__ import unicode_literals
import math
import re

text_type = type(u"")


def interval(text):
    """Parse the visible W condition into explicit millimetre bounds."""
    text = text.strip().replace(u"≤", "<=").replace(u"≥", ">=").upper()
    number = r"([0-9]+(?:\.[0-9]+)?)"
    pair = re.match(r"^" + number + r"\s*(<=|<)\s*W\s*(<=|<)\s*" + number + r"$", text)
    if pair:
        lo, lop, hop, hi = pair.groups()
        lo, hi = float(lo), float(hi)
        if lo >= hi:
            raise ValueError(u"Cận dưới phải nhỏ hơn cận trên: " + text)
        return dict(min_mm=lo, min_op=">=" if lop == "<=" else ">", max_mm=hi, max_op=hop)
    single = re.match(r"^W\s*(<=|<|>=|>)\s*" + number + r"$", text)
    if single:
        op, value = single.groups()
        return dict(min_mm=float(value) if op.startswith(">") else None,
                    min_op=op if op.startswith(">") else "",
                    max_mm=float(value) if op.startswith("<") else None,
                    max_op=op if op.startswith("<") else "")
    raise ValueError(u"Điều kiện W không hợp lệ: " + text)


def positive(value, caption, optional=False):
    if optional and not text_type(value).strip():
        return None
    try:
        result = float(text_type(value).replace(",", "."))
        if math.isnan(result) or math.isinf(result) or result <= 0:
            raise ValueError()
        return result
    except (ValueError, TypeError):
        raise ValueError(caption + u" phải là số lớn hơn 0.")
