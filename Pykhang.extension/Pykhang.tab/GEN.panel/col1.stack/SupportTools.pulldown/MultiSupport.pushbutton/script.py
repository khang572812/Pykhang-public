# -*- coding: utf-8 -*-
"""Direct entry for multi-run / multi-tier supports."""
from pyrevit import revit, forms
import multi_support_runner

if revit.uidoc:
    multi_support_runner.run(revit.uidoc)
else:
    forms.alert('Vui lòng mở project Revit trước khi bố trí giá đỡ.', title='Pykhang')
