# -*- coding: utf-8 -*-
"""Dim MEP: ghi kích thước vị trí tuyến (ngang qua các tuyến) hoặc dọc tuyến.

Mốc lấy từ phần tử thật nên số đo tự đổi khi dời ống. Revit có thể nhận một mốc rồi trả số đo sai,
nên mọi chuỗi đều được đo lại và so với khoảng cách tính từ hình học (``mep_dim_core.values_match``).
"""
from __future__ import unicode_literals

import os

from pyrevit import DB, UI, forms, revit
from Autodesk.Revit.DB.Electrical import CableTray, Conduit
from Autodesk.Revit.DB.Mechanical import Duct
from Autodesk.Revit.DB.Plumbing import Pipe
from Autodesk.Revit.Exceptions import OperationCanceledException
from System.Collections.Generic import List

import conn_utils
import manage_actions
import mep_dim_core as core
import pk_styles
import settings_manager

TITLE = "Dim MEP"
KEY = "mep_dim"
DEFAULTS = {"mode": "across", "edge": True, "link": False, "type_name": ""}
FT = 304.8
RUNS = (Pipe, Duct, CableTray, Conduit)
VIEW_TYPES = (DB.ViewType.FloorPlan, DB.ViewType.CeilingPlan, DB.ViewType.EngineeringPlan,
              DB.ViewType.Section, DB.ViewType.Elevation, DB.ViewType.Detail)
PLANS = VIEW_TYPES[:3]


def _mm(point):
    return (point.X * FT, point.Y * FT, point.Z * FT)


def _vec(v):
    return (v.X, v.Y, v.Z)


def _xyz(v):
    return DB.XYZ(v[0], v[1], v[2])


def _id(element):
    return conn_utils.get_id_val(element.Id)


def view_error(view):
    if view is None or view.IsTemplate or view.ViewType not in VIEW_TYPES:
        return "Mở mặt bằng, mặt cắt hoặc mặt đứng rồi chạy lại. View 3D, sheet và view template không ghi dim được."
    return None


# ------------------------------------------------------------ mốc từ hình học
def _planar_faces(items, transform, out):
    for item in items:
        if isinstance(item, DB.GeometryInstance):
            # Mặt của GetInstanceGeometry cho số đo sai; mặt của symbol thì đúng (đã thử tê, măng xông, co).
            _planar_faces(item.GetSymbolGeometry(), transform.Multiply(item.Transform), out)
        elif isinstance(item, DB.Solid):
            for face in item.Faces:
                if isinstance(face, DB.PlanarFace) and face.Reference is not None:
                    out.append((_mm(transform.OfPoint(face.Origin)), _vec(transform.OfVector(face.FaceNormal)),
                                face.Reference))


def faces_along(element, axis):
    """[(vị trí mm trên axis, Reference)] của các mặt phẳng vuông góc axis."""
    options = DB.Options()
    options.ComputeReferences = True
    options.IncludeNonVisibleObjects = True
    options.DetailLevel = DB.ViewDetailLevel.Fine
    found = []
    geometry = element.get_Geometry(options)
    if geometry is not None:
        _planar_faces(geometry, DB.Transform.Identity, found)
    return [(core.dot(origin, axis), ref) for origin, normal, ref in found
            if abs(core.dot(normal, axis)) >= 1 - 1e-4]


def _curve_dir(element):
    line = element.Location.Curve
    return _vec((line.GetEndPoint(1) - line.GetEndPoint(0)).Normalize())


def _curve_mid(element):
    return _mm(element.Location.Curve.Evaluate(0.5, True))


def run_marks(element, axis, edge):
    """Tim tuyến, hoặc hai mép với ống gió / máng cáp có mặt bên phẳng."""
    if edge and isinstance(element, (Duct, CableTray)):
        faces = faces_along(element, axis)
        if len(faces) > 1:
            ends = (min(f[0] for f in faces), max(f[0] for f in faces))
            if ends[1] - ends[0] > core.SAME_MM:
                return [(t, [ref for pos, ref in faces if abs(pos - t) <= 0.1]) for t in ends]
    return [(core.dot(_curve_mid(element), axis), [DB.Reference(element)])]


