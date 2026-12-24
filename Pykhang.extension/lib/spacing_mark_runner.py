# -*- coding: utf-8 -*-
"""Set Distance · Đặt theo mốc: bấm mốc, bấm tuyến, gõ số mm, tuyến dời ngay.

Thay cho cách đặt dim, gõ số vào dim rồi xóa dim. Mốc là tuyến khác, line, trục, tường, dầm, cột, kể cả trong
file link. Phần tính khoảng cách nằm ở ``spacing_mark`` (thuần, có test).
"""
from __future__ import unicode_literals

import math
import os
import traceback

from pyrevit import DB, UI, forms, script
from pyrevit.framework import Forms
from Autodesk.Revit.DB.Electrical import CableTray, Conduit
from Autodesk.Revit.DB.Mechanical import Duct
from Autodesk.Revit.DB.Plumbing import Pipe
from Autodesk.Revit.Exceptions import OperationCanceledException
from System.Collections.Generic import List
from System.Windows import SystemParameters

import conn_utils
import manage_actions
import pk_styles
import settings_manager
import spacing_mark as core
from unit_converter import feet_to_mm, mm_to_feet

TITLE = "Đặt theo mốc"
KEY = "spacing_mark"
DEFAULTS = {"mm": 200.0}
RUNS = (Pipe, Duct, CableTray, Conduit)
NOUNS = ((Pipe, "ống"), (Duct, "ống gió"), (CableTray, "máng"), (Conduit, "conduit"))
SOLIDS = dict((int(getattr(DB.BuiltInCategory, key)), noun) for key, noun in (
    ("OST_Walls", "tường"), ("OST_StructuralFraming", "dầm"), ("OST_StructuralColumns", "cột"),
    ("OST_Columns", "cột"), ("OST_Floors", "sàn"), ("OST_Ceilings", "trần"), ("OST_Roofs", "mái"),
    ("OST_StructuralFoundation", "móng")))
SLABS = ("sàn", "trần", "mái", "móng")
POSITION_TOL = mm_to_feet(0.1)
PARALLEL_TOL = 0.0001
UPRIGHT, LEVEL = 0.97, 0.26  # |Z| của hướng coi là đứng, là nằm ngang (lệch tối đa khoảng 15°)
AUTO, EDGE, CENTER = range(3)


# ------------------------------------------------------------ đo một tuyến
def line_info(elem):
    if elem is None:
        raise ValueError("Một tuyến đã bị Revit xóa trong lúc xử lý.")
    loc = elem.Location
    if not isinstance(loc, DB.LocationCurve) or not isinstance(loc.Curve, DB.Line):
        raise ValueError("Phần tử {} không phải tuyến thẳng.".format(elem.Id.Value))
    line = loc.Curve
    start, end = line.GetEndPoint(0), line.GetEndPoint(1)
    delta = end.Subtract(start)
    if delta.GetLength() <= POSITION_TOL:
        raise ValueError("Tuyến {} quá ngắn.".format(elem.Id.Value))
    return {"start": start, "end": end,
            "middle": start.Add(end).Multiply(0.5),
            "direction": delta.Normalize()}


def check_movable(elem):
    # Hỏi Group trước: Revit coi mọi tuyến trong Group là đang Pin.
    if elem.GroupId.Value != DB.ElementId.InvalidElementId.Value:
        raise ValueError("Tuyến {} thuộc Group; không thể dịch riêng.".format(elem.Id.Value))
    if elem.Pinned:
        raise ValueError("Tuyến {} đang Pin; hãy bỏ Pin trước.".format(elem.Id.Value))


def _positive_param(elem, names):
    for name in names:
        bip = getattr(DB.BuiltInParameter, name, None)
        if bip is None:
            continue
        param = elem.get_Parameter(bip)
        if param is not None and param.HasValue:
            value = param.AsDouble()
            if value > 0:
                return value
    return None


