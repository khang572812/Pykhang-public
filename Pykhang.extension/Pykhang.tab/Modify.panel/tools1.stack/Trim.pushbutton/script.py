# -*- coding: utf-8 -*-
"""Trim: noi 2 ong gio / 2 ong nuoc tai giao diem (co, te hoac doan dung)."""
from pyrevit import revit
import trim_geometry
import trim_runner

try:
    reload(trim_geometry)
    reload(trim_runner)
except Exception:
    pass


if __name__ == "__main__":
    trim_runner.run(revit.uidoc)
