# -*- coding: utf-8 -*-
"""Model Health Check — đo trong Revit (IronPython 2.7) và thao tác sửa.

Mỗi hạng mục trả về (metric, items, applicable). item = {'name', 'detail', 'ids': [int]}.
Chỉ đọc model; thao tác Pin / Xoá / Cô lập có Transaction riêng (Ctrl+Z hoàn tác được).
"""
from __future__ import division

import os

from Autodesk.Revit import DB
from System.Collections.Generic import HashSet, List

import model_health_core as core

FT_PER_MM = 1.0 / 304.8
TINY_MM = 20.0
_MEP_CURVE_CATS = (DB.BuiltInCategory.OST_PipeCurves, DB.BuiltInCategory.OST_DuctCurves,
                   DB.BuiltInCategory.OST_CableTray, DB.BuiltInCategory.OST_Conduit,
                   DB.BuiltInCategory.OST_FlexPipeCurves, DB.BuiltInCategory.OST_FlexDuctCurves)
_FITTING_CATS = (DB.BuiltInCategory.OST_PipeFitting, DB.BuiltInCategory.OST_DuctFitting,
                 DB.BuiltInCategory.OST_CableTrayFitting, DB.BuiltInCategory.OST_ConduitFitting)
_SHEETABLE = ("FloorPlan", "CeilingPlan", "EngineeringPlan", "AreaPlan", "Elevation", "Section",
              "Detail", "ThreeD", "DraftingView")


def _iv(eid):
    return int(eid.Value)


def _name(el):
    """Tên phần tử; ElementType (DimensionType, GroupType, FamilySymbol...) không đọc được .Name
    trong IronPython nên đọc qua DB.Element.Name."""
    try:
        return DB.Element.Name.__get__(el) or u""
    except Exception:
        return u""


def _cat(el):
    return el.Category.Name if el.Category is not None else u""


def _item(el, detail=u"", name=None):
    return {"name": name if name is not None else u"{} : {}".format(_cat(el), _name(el)).strip(" :"),
            "detail": detail, "ids": [_iv(el.Id)]}


def _instances(doc, cats):
    flt = DB.ElementMulticategoryFilter(List[DB.BuiltInCategory](list(cats)))
    return DB.FilteredElementCollector(doc).WherePasses(flt).WhereElementIsNotElementType()


def _end_connectors(el):
    mgr = getattr(el, "ConnectorManager", None)
    if mgr is None:
        model = getattr(el, "MEPModel", None)
        mgr = model.ConnectorManager if model is not None else None
    if mgr is None:
        return []
    return [c for c in mgr.Connectors if c.ConnectorType == DB.ConnectorType.End]


# ---------------------------------------------------------------- checks

def _warnings(doc):
    items = []
    for w in doc.GetWarnings():
        ids = [_iv(i) for i in w.GetFailingElements()]
        items.append({"name": w.GetDescriptionText(), "detail": u", ".join(str(i) for i in ids[:6]), "ids": ids})
    return len(items), items, True


def _filesize(doc):
    path = doc.PathName
    if not path or not os.path.exists(path):
        return 0, [], False
    mb = round(os.path.getsize(path) / (1024.0 * 1024.0), 1)
    return mb, [{"name": os.path.basename(path), "detail": u"{} MB".format(mb), "ids": []}], True


def _cad(doc, linked):
    out = []
    for imp in DB.FilteredElementCollector(doc).OfClass(DB.ImportInstance):
        if bool(imp.IsLinked) == linked:
            out.append(imp)
    return out


def _cad_imports(doc):
    items = [_item(i, u"View-specific" if i.ViewSpecific else u"Model", name=_cat(i)) for i in _cad(doc, False)]
    return len(items), items, True


def _inplace(doc):
    items = []
    for fi in DB.FilteredElementCollector(doc).OfClass(DB.FamilyInstance):
        sym = fi.Symbol
        if sym is not None and sym.Family is not None and sym.Family.IsInPlace:
            items.append(_item(fi, sym.Family.Name))
    return len(items), items, True


def _model_groups(doc):
    items = [_item(g) for g in DB.FilteredElementCollector(doc).OfCategory(
        DB.BuiltInCategory.OST_IOSModelGroups).WhereElementIsNotElementType()]
    return len(items), items, True


def _unpinned(elements, label=None):
    items = [_item(e, name=label(e) if label else None) for e in elements if not e.Pinned]
    return len(items), items, True


def _rvt_links_unpinned(doc):
    return _unpinned(DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance))


def _cad_links_unpinned(doc):
    return _unpinned(_cad(doc, True), label=_cat)


