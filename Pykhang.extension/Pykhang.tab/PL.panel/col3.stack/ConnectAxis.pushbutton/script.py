# -*- coding: utf-8 -*-
from pyrevit import revit
import plb_bridge
import axis_runner
import pipe_connect_picker
import pipe_connect_scenes

COMMANDS = {
    "axis_wye": ("axis-Branch_Type1_Button", axis_runner.run_axis_wye),
    "axis_tee": ("axis-Branch_Type2_Button", axis_runner.run_axis_90),
    "axis_main45": ("axis-Main45_Button", axis_runner.run_axis_main_45),
    "axis_main90": ("axis-Main90_Button", axis_runner.run_axis_main_90),
    "axis_main180": ("axis-Main180_Button", axis_runner.run_axis_main_180),
}

if __name__ == "__main__":
    option = pipe_connect_picker.choose(
        u"Nối trục đứng", pipe_connect_scenes.AXIS_OPTIONS, "ConnectAxis")
    if option:
        cmd_id, runner = COMMANDS[option["key"]]
        plb_bridge.execute_command(option["title"], cmd_id, runner, revit.uidoc)
