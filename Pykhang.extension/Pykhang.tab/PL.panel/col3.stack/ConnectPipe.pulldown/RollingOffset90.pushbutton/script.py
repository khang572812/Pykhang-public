# -*- coding: utf-8 -*-
"""
Rolling Offset 90.
Bẻ né ống 90° trong không gian 3D khi 2 ống lệch tim.
"""
from pyrevit import revit
import plb_bridge
import rolling_offset_runner

if __name__ == "__main__":
    plb_bridge.execute_command(
        "Rolling Offset 90",
        "PipeRollingOffsetParallel90DegreeButton",
        rolling_offset_runner.run_rolling_offset_90,
        revit.uidoc,
    )