# ------------------------------------------------------------ mốc chuẩn (trục, tường, tuyến)
def _link_refs(doc, reference, link):
    """Revit từ chối Reference trục/tim của link ở dạng gốc nên thêm dạng viết lại; dạng sai bị loại khi đo."""
    raw = reference.CreateLinkReference(link)
    refs = [raw]
    for other in core.link_reference_forms(raw.ConvertToStableRepresentation(doc)):
        try:
            refs.append(DB.Reference.ParseFromStableRepresentation(doc, other))
        except Exception:
            pass
    return refs


class Base(object):
    """Mốc đã chọn, trong model hoặc trong file link."""

    def __init__(self, doc, picked):
        self.doc, self.link = doc, None
        self.element = doc.GetElement(picked.ElementId)
        self.transform = DB.Transform.Identity
        if isinstance(self.element, DB.RevitLinkInstance):
            self.link = self.element
            self.transform = self.link.GetTotalTransform()
            linked = self.link.GetLinkDocument()
            self.element = linked.GetElement(picked.LinkedElementId) if linked else None
        if self.element is None:
            raise ValueError("Không đọc được mốc trong file link. Kiểm tra link đã được nạp chưa.")
        self.is_run = isinstance(self.element, RUNS)
        curve = self.element.Curve if isinstance(self.element, DB.Grid) else self.element.Location.Curve
        if not isinstance(curve, DB.Line):
            raise ValueError("Mốc là trục hoặc tường cong, lệnh chỉ nhận trục và tường thẳng.")
        self.direction = _vec(self.transform.OfVector(curve.Direction))
        self.origin = _mm(self.transform.OfPoint(curve.GetEndPoint(0)))

    def axis(self, view_dir):
        """Hướng đo; None khi mốc là tuyến đâm thẳng vào view (lúc đó xét theo chỗ đặt dim)."""
        if self.is_run:
            return core.axis_across(self.direction, view_dir)
        normal = core.unit(core.cross(self.direction, (0.0, 0.0, 1.0)))
        axis = core.axis_along(normal, view_dir) if normal else None
        if axis is None:
            raise ValueError("Mốc này không đo được trên view đang mở. Chọn trục hoặc tường vuông góc hướng đo.")
        return axis

    def _refs(self, reference):
        return _link_refs(self.doc, reference, self.link) if self.link else [reference]

    def marks(self, axis, near, edge):
        """near: vị trí trung bình của các tuyến; tường lấy mặt gần phía đó."""
        if self.is_run and not self.link:
            return run_marks(self.element, axis, edge)
        if not isinstance(self.element, DB.Wall):
            return [(core.dot(self.origin, axis), self._refs(DB.Reference(self.element)))]
        faces = []
        for side in (DB.ShellLayerType.Exterior, DB.ShellLayerType.Interior):
            for ref in DB.HostObjectUtils.GetSideFaces(self.element, side):
                face = self.element.GetGeometryObjectFromReference(ref)
                if isinstance(face, DB.PlanarFace):
                    faces.append((core.dot(_mm(self.transform.OfPoint(face.Origin)), axis), ref))
        if not faces:
            raise ValueError("Tường này không có mặt phẳng để lấy mốc.")
        pos, ref = min(faces, key=lambda f: abs(f[0] - near))
        return [(pos, self._refs(ref))]


# ------------------------------------------------------------ đọc tuyến qua connector
class Network(object):
    """ports_of(id) cho mep_dim_core, đọc connector một lần cho mỗi phần tử."""

    def __init__(self, doc):
        self.doc = doc
        self._cache = {}

    def element(self, eid):
        return self.doc.GetElement(DB.ElementId(eid))

    def is_curve(self, eid):
        return isinstance(self.element(eid), RUNS)

    @staticmethod
    def _connectors(element):
        logical, physical = int(DB.ConnectorType.Logical), int(DB.ConnectorType.Physical)
        found = [c for c in conn_utils.get_connectors(element, ends_only=False)
                 if int(c.ConnectorType) & physical and not int(c.ConnectorType) & logical]
        return sorted(found, key=lambda c: c.Id)

    def ports(self, eid):
        if eid not in self._cache:
            self._cache[eid] = [self._port(eid, c) for c in self._connectors(self.element(eid))]
        return self._cache[eid]

    def _port(self, eid, connector):
        peer = None
        if connector.IsConnected:
            for other in connector.AllRefs:
                owner = other.Owner
                if not isinstance(owner, RUNS + (DB.FamilyInstance,)) or _id(owner) == eid:
                    continue
                ids = [c.Id for c in self._connectors(owner)]
                if other.Id in ids:
                    peer = (_id(owner), ids.index(other.Id))
                    break
        return core.Port(_mm(connector.Origin), _vec(connector.CoordinateSystem.BasisZ), peer,
                         connector.ConnectorType == DB.ConnectorType.Curve)


