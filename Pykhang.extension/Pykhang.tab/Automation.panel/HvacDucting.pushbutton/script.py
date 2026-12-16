# -*- coding: utf-8 -*-
"""Ve ong gio tu CAD: quet CAD Link va dung tu dong tuyen ong gio & phu kien."""
from pyrevit import revit
import cad_duct_runner


if __name__ == "__main__":
    cad_duct_runner.run_duct_from_cad(revit.uidoc)
