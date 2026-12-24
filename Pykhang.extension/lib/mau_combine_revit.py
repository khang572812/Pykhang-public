# -*- coding: utf-8 -*-
"""Mẫu combine: phần cần Revit (IronPython 2.7). Chỉ đọc, không mở Transaction."""
import os
import time

from Autodesk.Revit import DB

import soat_lien_core
import soat_lien_revit as engine

BIP = DB.BuiltInParameter


def _elements(doc, runs):
    found = [doc.GetElement(DB.ElementId(i)) for r in runs for i in r["ids"]]
    return [e for e in found if e is not None]


def _system(doc, e):
    for bip in (BIP.RBS_DUCT_SYSTEM_TYPE_PARAM, BIP.RBS_PIPING_SYSTEM_TYPE_PARAM):
        param = e.get_Parameter(bip)
        if param is not None and param.HasValue:
            return param.AsValueString() or u""
    kind = doc.GetElement(e.GetTypeId())  # máng không có hệ, lấy tên type
    return DB.Element.Name.GetValue(kind) if kind is not None else u""


def describe(doc, runs):
    """Thêm UniqueId (ID số bị đánh lại khi sync) và tên hệ cho từng tuyến."""
    return [dict(r, uids=[doc.GetElement(DB.ElementId(i)).UniqueId for i in r["ids"]],
                 system=_system(doc, doc.GetElement(DB.ElementId(r["k"])))) for r in runs]


def meta(doc, level):
    """Tên file central chứ không phải bản local, vì tên bản local có tên người."""
    name = doc.Title
    if doc.IsWorkshared:
        path = doc.GetWorksharingCentralModelPath()
        text = DB.ModelPathUtils.ConvertModelPathToUserVisiblePath(path) if path is not None else u""
        if text:
            name = os.path.splitext(os.path.basename(text))[0]
    return dict(file=name, level=level, taken=time.strftime("%Y-%m-%d %H:%M:%S"), source=u"nut_luu_mau")


def check(doc, view, sources, runs, ignored):
    """Soát các tuyến trong mẫu bằng Soát liền. Chỗ đã bấm «Bỏ qua» không tính."""
    found = engine.scan(doc, view, sources, _elements(doc, runs))
    live = [c for c in found["clashes"] if not soat_lien_core.is_ignored(ignored, c)]
    groups = soat_lien_core.group(live)

    def uid(i):
        return doc.GetElement(DB.ElementId(i)).UniqueId
    return dict(beam=len([g for g in groups if g["k"] == "beam"]), mep=len([g for g in groups if g["k"] == "mep"]),
                unsure=len(found["unsure"]), complete=bool(found["structure"]) and not found["missing"],
                pairs=[[uid(i) for i in c["ids"]] for c in live])
