# -*- coding: utf-8 -*-
"""
Branch Perpendicular.
Nối ống nhánh vào ống chính chạy vuông góc bằng Chếch Y 45°.
"""
from pyrevit import revit
import plb_bridge
import branch_runner

if __name__ == "__main__":
    plb_bridge.execute_command(
        "Branch Perpendicular",
        "PipeConnectBranchWithEighthWyePerpendicularButton",
        branch_runner.run_connect_1y1e_type2,
        revit.uidoc,
    )