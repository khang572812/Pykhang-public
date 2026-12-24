# -*- coding: utf-8 -*-
"""Soát liền: đọc mô hình Revit và giao khối thật. Chỉ đọc, không Transaction.

Tọa độ đưa sang soat_lien_core là mm theo hệ nội bộ của file chủ; khối Solid giữ nguyên feet.
"""
import time
from itertools import product

from Autodesk.Revit.Exceptions import ApplicationException
from pyrevit import DB
from System.Collections.Generic import List

import mep_graph
import soat_lien_core as core
from unit_converter import feet_to_mm, mm_to_feet

HOST = u"host"
STUB = 150.0  # mm: ống ngắn hơn mức này coi như một phần của mối nối
BIC = DB.BuiltInCategory
STRUCTURE = (BIC.OST_StructuralFraming, BIC.OST_StructuralColumns)
FLEX = (BIC.OST_FlexDuctCurves, BIC.OST_FlexPipeCurves)
INSULATION = (BIC.OST_PipeInsulations, BIC.OST_DuctInsulations)
FAR = 30000.0  # feet


class ScanError(Exception):
    """Lỗi có câu giải thích cho người dùng."""


class Unsure(Exception):
    """Revit không giao được hai khối."""


def _mm(p):
    return feet_to_mm(p.X), feet_to_mm(p.Y), feet_to_mm(p.Z)


def _vec(p):
    return p.X, p.Y, p.Z


def _xyz(p):
    return DB.XYZ(mm_to_feet(p[0]), mm_to_feet(p[1]), mm_to_feet(p[2]))


def _categories(items):
    return DB.ElementMulticategoryFilter(List[BIC](list(items)))


def corners(low, high, transform):
    return [transform.OfPoint(DB.XYZ(x, y, z)) for x, y, z in product(
        (low.X, high.X), (low.Y, high.Y), (low.Z, high.Z))]


def solids(geometry):
    for item in geometry:
        if isinstance(item, DB.GeometryInstance):
            for solid in solids(item.GetInstanceGeometry()):
                yield solid
        elif isinstance(item, DB.Solid) and item.Volume > 1e-9:
            yield item


def _box(points):
    pts = [_mm(p) for p in points]
    return tuple(min(p[i] for p in pts) for i in range(3)), tuple(max(p[i] for p in pts) for i in range(3))


def _solid_box(solid):
    box = solid.GetBoundingBox()
    return _box(corners(box.Min, box.Max, box.Transform))


# ---------------------------------------------------------------- nguồn kết cấu
def structure_sources(doc, saved):
    """Danh sách nguồn kết cấu: dict(uid, name, count, loaded, on, new, doc, transform)."""
    result = []

    def count(source):
        return DB.FilteredElementCollector(source).WherePasses(_categories(STRUCTURE)) \
            .WhereElementIsNotElementType().GetElementCount()

    n = count(doc)
    if n:
        result.append(dict(uid=HOST, name=u"Trong file này", count=n, loaded=True, doc=doc, transform=None))
    for link in DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance):
        linked = link.GetLinkDocument()
        n = count(linked) if linked is not None else 0
        if n or (linked is None and saved.get(link.UniqueId)):
            result.append(dict(uid=link.UniqueId, name=link.Name.split(u" : ")[0], count=n, loaded=linked is not None,
                               doc=linked, transform=link.GetTotalTransform() if linked is not None else None))
    for s in result:
        s["new"] = s["uid"] not in saved
        s["on"] = bool(saved.get(s["uid"], True))
    return result


# ---------------------------------------------------------------- phạm vi
class Region(object):
    """Hộp soát (feet) và khung crop theo hướng của view."""

    def __init__(self, low, high, right, up, text, crop=None):
        self.low, self.high, self.right, self.up, self.text, self.crop = low, high, right, up, text, crop
        self.frame = crop  # khung vẽ ban đầu; None là vừa hết các tuyến

    def outline(self, transform=None):
        if transform is None:
            return DB.Outline(self.low, self.high)
        pts = corners(self.low, self.high, transform.Inverse)
        outline = DB.Outline(pts[0], pts[0])
        for p in pts[1:]:
            outline.AddPoint(p)
        return outline

    def holds_point(self, p):
        return feet_to_mm(self.low.Z) <= p[2] <= feet_to_mm(self.high.Z) and self.holds((p, p))

    def holds(self, box):
        if self.crop is None:
            return True
        pts = [core.to_view(p, self.right, self.up) for p in core.box_corners(*box)]
        x0, y0, x1, y1 = self.crop
        return (min(p[0] for p in pts) < x1 and max(p[0] for p in pts) > x0 and
                min(p[1] for p in pts) < y1 and max(p[1] for p in pts) > y0)


