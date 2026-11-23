# -*- coding: utf-8 -*-
"""
Axis Branch Type 2.
"""
from pyrevit import revit
import plb_bridge
import axis_runner

if __name__ == "__main__":
    plb_bridge.execute_command("Axis Branch Type 2", "axis-Branch_Type2_Button", axis_runner.run_axis_90, revit.uidoc)
