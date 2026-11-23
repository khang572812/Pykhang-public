# -*- coding: utf-8 -*-
"""
90 To 45.
"""
from pyrevit import revit
import plb_bridge
import elbow_runner

if __name__ == "__main__":
    plb_bridge.execute_command("90 To 45", "90To45Button", elbow_runner.run_elbow_90_to_45, revit.uidoc)