def _section_connector(elem):
    for connector in elem.ConnectorManager.Connectors:
        if connector.ConnectorType == DB.ConnectorType.End:
            return connector
    raise ValueError("Không đọc được tiết diện tuyến {}.".format(elem.Id.Value))


def half_size(elem, section_axis, scale, rotation=None):
    """Nửa kích thước thân tuyến chiếu theo phương đo; không gồm bảo ôn.

    rotation: Transform xoay tiết diện khi tuyến được nắn song song tuyến mốc.
    """
    if isinstance(elem, Pipe):
        diameter = _positive_param(elem, ("RBS_PIPE_OUTER_DIAMETER", "RBS_PIPE_DIAMETER_PARAM"))
    elif isinstance(elem, Conduit):
        diameter = _positive_param(elem, ("RBS_CONDUIT_OUTER_DIAM_PARAM", "RBS_CONDUIT_DIAMETER_PARAM"))
    elif isinstance(elem, Duct):
        diameter = _positive_param(elem, ("RBS_CURVE_DIAMETER_PARAM",))
    else:
        diameter = None
    if diameter is not None:
        return diameter / (2.0 * scale)
    if isinstance(elem, (Pipe, Conduit)):
        raise ValueError("Không đọc được đường kính tuyến {}.".format(elem.Id.Value))
    if isinstance(elem, CableTray):
        width = _positive_param(elem, ("RBS_CABLETRAY_WIDTH_PARAM",))
        height = _positive_param(elem, ("RBS_CABLETRAY_HEIGHT_PARAM",))
    else:
        width = _positive_param(elem, ("RBS_CURVE_WIDTH_PARAM",))
        height = _positive_param(elem, ("RBS_CURVE_HEIGHT_PARAM",))
    if width is None or height is None:
        raise ValueError("Không đọc được rộng/cao tuyến {}.".format(elem.Id.Value))

    connector = _section_connector(elem)
    system = connector.CoordinateSystem
    basis_x, basis_y = system.BasisX, system.BasisY
    if rotation is not None:
        basis_x, basis_y = rotation.OfVector(basis_x), rotation.OfVector(basis_y)
    projected_width = width * abs(section_axis.DotProduct(basis_x))
    projected_height = height * abs(section_axis.DotProduct(basis_y))
    if connector.Shape == DB.ConnectorProfileType.Oval:
        span = math.hypot(projected_width, projected_height)
    else:
        span = projected_width + projected_height
    if span <= POSITION_TOL:
        raise ValueError("Không xác định được hướng tiết diện tuyến {}.".format(elem.Id.Value))
    return span / (2.0 * scale)


def _across(direction, axis):
    """(hướng trên tiết diện, hệ số) ứng với phương đo axis, để gọi half_size."""
    side = axis.Subtract(direction.Multiply(axis.DotProduct(direction)))
    scale = side.GetLength()
    return side.Multiply(1.0 / scale), scale


def _by_edge(element):
    """Máng cáp và ống gió chữ nhật đo theo mép; ống, conduit, ống gió tròn theo tim (như Dim MEP)."""
    return isinstance(element, CableTray) or (
        isinstance(element, Duct) and _section_connector(element).Shape == DB.ConnectorProfileType.Rectangular)


def run_name(run):
    noun = next(noun for cls, noun in NOUNS if isinstance(run, cls))
    size = run.get_Parameter(DB.BuiltInParameter.RBS_CALCULATED_SIZE)
    return "{} {}".format(noun, (size.AsString() or "") if size is not None else "").strip()


# ------------------------------------------------------------ mốc
def _noun(element):
    return SOLIDS.get(int(element.Category.Id.Value)) if element.Category is not None else None


def mark_name(element, plan):
    """Tên mốc để hiện ra; None khi phần tử không làm mốc được trên view này."""
    if isinstance(element, RUNS):
        return run_name(element)
    if isinstance(element, DB.Grid):
        return "trục " + element.Name
    if isinstance(element, DB.CurveElement):
        return "line"
    noun = _noun(element)
    # Trên mặt bằng, sàn và trần phủ kín nên bấm đâu cũng trúng: chỉ nhận ở mặt cắt và 3D.
    if noun is None or (plan and noun in SLABS):
        return None
    return "{} {}".format(noun, DB.Element.Name.GetValue(element))


