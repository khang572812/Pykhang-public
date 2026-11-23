# -*- coding: utf-8 -*-
"""
Offset Perpendicular.
Bẻ né ống góc vuông 90° vượt chướng ngại vật.
"""
from pyrevit import revit
import plb_bridge
import rolling_offset_runner

if __name__ == "__main__":
    plb_bridge.execute_command(
        "Offset Perpendicular",
        "PipeRollingOffsetPerpendicularButton",
        rolling_offset_runner.run_offset_perpendicular,
        revit.uidoc,
    )