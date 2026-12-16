# -*- coding: utf-8 -*-
"""Dat Family tai vi tri cac Block trong CAD Link."""
from pyrevit import revit
import cad_block_family_runner


if __name__ == "__main__":
    cad_block_family_runner.run_cad_block_to_family(revit.uidoc)
