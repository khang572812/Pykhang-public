# -*- coding: utf-8 -*-
"""Style Transfer — đọc kiểu và hợp nhất trong Revit (IronPython 2.7).

Một Transaction (một lần Undo). Mỗi lần xoá kiểu nguồn chạy trong SubTransaction và bị huỷ
nếu Revit xoá kéo theo đối tượng đang dùng kiểu (xoá dây chuyền).
"""
from Autodesk.Revit import DB

import style_transfer_core as core


def _iv(eid):
    return int(eid.Value)


def _name(el):
    """Tên phần tử; ElementType (DimensionType, GroupType, FamilySymbol...) không đọc được .Name
    trong IronPython nên đọc qua DB.Element.Name."""
    try:
        return DB.Element.Name.__get__(el) or u""
    except Exception:
        return u""


def _blocked(doc, el):
    """'group' / 'owned' nếu không sửa được đối tượng này, None nếu được."""
    gid = el.GroupId
    if gid is not None and gid != DB.ElementId.InvalidElementId:
        return "group"
    if doc.IsWorkshared:
        try:
            if DB.WorksharingUtils.GetCheckoutStatus(doc, el.Id) == DB.CheckoutStatus.OwnedByOtherUser:
                return "owned"
        except Exception:
            pass
    return None


# ---------------------------------------------------------------- users of each style

def _of_classes(doc, classes):
    """OfClass không lấy lớp con (SpotDimension...), nên gom từng lớp rồi bỏ trùng."""
    seen, out = set(), []
    for cls in classes:
        for el in DB.FilteredElementCollector(doc).OfClass(cls):
            if _iv(el.Id) not in seen:
                seen.add(_iv(el.Id))
                out.append(el)
    return out


def _dimensions(doc):
    return _of_classes(doc, (DB.Dimension, DB.SpotDimension))


def _texts(doc):
    return list(DB.FilteredElementCollector(doc).OfClass(DB.TextNote))


def _curves(doc):
    return [c for c in DB.FilteredElementCollector(doc).OfClass(DB.CurveElement) if c.LineStyle is not None]


def _views(doc):
    return [v for v in DB.FilteredElementCollector(doc).OfClass(DB.View) if not v.IsTemplate]


def _users(doc, kind):
    """{id kiểu: [đối tượng dùng]}"""
    out = {}
    if kind == "dim":
        for d in _dimensions(doc):
            out.setdefault(_iv(d.GetTypeId()), []).append(d)
    elif kind == "text":
        for t in _texts(doc):
            out.setdefault(_iv(t.GetTypeId()), []).append(t)
    elif kind == "line":
        for c in _curves(doc):
            out.setdefault(_iv(c.LineStyle.Id), []).append(c)
    else:
        for v in _views(doc):
            if v.ViewTemplateId != DB.ElementId.InvalidElementId:
                out.setdefault(_iv(v.ViewTemplateId), []).append(v)
    return out


# ---------------------------------------------------------------- styles

def list_styles(doc, kind):
    users = _users(doc, kind)
    items = []
    if kind == "dim":
        for dt in _of_classes(doc, (DB.DimensionType, DB.SpotDimensionType)):
            try:
                sub = str(dt.StyleType)
            except Exception:
                sub = u""
            if not _name(dt):
                continue
            items.append(_it(dt.Id, _name(dt), sub, sub, users, False))
    elif kind == "text":
        for tt in DB.FilteredElementCollector(doc).OfClass(DB.TextNoteType):
            p = tt.get_Parameter(DB.BuiltInParameter.TEXT_SIZE)
            size = u"{:g} mm".format(round(p.AsDouble() * 304.8, 2)) if p else u""
            font = tt.get_Parameter(DB.BuiltInParameter.TEXT_FONT)
            info = u"{} · {}".format(size, font.AsString() if font else u"")
            items.append(_it(tt.Id, _name(tt), u"", info, users, False))
    elif kind == "line":
        cat = DB.Category.GetCategory(doc, DB.BuiltInCategory.OST_Lines)
        for sub in cat.SubCategories:
            gs = sub.GetGraphicsStyle(DB.GraphicsStyleType.Projection)
            if gs is None:
                continue
            weight = sub.GetLineWeight(DB.GraphicsStyleType.Projection)
            pat = doc.GetElement(sub.GetLinePatternId(DB.GraphicsStyleType.Projection))
            info = u"Nét {} · {}".format(weight if weight is not None else u"-", _name(pat) if pat else u"Solid")
            item = _it(gs.Id, sub.Name, u"", info, users, _iv(sub.Id) < 0)
            item["delete_id"] = _iv(sub.Id)
            items.append(item)
    else:
        for v in DB.FilteredElementCollector(doc).OfClass(DB.View):
            if v.IsTemplate:
                items.append(_it(v.Id, _name(v), str(v.ViewType), str(v.ViewType), users, False))
    items.sort(key=lambda it: (it["builtin"], it["name"].lower()))
    return items


