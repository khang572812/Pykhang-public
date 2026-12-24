# -*- coding: utf-8 -*-
__persistentengine__ = True

from pyrevit import revit

import goi_y_tuyen_ui

if __name__ == "__main__":
    goi_y_tuyen_ui.open_window(revit.uidoc)