def frame(points):
    return (min(p[0] for p in points), min(p[1] for p in points),
            max(p[0] for p in points), max(p[1] for p in points))


def _axes(view):
    return _vec(view.RightDirection), _vec(view.UpDirection)


def is_plan(view):
    return isinstance(view, DB.ViewPlan) and not view.IsTemplate and view.GenLevel is not None


def view_region(doc, view):
    if not is_plan(view):
        raise ScanError(u"Hãy mở một mặt bằng rồi bấm lại.")
    level = view.GenLevel
    levels = [feet_to_mm(x.ProjectElevation) for x in DB.FilteredElementCollector(doc).OfClass(DB.Level)]
    base = feet_to_mm(level.ProjectElevation)
    top = core.top_level(base, levels)
    z0, z1 = mm_to_feet(base), mm_to_feet(top)
    right, up = _axes(view)
    crop, low, high = None, (-FAR, -FAR), (FAR, FAR)
    if view.CropBoxActive:
        box = view.CropBox
        pts = corners(box.Min, box.Max, box.Transform)
        low, high = (min(p.X for p in pts), min(p.Y for p in pts)), (max(p.X for p in pts), max(p.Y for p in pts))
        flat = [core.to_view(_mm(p), right, up) for p in pts]
        crop = frame(flat)
    text = u"{} · từ {} lên {:.2f} m{}".format(
        view.Name, level.Name, (top - base) / 1000.0, u"" if crop else u" · crop đang tắt, soát cả tầng")
    return Region(DB.XYZ(low[0], low[1], z0), DB.XYZ(high[0], high[1], z1), right, up, text, crop)


def subject_region(view, boxes):
    right, up = _axes(view) if isinstance(view, DB.ViewPlan) else ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0))
    pad = 200.0  # đủ cho bảo ôn của phần chọn và của vật bên cạnh
    flat = [core.to_view(p, right, up) for b in boxes for p in core.box_corners(*b)]
    low = _xyz([min(b[0][i] for b in boxes) - pad for i in range(3)])
    high = _xyz([max(b[1][i] for b in boxes) + pad for i in range(3)])
    region = Region(low, high, right, up, u"{} phần tử đang chọn".format(len(boxes)))
    region.frame = frame(flat)
    return region


