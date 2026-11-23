# -*- coding: utf-8 -*-
"""
1 Y + 3 Elbow Type 2 (Nối ống nhánh vuông góc cao hơn qua Co bẻ đáy + S-Curve đứng).
"""
from pyrevit import revit
import plb_bridge
import branch_runner

if __name__ == "__main__":
    plb_bridge.execute_command(
        "1 Y + 3 Elbow Type 2",
        "1Y+3ElbowType2_Button",
        branch_runner.run_connect_1y3e_type2,
        revit.uidoc
    )
