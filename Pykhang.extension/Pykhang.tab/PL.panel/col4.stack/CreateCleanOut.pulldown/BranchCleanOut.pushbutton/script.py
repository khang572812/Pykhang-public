# -*- coding: utf-8 -*-
"""
Branch CleanOut.
"""
from pyrevit import revit
import plb_bridge
import cleanout_runner

if __name__ == "__main__":
    plb_bridge.execute_command("Branch CleanOut", "branchCleanOut_Button", cleanout_runner.run_branch_cleanout, revit.uidoc)
