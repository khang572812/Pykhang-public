# -*- coding: utf-8 -*-
"""ASCII JSON without IronPython 2's unsafe ASCII-encoder byte decoding."""
from __future__ import unicode_literals
import json
import re

_NON_ASCII = re.compile(r'[^\x00-\x7f]')


def _escape(match):
    value = ord(match.group(0))
    if value <= 0xffff:
        return '\\u{:04x}'.format(value)
    value -= 0x10000
    return '\\u{:04x}\\u{:04x}'.format(0xd800 | (value >> 10), 0xdc00 | (value & 0x3ff))


def dumps_ascii(value, **options):
    """Match stdlib ensure_ascii=True output, including UTF-16 surrogate pairs.

    IronPython considers CLR text a str; its ASCII JSON encoder attempts an
    inappropriate UTF-8 decode for accented characters. The Unicode JSON path
    handles quoting and controls; only non-ASCII code points are escaped here.
    Keeping the exact ASCII representation preserves existing revision hashes.
    """
    options['ensure_ascii'] = False
    return _NON_ASCII.sub(_escape, json.dumps(value, **options))
