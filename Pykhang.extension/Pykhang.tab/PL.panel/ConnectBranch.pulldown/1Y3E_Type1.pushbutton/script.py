# -*- coding: utf-8 -*-
"""
1 Y + 3 Elbow Type 1 (Nối ống nhánh vuông góc cao hơn qua S-Curve 45 + Co đỉnh).
"""
from pyrevit import revit
import plb_bridge
import branch_runner

if __name__ == "__main__":
    plb_bridge.execute_command(
        "1 Y + 3 Elbow Type 1",
        "1Y+3ElbowType1_Button",
        branch_runner.run_connect_1y3e_type1,
        revit.uidoc
    )
