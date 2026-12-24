# -*- coding: utf-8 -*-
"""Đồ thị kết nối MEP trong Revit (IronPython 2.7): láng giềng và gỡ mối nối cũ.

Thuật toán thuần nằm ở ``branch_walk``.
"""
from Autodesk.Revit import DB

import branch_walk
import conn_utils


def _logical():
    return int(DB.ConnectorType.Logical)


def _id(eid):
    if hasattr(eid, "Id"):
        eid = eid.Id
    return int(eid.Value)


def neighbors_fn(doc):
    """neighbors(id) -> id phần tử MEP nối vật lý (kể cả Tap trên thân ống)."""
    logical = _logical()
    physical = int(DB.ConnectorType.Physical)

    def _is_physical(c):
        # IsConnected/AllRefs chỉ hợp lệ với connector PhysicalConn (End/Curve);
        # Reference/Logical (thiết bị, sprinkler...) gọi vào là Revit ném lỗi.
        ct = int(c.ConnectorType)
        return bool(ct & physical) and not (ct & logical)

    def neighbors(eid):
        el = doc.GetElement(DB.ElementId(eid))
        out = []
        for c in conn_utils.get_connectors(el, ends_only=False):
            if not _is_physical(c) or not c.IsConnected:
                continue
            for ref in c.AllRefs:
                if not _is_physical(ref):
                    continue
                owner = ref.Owner
                if isinstance(owner, (DB.MEPCurve, DB.FamilyInstance)):
                    oid = _id(owner)
                    if oid != eid:
                        out.append(oid)
        return out
    return neighbors


def body_tap_ids(curve_elem):
    """Id phụ kiện Tap gắn trên THÂN ống (connector kiểu Curve), không gồm phần tử ở hai đầu ống."""
    own = _id(curve_elem)
    out = []
    for c in conn_utils.get_connectors(curve_elem, ends_only=False):
        if c.ConnectorType != DB.ConnectorType.Curve or not c.IsConnected:
            continue
        for ref in c.AllRefs:
            if ref.ConnectorType not in (DB.ConnectorType.End, DB.ConnectorType.Physical):
                continue
            owner = ref.Owner
            if isinstance(owner, DB.FamilyInstance):
                oid = _id(owner)
                if oid != own and oid not in out:
                    out.append(oid)
    return out


def _passable_fn(doc):
    """Được gỡ khi thay kiểu nối: co/côn/măng xông (phụ kiện 2 đầu) và đoạn ống/ống gió thẳng."""
    fitting_cats = (int(DB.BuiltInCategory.OST_PipeFitting), int(DB.BuiltInCategory.OST_DuctFitting),
                    int(DB.BuiltInCategory.OST_CableTrayFitting))

    def passable(eid):
        el = doc.GetElement(DB.ElementId(eid))
        if el is None or el.Pinned:
            return False
        if isinstance(el, DB.MEPCurve):
            return isinstance(el.Location, DB.LocationCurve) and isinstance(el.Location.Curve, DB.Line)
        cat = el.Category
        if not isinstance(el, DB.FamilyInstance) or cat is None or int(cat.Id.Value) not in fitting_cats:
            return False
        return len(conn_utils.get_connectors(el)) == 2
    return passable


def joint_chain(doc, a, b):
    """Id phần tử trung gian đang nối a với b ([] = nối thẳng), None nếu không có mối nối 2 đầu."""
    return branch_walk.find_joint_chain(_id(a), _id(b), neighbors_fn(doc), _passable_fn(doc))


def release_joint(doc, a, b, chain=None):
    """Gỡ mối nối cũ giữa a và b (trong Transaction) để nối lại kiểu khác.

    Xoá phụ kiện/đoạn ống trung gian; nếu nối thẳng thì ngắt kết nối. Trả số phần tử đã xoá,
    0 nếu a, b không nối với nhau (không làm gì).
    """
    if chain is None:
        chain = joint_chain(doc, a, b)
    if chain is None:
        return 0
    if chain:
        for eid in chain:
            doc.Delete(DB.ElementId(eid))
    else:
        ids = set([_id(b)])
        for c in conn_utils.get_connectors(a):
            for ref in list(c.AllRefs):
                if _id(ref.Owner) in ids:
                    c.DisconnectFrom(ref)
    doc.Regenerate()
    return len(chain)
