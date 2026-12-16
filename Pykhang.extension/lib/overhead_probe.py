# -*- coding: utf-8 -*-
"""Dò trần / mặt dưới sàn ngay phía trên một điểm (file hiện tại và Revit Link).

Dùng chung cho các lệnh đặt theo CAD: mỗi vị trí tự tìm vật chủ phía trên thay vì một mặt
chọn tay. Phần chọn kết quả là hàm thuần (test CPython); phần Revit import trễ.
"""

CEILING = "ceiling"
FLOOR = "floor"


def nearest_above(hits, min_ft=0.0, max_ft=None):
    """hits: [(proximity_ft, payload)] -> payload gần nhất trong (min_ft, max_ft], hoặc None."""
    best = None
    for prox, payload in hits:
        if prox <= min_ft or (max_ft is not None and prox > max_ft):
            continue
        if best is None or prox < best[0]:
            best = (prox, payload)
    return best


def find_probe_view(doc):
    """View 3D trực giao dùng để bắn tia: view đang mở nếu là 3D, rồi '{3D}', rồi view 3D bất kỳ."""
    from Autodesk.Revit import DB
    av = doc.ActiveView
    if isinstance(av, DB.View3D) and not av.IsTemplate and not av.IsPerspective:
        return av
    views = [v for v in DB.FilteredElementCollector(doc).OfClass(DB.View3D)
             if not v.IsTemplate and not v.IsPerspective]
    views.sort(key=lambda v: (0 if v.Name == "{3D}" else 1, 1 if v.IsSectionBoxActive else 0, v.Name))
    return views[0] if views else None


class OverheadProbe(object):
    """probe.hit(x, y, z_from) -> (z_hit_ft, reference) của mặt trần/sàn đầu tiên phía trên, hoặc None.

    Kết quả phụ thuộc hiển thị và Section Box của view 3D dùng để dò.
    """

    def __init__(self, doc, kind=CEILING, view=None, max_up_mm=10000.0):
        from Autodesk.Revit import DB
        from unit_converter import mm_to_feet
        self.view = view or find_probe_view(doc)
        if self.view is None:
            raise ValueError(u"Cần một view 3D (không phối cảnh) để dò trần/sàn phía trên.")
        cat = DB.BuiltInCategory.OST_Ceilings if kind == CEILING else DB.BuiltInCategory.OST_Floors
        self._ri = DB.ReferenceIntersector(DB.ElementCategoryFilter(cat), DB.FindReferenceTarget.Face, self.view)
        self._ri.FindReferencesInRevitLinks = True
        self._max_ft = mm_to_feet(max_up_mm)
        self._min_ft = mm_to_feet(1.0)
        self._DB = DB

    def hit(self, x, y, z_from):
        DB = self._DB
        origin = DB.XYZ(x, y, z_from)
        found = self._ri.Find(origin, DB.XYZ.BasisZ)
        hits = [(rwc.Proximity, rwc.GetReference()) for rwc in found] if found else []
        best = nearest_above(hits, self._min_ft, self._max_ft)
        if best is None:
            return None
        return z_from + best[0], best[1]

    def dispose(self):
        try:
            self._ri.Dispose()
        except Exception:
            pass