def _resolve(doc, reference):
    """(phần tử, link) của điểm vừa bấm; phần tử None khi link chưa nạp."""
    element = doc.GetElement(reference.ElementId)
    if not isinstance(element, DB.RevitLinkInstance):
        return element, None
    linked = element.GetLinkDocument()
    return (linked.GetElement(reference.LinkedElementId) if linked is not None else None), element


def _flat(v):
    return v.X, v.Y


def _is_riser(direction):
    return abs(direction.Z) > UPRIGHT


def _plane_hit(at, axis, origin, normal):
    """Mặt nằm khi đo đứng, mặt đứng khi đo ngang; None khi mặt không hợp phương đo."""
    if axis.Z > 0.5:
        if abs(normal.Z) < 0.5:
            return None
        drop = ((at.X - origin.X) * normal.X + (at.Y - origin.Y) * normal.Y) / normal.Z
        return origin.Z - drop - at.Z, 0.0
    if abs(normal.Z) > LEVEL:
        return None
    return core.line_hit(_flat(at), _flat(axis), _flat(origin), (-normal.Y, normal.X))


def _faces(geometry):
    for item in geometry or ():
        if isinstance(item, DB.GeometryInstance):
            for face in _faces(item.GetInstanceGeometry()):
                yield face
        elif isinstance(item, DB.Solid):
            for face in item.Faces:
                yield face


