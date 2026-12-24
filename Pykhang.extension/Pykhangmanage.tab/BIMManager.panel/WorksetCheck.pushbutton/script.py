# -*- coding: utf-8 -*-
__title__ = u"Kiểm tra\nworkset"
__author__ = "Pykhang"

from pyrevit import revit

import workset_check_ui

if __name__ == "__main__":
    workset_check_ui.run(revit.uidoc)
