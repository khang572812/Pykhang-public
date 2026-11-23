# -*- coding: utf-8 -*-
"""
Axis Main 90.
"""
from pyrevit import revit
import plb_bridge
import axis_runner

if __name__ == "__main__":
    plb_bridge.execute_command("Axis Main 90", "axis-Main90_Button", axis_runner.run_axis_main_90, revit.uidoc)