class Mark(object):
    """Mốc đã bấm, trong model hoặc trong file link; mọi tọa độ trả về theo model đang mở."""

    def __init__(self, doc, reference, view):
        self.element, link = _resolve(doc, reference)
        if self.element is None:
            raise ValueError("Không đọc được mốc trong file link. Kiểm tra link đã được nạp chưa.")
        self.view, self.plan, self.point = view, isinstance(view, DB.ViewPlan), reference.GlobalPoint
        self.transform = link.GetTotalTransform() if link is not None else DB.Transform.Identity
        self.host_id = self.element.Id.Value if link is None else None
        self.name = mark_name(self.element, self.plan)
        if self.name is None:
            raise ValueError("Phần tử này không làm mốc được.")
        if link is not None:
            self.name += " (link)"
        self.run = isinstance(self.element, RUNS)
        self.noun = _noun(self.element)
        self.solid = self.noun is not None
        self.faces = []
        if self.solid:
            options = DB.Options()
            options.DetailLevel = DB.ViewDetailLevel.Fine
            self.faces = list(_faces(self.element.get_Geometry(options)))

    # ---- hình học theo model đang mở
    def _run_line(self):
        info = line_info(self.element)
        return self.transform.OfPoint(info["start"]), self.transform.OfVector(info["direction"])

    def _curve(self):
        curve = self.element.Curve if isinstance(self.element, DB.Grid) else self.element.GeometryCurve
        return curve.CreateTransformed(self.transform)

    def _face_plane(self, face):
        return self.transform.OfPoint(face.Origin), self.transform.OfVector(face.FaceNormal)

    def _cylinder(self, face):
        """(tâm, bán kính) của mặt trụ đứng: tường cong, dầm cong, cột tròn."""
        if isinstance(face, DB.CylindricalFace) and _is_riser(face.Axis):
            return self.transform.OfPoint(face.Origin), face.GetSurface().Radius
        return None

    # ---- mốc chiếm khoảng nào trên phương đo
    def span(self, at, axis, edge, direction, half=0.0):
        """(lo, hi, góc lệch) trên axis, gốc tại at; None khi không đo được.

        edge: theo mép tuyến mốc. direction, half: hướng và nửa bề rộng tuyến, để đo đứng xét hết bề rộng đó.
        """
        vertical = axis.Z > 0.5
        if self.solid:
            return self._decks(at, direction, half) if vertical else self._sides(at, axis)
        if self.run:
            return self._run_span(at, axis, vertical, edge)
        # Line vẽ trên view chỉ có nghĩa trong mặt phẳng của view đó.
        if self.element.ViewSpecific and abs(axis.DotProduct(self.view.ViewDirection)) > LEVEL:
            return None
        return self._curve_span(at, axis, vertical)

    def _decks(self, at, direction, half):
        """Các mặt nằm phủ lên bề rộng tuyến tại at; tuyến nằm hẳn ngoài phần tử thì lấy mọi mặt nằm."""
        def local(point):
            x, y = point.X - at.X, point.Y - at.Y
            return x * direction.X + y * direction.Y, y * direction.X - x * direction.Y

        length = math.hypot(direction.X, direction.Y)
        over, every = [], []
        for face in self.faces:
            hit = _plane_hit(at, DB.XYZ.BasisZ, *self._face_plane(face)) if isinstance(face, DB.PlanarFace) else None
            if hit is None:
                continue
            every.append(hit)
            loops = [[local(self.transform.OfPoint(p)) for curve in loop for p in list(curve.Tessellate())[:-1]]
                     for loop in face.GetEdgesAsCurveLoops()]
            if core.covers(loops, half * length):
                over.append(hit)
        return core.span(over or every)

    def _sides(self, at, axis):
        hits = []
        for face in self.faces:
            if isinstance(face, DB.PlanarFace):
                hits.append(_plane_hit(at, axis, *self._face_plane(face)))
                continue
            cylinder = self._cylinder(face)
            if cylinder is None:
                continue
            centre, radius = cylinder
            if self.noun == "cột":  # cột tròn: đo tới thân cột dù bấm tuyến ở đâu
                t = centre.Subtract(at).DotProduct(axis)
                hits += [(t - radius, 0.0), (t + radius, 0.0)]
            else:
                hits.append(core.circle_hit(_flat(at), _flat(axis), _flat(centre), radius))
        found = core.span(hits)
        if found is not None and found[0] < 0 < found[1] and self._crosses(at, axis):
            return None  # chỉ còn hai mặt đầu tường, đầu dầm: không phải khoảng cách cần đo
        return found

    def _crosses(self, at, axis):
        """Tường, dầm chạy cắt ngang tuyến tại chỗ đo."""
        if not isinstance(self.element.Location, DB.LocationCurve):
            return False
        curve = self.element.Location.Curve.CreateTransformed(self.transform)
        tangent = curve.ComputeDerivatives(curve.Project(at).Parameter, False).BasisX.Normalize()
        return abs(tangent.DotProduct(axis)) > LEVEL

    def _run_span(self, at, axis, vertical, edge):
        start, direction = self._run_line()
        riser = _is_riser(direction)
        if vertical:
            if riser:
                return None
            flat = direction.X ** 2 + direction.Y ** 2
            along = ((at.X - start.X) * direction.X + (at.Y - start.Y) * direction.Y) / flat
            t, skew = start.Z + direction.Z * along - at.Z, 0.0
        elif riser:
            t, skew = start.Subtract(at).DotProduct(axis), 0.0
        else:
            hit = core.line_hit(_flat(at), _flat(axis), _flat(start), _flat(direction))
            if hit is None:
                return None
            t, skew = hit
        half = 0.0
        if edge:
            section, scale = _across(direction, axis)
            half = half_size(self.element, self.transform.Inverse.OfVector(section), scale)
        return t - half, t + half, skew

    def _curve_span(self, at, axis, vertical):
        curve = self._curve()
        if isinstance(curve, DB.Arc):
            if vertical or not _is_riser(curve.Normal):
                return None
            return core.span([core.circle_hit(_flat(at), _flat(axis), _flat(curve.Center), curve.Radius)])
        if not isinstance(curve, DB.Line):
            return None
        offset = curve.Origin.Subtract(at)
        if vertical:
            t = offset.Z
            return (t, t, 0.0) if abs(curve.Direction.Z) < 0.01 and not isinstance(self.element, DB.Grid) else None
        if _is_riser(curve.Direction):  # line đứng vẽ trên mặt cắt
            t = offset.DotProduct(axis)
            return t, t, 0.0
        return core.span([core.line_hit(_flat(at), _flat(axis), _flat(curve.Origin), _flat(curve.Direction))])

    # ---- chỗ đo và phương đo
    def station(self, info, click, vertical):
        """Điểm trên tim tuyến để đo: chỗ bấm tuyến; đo đứng thì chỗ tuyến gặp mốc."""
        start, direction = info["start"], info["direction"]
        if _is_riser(direction):
            return start
        flat = math.hypot(direction.X, direction.Y)
        spot = self.point if vertical and self.solid and self.point is not None else click
        along = ((spot.X - start.X) * direction.X + (spot.Y - start.Y) * direction.Y) / flat ** 2
        if vertical and self.run:
            other, heading = self._run_line()
            crossing = core.line_hit(_flat(start), (direction.X / flat, direction.Y / flat), _flat(other),
                                     _flat(heading), 90.0 - core.MAX_SKEW_DEG)
            if crossing is not None:
                along = crossing[0] / flat
        length = info["end"].DistanceTo(start)
        return start.Add(direction.Multiply(max(0.0, min(length, along))))

    def normal(self, at):
        """Phương ngang vuông góc với mốc, dùng khi tuyến cần dời là ống đứng."""
        found = None
        if self.solid:
            best = None
            for face in self.faces:
                if isinstance(face, DB.PlanarFace):
                    origin, normal = self._face_plane(face)
                    if abs(normal.Z) > LEVEL:
                        continue
                    away = abs((self.point or at).Subtract(origin).DotProduct(normal))
                else:
                    cylinder = self._cylinder(face)
                    if cylinder is None:
                        continue
                    normal = at.Subtract(cylinder[0])
                    away = abs(math.hypot(*_flat((self.point or at).Subtract(cylinder[0]))) - cylinder[1])
                if best is None or away < best:
                    best, found = away, normal
        else:
            if self.run:
                origin, direction = self._run_line()
            else:
                curve = self._curve()
                arc = isinstance(curve, DB.Arc)
                origin, direction = (curve.Center, DB.XYZ.BasisZ) if arc else (curve.Origin, curve.Direction)
            found = at.Subtract(origin) if _is_riser(direction) else DB.XYZ(-direction.Y, direction.X, 0.0)
        found = DB.XYZ(found.X, found.Y, 0.0) if found is not None else DB.XYZ.Zero
        if found.GetLength() <= POSITION_TOL:
            raise ValueError("Không xác định được hướng đo giữa ống đứng và {}.".format(self.name))
        return found.Normalize()