def _it(eid, name, sub, info, users, builtin):
    i = _iv(eid)
    return {"id": i, "name": name, "sub": sub, "info": info, "usage": len(users.get(i, [])),
            "builtin": builtin, "delete_id": i}


# ---------------------------------------------------------------- merge

def _apply(doc, kind, el, target_id, target_style):
    if kind in ("dim", "text"):
        el.ChangeTypeId(target_id)
        return True
    if kind == "line":
        if target_id not in [i for i in el.GetLineStyleIds()]:
            return False
        el.LineStyle = target_style
        return True
    if not el.IsValidViewTemplate(target_id):
        return False
    el.ViewTemplateId = target_id
    return True


def merge(doc, kind, items, source_ids, target_id, purge):
    sources, mismatched, err = core.plan_merge(items, source_ids, target_id, kind)
    if err:
        raise ValueError(err)
    stats = {"moved": 0, "skipped_group": 0, "skipped_owned": 0, "skipped_invalid": 0,
             "skipped_mismatch": len(mismatched), "failed": 0, "purged": 0, "purge": purge, "not_purged": []}
    target_eid = DB.ElementId(target_id)
    target_style = doc.GetElement(target_eid)
    t = DB.Transaction(doc, u"Pykhang · Hợp nhất kiểu")
    t.Start()
    try:
        users = _users(doc, kind)
        for src in sources:
            for el in users.get(src["id"], []):
                why = _blocked(doc, el)
                if why:
                    stats["skipped_" + why] += 1
                    continue
                try:
                    if _apply(doc, kind, el, target_eid, target_style):
                        stats["moved"] += 1
                    else:
                        stats["skipped_invalid"] += 1
                except Exception:
                    stats["failed"] += 1
        if purge:
            doc.Regenerate()
            _purge(doc, kind, sources, stats)
        if t.Commit() != DB.TransactionStatus.Committed:
            raise RuntimeError(u"Revit huỷ giao dịch - mô hình không thay đổi.")
    except Exception:
        if t.HasStarted() and not t.HasEnded():
            t.RollBack()
        raise
    return stats


def _purge(doc, kind, sources, stats):
    users = _users(doc, kind)
    watched = set(_iv(el.Id) for els in users.values() for el in els)
    for src in sources:
        if src["builtin"]:
            stats["not_purged"].append(u"{}: kiểu hệ thống của Revit (chỉ chuyển đối tượng)".format(src["name"]))
            continue
        left = len(users.get(src["id"], []))
        if left:
            stats["not_purged"].append(u"{}: còn {} đối tượng dùng (Group / Workshared / lỗi)".format(src["name"], left))
            continue
        del_id = DB.ElementId(src["delete_id"])
        if kind != "line":
            try:
                if not DB.DocumentValidation.CanDeleteElement(doc, del_id):
                    stats["not_purged"].append(u"{}: Revit không cho xoá".format(src["name"]))
                    continue
            except Exception:
                pass
        st = DB.SubTransaction(doc)
        st.Start()
        try:
            deleted = doc.Delete(del_id)
            if any(_iv(i) in watched for i in deleted):
                st.RollBack()
                stats["not_purged"].append(u"{}: xoá sẽ kéo theo đối tượng - đã huỷ xoá".format(src["name"]))
            else:
                st.Commit()
                stats["purged"] += 1
        except Exception as ex:
            if st.HasStarted() and not st.HasEnded():
                st.RollBack()
            stats["not_purged"].append(u"{}: {}".format(src["name"], ex))
