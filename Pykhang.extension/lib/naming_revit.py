# -*- coding: utf-8 -*-
"""Naming Check — thu thập tên và đổi tên trong Revit (IronPython 2.7)."""
from Autodesk.Revit import DB

import naming_core as core
import project_store

STORE_KEY = "naming_rules"
_SKIP_VIEW_TYPES = ("DrawingSheet", "ProjectBrowser", "SystemBrowser", "Internal", "Undefined")


def load_rules(doc):
    """(bộ quy tắc, nguồn) — nguồn 'document' nếu đã lưu trong dự án, 'default' nếu chưa."""
    stored = project_store.load(doc, STORE_KEY)
    if stored:
        try:
            return core.normalize_rules(stored), "document"
        except ValueError:
            pass
    return core.default_rules(), "default"


def save_rules(doc, rules):
    return project_store.save(doc, STORE_KEY, rules, u"[PYKHANG] Lưu quy tắc đặt tên")


def _name(el):
    """Tên phần tử; ElementType (DimensionType, GroupType, FamilySymbol...) không đọc được .Name
    trong IronPython nên đọc qua DB.Element.Name."""
    try:
        return DB.Element.Name.__get__(el) or u""
    except Exception:
        return u""


def _row(kind, el_id, name, group, ctx=None, editable=True):
    return {"kind": kind, "id": el_id, "name": name, "group": group, "ctx": ctx or {}, "editable": editable}


def collect(doc, rules):
    """Dòng tên cho mọi loại đang bật."""
    targets = rules["targets"]
    on = lambda k: k in targets and targets[k]["enabled"]  # noqa: E731
    rows = []
    if on("file"):
        rows.append(_row("file", None, doc.Title, u"Model đang mở", editable=False))
    if on("view"):
        codes = rules.get("view_codes") or {}
        for v in DB.FilteredElementCollector(doc).OfClass(DB.View):
            vt = str(v.ViewType)
            if v.IsTemplate or vt in _SKIP_VIEW_TYPES:
                continue
            if isinstance(v, DB.ViewSchedule) and (v.IsTitleblockRevisionSchedule or v.IsInternalKeynoteSchedule):
                continue
            rows.append(_row("view", v.Id.Value, _name(v), vt, {"view_code": codes.get(vt, "")}))
    if on("sheet_number") or on("sheet_name"):
        for s in DB.FilteredElementCollector(doc).OfClass(DB.ViewSheet):
            if on("sheet_number"):
                rows.append(_row("sheet_number", s.Id.Value, s.SheetNumber, s.Name))
            if on("sheet_name"):
                rows.append(_row("sheet_name", s.Id.Value, s.Name, s.SheetNumber))
    if on("family") or on("type"):
        for fam in DB.FilteredElementCollector(doc).OfClass(DB.Family):
            if fam.IsInPlace or not fam.IsEditable or fam.FamilyCategory is None:
                continue
            cat = fam.FamilyCategory.Name
            if on("family"):
                rows.append(_row("family", fam.Id.Value, _name(fam), cat))
            if on("type"):
                for sid in fam.GetFamilySymbolIds():
                    sym = doc.GetElement(sid)
                    rows.append(_row("type", sid.Value, _name(sym), u"{} · {}".format(cat, _name(fam))))
    if on("workset") and doc.IsWorkshared:
        for ws in DB.FilteredWorksetCollector(doc).OfKind(DB.WorksetKind.UserWorkset):
            wid = ws.Id
            rows.append(_row("workset", wid.Value if hasattr(wid, "Value") else wid.IntegerValue, ws.Name,
                             u"Đang mở" if ws.IsOpen else u"Đang đóng"))
    if on("group"):
        codes = rules.get("group_codes") or {}
        for gt in DB.FilteredElementCollector(doc).OfClass(DB.GroupType):
            cat = gt.Category
            kind = "Detail" if cat is not None and cat.Id.Value == int(DB.BuiltInCategory.OST_IOSDetailGroups) else "Model"
            rows.append(_row("group", gt.Id.Value, _name(gt), u"{} Group".format(kind),
                             {"group_code": codes.get(kind, "")}))
    for row in rows:
        row["issues"] = core.check_name(row["name"], targets[row["kind"]], row["ctx"])
    return rows


def _rename_one(doc, row, new):
    kind = row["kind"]
    if kind == "workset":
        DB.WorksetTable.RenameWorkset(doc, DB.WorksetId(int(row["id"])), new)
        return
    el = doc.GetElement(DB.ElementId(row["id"]))
    if el is None:
        raise ValueError(u"đối tượng không còn trong model")
    if kind == "sheet_number":
        el.SheetNumber = new
    else:
        DB.Element.Name.__set__(el, new)  # .Name = không gán được cho ElementType


def rename(doc, rows):
    """rows có 'new_name'. Một Transaction, mỗi dòng một SubTransaction. Trả (số đổi được, [(tên, lỗi)])."""
    done, failed = 0, []
    t = DB.Transaction(doc, u"Pykhang · Đổi tên theo quy tắc")
    t.Start()
    try:
        for row in rows:
            new = (row.get("new_name") or u"").strip()
            if not new or new == row["name"] or not row["editable"]:
                continue
            st = DB.SubTransaction(doc)
            st.Start()
            try:
                _rename_one(doc, row, new)
                st.Commit()
                done += 1
            except Exception as ex:
                st.RollBack()
                failed.append((row["name"], u"{}".format(ex)))
        if t.Commit() != DB.TransactionStatus.Committed:
            return 0, [(u"", u"Revit không chấp nhận đổi tên.")]
    except Exception:
        if t.HasStarted() and not t.HasEnded():
            t.RollBack()
        raise
    return done, failed