class Measure(object):
    """Khoảng cách từ mốc tới tuyến theo một phương, và quãng dời để đưa nó về số mới."""

    def __init__(self, mark, run, click, vertical, how=AUTO):
        info = line_info(run)
        direction = info["direction"]
        riser = _is_riser(direction)
        if vertical and riser:
            raise ValueError("Ống đứng chỉ đo theo phương ngang.")
        at = mark.station(info, click or info["middle"], vertical)
        across = mark.normal(at) if riser else DB.XYZ(-direction.Y, direction.X, 0.0).Normalize()
        self.axis = DB.XYZ.BasisZ if vertical else across
        clear = vertical and mark.solid  # khoảng thông: đáy dầm tới đỉnh ống, kể cả ống tròn
        run_edge = how == EDGE or (how == AUTO and (clear or _by_edge(run)))
        mark_edge = how == EDGE or (how == AUTO and (mark.solid or _by_edge(mark.element)))
        found = mark.span(at, self.axis, mark_edge, direction, half_size(run, across, 1.0) if clear else 0.0)
        if found is None:
            raise ValueError("Không đo {} được: {} {}.".format(
                "đứng" if vertical else "ngang", mark.name,
                "không có mặt nằm hoặc cao độ" if vertical else "không chạy dọc theo tuyến này"))
        self.lo, self.hi, self.skew = found
        if mark.solid and how == CENTER:
            self.lo = self.hi = (self.lo + self.hi) / 2.0
        section, scale = _across(direction, self.axis)
        self.half = half_size(run, section, scale) if run_edge else 0.0
        self.side = core.side_of(self.lo, self.hi, under=clear)
        self.gap = feet_to_mm(core.gap(self.lo, self.hi, self.half, self.side))
        self.text = "Từ {}{} đến {}{}".format(
            self._part(mark, mark_edge, vertical, self.side < 0), mark.name,
            self._part(None, run_edge, vertical, self.side > 0), run_name(run))

    @staticmethod
    def _part(mark, edge, vertical, bottom):
        """"tim", "mép", "đáy"… để người dùng thấy rõ đang đo từ đâu tới đâu."""
        if mark is not None and not (mark.solid or mark.run):
            return ""
        if not edge:
            return "tim "
        if vertical:
            return "đáy " if bottom else "đỉnh "
        return "mặt " if mark is not None and mark.solid else "mép "

    def vector(self, mm):
        return self.axis.Multiply(core.shift(self.lo, self.hi, self.half, mm_to_feet(mm), self.side))


