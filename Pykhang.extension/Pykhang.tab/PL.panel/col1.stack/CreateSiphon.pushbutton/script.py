# -*- coding: utf-8 -*-
from pyrevit import revit
import plb_bridge
import siphon_runner
import pipe_connect_picker
import pipe_connect_scenes

COMMANDS = {
    "siphon_e90": ("90ToSiphonButton", siphon_runner.run_elbow90_to_siphon),
    "siphon_e45": ("45ToSiphonButton", siphon_runner.run_elbow45_to_siphon),
    "siphon_2pipes": ("2PipesToSiphonButton", siphon_runner.run_2pipes_to_siphon),
    "siphon_main45": ("Siphon45Button", siphon_runner.run_connect_siphon_45),
    "siphon_main90": ("Siphon90Button", siphon_runner.run_connect_siphon_90),
    "siphon_main180": ("Siphon180Button", siphon_runner.run_connect_siphon_180),
}

if __name__ == "__main__":
    option = pipe_connect_picker.choose(
        u"Siphon (bẫy chống hôi)", pipe_connect_scenes.SIPHON_OPTIONS, "CreateSiphon")
    if option:
        cmd_id, runner = COMMANDS[option["key"]]
        plb_bridge.execute_command(option["title"], cmd_id, runner, revit.uidoc)
