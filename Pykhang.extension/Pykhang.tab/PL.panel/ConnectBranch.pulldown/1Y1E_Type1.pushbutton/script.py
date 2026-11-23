# -*- coding: utf-8 -*-
"""
1 Y + 1 Elbow Type 1 (Nối ống nhánh song song vào ống chính).
"""
from pyrevit import revit
import plb_bridge
import branch_runner

if __name__ == "__main__":
    plb_bridge.execute_command(
        "1 Y + 1 Elbow Type 1",
        "1Y+1ElbowType1_Button",
        branch_runner.run_connect_1y1e_type1,
        revit.uidoc
    )