def along_marks(doc, seed, view_dir):
    """(axis, mốc) của tuyến chứa phần tử seed: mọi mối nối và tim các nhánh."""
    net = Network(doc)
    direction, _, joints, branches = core.walk_run(_id(seed), net.ports)
    if direction is None:
        raise ValueError("Bấm vào đoạn thẳng của tuyến, không bấm vào co hoặc thiết bị.")
    axis = core.axis_along(direction, view_dir)
    if axis is None:
        raise ValueError("Tuyến nghiêng {:.1f}° so với mặt phẳng view. Mở mặt cắt dọc tuyến rồi chạy lại."
                         .format(core.tilt_deg(direction, view_dir)))
    faces = {}
    marks = []
    for point, ids in joints:
        t = core.dot(point, axis)
        refs = []
        for eid in sorted(ids, key=lambda i: not net.is_curve(i)):
            if eid not in faces:
                faces[eid] = faces_along(net.element(eid), axis)
            refs += [ref for pos, ref in faces[eid] if abs(pos - t) <= core.SAME_MM]
        marks.append((t, refs))
    for _, port in branches:
        curve = core.branch_curve(port, net.ports, net.is_curve)
        element = net.element(curve) if curve is not None else None
        if element is not None and core.split_runs([(0, _curve_dir(element))], axis)[0]:
            marks.append((core.dot(_curve_mid(element), axis), [DB.Reference(element)]))
        else:
            marks.append((core.dot(port.pos, axis), []))
    return axis, marks


# ------------------------------------------------------------ vẽ và đo lại
def _values(dimension):
    if dimension.NumberOfSegments:
        return [s.Value * FT if s.Value is not None else None for s in dimension.Segments]
    return [dimension.Value * FT if dimension.Value is not None else None]


def draw(doc, view, marks, axis, place, dim_type):
    """Tạo một chuỗi dim. Trả (số mốc ghi được, số mốc cần ghi)."""
    marks = core.merge_marks(marks)
    usable = [m for m in marks if m[1]]
    if len(usable) < 2:
        raise ValueError("Không đủ hai mốc để ghi kích thước.")
    direction = _xyz(axis)
    at = core.dot(_mm(place), axis)

    def create(chosen):
        refs = DB.ReferenceArray()
        for _, ref in chosen:
            refs.Append(ref)
        first, last = [place + direction.Multiply((pos - at) / FT) for pos in (chosen[0][0], chosen[-1][0])]
        dimension = doc.Create.NewDimension(view, DB.Line.CreateBound(first, last), refs, dim_type)
        doc.Regenerate()
        return dimension

    positions = {}
    for pos, refs in usable:
        for ref in refs:
            positions[ref] = pos

    def trial(chosen, keep):
        """Số đo của một chuỗi thử; giữ lại khi keep(values) đúng."""
        sub = DB.SubTransaction(doc)
        sub.Start()
        try:
            dimension = create(chosen)
            values = _values(dimension)
            if keep(values):
                sub.Commit()
                return dimension, values
        except Exception:
            values = None
        sub.RollBack()
        return None, values

    def measure(a, b):
        pair = sorted([(positions[a], a), (positions[b], b)], key=lambda p: p[0])
        values = trial(pair, lambda v: False)[1]
        return abs(values[0]) if values and values[0] is not None else None

    def action():
        chosen = [(pos, refs[0]) for pos, refs in usable]
        dimension = trial(chosen, lambda v: core.values_match([c[0] for c in chosen], v))[0]
        if dimension is None:
            chosen = core.resolve(usable, measure)
            if len(chosen) < 2:
                raise ValueError("Revit không nhận các mốc này nên không tạo dim.")
            dimension = trial(chosen, lambda v: core.values_match([c[0] for c in chosen], v))[0]
            if dimension is None:
                raise ValueError("Revit đo sai với các mốc này nên không tạo dim.")
        return dimension.Id, [c[0] for c in chosen]

    def verify(result):
        dimension = doc.GetElement(result[0])
        if dimension is None or not core.values_match(result[1], _values(dimension)):
            raise ValueError("Số đo sau khi tạo không khớp khoảng cách thật. Đã hoàn tác.")

    result = manage_actions.atomic(doc, TITLE, action, verify)
    return len(result[1]), len(marks)


