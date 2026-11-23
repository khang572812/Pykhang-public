# -*- coding: utf-8 -*-
"""
1 Y + 2 Elbow Type 1 (Nối ống nhánh vuông góc cao hơn qua Wye phẳng + 2 Co 45 3D).
"""
from pyrevit import revit
import plb_bridge
import branch_runner

if __name__ == "__main__":
    plb_bridge.execute_command(
        "1 Y + 2 Elbow Type 1",
        "1Y+2ElbowType1_Button",
        branch_runner.run_connect_1y2e_type1,
        revit.uidoc
    )
