# -*- coding: utf-8 -*-
"""Clockwise: xoay nhom MEP theo chieu kim dong ho theo goc da chon."""
from pyrevit import revit
import mep_align_rotate_runner


if __name__ == "__main__":
    mep_align_rotate_runner.run_rotate(revit.uidoc, is_clockwise=True)
