# -*- coding: utf-8 -*-
"""
45 To 90.
"""
from pyrevit import revit
import plb_bridge
import elbow_runner

if __name__ == "__main__":
    plb_bridge.execute_command("45 To 90", "45To90Button", elbow_runner.run_elbow_45_to_90, revit.uidoc)
