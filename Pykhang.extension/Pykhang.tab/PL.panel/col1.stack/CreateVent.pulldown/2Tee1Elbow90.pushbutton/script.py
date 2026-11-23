# -*- coding: utf-8 -*-
"""
Vent Branch 2 Tee + 1 Elbow 90.
"""
from pyrevit import revit
import plb_bridge
import vent_runner

if __name__ == "__main__":
    plb_bridge.execute_command(
        "Vent Branch 2 Tee + 1 Elbow 90",
        "ventBranch2Tee+1E90_Button",
        getattr(vent_runner, "run_vent_2tee_1elbow90"),
        revit.uidoc
    )
