# -*- coding: utf-8 -*-
"""Delete System: xoa PipingSystem / MechanicalSystem cua doi tuong MEP."""
from pyrevit import revit
import mep_align_rotate_runner


if __name__ == "__main__":
    mep_align_rotate_runner.run_delete_system(revit.uidoc)
