# -*- coding: utf-8 -*-
"""Click a duct -> sprinkler under it + local pipe branch copied from a sample.

The sample is a connected sprinkler; its branch is walked through 2-port elements
(reducer, pipes, elbows) up to an open end or a tee. Each click is one Undo step.
"""
from __future__ import division, unicode_literals

from pyrevit import DB, UI, forms, script
from Autodesk.Revit.DB.Mechanical import Duct
from Autodesk.Revit.DB.Plumbing import Pipe
from Autodesk.Revit.Exceptions import OperationCanceledException

import conn_utils as cu
import settings_manager
import sprinkler_under_duct_rules as rules
from sprinkler_flex_runner import _pipe, _ports, _nearest
from hvac_connection_revit import RecordingFailurePreprocessor, safe_rollback_tx, safe_rollback_tg
from pick_loop import run_until_cancel
from unit_converter import mm_to_feet

TITLE = "Đầu phun dưới ống gió"
KEY = "sprinkler_under_duct"
PHYSICAL = (DB.ConnectorType.End, DB.ConnectorType.Curve, DB.ConnectorType.Physical)


def _t(p):
    return (p.X, p.Y, p.Z)


def _is_sprinkler(elem):
    return (elem is not None and elem.Category is not None
            and cu.get_id_val(elem.Category.Id) == int(DB.BuiltInCategory.OST_Sprinklers))


def _duct_shape(duct):
    try:
        return duct.Width / 2.0, duct.Height
    except Exception:
        return duct.Diameter / 2.0, duct.Diameter


def _duct_frame(duct, point):
    curve = duct.Location.Curve
    half, height = _duct_shape(duct)
    frame = rules.frame_at(_t(curve.GetEndPoint(0)), _t(curve.GetEndPoint(1)), _t(point), height)
    return frame, half


def _duct_above(doc, point):
    best = None
    for duct in DB.FilteredElementCollector(doc).OfClass(Duct):
        bb = duct.get_BoundingBox(None)
        if (bb is None or not (bb.Min.X <= point.X <= bb.Max.X and bb.Min.Y <= point.Y <= bb.Max.Y)
                or bb.Min.Z < point.Z):
            continue
        try:
            frame, half = _duct_frame(duct, point)
        except ValueError:
            continue
        s, t, h = rules.to_local(frame, _t(point))
        if abs(t) <= half and h < 0 and (best is None or h > best[0]):
            best = (h, duct)
    if best is None:
        raise ValueError("Không tìm thấy ống gió nằm ngay trên đầu phun mẫu.")
    return best[1]


def _peer(port, owner_id):
    for ref in port.AllRefs:
        if (ref.Owner.Id != owner_id and ref.ConnectorType in PHYSICAL
                and ref.Domain == DB.Domain.DomainPiping and port.IsConnectedTo(ref)):
            return ref
    return None


def learn(doc, sample):
    """Template dict from a connected sample sprinkler."""
    ports = [c for c in _ports(sample) if c.IsConnected]
    if not ports:
        raise ValueError("Đầu phun mẫu chưa nối ống: cần một nhánh mẫu đã nối.")
    port, prev = ports[0], sample
    route, pipes = [_t(port.Origin)], []
    for _ in range(100):
        ref = _peer(port, prev.Id)
        if ref is None:
            break
        owner = ref.Owner
        owned = _ports(owner)
        if len(owned) != 2:
            break  # tee/cross on the main: the local branch ends here
        other = owned[0] if owned[1].Origin.DistanceTo(ref.Origin) < 1e-6 else owned[1]
        if isinstance(owner, Pipe):
            pipes.append(owner)
        elif ref.CoordinateSystem.BasisZ.DotProduct(other.CoordinateSystem.BasisZ) > -0.99:
            route.append(_t(owner.Location.Point))  # elbow: a corner of the route
        prev, port = owner, other
    route.append(_t(port.Origin))
    if not pipes:
        raise ValueError("Nhánh mẫu không có đoạn ống nào.")
    duct = _duct_above(doc, ports[0].Origin)
    frame, half = _duct_frame(duct, ports[0].Origin)
    first = pipes[0]
    return {"sample": sample, "origin": ports[0].Origin, "u": frame[1],
            "nodes": rules.learn(frame, half, route, first.ReferenceLevel.ProjectElevation),
            "pipe_type": first.GetTypeId(),
            "system": first.get_Parameter(DB.BuiltInParameter.RBS_PIPING_SYSTEM_TYPE_PARAM).AsElementId(),
            "level": first.ReferenceLevel.Id,
            "diameter": cu.get_diameter(first)}


