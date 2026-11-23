# -*- coding: utf-8 -*-
"""
Connect Siphon 45.
"""
from pyrevit import revit
import plb_bridge
import siphon_runner

if __name__ == "__main__":
    plb_bridge.execute_command("Connect Siphon 45", "Siphon45Button", siphon_runner.run_connect_siphon_45, revit.uidoc)