def _gridlevel_unpinned(doc):
    els = list(DB.FilteredElementCollector(doc).OfClass(DB.Level)) + \
        list(DB.FilteredElementCollector(doc).OfClass(DB.Grid))
    return _unpinned(els, label=lambda e: u"{}: {}".format("Level" if isinstance(e, DB.Level) else "Grid", _name(e)))


def _link_worksets(doc):
    if not doc.IsWorkshared:
        return 0, [], False
    table = doc.GetWorksetTable()
    mixed = {}
    items = []
    for link in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance):
        wid = link.WorksetId
        if wid is None or wid == DB.WorksetId.InvalidWorksetId:
            continue
        key = wid.Value if hasattr(wid, "Value") else wid.IntegerValue  # WorksetId
        if key not in mixed:
            mixed[key] = False
            for el in DB.FilteredElementCollector(doc).WhereElementIsNotElementType().WherePasses(
                    DB.ElementWorksetFilter(wid, False)):
                cat = el.Category
                if not isinstance(el, (DB.RevitLinkInstance, DB.Level, DB.Grid)) and cat is not None \
                        and cat.CategoryType == DB.CategoryType.Model:
                    mixed[key] = True
                    break
        if mixed[key]:
            items.append(_item(link, u"Workset: {}".format(table.GetWorkset(wid).Name)))
    return len(items), items, True


def _mep_open_ends(doc):
    items, count = [], 0
    for el in _instances(doc, _MEP_CURVE_CATS):
        open_n = sum(1 for c in _end_connectors(el) if not c.IsConnected)
        if open_n:
            count += open_n
            items.append(_item(el, u"{} đầu hở".format(open_n)))
    return count, items, True


def _mep_open_fittings(doc):
    items = []
    for el in _instances(doc, _FITTING_CATS):
        conns = _end_connectors(el)
        open_n = sum(1 for c in conns if not c.IsConnected)
        if open_n:
            items.append(_item(el, u"{}/{} đầu hở".format(open_n, len(conns))))
    return len(items), items, True


def _mep_no_system(doc):
    items = []
    for el in _instances(doc, (DB.BuiltInCategory.OST_PipeCurves, DB.BuiltInCategory.OST_DuctCurves)):
        if getattr(el, "MEPSystem", None) is None:
            items.append(_item(el))
    return len(items), items, True


def _mep_tiny_segments(doc):
    items = []
    limit = TINY_MM * FT_PER_MM
    for el in _instances(doc, _MEP_CURVE_CATS):
        loc = el.Location
        if isinstance(loc, DB.LocationCurve) and loc.Curve.IsBound and loc.Curve.Length < limit:
            items.append(_item(el, u"{:.1f} mm".format(loc.Curve.Length * 304.8)))
    return len(items), items, True


def _views(doc):
    return [v for v in DB.FilteredElementCollector(doc).OfClass(DB.View)
            if not v.IsTemplate and str(v.ViewType) in _SHEETABLE]


def _placed_view_ids(doc):
    placed = set()
    for sheet in DB.FilteredElementCollector(doc).OfClass(DB.ViewSheet):
        for vid in sheet.GetAllPlacedViews():
            placed.add(_iv(vid))
    return placed


def _views_not_on_sheet(doc):
    placed = _placed_view_ids(doc)
    items = []
    for v in _views(doc):
        if _iv(v.Id) in placed or v.GetDependentViewIds().Count > 0:
            continue
        items.append(_item(v, str(v.ViewType), name=_name(v)))
    return len(items), items, True


def _views_no_template(doc):
    placed = _placed_view_ids(doc)
    items = [_item(v, str(v.ViewType), name=_name(v)) for v in _views(doc)
             if _iv(v.Id) in placed and v.ViewTemplateId == DB.ElementId.InvalidElementId
             and str(v.ViewType) != "DraftingView"]
    return len(items), items, True


def _templates_unused(doc):
    views = list(DB.FilteredElementCollector(doc).OfClass(DB.View))
    used = set(_iv(v.ViewTemplateId) for v in views if not v.IsTemplate)
    for vft in DB.FilteredElementCollector(doc).OfClass(DB.ViewFamilyType):
        try:
            used.add(_iv(vft.DefaultTemplateId))
        except Exception:
            pass
    items = [_item(v, str(v.ViewType), name=_name(v)) for v in views if v.IsTemplate and _iv(v.Id) not in used]
    return len(items), items, True


def _purgeable(doc):
    items = []
    for eid in doc.GetUnusedElements(HashSet[DB.ElementId]()):
        el = doc.GetElement(eid)
        if el is not None:
            items.append(_item(el))
    return len(items), items, True


def _import_linepatterns(doc):
    items = [_item(p, name=_name(p)) for p in DB.FilteredElementCollector(doc).OfClass(DB.LinePatternElement)
             if _name(p).upper().startswith(u"IMPORT-")]
    return len(items), items, True


