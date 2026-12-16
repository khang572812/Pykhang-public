# -*- coding: utf-8 -*-
"""Trim: join two ducts or two pipes at their intersection (IronPython 2.7).

Geometry decisions live in ``trim_geometry``; this module applies them in one
atomic Undo step (``manage_actions.atomic``) per picked pair.
"""
from Autodesk.Revit import DB, UI
from Autodesk.Revit.DB.Mechanical import Duct, MechanicalUtils
from Autodesk.Revit.DB.Plumbing import Pipe, PlumbingUtils
from Autodesk.Revit.Exceptions import OperationCanceledException

import conn_utils
import branch_walk
import mep_graph
import pick_loop
import pick_review_ui
import trim_geometry
from manage_actions import atomic

TITLE = u"Trim"
CONN_TOL = 1.0 / 304.8  # 1 mm
ALIGN_TOL = 30.0 / 304.8  # axes closer than this are aligned automatically
BRANCH_LIMIT = 200
MOVE_OPTIONS = [('a', u"Dời ống thứ nhất cùng cả nhánh nối với nó"),
                ('b', u"Dời ống thứ hai cùng cả nhánh nối với nó")]


class _CurveFilter(UI.Selection.ISelectionFilter):
    def __init__(self, cls=None):
        self.cls = cls

    def AllowElement(self, elem):
        if self.cls is not None:
            return isinstance(elem, self.cls)
        return isinstance(elem, (Duct, Pipe))

    def AllowReference(self, reference, position):
        return False


def _pt(xyz):
    return (xyz.X, xyz.Y, xyz.Z)


def _xyz(p):
    return DB.XYZ(p[0], p[1], p[2])


def _line(elem):
    curve = elem.Location.Curve
    if not isinstance(curve, DB.Line):
        raise trim_geometry.TrimError(u"Chỉ hỗ trợ ống thẳng.")
    return curve


def _size(elem):
    """Largest cross-section dimension (feet)."""
    for conn in conn_utils.get_connectors(elem):
        if conn.Shape == DB.ConnectorProfileType.Round:
            return conn.Radius * 2.0
        return max(conn.Width, conn.Height)
    raise trim_geometry.TrimError(u"Không đọc được kích thước ống {}.".format(elem.Id.Value))


def _end_connector(elem, point):
    conns = conn_utils.get_connectors(elem)
    best = min(conns, key=lambda c: c.Origin.DistanceTo(point)) if conns else None
    if best is None or best.Origin.DistanceTo(point) > CONN_TOL:
        raise RuntimeError(u"Không tìm thấy đầu nối của ống {} tại giao điểm.".format(elem.Id.Value))
    return best


def _check_movable(elem, entry, released=()):
    """Đầu ống cần cắt/kéo phải hở, trừ khi chỉ nối vào mối nối cũ sẽ được gỡ (released)."""
    if entry['action'] != 'trim':
        return
    curve = _line(elem)
    moved = curve.GetEndPoint(entry['moved'])
    conn = _end_connector(elem, moved)
    logical = int(DB.ConnectorType.Logical)
    if conn.IsConnected and any(r.Owner.Id.Value not in released for r in conn.AllRefs
                                if r.Owner.Id != elem.Id and not int(r.ConnectorType) & logical):
        raise trim_geometry.TrimError(
            u"Đầu ống {} cần cắt/kéo đang nối với phần tử khác. Hãy ngắt nối trước.".format(elem.Id.Value))


def _is_free(elem, released=()):
    """True when no connector of ``elem`` is joined to an element outside ``released``."""
    logical = int(DB.ConnectorType.Logical)
    for conn in conn_utils.get_connectors(elem):
        if conn.IsConnected and any(r.Owner.Id.Value not in released for r in conn.AllRefs
                                    if r.Owner.Id != elem.Id and not int(r.ConnectorType) & logical):
            return False
    return True


def _break(doc, elem, point):
    system_bip = (DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM if isinstance(elem, Duct)
                  else DB.BuiltInParameter.RBS_PIPING_SYSTEM_TYPE_PARAM)
    system_id = elem.get_Parameter(system_bip).AsElementId()
    utils = MechanicalUtils if isinstance(elem, Duct) else PlumbingUtils
    new_id = utils.BreakCurve(doc, elem.Id, point)
    if new_id is None or new_id == DB.ElementId.InvalidElementId:
        raise RuntimeError(u"Revit từ chối cắt ống {}.".format(elem.Id.Value))
    new_elem = doc.GetElement(new_id)
    # BreakCurve may leave the new piece without System Type until commit.
    param = new_elem.get_Parameter(system_bip)
    if param is not None and not param.IsReadOnly and param.AsElementId() != system_id \
            and system_id != DB.ElementId.InvalidElementId:
        param.Set(system_id)
    doc.Regenerate()
    return new_elem


