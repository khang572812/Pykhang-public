# -*- coding: utf-8 -*-
"""
Chuyển đổi đơn vị tập trung (Revit nội bộ dùng Feet).
LƯU Ý: Không đặt tên module là "units" vì trùng với Autodesk.Revit.DB.Units.
"""

MM_PER_FOOT = 304.8


def mm_to_feet(mm):
    """Chuyển đổi từ milimet (mm) sang feet."""
    return float(mm) / MM_PER_FOOT


def feet_to_mm(feet):
    """Chuyển đổi từ feet sang milimet (mm)."""
    return float(feet) * MM_PER_FOOT


def feet_to_meters(feet):
    return feet_to_mm(feet) / 1000.0


def square_feet_to_square_meters(area):
    return float(area) * (MM_PER_FOOT / 1000.0) ** 2


def cubic_feet_to_cubic_meters(volume):
    return float(volume) * (MM_PER_FOOT / 1000.0) ** 3