def default_vertical(mark, run, click):
    """Phương mở sẵn trong hộp gõ số; người dùng đổi được ngay tại đó."""
    direction = line_info(run)["direction"]
    # Bấm tường, cột là muốn đo ngang; không tự chuyển sang đứng kẻo bấm nhầm tường cắt ngang lại dời cao độ.
    if _is_riser(direction) or mark.noun in ("tường", "cột"):
        return False
    try:
        flat = Measure(mark, run, click, False)
    except ValueError:  # mốc cắt ngang tuyến: chỉ còn chênh cao
        return True
    if mark.solid and flat.lo < 0 < flat.hi:  # tuyến chạy ngay dưới hoặc trên mốc
        return True
    if mark.plan:
        return False
    try:
        up = Measure(mark, run, click, True)
    except ValueError:
        return False
    if mark.solid and mark.point is not None:  # mặt cắt: theo mặt gần chỗ bấm
        near = [min(abs(v) for v in (mark.span(mark.point, axis, True, direction) or (1e9, 1e9))[:2])
                for axis in (up.axis, flat.axis)]
        return near[0] < near[1]
    return abs(up.lo + up.hi) > abs(flat.lo + flat.hi)


# ------------------------------------------------------------ dời và kiểm lại
def _off_line(now, old, vector):
    """Tuyến lệch bao nhiêu khỏi đường phải nằm; trượt dọc theo chính nó (co 45°) thì không tính."""
    origin = old["start"].Add(vector)
    return max(now[key].Subtract(origin).CrossProduct(old["direction"]).GetLength() for key in ("start", "end"))


def _joined(run):
    return sum(1 for connector in conn_utils.get_connectors(run) if connector.IsConnected)


def move(doc, ids, vector, still=None):
    """Dời các tuyến trong một Undo rồi đo lại sau Commit. still: tuyến làm mốc, phải đứng yên."""
    before = []
    for item in ids:
        run = doc.GetElement(item)
        check_movable(run)
        before.append((item, line_info(run), _joined(run)))
    anchor = line_info(still) if still is not None else None
    if vector.GetLength() <= POSITION_TOL:
        return

    def action():
        DB.ElementTransformUtils.MoveElements(doc, List[DB.ElementId](ids), vector)

    def verify(_result):
        if anchor is not None and _off_line(line_info(still), anchor, DB.XYZ.Zero) > POSITION_TOL:
            raise RuntimeError("Tuyến mốc đang nối với tuyến cần dời nên bị kéo theo. Đã hoàn tác.")
        for item, old, joined in before:
            run = doc.GetElement(item)
            if _off_line(line_info(run), old, vector) > POSITION_TOL:
                raise RuntimeError("Tuyến {} bị ràng buộc nên không tới đúng khoảng cách. Đã hoàn tác."
                                   .format(item.Value))
            if _joined(run) < joined:
                raise RuntimeError("Dời như vậy làm rời mối nối của tuyến {}. Đã hoàn tác.".format(item.Value))

    manage_actions.atomic(doc, TITLE, action, verify)


