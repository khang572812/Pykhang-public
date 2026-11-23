# -*- coding: utf-8 -*-
"""
Branch Parallel.
Nối ống nhánh vào ống chính chạy song song bằng Chếch Y 45°.
"""
from pyrevit import revit
import plb_bridge
import branch_runner

if __name__ == "__main__":
    plb_bridge.execute_command(
        "Branch Parallel",
        "PipeConnectBranchWithEighthWyeParallelButton",
        branch_runner.run_connect_1y1e_type1,
        revit.uidoc,
    )