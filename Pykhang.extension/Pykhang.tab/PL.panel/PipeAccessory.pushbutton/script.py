# -*- coding: utf-8 -*-
"""Van & phu kien: chen cum van va phu kien vao duong ong."""
from pyrevit import revit
import pipe_accessory_runner


if __name__ == "__main__":
    pipe_accessory_runner.run_pipe_accessory(revit.uidoc)
