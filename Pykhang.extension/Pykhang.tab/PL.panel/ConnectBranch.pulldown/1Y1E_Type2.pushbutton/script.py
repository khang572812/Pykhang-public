# -*- coding: utf-8 -*-
"""
1 Y + 1 Elbow Type 2 (Nối ống nhánh vuông góc cùng mặt bằng vào ống chính).
"""
from pyrevit import revit
import plb_bridge
import branch_runner

if __name__ == "__main__":
    plb_bridge.execute_command(
        "1 Y + 1 Elbow Type 2",
        "1Y+1ElbowType2_Button",
        branch_runner.run_connect_1y1e_type2,
        revit.uidoc
    )
