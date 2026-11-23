# -*- coding: utf-8 -*-
"""
Rolling Offset 45.
Bẻ né ống 45° trong không gian 3D khi 2 ống lệch tim và lệch cao độ.
"""
from pyrevit import revit
import plb_bridge
import rolling_offset_runner

if __name__ == "__main__":
    plb_bridge.execute_command(
        "Rolling Offset 45",
        "PipeRollingOffsetParallelButton",
        rolling_offset_runner.run_rolling_offset_45,
        revit.uidoc,
    )