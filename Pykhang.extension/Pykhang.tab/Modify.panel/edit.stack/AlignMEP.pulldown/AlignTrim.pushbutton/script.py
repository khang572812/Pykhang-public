# -*- coding: utf-8 -*-
"""Align + Trim: can nhanh ve giao voi truc tuyen chinh roi noi nhu Trim, mot Undo."""
from pyrevit import revit
import trim_geometry
import trim_runner

try:
    reload(trim_geometry)
    reload(trim_runner)
except Exception:
    pass


if __name__ == "__main__":
    trim_runner.run_align(revit.uidoc)
