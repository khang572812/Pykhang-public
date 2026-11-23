# -*- coding: utf-8 -*-
"""Co + Chech 45: noi 2 ong vuong goc bang Co 90 + ong noi + Chech 45."""
from pyrevit import revit
import pipe_elbow45_runner


if __name__ == "__main__":
    pipe_elbow45_runner.run_pipe_elbow45(revit.uidoc)
