# -*- coding: utf-8 -*-
"""Align Branch: can nhanh MEP giao voi truc tuyen chinh trong 3D theo Microdesk Align Branch LT."""
from pyrevit import revit
import mep_tools_core
import mep_align_rotate_runner

try:
    reload(mep_tools_core)
    reload(mep_align_rotate_runner)
except Exception:
    pass


if __name__ == "__main__":
    mep_align_rotate_runner.run_align_branch(revit.uidoc)