# ---------------------------------------------------------------- một phần tử MEP
class Model(object):
    """Bộ nhớ tạm của một lượt soát."""

    def __init__(self, doc):
        self.doc = doc
        self.elements, self.kinds, self.boxes, self.bars = {}, {}, {}, {}
        self.insulation, self.supports = {}, set()
        self._solids, self._near = {}, {}
        self._neighbors = mep_graph.neighbors_fn(doc)
        self.options = DB.Options()
        self.options.DetailLevel = DB.ViewDetailLevel.Fine
        self.options.ComputeReferences = False

    # -- đọc
    def read_insulation(self, outline):
        for e in (DB.FilteredElementCollector(self.doc).WherePasses(_categories(INSULATION))
                  .WhereElementIsNotElementType().WherePasses(DB.BoundingBoxIntersectsFilter(outline))):
            self.insulation.setdefault(e.HostElementId.Value, []).append(e)

    def add(self, e):
        key = e.Id.Value
        if key in self.elements:
            return True
        kind = hard_kind(e)
        if kind is not None and is_support(e):
            self.supports.add(key)
            return False
        option = e.DesignOption
        if kind is None or (option is not None and not option.IsPrimary):
            return False
        bar = self._bar(e)
        if bar is not None:
            box = core.bar_box(bar)
        else:
            raw = e.get_BoundingBox(None)
            if raw is None:
                return False
            box = _box(corners(raw.Min, raw.Max, raw.Transform))
            for wrap in self.insulation.get(key, ()):
                pad = feet_to_mm(wrap.Thickness)
                box = tuple(v - pad for v in box[0]), tuple(v + pad for v in box[1])
        self.elements[key], self.kinds[key], self.boxes[key] = e, kind, box
        if bar is not None:
            self.bars[key] = bar
        return True

    def remove(self, key):
        for table in (self.elements, self.kinds, self.boxes, self.bars):
            table.pop(key, None)

    def _bar(self, e):
        """Khối đặc của đoạn thẳng tròn/chữ nhật kể cả bảo ôn; None nếu phải dùng hình gốc."""
        curve = getattr(e.Location, "Curve", None) if isinstance(e, DB.MEPCurve) else None
        if not isinstance(curve, DB.Line):
            return None
        a, b = _mm(curve.GetEndPoint(0)), _mm(curve.GetEndPoint(1))
        if sum((a[i] - b[i]) ** 2 for i in range(3)) < 1.0:
            return None
        wrap = sum(feet_to_mm(i.Thickness) for i in self.insulation.get(e.Id.Value, ()))
        for bip in (DB.BuiltInParameter.RBS_PIPE_OUTER_DIAMETER, DB.BuiltInParameter.RBS_CONDUIT_OUTER_DIAM_PARAM,
                    DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM):
            param = e.get_Parameter(bip)
            if param is not None and param.HasValue and param.AsDouble() > 0:
                return core.round_bar(a, b, feet_to_mm(param.AsDouble()) / 2.0 + wrap)
        for c in e.ConnectorManager.Connectors:
            if c.ConnectorType == DB.ConnectorType.End and c.Shape == DB.ConnectorProfileType.Rectangular:
                return core.rect_bar(a, b, _vec(c.CoordinateSystem.BasisX), feet_to_mm(c.Width) / 2.0 + wrap,
                                     feet_to_mm(c.Height) / 2.0 + wrap)
        return None

    # -- khối
    def solids(self, key):
        if key not in self._solids:
            bar = self.bars.get(key)
            if bar is not None:
                found = [bar_solid(bar)]
            else:
                found = []
                for e in [self.elements[key]] + self.insulation.get(key, []):
                    geometry = e.get_Geometry(self.options)
                    if geometry is not None:
                        found += [s for s in solids(geometry) if not self._is_clearance(s)]
            self._solids[key] = [(s, _solid_box(s)) for s in found]
        return self._solids[key]

    def _is_clearance(self, solid):
        style = self.doc.GetElement(solid.GraphicsStyleId)
        return isinstance(style, DB.GraphicsStyle) and core.is_clearance_style(style.GraphicsStyleCategory.Name)

    # -- nối
    def near(self, key):
        if key not in self._near:
            try:
                self._near[key] = set(self._neighbors(key))
            except ApplicationException:
                self._near[key] = set()
        return self._near[key]

    def joint_boxes(self, a, b):
        """Hộp của co/tê chung hoặc mẩu ống ngắn chung. Ống chính hay thiết bị chung không miễn: hộp quá lớn."""
        result = []
        for key in self.near(a) & self.near(b):
            e = self.doc.GetElement(DB.ElementId(key))
            if e is None or e.Category is None or e.Category.Id.Value == int(BIC.OST_MechanicalEquipment):
                continue
            curve = getattr(e.Location, "Curve", None)
            if curve is not None and feet_to_mm(curve.Length) > STUB:
                continue
            raw = e.get_BoundingBox(None)
            if raw is not None:
                result.append(_box(corners(raw.Min, raw.Max, raw.Transform)))
        return result

    def label(self, key):
        e = self.elements[key]
        param = e.get_Parameter(DB.BuiltInParameter.RBS_CALCULATED_SIZE)
        size = param.AsString() if param is not None else None
        return u"{} {}".format(core.KIND_TEXT[self.kinds[key]], size) if size else core.KIND_TEXT[self.kinds[key]]


_KINDS = dict((int(getattr(BIC, name)), kind) for name, kind in core.HARD.items())


def is_support(e):
    return isinstance(e, DB.FamilyInstance) and core.is_support_name(e.Symbol.Family.Name)


