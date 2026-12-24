# -*- coding: utf-8 -*-
"""Dung ong tu CAD - bo mon hvac_piping."""
from pyrevit import revit
import cad_pipe_runner


if __name__ == "__main__":
    cad_pipe_runner.run_pipe_from_cad(revit.uidoc, discipline="hvac_piping")
