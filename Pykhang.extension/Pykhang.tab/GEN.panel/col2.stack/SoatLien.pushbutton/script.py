# -*- coding: utf-8 -*-
__persistentengine__ = True

from pyrevit import revit

import soat_lien_ui

if __name__ == "__main__":
    soat_lien_ui.open_window(revit.uidoc)