# ------------------------------------------------------------ bấm chọn
class MarkFilter(UI.Selection.ISelectionFilter):
    def __init__(self, doc):
        self.doc = doc

    def _is_mark(self, element):
        return element is not None and mark_name(element, isinstance(self.doc.ActiveView, DB.ViewPlan)) is not None

    def AllowElement(self, element):
        return isinstance(element, DB.RevitLinkInstance) or self._is_mark(element)

    def AllowReference(self, reference, position):
        return self._is_mark(_resolve(self.doc, reference)[0])


class RunFilter(UI.Selection.ISelectionFilter):
    def __init__(self, skip=None):
        self.skip = skip

    def AllowElement(self, element):
        return isinstance(element, RUNS) and not element.Pinned and element.Id.Value != self.skip

    def AllowReference(self, reference, position):
        return True


class DistanceBox(forms.WPFWindow):
    """Cho thấy khoảng cách hiện tại và nhận số mới. ``action``: "move", "more" hoặc None khi hủy."""

    def __init__(self, measure, count, state):
        self._ready = False
        forms.WPFWindow.__init__(self, os.path.join(os.path.dirname(__file__), "SpacingMarkWindow.xaml"))
        pk_styles.apply(self)
        self.measure, self.state, self.action, self.current = measure, state, None, None
        self.rb_vertical.IsChecked = state["vertical"]
        self.rb_flat.IsChecked = not state["vertical"]
        self.cb_how.SelectedIndex = state["how"]
        self.tb_mm.Text = state["text"]
        if count > 1:
            self.btn_ok.Content = "Dời {} tuyến".format(count)
        self._ready = True
        self.refresh(None, None)

    def loaded(self, sender, event):
        """Đặt hộp cạnh con trỏ, không đè lên chỗ vừa bấm, và cho gõ số ngay."""
        mouse = Forms.Cursor.Position
        area = Forms.Screen.FromPoint(mouse).WorkingArea
        scale = Forms.Screen.PrimaryScreen.Bounds.Width / SystemParameters.PrimaryScreenWidth
        self.Left = min(mouse.X / scale + 24, area.Right / scale - self.ActualWidth)
        self.Top = min(mouse.Y / scale + 24, area.Bottom / scale - self.ActualHeight)
        self.tb_mm.Focus()
        self.tb_mm.SelectAll()

    def refresh(self, sender, event):
        if not self._ready:
            return
        self.state["vertical"], self.state["how"] = bool(self.rb_vertical.IsChecked), self.cb_how.SelectedIndex
        what, now, note = "", "", ""
        try:
            self.current = self.measure(self.state["vertical"], self.state["how"])
            what = self.current.text
            now = "{} {} mm".format("Đang cách" if self.current.gap >= 0 else "Đang đè lên mốc",
                                    core.format_mm(abs(self.current.gap)))
            if self.current.skew > 0.05:
                note = "Mốc lệch {:.1f}° so với tuyến, đo tại chỗ bấm.".format(self.current.skew).replace(".", ",", 1)
        except Exception as error:  # hiện ngay trong hộp, đừng để rơi vào vòng lặp sự kiện của WPF
            self.current, note = None, "{}".format(error)
        self.lb_what.Text, self.lb_now.Text, self.lb_note.Text = what, now, note
        self.btn_ok.IsEnabled = self.current is not None

    def drag_header(self, sender, event):
        self.DragMove()

    def cancel_click(self, sender, event):
        self.Close()

    def more_click(self, sender, event):
        self.state["text"], self.action = self.tb_mm.Text, "more"
        self.Close()

    def ok_click(self, sender, event):
        try:
            self.state["mm"] = core.parse_mm(self.tb_mm.Text)
        except ValueError as error:
            self.lb_note.Text = "{}".format(error)
            self.tb_mm.Focus()
            return
        self.action = "move"
        self.Close()


