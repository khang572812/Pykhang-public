# -*- coding: utf-8 -*-
"""Bảng luật khe hở dùng chung với máy kiểm luật ``BIM_AI/40_TOOLS/rule_check`` (thuần, mm).

Số chỉ sửa ở ``rules_default.json`` của BIM_AI. ``mep_rules.json`` là bản sao y nguyên cho máy không có BIM_AI;
``tests/test_mep_rules.py`` báo khi hai bản khác nhau.
"""
import os

from settings_manager import _read_json_file

SHARED = os.path.join("40_TOOLS", "rule_check", "rules_default.json")
SHIPPED = os.path.join(os.path.dirname(os.path.abspath(__file__)), "mep_rules.json")
# Loại tuyến của add-in → hệ trong bảng luật. Ống nước chưa tách PD, ME-PIPE nên lấy khe lớn hơn.
SYSTEMS = {"duct": ("ME-DUCT",), "tray": ("EL",), "busway": ("EL",), "pipe": ("PD", "ME-PIPE"), "fire": ("FP",)}


def _numbers(table):
    pairs, default = table["clearance"]["pairs"], table["clearance"]["default"]

    def gap(a, b):
        return float((pairs.get(a + "|" + b) or pairs.get(b + "|" + a) or default)["value"])
    result = dict((k, float(table[key]["value"])) for k, key in (
        ("wall", "wall_mm"), ("beam", "structure_mm"), ("tray_stack", "el_tray_stack_mm"), ("fcl", "fcl_mm"),
        ("fcl_fire", "fp_above_fcl_mm")))
    result.update(default=float(default["value"]), version=table["version"], gaps=dict(
        ((x, y), max(gap(a, b) for a in SYSTEMS[x] for b in SYSTEMS[y])) for x in SYSTEMS for y in SYSTEMS))
    return result


def load(samples_folder=None):
    """(các số, câu cảnh báo hoặc None). samples_folder là ``BIM_AI/00_PROJECTS/<DA>/MAU`` đã chọn cho dự án."""
    note = None
    if samples_folder:
        path = os.path.join(os.path.normpath(samples_folder), "..", "..", "..", SHARED)
        if os.path.isfile(path):
            try:
                return _numbers(_read_json_file(path)), None
            except (ValueError, KeyError, TypeError, AttributeError, EnvironmentError):
                note = u"bảng luật của BIM_AI đọc không được, đang dùng bản đi kèm"
    return _numbers(_read_json_file(SHIPPED)), note
