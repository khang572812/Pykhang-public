# -*- coding: utf-8 -*-
"""
Vent Branch 2 Tee.
"""
from pyrevit import revit
import plb_bridge
import vent_runner

if __name__ == "__main__":
    plb_bridge.execute_command(
        "Vent Branch 2 Tee",
        "ventBranch2Tee_Button",
        getattr(vent_runner, "run_vent_2tee"),
        revit.uidoc
    )
