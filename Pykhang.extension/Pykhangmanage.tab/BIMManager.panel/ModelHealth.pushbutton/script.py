# -*- coding: utf-8 -*-
__title__ = u"Kiểm tra\nmodel"
__author__ = "Pykhang"

from pyrevit import revit

import model_health_ui

if __name__ == "__main__":
    model_health_ui.run(revit.uidoc)
