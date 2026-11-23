# -*- coding: utf-8 -*-
"""
1 Y + 2 Elbow Type 2 (Nối ống nhánh vuông góc cao hơn qua Wye cuốn 45° + 2 Co 45°).
"""
from pyrevit import revit
import plb_bridge
import branch_runner

if __name__ == "__main__":
    plb_bridge.execute_command(
        "1 Y + 2 Elbow Type 2",
        "1Y+2ElbowType2_Button",
        branch_runner.run_connect_1y2e_type2,
        revit.uidoc
    )
