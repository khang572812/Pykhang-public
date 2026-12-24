# -*- coding: utf-8 -*-
from pyrevit import revit, EXEC_PARAMS
from sprinkler_under_duct import run

if __name__ == "__main__":
    run(revit.uidoc, repick=EXEC_PARAMS.config_mode)
