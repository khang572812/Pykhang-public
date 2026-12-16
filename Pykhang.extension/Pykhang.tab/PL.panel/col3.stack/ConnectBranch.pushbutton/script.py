# -*- coding: utf-8 -*-
"""
Nối nhánh: chọn kiểu nối trong cửa sổ có hình minh họa, rồi chạy đúng runner của kiểu đó.
"""
from pyrevit import revit
import plb_bridge
import branch_runner
import pipe_connect_picker
import pipe_connect_scenes

RUNNERS = {
    "1y1e_type1": branch_runner.run_connect_1y1e_type1,
    "1y1e_type2": branch_runner.run_connect_1y1e_type2,
    "1y2e_type1": branch_runner.run_connect_1y2e_type1,
    "1y2e_type2": branch_runner.run_connect_1y2e_type2,
    "1y3e_type1": branch_runner.run_connect_1y3e_type1,
    "1y3e_type2": branch_runner.run_connect_1y3e_type2,
}

if __name__ == "__main__":
    option = pipe_connect_picker.choose(
        u"Nối nhánh vào ống chính", pipe_connect_scenes.BRANCH_OPTIONS, "ConnectBranch")
    if option:
        plb_bridge.execute_command(option["title"], option["key"], RUNNERS[option["key"]], revit.uidoc)
