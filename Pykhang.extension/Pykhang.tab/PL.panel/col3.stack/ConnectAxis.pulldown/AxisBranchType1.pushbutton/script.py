# -*- coding: utf-8 -*-
"""
Axis Branch Type 1.
"""
from pyrevit import revit
import plb_bridge
import axis_runner

if __name__ == "__main__":
    plb_bridge.execute_command("Axis Branch Type 1", "axis-Branch_Type1_Button", axis_runner.run_axis_wye, revit.uidoc)