def _highlight(uidoc, ids):
    uidoc.Selection.SetElementIds(List[DB.ElementId](ids))


def _pick(uidoc, allowed, prompt):
    """Điểm vừa bấm, trong model hoặc trong link; None khi ESC."""
    try:
        return uidoc.Selection.PickObject(UI.Selection.ObjectType.PointOnElement, allowed, prompt)
    except OperationCanceledException:
        return None


def _pick_more(uidoc, run, group, skip):
    """Chọn lại các tuyến dời cùng; ESC thì giữ nhóm cũ."""
    doc = uidoc.Document
    chosen = List[DB.Reference]([DB.Reference(doc.GetElement(item)) for item in group])
    try:
        found = uidoc.Selection.PickObjects(
            UI.Selection.ObjectType.Element, RunFilter(skip),
            "Chọn các tuyến dời cùng, giữ nguyên khoảng cách giữa chúng, rồi bấm Finish", chosen)
    except OperationCanceledException:
        return group
    ids = [reference.ElementId for reference in found]
    return ids if run.Id in ids else ids + [run.Id]


def _one(uidoc, reference, state, preselected):
    """Một lượt sau khi bấm mốc. True khi đã dời."""
    doc = uidoc.Document
    mark = Mark(doc, reference, doc.ActiveView)
    picked = _pick(uidoc, RunFilter(mark.host_id),
                   "Mốc: {}. Bấm tuyến cần dời (ESC để chọn lại mốc)".format(mark.name))
    if picked is None:
        return False
    run, click = doc.GetElement(picked.ElementId), picked.GlobalPoint
    group = [item for item in preselected if item.Value != mark.host_id] if run.Id in preselected else [run.Id]
    state["vertical"], state["how"] = default_vertical(mark, run, click), AUTO
    state["text"] = core.format_mm(state["mm"])
    while True:
        _highlight(uidoc, group)
        box = DistanceBox(lambda vertical, how: Measure(mark, run, click, vertical, how), len(group), state)
        box.ShowDialog()
        if box.action != "more":
            break
        group = _pick_more(uidoc, run, group, mark.host_id)
    if box.action is None:
        return False
    move(doc, group, box.current.vector(state["mm"]), mark.element if mark.run and mark.host_id else None)
    settings_manager.save_settings(KEY, {"mm": state["mm"]})
    return True


def run(uidoc, preselected=()):
    """Lặp tới khi ESC ở bước bấm mốc; mỗi lần dời là một Undo. preselected: nhóm tuyến chọn sẵn, chỉ cho lần dời đầu."""
    state = {"mm": float(settings_manager.load_settings(KEY, DEFAULTS)["mm"])}
    group = [element.Id for element in preselected]
    try:
        while True:
            reference = _pick(uidoc, MarkFilter(uidoc.Document),
                              "Bấm mốc đứng yên: tuyến, line, trục, tường, dầm, cột, kể cả trong link (ESC để thoát)")
            if reference is None:
                return
            try:
                if _one(uidoc, reference, state, group):
                    group = []
            except (ValueError, RuntimeError) as error:
                forms.alert("{}".format(error), title=TITLE)
            except Exception as error:
                script.get_logger().error(traceback.format_exc())
                forms.alert("{}".format(error), title=TITLE)
    except Exception as error:  # view không cho bấm chọn: báo một lần rồi thoát, không lặp
        forms.alert("{}".format(error), title=TITLE)
    finally:
        _highlight(uidoc, [])
