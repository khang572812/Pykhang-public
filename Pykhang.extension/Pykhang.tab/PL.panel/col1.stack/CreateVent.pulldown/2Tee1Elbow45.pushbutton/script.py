# -*- coding: utf-8 -*-
"""
Vent Branch 2 Tee + 1 Elbow 45.
"""
from pyrevit import revit
import plb_bridge
import vent_runner

if __name__ == "__main__":
    plb_bridge.execute_command(
        "Vent Branch 2 Tee + 1 Elbow 45",
        "ventBranch2Tee+1E45_Button",
        getattr(vent_runner, "run_vent_2tee_1elbow45"),
        revit.uidoc
    )
