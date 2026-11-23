# -*- coding: utf-8 -*-
"""
Elbow 90 To Siphon.
"""
from pyrevit import revit
import plb_bridge
import siphon_runner

if __name__ == "__main__":
    plb_bridge.execute_command("Elbow 90 To Siphon", "90ToSiphonButton", siphon_runner.run_elbow90_to_siphon, revit.uidoc)
