# -*- coding: utf-8 -*-
"""Anticlockwise 45: xoay nhom MEP 45 do nguoc chieu kim dong ho."""
from pyrevit import revit
import mep_align_rotate_runner


if __name__ == "__main__":
    mep_align_rotate_runner.run_rotate_45(revit.uidoc, is_clockwise=False)