def _groups_unused(doc):
    items = [_item(gt, name=_name(gt)) for gt in DB.FilteredElementCollector(doc).OfClass(DB.GroupType)
             if gt.Groups.Size == 0]
    return len(items), items, True


_RUNNERS = {
    "warnings": _warnings, "filesize": _filesize, "cad_imports": _cad_imports, "inplace": _inplace,
    "model_groups": _model_groups, "rvt_links_unpinned": _rvt_links_unpinned,
    "cad_links_unpinned": _cad_links_unpinned, "gridlevel_unpinned": _gridlevel_unpinned,
    "link_worksets": _link_worksets, "mep_open_ends": _mep_open_ends, "mep_open_fittings": _mep_open_fittings,
    "mep_no_system": _mep_no_system, "mep_tiny_segments": _mep_tiny_segments,
    "views_not_on_sheet": _views_not_on_sheet, "views_no_template": _views_no_template,
    "templates_unused": _templates_unused, "purgeable": _purgeable,
    "import_linepatterns": _import_linepatterns, "groups_unused": _groups_unused,
}


SLOW_KEYS = ("purgeable",)  # GetUnusedElements: hàng chục giây trên model lớn


def scan(doc, log=None, deep=False):
    """Chạy mọi hạng mục. Hạng mục lỗi khi quét được đánh dấu N/A kèm lý do, không làm hỏng cả lượt.

    deep=False bỏ qua hạng mục chậm (SLOW_KEYS): đánh dấu N/A, 'skipped' = True.
    """
    results = []
    for check in core.definitions():
        if not deep and check["key"] in SLOW_KEYS:
            res = core.evaluate(check, 0, False)
            res.update(items=[], error=u"", skipped=True)
            results.append(res)
            continue
        try:
            metric, items, applicable = _RUNNERS[check["key"]](doc)
            res = core.evaluate(check, metric, applicable)
            res["items"] = items
            res["error"] = u""
        except Exception as ex:
            res = core.evaluate(check, 0, False)
            res["items"] = []
            res["error"] = u"{}".format(ex)
            if log:
                log(u"{}: {}".format(check["key"], ex))
        results.append(res)
    return results


def model_key(doc):
    try:
        if doc.IsWorkshared:
            central = doc.GetWorksharingCentralModelPath()
            if central is not None:
                return DB.ModelPathUtils.ConvertModelPathToUserVisiblePath(central)
    except Exception:
        pass
    return doc.PathName or doc.Title


# ---------------------------------------------------------------- actions

def _ids(doc, int_ids):
    out = List[DB.ElementId]()
    for i in int_ids:
        eid = DB.ElementId(i)
        if doc.GetElement(eid) is not None:
            out.Add(eid)
    return out


def select(uidoc, int_ids):
    ids = _ids(uidoc.Document, int_ids)
    uidoc.Selection.SetElementIds(ids)
    if ids.Count:
        try:
            uidoc.ShowElements(ids)
        except Exception:
            pass
    return ids.Count


def isolate(uidoc, int_ids):
    doc = uidoc.Document
    view = doc.ActiveView
    ids = _ids(doc, int_ids)
    if ids.Count == 0:
        return 0
    t = DB.Transaction(doc, u"Pykhang · Cô lập tạm")
    t.Start()
    try:
        view.IsolateElementsTemporary(ids)
        t.Commit()
    except Exception:
        if t.HasStarted() and not t.HasEnded():
            t.RollBack()
        raise
    return ids.Count


def pin(doc, int_ids):
    return _modify(doc, int_ids, u"Pykhang · Pin đối tượng", lambda el: setattr(el, "Pinned", True))


def delete(doc, int_ids):
    ids = _ids(doc, int_ids)
    if ids.Count == 0:
        return 0, 0
    t = DB.Transaction(doc, u"Pykhang · Xoá mục kiểm tra model")
    t.Start()
    try:
        done = 0
        for eid in ids:
            st = DB.SubTransaction(doc)
            st.Start()
            try:
                doc.Delete(eid)
                st.Commit()
                done += 1
            except Exception:
                st.RollBack()
        if t.Commit() != DB.TransactionStatus.Committed:
            return 0, ids.Count
        return done, ids.Count - done
    except Exception:
        if t.HasStarted() and not t.HasEnded():
            t.RollBack()
        raise


def _modify(doc, int_ids, name, fn):
    ids = _ids(doc, int_ids)
    t = DB.Transaction(doc, name)
    t.Start()
    try:
        done = 0
        for eid in ids:
            try:
                fn(doc.GetElement(eid))
                done += 1
            except Exception:
                pass
        if t.Commit() != DB.TransactionStatus.Committed:
            return 0, ids.Count
        return done, ids.Count - done
    except Exception:
        if t.HasStarted() and not t.HasEnded():
            t.RollBack()
        raise
