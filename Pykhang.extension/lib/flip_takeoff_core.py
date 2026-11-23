# -*- coding: utf-8 -*-
"""Pure Flip Takeoff policy helpers; no Revit imports."""


SUPPORTED_DUCT_TAP_PART_TYPES = frozenset(("TapPerpendicular", "TapAdjustable"))


def part_type_name(value):
    if value is None:
        return ""
    to_string = getattr(value, "ToString", None)
    return to_string() if to_string else str(value)


def is_supported_tap(is_family_instance, category_id, duct_fitting_category, part_type):
    return bool(is_family_instance and category_id == duct_fitting_category
                and part_type_name(part_type) in SUPPORTED_DUCT_TAP_PART_TYPES)


def choose_flip_mode(can_flip_facing, can_flip_hand, can_rotate=False):
    """Ưu tiên API Flip của Revit; "rotate" (xoay 180° quanh trục nhánh, cách KEYBIM) là dự phòng."""
    if can_flip_facing:
        return "facing"
    if can_flip_hand:
        return "hand"
    if can_rotate:
        return "rotate"
    return None


def orientation_changed(mode, before, after):
    if mode == "rotate":
        return before != after
    if mode not in ("facing", "hand"):
        return False
    return bool(before) != bool(after)


def peer_links_preserved(before, after):
    return tuple(sorted(before)) == tuple(sorted(after))
