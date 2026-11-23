# -*- coding: utf-8 -*-
"""
Vent Branch 1 Tee + 1 Elbow 90 + 1 Elbow 45.
"""
from pyrevit import revit
import plb_bridge
import vent_runner

if __name__ == "__main__":
    plb_bridge.execute_command(
        "Vent Branch 1 Tee + 1 Elbow 90 + 1 Elbow 45",
        "ventBranch1Tee+1E90+1E45_Button",
        getattr(vent_runner, "run_vent_1tee_1elbow90_1elbow45"),
        revit.uidoc
    )
