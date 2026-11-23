# -*- coding: utf-8 -*-
"""
2 Pipes To Elbow 45.
"""
from pyrevit import revit
import plb_bridge
import elbow_runner

if __name__ == "__main__":
    plb_bridge.execute_command("2 Pipes To Elbow 45", "2PipesToElbowButton", elbow_runner.run_elbow_45, revit.uidoc)