def _apply(doc, elem, entry, point):
    """Trim or split ``elem`` at ``point``; return its open connectors there."""
    if entry['action'] == 'split':
        other = _break(doc, elem, point)
        return [_end_connector(elem, point), _end_connector(other, point)]
    curve = _line(elem)
    keep = curve.GetEndPoint(entry['keep'])
    new = DB.Line.CreateBound(keep, point) if entry['keep'] == 0 else DB.Line.CreateBound(point, keep)
    elem.Location.Curve = new
    doc.Regenerate()
    return [_end_connector(elem, point)]


def _join(doc, conns_a, conns_b):
    if len(conns_a) == 2 and len(conns_b) == 1:
        return doc.Create.NewTeeFitting(conns_a[0], conns_a[1], conns_b[0])
    if len(conns_b) == 2 and len(conns_a) == 1:
        return doc.Create.NewTeeFitting(conns_b[0], conns_b[1], conns_a[0])
    return doc.Create.NewElbowFitting(conns_a[0], conns_b[0])


def _fitting_kind(conns_a, conns_b):
    return u"tê" if len(conns_a) + len(conns_b) == 3 else u"co"


def plan_pair(a, click_a, b, click_b, released=(), move_branch=None):
    """Pure plan for two Revit curves (no model change).

    ``released``: id phụ kiện/ống của mối nối cũ giữa a và b sẽ bị gỡ trước khi nối lại.
    """
    if not isinstance(b, type(a)):
        raise trim_geometry.TrimError(u"Hai đối tượng phải cùng loại (ống gió với ống gió, ống nước với ống nước).")
    if a.Id == b.Id:
        raise trim_geometry.TrimError(u"Hãy chọn hai ống khác nhau.")
    for e in (a, b):
        if e.Pinned:
            raise trim_geometry.TrimError(u"Ống {} đang bị ghim (Pin).".format(e.Id.Value))
    la, lb = _line(a), _line(b)
    plan = trim_geometry.plan_trim(
        _pt(la.GetEndPoint(0)), _pt(la.GetEndPoint(1)),
        _pt(lb.GetEndPoint(0)), _pt(lb.GetEndPoint(1)),
        _size(a), _size(b),
        _pt(click_a) if click_a is not None else None,
        _pt(click_b) if click_b is not None else None,
        align_tol=ALIGN_TOL,
        movable=((move_branch == 'a', move_branch == 'b') if move_branch
                 else (_is_free(a, released), _is_free(b, released))))
    _check_movable(a, plan['a'], released)
    _check_movable(b, plan['b'], released)
    return plan


def _branch_ids(doc, elem, other, released):
    """Ids of ``elem`` and everything joined to it, not reaching ``other``."""
    blocked = [other.Id.Value] + [i for i in released if i not in (elem.Id.Value, other.Id.Value)]
    status, ids = branch_walk.collect_branch(elem.Id.Value, mep_graph.neighbors_fn(doc),
                                             blocked_ids=blocked, limit=BRANCH_LIMIT)
    if status == branch_walk.LOOP:
        raise trim_geometry.TrimError(u"Nhánh của ống {} nối vòng về ống kia, không dời riêng được.".format(elem.Id.Value))
    if status == branch_walk.TOO_BIG:
        raise trim_geometry.TrimError(u"Nhánh của ống {} có hơn {} phần tử, không tự dời.".format(elem.Id.Value, BRANCH_LIMIT))
    for eid in ids:
        if doc.GetElement(DB.ElementId(eid)).Pinned:
            raise trim_geometry.TrimError(u"Phần tử {} trong nhánh đang bị ghim (Pin).".format(eid))
    return ids


