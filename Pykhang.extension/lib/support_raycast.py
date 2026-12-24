# -*- coding: utf-8 -*-
"""Shared structural raycast for Support and MultiSupport.

One dedicated 3D view (no template, no section box, all worksets visible) and
one ReferenceIntersector per run. Only floors, structural framing and roofs
count as an anchor, also inside Revit links. Units are Revit feet.
"""
from pyrevit import DB

VIEW_NAME = 'Pykhang Raycast 3D'
CATEGORIES = (DB.BuiltInCategory.OST_Floors,
              DB.BuiltInCategory.OST_StructuralFraming,
              DB.BuiltInCategory.OST_Roofs)
MIN_HIT_FT = 1.0 / 304.8  # bỏ mặt chạm sát điểm gốc (< 1 mm)


def ensure_view(doc):
    """Return the dedicated raycast view, creating or cleaning it. Needs an open Transaction."""
    view = next((v for v in DB.FilteredElementCollector(doc).OfClass(DB.View3D)
                 if not v.IsTemplate and v.Name == VIEW_NAME), None)
    if view is None:
        vft = next((t for t in DB.FilteredElementCollector(doc).OfClass(DB.ViewFamilyType)
                    if t.ViewFamily == DB.ViewFamily.ThreeDimensional), None)
        if vft is None:
            raise ValueError('Dự án không có loại View 3D để tạo view dò sàn.')
        view = DB.View3D.CreateIsometric(doc, vft.Id)
        view.Name = VIEW_NAME
    if view.ViewTemplateId != DB.ElementId.InvalidElementId:
        view.ViewTemplateId = DB.ElementId.InvalidElementId
    if view.IsSectionBoxActive:
        view.IsSectionBoxActive = False
    for bic in CATEGORIES + (DB.BuiltInCategory.OST_RvtLinks,):
        category_id = DB.ElementId(bic)
        if view.CanCategoryBeHidden(category_id) and view.GetCategoryHidden(category_id):
            view.SetCategoryHidden(category_id, False)
    if doc.IsWorkshared:
        for workset in DB.FilteredWorksetCollector(doc).OfKind(DB.WorksetKind.UserWorkset):
            if view.GetWorksetVisibility(workset.Id) != DB.WorksetVisibility.Visible:
                view.SetWorksetVisibility(workset.Id, DB.WorksetVisibility.Visible)
    return view


class StructuralRay(object):
    """Upward ray to the nearest floor/framing/roof face. Call dispose() when done."""

    def __init__(self, doc, view, link_id=None):
        if view is None or view.IsTemplate or view.IsPerspective:
            raise ValueError('Cần View 3D trực giao để dò sàn/dầm.')
        from System.Collections.Generic import List
        self.doc = doc
        self.link_id = link_id if link_id and link_id != DB.ElementId.InvalidElementId else None
        self.accepted = set(int(c) for c in CATEGORIES)
        selector = DB.ElementMulticategoryFilter(List[DB.BuiltInCategory](list(CATEGORIES)))
        self.intersector = DB.ReferenceIntersector(selector, DB.FindReferenceTarget.Face, view)
        self.intersector.FindReferencesInRevitLinks = True

    def distance_up(self, point):
        """Feet from point to the nearest accepted face above it, or None on a miss."""
        hits = sorted(self.intersector.Find(point, DB.XYZ.BasisZ), key=lambda h: h.Proximity)
        for hit in hits:
            if hit.Proximity <= MIN_HIT_FT:
                continue
            reference = hit.GetReference()
            owner = self.doc.GetElement(reference.ElementId)
            if isinstance(owner, DB.RevitLinkInstance):
                if self.link_id is not None and owner.Id != self.link_id:
                    continue
                linked = owner.GetLinkDocument()
                target = linked.GetElement(reference.LinkedElementId) if linked else None
            else:
                if self.link_id is not None:
                    continue
                target = owner
            if target is not None and target.Category and int(target.Category.Id.Value) in self.accepted:
                return hit.Proximity
        return None

    def dispose(self):
        try:
            self.intersector.Dispose()
        except Exception:
            pass
