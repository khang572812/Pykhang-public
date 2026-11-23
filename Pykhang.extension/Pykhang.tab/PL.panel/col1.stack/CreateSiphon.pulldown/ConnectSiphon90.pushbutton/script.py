# -*- coding: utf-8 -*-
"""
Connect Siphon 90.
"""
from pyrevit import revit
import plb_bridge
import siphon_runner

if __name__ == "__main__":
    plb_bridge.execute_command("Connect Siphon 90", "Siphon90Button", siphon_runner.run_connect_siphon_90, revit.uidoc)
