# -*- coding: utf-8 -*-
"""
Elbow 45 To Siphon.
"""
from pyrevit import revit
import plb_bridge
import siphon_runner

if __name__ == "__main__":
    plb_bridge.execute_command("Elbow 45 To Siphon", "45ToSiphonButton", siphon_runner.run_elbow45_to_siphon, revit.uidoc)
