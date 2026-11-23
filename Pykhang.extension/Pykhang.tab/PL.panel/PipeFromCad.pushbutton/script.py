# -*- coding: utf-8 -*-
"""Ve ong tu CAD: quet CAD Link va dung tu dong tuyen ong nuoc & phu kien."""
from pyrevit import revit
import cad_pipe_runner


if __name__ == "__main__":
    cad_pipe_runner.run_pipe_from_cad(revit.uidoc)
