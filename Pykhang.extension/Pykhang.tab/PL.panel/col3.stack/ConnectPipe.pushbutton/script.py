# -*- coding: utf-8 -*-
"""
Nối ống lệch (Rolling Offset): chọn kiểu 45°/90° trong cửa sổ có hình minh họa, rồi chọn 2 ống.
"""
from pyrevit import revit
import plb_bridge
import rolling_offset_runner
import pipe_connect_picker
import pipe_connect_scenes

RUNNERS = {
    "rolling_45": rolling_offset_runner.run_rolling_offset_45,
    "rolling_90": rolling_offset_runner.run_rolling_offset_90,
}

if __name__ == "__main__":
    option = pipe_connect_picker.choose(
        u"Nối 2 ống lệch (Rolling Offset)", pipe_connect_scenes.OFFSET_OPTIONS, "ConnectPipe")
    if option:
        plb_bridge.execute_command(option["title"], option["key"], RUNNERS[option["key"]], revit.uidoc)