def across(doc, view, runs, base, place, edge, dim_type):
    """Dim vị trí tuyến. Trả (số mốc được, số mốc cần, số tuyến bị bỏ vì lệch hướng)."""
    view_dir = _vec(view.ViewDirection)
    runs = [r for r in runs if base.link or _id(r) != _id(base.element)]
    axis = base.axis(view_dir)
    if axis is None:   # mốc là ống đứng trên mặt bằng: đo ngang các tuyến nằm trong view
        axis = next((a for a in [core.axis_across(_curve_dir(r), view_dir) for r in runs] if a), None)
    if axis is None:
        axis = core.axis_from_place([_curve_mid(r) for r in runs] + [base.origin], _mm(place),
                                    _vec(view.RightDirection), _vec(view.UpDirection))
    keep, drop = core.split_runs([(r, _curve_dir(r)) for r in runs], axis)
    if not keep:
        raise ValueError("Không có tuyến nào song song với mốc đã chọn.")
    marks = []
    for run in keep:
        marks += run_marks(run, axis, edge)
    near = sum(m[0] for m in marks) / len(marks)
    marks += base.marks(axis, near, edge)
    done, want = draw(doc, view, marks, axis, place, dim_type)
    return done, want, len(drop)


# ------------------------------------------------------------ giao diện và vòng chọn
class _Filter(UI.Selection.ISelectionFilter):
    def __init__(self, test, reference_test=None):
        self.test, self.reference_test = test, reference_test

    def AllowElement(self, element):
        return self.test(element)

    def AllowReference(self, reference, position):
        return self.reference_test(reference) if self.reference_test else False


def _is_base(element):
    return isinstance(element, (DB.Grid, DB.Wall) + RUNS)


def _pick_base(uidoc, linked):
    doc = uidoc.Document
    prompt = "Chọn mốc: trục, tường hoặc tuyến{} - ESC để thoát".format(" trong file link" if linked else "")
    if not linked:
        return uidoc.Selection.PickObject(UI.Selection.ObjectType.Element, _Filter(_is_base), prompt)

    def allowed(reference):
        link = doc.GetElement(reference.ElementId)
        source = link.GetLinkDocument() if isinstance(link, DB.RevitLinkInstance) else None
        return source is not None and _is_base(source.GetElement(reference.LinkedElementId))
    flt = _Filter(lambda e: isinstance(e, DB.RevitLinkInstance), allowed)
    return uidoc.Selection.PickObject(UI.Selection.ObjectType.LinkedElement, flt, prompt)


def _pick_place(uidoc, view):
    """Điểm đặt dim. Mặt cắt cần mặt phẳng làm việc: đặt tạm rồi hoàn tác, không để lại gì trong model."""
    prompt = "Bấm chỗ đặt đường dim - ESC để thoát"
    if view.ViewType in PLANS:
        return uidoc.Selection.PickPoint(prompt)
    doc = uidoc.Document
    group = DB.TransactionGroup(doc, TITLE)
    group.Start()
    try:
        transaction = DB.Transaction(doc, TITLE)
        transaction.Start()
        view.SketchPlane = DB.SketchPlane.Create(
            doc, DB.Plane.CreateByNormalAndOrigin(view.ViewDirection, view.Origin))
        transaction.Commit()
        return uidoc.Selection.PickPoint(prompt)
    finally:
        group.RollBack()


def dimension_types(doc):
    names = {}
    for item in DB.FilteredElementCollector(doc).OfClass(DB.DimensionType):
        name = DB.Element.Name.GetValue(item)
        if item.StyleType == DB.DimensionStyleType.Linear and name and name != item.FamilyName:
            names[name] = item
    return names