def _build(doc, tpl, duct, point, level_id):
    frame, half = _duct_frame(duct, point)
    level_z = doc.GetElement(level_id).ProjectElevation
    route = [DB.XYZ(*p) for p in rules.apply(frame, half, tpl["nodes"], rules.click_side(frame, _t(point)), level_z)]
    spr = doc.GetElement(DB.ElementTransformUtils.CopyElement(doc, tpl["sample"].Id, route[0] - tpl["origin"])[0])
    angle = rules.rotation_angle(tpl["u"], frame[1])
    if abs(angle) > 1e-6:
        axis = DB.Line.CreateBound(route[0], route[0] + DB.XYZ.BasisZ)
        DB.ElementTransformUtils.RotateElement(doc, spr.Id, axis, angle)
    doc.Regenerate()
    pipes = [_pipe(doc, tpl["system"], tpl["pipe_type"], level_id, a, b, tpl["diameter"])
             for a, b in zip(route, route[1:])]
    made = [spr] + pipes
    for i in range(1, len(pipes)):
        made.append(doc.Create.NewElbowFitting(_nearest(pipes[i - 1], route[i]), _nearest(pipes[i], route[i])))
    head = _nearest(spr, route[0])
    start = _nearest(pipes[0], route[0])
    if abs(head.Radius - start.Radius) * 2 <= mm_to_feet(0.5):
        start.ConnectTo(head)
    else:
        made.append(doc.Create.NewTransitionFitting(start, head))
    doc.Regenerate()
    return [e.Id for e in made], route[-1]


def _verify(doc, ids, end):
    for eid in ids:
        elem = doc.GetElement(eid)
        if elem is None:
            raise ValueError("Phần tử mới tạo bị Revit xoá.")
        for c in _ports(elem):
            if not c.IsConnected and c.Origin.DistanceTo(end) > mm_to_feet(0.5):
                raise ValueError("Nhánh mới còn đầu nối hở ngoài đầu cuối.")


def place(doc, tpl, duct, point, level_id):
    group = DB.TransactionGroup(doc, "Pykhang: " + TITLE)
    tx = DB.Transaction(doc, TITLE)
    failures = RecordingFailurePreprocessor()
    try:
        group.Start()
        tx.Start()
        options = tx.GetFailureHandlingOptions()
        options.SetFailuresPreprocessor(failures)
        options.SetClearAfterRollback(True)
        tx.SetFailureHandlingOptions(options)
        ids, end = _build(doc, tpl, duct, point, level_id)
        if tx.Commit() != DB.TransactionStatus.Committed:
            raise ValueError("Không Commit được nhánh. {}".format("; ".join(failures.recorded_errors)))
        _verify(doc, ids, end)
        if group.Assimilate() != DB.TransactionStatus.Committed:
            raise ValueError("Không hoàn tất được nhóm Undo.")
        return ids
    except Exception:
        safe_rollback_tx(tx)
        safe_rollback_tg(group)
        raise
    finally:
        tx.Dispose()
        group.Dispose()


class _Filter(UI.Selection.ISelectionFilter):
    def __init__(self, test):
        self.test = test

    def AllowElement(self, elem):
        return self.test(elem)

    def AllowReference(self, reference, point):
        return False


def _doc_key(doc):
    return doc.PathName or doc.Title


def _sample(uidoc, repick):
    doc = uidoc.Document
    if not repick:
        chosen = [e for e in (doc.GetElement(i) for i in uidoc.Selection.GetElementIds()) if _is_sprinkler(e)]
        if len(chosen) == 1:
            return chosen[0]
        uid = settings_manager.load_settings(KEY, {"samples": {}})["samples"].get(_doc_key(doc))
        saved = doc.GetElement(uid) if uid else None
        if _is_sprinkler(saved):
            return saved
    ref = uidoc.Selection.PickObject(UI.Selection.ObjectType.Element, _Filter(_is_sprinkler),
                                     "Chọn đầu phun MẪU (đã nối nhánh dưới ống gió)")
    return doc.GetElement(ref.ElementId)


def run(uidoc, repick=False):
    doc = uidoc.Document
    if doc.IsFamilyDocument or doc.IsReadOnly:
        forms.alert("Mở model dự án có thể chỉnh sửa.", title=TITLE)
        return
    try:
        sample = _sample(uidoc, repick)
        tpl = learn(doc, sample)
    except OperationCanceledException:
        return
    except Exception as exc:
        forms.alert("Không đọc được nhánh mẫu.\n{}".format(exc), title=TITLE)
        return
    saved = settings_manager.load_settings(KEY, {"samples": {}})
    saved["samples"][_doc_key(doc)] = sample.UniqueId
    settings_manager.save_settings(KEY, saved)
    view_level = getattr(uidoc.ActiveView, "GenLevel", None)
    level_id = view_level.Id if view_level is not None else tpl["level"]
    is_duct = lambda e: isinstance(e, Duct)

    def pick():
        ref = uidoc.Selection.PickObject(UI.Selection.ObjectType.Element, _Filter(is_duct),
                                         "Click lên ống gió để đặt đầu phun — ESC kết thúc")
        return doc.GetElement(ref.ElementId), ref.GlobalPoint

    def handle(picked):
        try:
            place(doc, tpl, picked[0], picked[1], level_id)
        except Exception as exc:
            script.get_logger().exception("Sprinkler under duct failed")
            forms.alert("Không tạo được nhánh tại điểm này; đã hoàn tác.\n{}".format(exc), title=TITLE)

    run_until_cancel(pick, handle, OperationCanceledException)
