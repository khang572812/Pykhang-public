# -*- coding: utf-8 -*-
"""
Parallel Riser.
Nối ống nhánh nằm ngang vào trục đứng (Riser) bằng Chếch Y 45°.
"""
from pyrevit import revit
import plb_bridge
import axis_runner

if __name__ == "__main__":
    plb_bridge.execute_command(
        "Parallel Riser",
        "ConnectParallelRiserWithEighthWyeButton",
        axis_runner.run_axis_wye,
        revit.uidoc,
    )