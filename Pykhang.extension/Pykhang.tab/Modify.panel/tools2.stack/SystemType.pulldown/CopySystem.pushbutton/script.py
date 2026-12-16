# -*- coding: utf-8 -*-
"""Copy System: lay System Type tu 1 phan tu nguon, gan cho nhieu phan tu dich."""
from pyrevit import revit, forms, script
from Autodesk.Revit.DB import (BuiltInParameter, Transaction, ElementId,
                               Domain, FamilyInstance)
from Autodesk.Revit.DB.Plumbing import Pipe, FlexPipe, PipingSystemType
from Autodesk.Revit.DB.Mechanical import Duct, FlexDuct, MechanicalSystemType
from Autodesk.Revit.UI.Selection import ISelectionFilter, ObjectType
from Autodesk.Revit.Exceptions import OperationCanceledException

doc = revit.doc
uidoc = revit.uidoc
SYS_PARAM = BuiltInParameter.RBS_PIPING_SYSTEM_TYPE_PARAM
DUCT_PARAM = BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM


def connectors(el):
    try:
        if isinstance(el, FamilyInstance):
            mep = el.MEPModel
            return list(mep.ConnectorManager.Connectors) if mep and mep.ConnectorManager else []
        return list(el.ConnectorManager.Connectors)
    except Exception:
        return []


def domains(el):
    if isinstance(el, (Pipe, FlexPipe)):
        return set(["pipe"])
    if isinstance(el, (Duct, FlexDuct)):
        return set(["duct"])
    res = set()
    for c in connectors(el):
        try:
            if c.Domain == Domain.DomainPiping:
                res.add("pipe")
            elif c.Domain == Domain.DomainHvac:
                res.add("duct")
        except Exception:
            pass
    return res


def system_type_of(el):
    """Tra ve (kind, type_id) cua phan tu nguon."""
    for kind, bip in (("pipe", SYS_PARAM), ("duct", DUCT_PARAM)):
        p = el.get_Parameter(bip)
        if p and p.AsElementId() != ElementId.InvalidElementId:
            return kind, p.AsElementId()
    for c in connectors(el):
        try:
            ms = c.MEPSystem
            if ms:
                t = doc.GetElement(ms.GetTypeId())
                if isinstance(t, PipingSystemType):
                    return "pipe", t.Id
                if isinstance(t, MechanicalSystemType):
                    return "duct", t.Id
        except Exception:
            pass
    return None, None


class MepFilter(ISelectionFilter):
    def AllowElement(self, el):
        return bool(domains(el))

    def AllowReference(self, ref, pt):
        return False


def shape_of(el):
    try:
        return str(doc.GetElement(el.GetTypeId()).Shape)
    except Exception:
        return None


def main():
    try:
        ref = uidoc.Selection.PickObject(ObjectType.Element, MepFilter(),
                                         u"Chọn phần tử NGUỒN để lấy System Type + Duct/Pipe Type")
    except OperationCanceledException:
        return
    src = doc.GetElement(ref)
    kind, type_id = system_type_of(src)
    if not type_id:
        forms.alert(u"Phần tử nguồn chưa có System Type.", exitscript=True)
    st = doc.GetElement(type_id)
    np = st.get_Parameter(BuiltInParameter.SYMBOL_NAME_PARAM) or         st.get_Parameter(BuiltInParameter.ALL_MODEL_TYPE_NAME)
    type_name = np.AsString() if np else str(type_id)
    bip = SYS_PARAM if kind == "pipe" else DUCT_PARAM
    curve_type_id = src.GetTypeId() if isinstance(src, (Pipe, FlexPipe, Duct, FlexDuct)) else None
    src_shape = shape_of(src) if isinstance(src, (Duct, FlexDuct)) else None

    try:
        refs = [uidoc.Selection.PickObject(ObjectType.Element, MepFilter(),
                                           u"Chọn phần tử ĐÍCH để gán '%s'" % type_name)]
    except OperationCanceledException:
        return

    changed, skipped, reasons = 0, 0, []
    t = Transaction(doc, "Pykhang - Copy System & Type")
    t.Start()
    try:
        for r in refs:
            el = doc.GetElement(r)
            if el.Id == src.Id:
                continue
            if kind not in domains(el):
                skipped += 1
                reasons.append(u"%s: khác loại (Pipe/Duct)" % el.Id)
                continue
            did = False
            # 1) System Type
            p = el.get_Parameter(bip)
            if p is None or p.IsReadOnly:
                reasons.append(u"%s: không gán được System Type (fitting/thiết bị lấy theo ống nối)" % el.Id)
            elif p.AsElementId() != type_id:
                try:
                    p.Set(type_id)
                    did = True
                except Exception as ex:
                    reasons.append(u"%s: System Type - %s" % (el.Id, ex))
            # 2) Duct Type / Pipe Type (chi khi cung class, cung hinh dang)
            if curve_type_id is not None and el.GetTypeId() != curve_type_id:
                if type(el) is not type(src):
                    reasons.append(u"%s: khác loại ống (%s ≠ %s), không đổi Type" % (el.Id, type(el).__name__, type(src).__name__))
                elif src_shape is not None and shape_of(el) != src_shape:
                    reasons.append(u"%s: khác hình dạng ống gió (%s ≠ %s), không đổi Duct Type" % (el.Id, shape_of(el), src_shape))
                else:
                    try:
                        el.ChangeTypeId(curve_type_id)
                        did = True
                    except Exception as ex:
                        reasons.append(u"%s: Type - %s" % (el.Id, ex))
            if did:
                changed += 1
            elif reasons and reasons[-1].startswith(u"%s:" % el.Id):
                skipped += 1
        t.Commit()
    except Exception:
        t.RollBack()
        raise

    if not reasons:
        return
    msg = u"System Type: %s\nĐã đổi: %d phần tử\nBỏ qua: %d phần tử" % (type_name, changed, skipped)
    if reasons:
        msg += u"\n\n" + u"\n".join(reasons[:15])
    forms.alert(msg, title="Copy System")


main()
