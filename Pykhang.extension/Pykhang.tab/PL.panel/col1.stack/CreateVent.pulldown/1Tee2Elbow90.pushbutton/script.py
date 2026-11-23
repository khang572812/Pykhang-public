# -*- coding: utf-8 -*-
"""
Vent Branch 1 Tee + 2 Elbow 90.
"""
from pyrevit import revit
import plb_bridge
import vent_runner

if __name__ == "__main__":
    plb_bridge.execute_command(
        "Vent Branch 1 Tee + 2 Elbow 90",
        "ventBranch1Tee+2E90_Button",
        getattr(vent_runner, "run_vent_1tee_2elbow90"),
        revit.uidoc
    )
