# -*- coding: utf-8 -*-
"""Mang cap tu CAD: quet CAD Link va dung Cable Tray + phu kien tu dong."""
from pyrevit import revit
import cad_tray_runner


if __name__ == "__main__":
    cad_tray_runner.run(revit.uidoc)
