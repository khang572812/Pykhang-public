# -*- coding: utf-8 -*-
from System.Collections.Generic import List
from pyrevit import DB, forms, revit


CATEGORIES = (
    DB.BuiltInCategory.OST_PipeCurves,
    DB.BuiltInCategory.OST_DuctCurves,
    DB.BuiltInCategory.OST_CableTray,
)
HORIZONTAL_DIRECTION_TOLERANCE = 1e-6
TITLE = u"Rà tầng MEP"


def find_mismatches(doc, view, level_id):
    category_filter = DB.ElementMulticategoryFilter(List[DB.BuiltInCategory](CATEGORIES))
    elements = (DB.FilteredElementCollector(doc, view.Id)
                .WherePasses(category_filter)
                .WhereElementIsNotElementType())
    mismatches = List[DB.ElementId]()
    missing_level = 0
    for element in elements:
        location = element.Location
        if not isinstance(location, DB.LocationCurve):
            continue
        curve = location.Curve
        if not isinstance(curve, DB.Line) or not curve.IsBound:
            continue
        if abs(curve.Direction.Z) > HORIZONTAL_DIRECTION_TOLERANCE:
            continue

        reference_level = element.ReferenceLevel
        if reference_level is None:
            missing_level += 1
        elif reference_level.Id != level_id:
            mismatches.Add(element.Id)
    return mismatches, missing_level


def main():
    doc = revit.doc
    view = doc.ActiveView
    if not isinstance(view, DB.ViewPlan) or view.GenLevel is None:
        forms.alert(u"Hãy mở một mặt bằng có tầng tham chiếu.", title=TITLE)
        return

    level = view.GenLevel
    mismatches, missing_level = find_mismatches(doc, view, level.Id)
    if mismatches.Count:
        revit.uidoc.Selection.SetElementIds(mismatches)
        message = u"Đã chọn {} đoạn MEP ngang tham chiếu khác tầng {}.".format(
            mismatches.Count, level.Name
        )
    else:
        message = u"Không tìm thấy đoạn MEP ngang tham chiếu khác tầng {}.".format(level.Name)
    if missing_level:
        message += u"\nBỏ qua {} đoạn chưa xác định được tầng tham chiếu.".format(missing_level)
    forms.alert(message, title=TITLE)


if __name__ == "__main__":
    main()
