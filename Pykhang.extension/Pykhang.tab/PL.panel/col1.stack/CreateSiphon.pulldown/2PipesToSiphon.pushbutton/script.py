# -*- coding: utf-8 -*-
"""
2 Pipes To Siphon.
"""
from pyrevit import revit
import plb_bridge
import siphon_runner

if __name__ == "__main__":
    plb_bridge.execute_command("2 Pipes To Siphon", "2PipesToSiphonButton", siphon_runner.run_2pipes_to_siphon, revit.uidoc)