def hard_kind(e):
    kind = _KINDS.get(int(e.Category.Id.Value)) if e.Category is not None else None
    if kind == "pipe":
        param = e.get_Parameter(DB.BuiltInParameter.RBS_SYSTEM_CLASSIFICATION_PARAM)
        if param is not None and u"fire" in (param.AsString() or u"").lower():
            return "fire"
    return kind


def bar_solid(s):
    start = [s["c"][i] - s["u"][i] * s["half"] for i in range(3)]
    direction = DB.XYZ(*s["u"])
    v, w = DB.XYZ(*s["v"]), DB.XYZ(*s["w"])
    loop = DB.CurveLoop()
    if s["r"] is not None:
        origin, r = _xyz(start), mm_to_feet(s["r"])
        for a0, a1 in ((0.0, 3.141592653589793), (3.141592653589793, 6.283185307179586)):
            loop.Append(DB.Arc.Create(origin, r, a0, a1, v, w))
    else:
        pts = [_xyz([start[i] + s["v"][i] * x * s["hv"] + s["w"][i] * y * s["hw"] for i in range(3)])
               for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        for i in range(4):
            loop.Append(DB.Line.CreateBound(pts[i], pts[(i + 1) % 4]))
    return DB.GeometryCreationUtilities.CreateExtrusionGeometry(
        List[DB.CurveLoop]([loop]), direction, mm_to_feet(2 * s["half"]))


# ---------------------------------------------------------------- giao khối
def _boolean(a, b):
    return DB.BooleanOperationsUtils.ExecuteBooleanOperation(a, b, DB.BooleanOperationsType.Intersect)


def _intersect(a, b):
    try:
        return _boolean(a, b)
    except ApplicationException:
        pass
    # Mặt trùng khít hay làm Revit báo lỗi: xê dịch 0,2 mm rồi thử lại.
    nudge = DB.Transform.CreateTranslation(_xyz((0.2, 0.17, 0.13)))
    try:
        return _boolean(a, DB.SolidUtils.CreateTransformed(b, nudge))
    except ApplicationException:
        raise Unsure()


def _points(solid):
    return [_mm(p) for face in solid.Faces for p in face.Triangulate().Vertices]


def _deep(part):
    """Phần giao dày hơn mức cho phép. Bề dày trung bình 2V/S loại nhanh, chỉ đo kỹ khi nó sát mức."""
    mean = feet_to_mm(2.0 * part.Volume / part.SurfaceArea)
    if mean <= core.TOLERANCE / 2.0 or mean > core.TOLERANCE:
        return mean > core.TOLERANCE
    normals = [_vec(f.FaceNormal) for f in part.Faces if isinstance(f, DB.PlanarFace)]
    return not normals or core.thickness(_points(part), normals) > core.TOLERANCE


def hit(solids_a, solids_b, joints=(), measured=False):
    """Phần giao lớn nhất ngoài mối nối: (điểm giữa mm, chiều cao mm) hoặc None.

    measured: độ chồng của hai đoạn thẳng đã được đo là trên mức cho phép.
    """
    best, failed = None, False
    for a, box_a in solids_a:
        for b, box_b in solids_b:
            if not core.boxes_touch(box_a, box_b):
                continue
            try:
                part = _intersect(a, b)
            except Unsure:
                failed = True
                continue
            if part is None or part.Volume < 1e-9 or part.SurfaceArea <= 0:
                continue
            if not measured and not _deep(part):
                continue
            for piece in DB.SolidUtils.SplitVolumes(part):
                if best is not None and piece.Volume <= best[0]:
                    continue
                point = _mm(piece.ComputeCentroid())
                if not core.at_joint(point, joints):
                    best = piece.Volume, point, core.thickness(_points(piece), [(0, 0, 1)])
    if best is None:
        if failed:
            raise Unsure()
        return None
    return best[1:]


# ---------------------------------------------------------------- kết cấu
def _footprint(shapes, right, up):
    """Mặt dưới của khối, trải theo hướng view."""
    polygons = []
    for solid in shapes:
        for face in solid.Faces:
            if isinstance(face, DB.PlanarFace) and face.FaceNormal.Z < -0.5:
                for loop in face.GetEdgesAsCurveLoops():
                    points = []
                    for curve in loop:
                        points += [core.to_view(_mm(p), right, up) for p in list(curve.Tessellate())[:-1]]
                    polygons.append(points)
    return polygons


def read_structure(region, sources, options):
    """{khóa: dict(id, boxes, solids, outline)} của dầm và cột trong vùng."""
    result = {}
    for source in sources:
        if not (source["on"] and source["loaded"]):
            continue
        transform = source["transform"]
        for e in (DB.FilteredElementCollector(source["doc"]).WherePasses(_categories(STRUCTURE))
                  .WhereElementIsNotElementType()
                  .WherePasses(DB.BoundingBoxIntersectsFilter(region.outline(transform)))):
            if e.DesignOption is not None and not e.DesignOption.IsPrimary:
                continue
            geometry = e.get_Geometry(options)
            shapes = list(solids(geometry)) if geometry is not None else []
            if transform is not None:
                shapes = [DB.SolidUtils.CreateTransformed(s, transform) for s in shapes]
            if not shapes:
                continue
            boxed = [(s, _solid_box(s)) for s in shapes]
            box = (tuple(min(b[0][i] for _s, b in boxed) for i in range(3)),
                   tuple(max(b[1][i] for _s, b in boxed) for i in range(3)))
            if region.holds(box):
                result[source["uid"], e.Id.Value] = dict(id=e.Id.Value, box=box, solids=boxed,
                                                         outline=_footprint(shapes, region.right, region.up))
    return result


# ---------------------------------------------------------------- soát
def count_in(doc, region):
    return (DB.FilteredElementCollector(doc).WherePasses(_categories([getattr(BIC, n) for n in core.HARD]))
            .WhereElementIsNotElementType().WherePasses(DB.BoundingBoxIntersectsFilter(region.outline()))
            .GetElementCount())


def closed_worksets(doc):
    if not doc.IsWorkshared:
        return []
    return [w.Name for w in DB.FilteredWorksetCollector(doc).OfKind(DB.WorksetKind.UserWorkset) if not w.IsOpen]


def selected_hard(doc, ids):
    elements = [doc.GetElement(i) for i in ids]
    return [e for e in elements if e is not None and hard_kind(e) is not None and not is_support(e)]


def subject_of(doc, elements):
    """Phần tử đang chọn và phần tử nối trực tiếp (co, tê bị kéo theo khi dời)."""
    neighbors, keys = mep_graph.neighbors_fn(doc), set()
    for e in elements:
        keys.add(e.Id.Value)
        try:
            keys.update(neighbors(e.Id.Value))
        except ApplicationException:
            pass
    found = [doc.GetElement(DB.ElementId(k)) for k in keys]
    return [e for e in found if e is not None and hard_kind(e) is not None and not is_support(e)]


def scan(doc, view, sources, chosen=None, axes=None):
    """chosen: danh sách phần tử MEP cần soát; None là cả mặt bằng. axes: hướng vẽ giữ theo lượt trước."""
    start = time.time()
    subject = None
    if chosen is None:
        region = view_region(doc, view)
    else:
        chosen = subject_of(doc, chosen)
        boxes = [_box(corners(b.Min, b.Max, b.Transform)) for b in (e.get_BoundingBox(None) for e in chosen)
                 if b is not None]
        if not boxes:
            raise ScanError(u"Phần đang chọn không có ống, ống gió, máng hay phụ kiện nào để soát.")
        region = subject_region(view, boxes)
        subject = set(e.Id.Value for e in chosen)
    if axes is not None:
        region.right, region.up = axes

    model, outline = Model(doc), region.outline()
    model.read_insulation(outline)
    for e in (DB.FilteredElementCollector(doc).WherePasses(_categories([getattr(BIC, n) for n in core.HARD]))
              .WhereElementIsNotElementType().WherePasses(DB.BoundingBoxIntersectsFilter(outline))):
        if model.add(e) and not region.holds(model.boxes[e.Id.Value]):
            model.remove(e.Id.Value)
    structure = read_structure(region, sources, model.options)

    clashes, unsure = [], []

    def record(kind, ids, found, beam, beam_id, text):
        point, height = found
        clashes.append({"k": kind, "ids": ids, "beam": beam_id, "pt": point,
                        "xy": core.to_view(point, region.right, region.up), "height": height,
                        "key": core.pair_key(*(ids + ([u"{}:{}".format(*beam)] if beam else []))), "text": text})

    def revit_filter(ids):
        """Không giao được khối thì hỏi bộ lọc có sẵn của Revit. Nó chỉ chắc khi trả lời là có chạm."""
        a, b = [doc.GetElement(DB.ElementId(i)) for i in ids]
        try:
            if not DB.ElementIntersectsElementFilter(a).PassesFilter(b):
                return None
        except ApplicationException:
            return None
        (low_a, high_a), (low_b, high_b) = model.boxes[ids[0]], model.boxes[ids[1]]
        low = [max(p, q) for p, q in zip(low_a, low_b)]
        high = [min(p, q) for p, q in zip(high_a, high_b)]
        return tuple((p + q) / 2.0 for p, q in zip(low, high)), high[2] - low[2]

    def test(get_solids, ids, joints=(), measured=False):
        try:
            found = hit(*get_solids(), joints=joints, measured=measured)
        except (Unsure, ApplicationException):
            found = revit_filter(ids) if len(ids) == 2 else None
            if found is None:
                unsure.append(ids)
                return None
        # Soát cả mặt bằng: tuyến dài có thể va nhau ở ngoài crop hoặc ở tầng khác.
        return found if found and (subject is not None or region.holds_point(found[0])) else None

    beam_boxes = dict((k, s["box"]) for k, s in structure.items())
    for key, beam in core.cross_pairs(model.boxes, beam_boxes, subject):
        found = test(lambda: (model.solids(key), structure[beam]["solids"]), [key])
        if found:
            record("beam", [key], found, beam, structure[beam]["id"], u"{} đâm dầm/cột".format(model.label(key)))
    for a, b in core.candidate_pairs(model.boxes, subject):
        both = a in model.bars and b in model.bars
        if both and not core.may_clash(model.bars[a], model.bars[b]):
            continue
        if b in model.near(a) or a in model.near(b):
            continue
        found = test(lambda: (model.solids(a), model.solids(b)), [a, b], model.joint_boxes(a, b), both)
        if found:
            record("mep", [a, b], found, None, None, u"{} vướng {}".format(model.label(a), model.label(b)))

    missing = [u"link {} chưa tải".format(s["name"]) for s in sources if s["on"] and not s["loaded"]]
    closed = closed_worksets(doc)
    for s in sources:
        if s["on"] and s["loaded"] and s["uid"] != HOST:
            closed += closed_worksets(s["doc"])
    if closed:
        missing.append(u"{} workset đang đóng".format(len(closed)))
    flex = (DB.FilteredElementCollector(doc).WherePasses(_categories(FLEX)).WhereElementIsNotElementType()
            .WherePasses(DB.BoundingBoxIntersectsFilter(outline)).GetElementCount())
    shapes = {}
    for key, box in model.boxes.items():
        poly = (core.bar_outline(model.bars[key], region.right, region.up) if key in model.bars else
                core.hull([core.to_view(p, region.right, region.up) for p in core.box_corners(*box)]))
        shapes[key] = (model.kinds[key], poly)
    return dict(clashes=clashes, unsure=unsure, missing=missing, flex=flex, supports=len(model.supports), shapes=shapes,
                beams=dict((k, s["outline"]) for k, s in structure.items()),
                structure=sum(1 for s in sources if s["on"] and s["loaded"]),
                used=set(s["uid"] for s in sources if s["on"]),
                subject=subject, axes=(region.right, region.up), text=region.text, frame=region.frame, seconds=time.time() - start)


def focus(uidoc, ids, point):
    """Chọn phần tử và phóng view đang mở tới điểm va chạm (không có điểm thì chỉ chọn)."""
    doc = uidoc.Document
    uidoc.Selection.SetElementIds(List[DB.ElementId](
        [i for i in (DB.ElementId(k) for k in ids) if doc.GetElement(i) is not None]))
    if point is None:
        return
    center, pad = _xyz(point), mm_to_feet(1500)
    for ui_view in uidoc.GetOpenUIViews():
        if ui_view.ViewId == uidoc.ActiveView.Id:
            right, up = uidoc.ActiveView.RightDirection, uidoc.ActiveView.UpDirection
            offset = (right + up).Multiply(pad)
            ui_view.ZoomAndCenterRectangle(center - offset, center + offset)
