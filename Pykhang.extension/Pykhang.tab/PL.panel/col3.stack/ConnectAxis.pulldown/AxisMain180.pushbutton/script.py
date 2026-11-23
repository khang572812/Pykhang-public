# -*- coding: utf-8 -*-
"""
Axis Main 180.
"""
from pyrevit import revit
import plb_bridge
import axis_runner

if __name__ == "__main__":
    plb_bridge.execute_command("Axis Main 180", "axis-Main180_Button", axis_runner.run_axis_main_180, revit.uidoc)
