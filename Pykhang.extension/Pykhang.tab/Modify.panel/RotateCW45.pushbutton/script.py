# -*- coding: utf-8 -*-
"""Clockwise 45: xoay nhom MEP 45 do theo chieu kim dong ho."""
from pyrevit import revit
import mep_align_rotate_runner


if __name__ == "__main__":
    mep_align_rotate_runner.run_rotate_45(revit.uidoc, is_clockwise=True)
