# -*- coding: utf-8 -*-
"""
Axis CleanOut.
"""
from pyrevit import revit
import plb_bridge
import cleanout_runner

if __name__ == "__main__":
    plb_bridge.execute_command("Axis CleanOut", "axisCleanOut_Button", cleanout_runner.run_axis_cleanout, revit.uidoc)