def default_type_name(doc, names):
    """Kiểu dim thẳng Revit đang dùng, để lần đầu mở lệnh không rơi vào tên xếp đầu bảng chữ cái."""
    current = doc.GetElement(doc.GetDefaultElementTypeId(DB.ElementTypeGroup.LinearDimensionType))
    name = DB.Element.Name.GetValue(current) if current is not None else None
    return name if name in names else sorted(names)[0]


class OptionsWindow(forms.WPFWindow):
    def __init__(self, names, values):
        forms.WPFWindow.__init__(self, os.path.join(os.path.dirname(__file__), "MepDimWindow.xaml"))
        pk_styles.apply(self)
        self.values = None
        for name in names:
            self.cb_type.Items.Add(name)
        saved = values.get("type_name")
        self.cb_type.SelectedIndex = names.index(saved)
        self.rb_along.IsChecked = values.get("mode") == "along"
        self.rb_across.IsChecked = values.get("mode") != "along"
        self.rb_edge.IsChecked = bool(values.get("edge"))
        self.rb_center.IsChecked = not values.get("edge")
        self.cb_link.IsChecked = bool(values.get("link"))

    def drag_header(self, sender, event):
        self.DragMove()

    def cancel_click(self, sender, event):
        self.Close()

    def run_click(self, sender, event):
        self.values = {"mode": "along" if self.rb_along.IsChecked else "across",
                       "edge": bool(self.rb_edge.IsChecked), "link": bool(self.cb_link.IsChecked),
                       "type_name": str(self.cb_type.SelectedItem)}
        self.Close()


def _message(done, want, dropped=0):
    notes = []
    if done < want:
        notes.append("Ghi được {}/{} mốc. Revit không cho lấy mốc ở các vị trí còn lại.".format(done, want))
    if dropped:
        notes.append("Bỏ {} tuyến không song song với mốc.".format(dropped))
    return "\n".join(notes)


def _one_across(uidoc, view, values, dim_type):
    doc = uidoc.Document
    refs = uidoc.Selection.PickObjects(
        UI.Selection.ObjectType.Element, _Filter(lambda e: isinstance(e, RUNS)),
        "Chọn các tuyến cần dim rồi bấm Finish - ESC để thoát")
    runs = [doc.GetElement(r.ElementId) for r in refs]
    if not runs:
        return None
    uidoc.Selection.SetElementIds(List[DB.ElementId]([r.Id for r in runs]))
    base = Base(doc, _pick_base(uidoc, values["link"]))
    base.axis(_vec(view.ViewDirection))
    place = _pick_place(uidoc, view)
    return _message(*across(doc, view, runs, base, place, values["edge"], dim_type))


def _one_along(uidoc, view, values, dim_type):
    doc = uidoc.Document
    ref = uidoc.Selection.PickObject(UI.Selection.ObjectType.Element, conn_utils.MepSelectionFilter(),
                                     "Bấm một phần tử trên đoạn thẳng của tuyến - ESC để thoát")
    axis, marks = along_marks(doc, doc.GetElement(ref.ElementId), _vec(view.ViewDirection))
    return _message(*draw(doc, view, marks, axis, _pick_place(uidoc, view), dim_type))


def run():
    doc, uidoc = revit.doc, revit.uidoc
    view = doc.ActiveView
    error = view_error(view)
    if error:
        forms.alert(error, title=TITLE)
        return
    types = dimension_types(doc)
    if not types:
        forms.alert("Model chưa có kiểu dim thẳng (Linear Dimension) nào.", title=TITLE)
        return
    saved = dict(settings_manager.load_settings(KEY, DEFAULTS))
    if saved.get("type_name") not in types:
        saved["type_name"] = default_type_name(doc, types)
    window = OptionsWindow(sorted(types), saved)
    window.ShowDialog()
    if window.values is None:
        return
    values = window.values
    settings_manager.save_settings(KEY, values)
    one = _one_along if values["mode"] == "along" else _one_across
    while True:
        try:
            note = one(uidoc, view, values, types[values["type_name"]])
        except OperationCanceledException:
            return
        except (ValueError, RuntimeError) as exc:
            note = str(exc)
        if note is None:   # bấm Finish mà không chọn tuyến nào
            return
        if note:
            forms.alert(note, title=TITLE)
