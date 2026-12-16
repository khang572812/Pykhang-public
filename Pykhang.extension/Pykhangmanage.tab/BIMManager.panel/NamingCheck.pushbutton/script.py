# -*- coding: utf-8 -*-
__title__ = u"Kiểm tra\ntên"
__author__ = "Pykhang"

from pyrevit import revit

import naming_ui

if __name__ == "__main__":
    naming_ui.run(revit.uidoc)
