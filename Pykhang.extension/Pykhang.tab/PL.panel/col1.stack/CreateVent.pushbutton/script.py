# -*- coding: utf-8 -*-
from pyrevit import revit
import plb_bridge
import vent_runner
import pipe_connect_picker
import pipe_connect_scenes

COMMANDS = {
    "vent_1tee_1e90": ("ventBranch1Tee+1E90_Button", vent_runner.run_vent_1tee_1elbow90),
    "vent_1tee_2e90": ("ventBranch1Tee+2E90_Button", vent_runner.run_vent_1tee_2elbow90),
    "vent_1tee_e90_e45": ("ventBranch1Tee+1E90+1E45_Button", vent_runner.run_vent_1tee_1elbow90_1elbow45),
    "vent_2tee": ("ventBranch2Tee_Button", vent_runner.run_vent_2tee),
    "vent_2tee_e90": ("ventBranch2Tee+1E90_Button", vent_runner.run_vent_2tee_1elbow90),
    "vent_2tee_e45": ("ventBranch2Tee+1E45_Button", vent_runner.run_vent_2tee_1elbow45),
}

if __name__ == "__main__":
    option = pipe_connect_picker.choose(
        u"Ống thông hơi", pipe_connect_scenes.VENT_OPTIONS, "CreateVent")
    if option:
        cmd_id, runner = COMMANDS[option["key"]]
        plb_bridge.execute_command(option["title"], cmd_id, runner, revit.uidoc)