def trim_pair(doc, a, click_a, b, click_b, move_branch=None):
    """Join ``a`` and ``b`` in one Undo step. Returns list of new fitting ids.

    Hai ống đang nối sẵn với nhau (qua co/côn/đoạn ống) thì gỡ mối nối cũ rồi nối lại.
    Trục lệch nhau tới 30 mm: dời nguyên ống đang hở (ưu tiên ống thứ hai) cho trục gặp nhau.
    """
    chain = mep_graph.joint_chain(doc, a, b)
    released = set(chain or ()) | (set([a.Id.Value, b.Id.Value]) if chain is not None else set())
    plan = plan_pair(a, click_a, b, click_b, released, move_branch)
    if move_branch and plan['align'] is not None:
        mover, other = (a, b) if plan['align'][0] == 'a' else (b, a)
        branch = _branch_ids(doc, mover, other, released)
    else:
        branch = None

    def action():
        fittings = []
        if chain is not None:
            mep_graph.release_joint(doc, a, b, chain)
        if plan['align'] is not None:
            which, shift = plan['align']
            if branch:
                from System.Collections.Generic import List
                DB.ElementTransformUtils.MoveElements(
                    doc, List[DB.ElementId]([DB.ElementId(i) for i in branch]), _xyz(shift))
            else:
                DB.ElementTransformUtils.MoveElement(doc, (a if which == 'a' else b).Id, _xyz(shift))
            doc.Regenerate()
        riser = plan['riser']
        if riser is None:
            point = _xyz(plan['a']['point'])
            ca = _apply(doc, a, plan['a'], point)
            cb = _apply(doc, b, plan['b'], point)
            fittings.append(_join(doc, ca, cb))
        else:
            pa, pb = _xyz(riser[0]), _xyz(riser[1])
            riser_id = DB.ElementTransformUtils.CopyElement(doc, a.Id, DB.XYZ.Zero)[0]
            riser_elem = doc.GetElement(riser_id)
            riser_elem.Location.Curve = DB.Line.CreateBound(pa, pb)
            doc.Regenerate()
            ca = _apply(doc, a, plan['a'], pa)
            cb = _apply(doc, b, plan['b'], pb)
            fittings.append(_join(doc, ca, [_end_connector(riser_elem, pa)]))
            fittings.append(_join(doc, cb, [_end_connector(riser_elem, pb)]))
        if any(f is None for f in fittings):
            raise RuntimeError(u"Revit không tạo được phụ kiện nối.")
        return [f.Id for f in fittings]

    def verify(ids):
        for fid in ids:
            fit = doc.GetElement(fid)
            if fit is None or not fit.IsValidObject:
                raise RuntimeError(u"Phụ kiện nối bị Revit xóa khi hoàn tất giao dịch.")
            for conn in fit.MEPModel.ConnectorManager.Connectors:
                if not conn.IsConnected:
                    raise RuntimeError(u"Phụ kiện {} còn đầu chưa nối.".format(fid.Value))

    return atomic(doc, TITLE, action, verify)


def _pick(uidoc, prompt, cls=None):
    ref = uidoc.Selection.PickObject(UI.Selection.ObjectType.Element, _CurveFilter(cls), prompt)
    return uidoc.Document.GetElement(ref.ElementId), ref.GlobalPoint


def run(uidoc):
    from pyrevit import forms
    doc = uidoc.Document
    counts = pick_loop.Counts()

    def pick_pair():
        tally = counts.text()
        a, click_a = _pick(uidoc, u"Trim [{}]: chọn ống thứ nhất (click phía cần giữ) — ESC để kết thúc".format(tally))
        b, click_b = _pick(uidoc, u"Trim [{}]: chọn ống thứ hai cùng loại (click phía cần giữ)".format(tally), type(a))
        return (a, click_a, b, click_b)

    def handle(pair):
        try:
            trim_pair(doc, *pair)
        except trim_geometry.AlignBlocked as ex:
            raise pick_loop.Defer(u"ống {} – {}: lệch trục {:.0f} mm, cả hai ống đang nối".format(
                pair[0].Id.Value, pair[2].Id.Value, ex.gap * 304.8), MOVE_OPTIONS)

    def retry(pair, key):
        trim_pair(doc, *pair, move_branch=key)

    def on_error(pair, ex):
        if isinstance(ex, trim_geometry.TrimError):
            forms.alert(u"{}".format(ex), title=TITLE)
        else:
            forms.alert(u"Không nối được, đã hoàn tác.\n{}".format(ex), title=TITLE)

    pick_loop.run_with_review(
        pick_pair, handle, OperationCanceledException,
        review=lambda queue: pick_review_ui.review(queue, TITLE), retry=retry,
        on_error=on_error, counts=counts)
    pick_review_ui.summary(counts, TITLE)
