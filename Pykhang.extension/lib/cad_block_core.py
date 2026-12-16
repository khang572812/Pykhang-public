# -*- coding: utf-8 -*-
"""Pure rules for CAD Block -> Family (no Revit imports; CPython + IronPython)."""
from __future__ import division

import math

UNNAMED = u"Unnamed_Block"


def clean_block_name(raw):
    """Revit names CAD block symbols '<file>.dwg.<BLOCK>'; keep only the block name."""
    raw = (raw or u"").strip()
    if not raw:
        return UNNAMED
    idx = raw.lower().rfind(u".dwg.")
    if idx >= 0 and idx + 5 < len(raw):
        raw = raw[idx + 5:]
    if raw.startswith(u"*"):
        return u"Dynamic Block ({})".format(raw)
    return raw


def plan_orientation(basis_x, basis_y):
    """Plan rotation (rad) of a block from its transform basis, and whether it is mirrored.

    The family is rotated so its X axis follows the block X axis; a mirrored block
    (negative plan determinant) then needs a flip across the block X axis, i.e. a
    mirror plane whose normal is the block Y axis (returned as a unit 2D vector).
    """
    angle = math.atan2(basis_x[1], basis_x[0])
    det = basis_x[0] * basis_y[1] - basis_x[1] * basis_y[0]
    mirrored = det < 0.0
    length = math.hypot(basis_y[0], basis_y[1]) or 1.0
    normal = (basis_y[0] / length, basis_y[1] / length)
    return angle, mirrored, normal


def in_crop(pt, crop_box):
    """crop_box = (min_x, min_y, max_x, max_y) or None."""
    if not crop_box:
        return True
    return crop_box[0] <= pt[0] <= crop_box[2] and crop_box[1] <= pt[1] <= crop_box[3]


def is_duplicate(pt, existing, tol):
    """True when an existing point lies within tol in plan (re-running must not stack copies)."""
    for q in existing:
        if abs(q[0] - pt[0]) <= tol and abs(q[1] - pt[1]) <= tol:
            return True
    return False


def group_blocks(entries):
    """entries: [(block, layer, placement)] -> sorted [{'block','layer','placements'}]."""
    groups = {}
    for block, layer, placement in entries:
        key = (block, layer)
        if key not in groups:
            groups[key] = {"block": block, "layer": layer, "placements": []}
        groups[key]["placements"].append(placement)
    return [groups[k] for k in sorted(groups, key=lambda k: (k[0].lower(), k[1].lower()))]
