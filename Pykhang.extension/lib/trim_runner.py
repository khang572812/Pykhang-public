# -*- coding: utf-8 -*-
"""Trim: join two ducts, pipes or cable trays at their intersection (IronPython 2.7).

Geometry decisions live in ``trim_geometry``; this module applies them in one
atomic Undo step (``manage_actions.atomic``) per picked pair.
"""
import math

from Autodesk.Revit import DB, UI
from Autodesk.Revit.DB.Structure import StructuralType
from Autodesk.Revit.DB.Electrical import CableTray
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
ALIGN_TITLE = u"Align + Trim"
CONN_TOL = 1.0 / 304.8  # 1 mm
ALIGN_TOL = 30.0 / 304.8  # axes closer than this are aligned automatically
ANY_GAP = float('inf')  # Align + Trim: align whatever the distance, never build a riser
BRANCH_LIMIT = 200
MOVE_OPTIONS = [('a', u"Dời ống thứ nhất cùng cả nhánh nối với nó"),
                ('b', u"Dời ống thứ hai cùng cả nhánh nối với nó")]


class _CurveFilter(UI.Selection.ISelectionFilter):
    def __init__(self, cls=None):
        self.cls = cls

    def AllowElement(self, elem):
        if self.cls is not None:
            return isinstance(elem, self.cls)
        return isinstance(elem, (Duct, Pipe, CableTray))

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


def _break_cable_tray(doc, tray, point, direct_pairs=None):
    line = _line(tray)
    p0, p1 = line.GetEndPoint(0), line.GetEndPoint(1)
    far = _end_connector(tray, p1)
    physical = int(DB.ConnectorType.Physical) | int(DB.ConnectorType.End)
    peers = [r for r in far.AllRefs if r.Owner.Id != tray.Id
             and not int(r.ConnectorType) & int(DB.ConnectorType.Logical)
             and int(r.ConnectorType) & physical]
    for peer in peers:
        far.DisconnectFrom(peer)
    new_tray = doc.GetElement(DB.ElementTransformUtils.CopyElement(doc, tray.Id, DB.XYZ.Zero)[0])
    tray.Location.Curve = DB.Line.CreateBound(p0, point)
    new_tray.Location.Curve = DB.Line.CreateBound(point, p1)
    doc.Regenerate()
    end = _end_connector(new_tray, p1)
    for peer in peers:
        end.ConnectTo(peer)
        if not end.IsConnectedTo(peer):
            raise RuntimeError(u"Không nối lại được đầu xa của máng cáp.")
        if direct_pairs is not None:
            direct_pairs.append((new_tray.Id, peer.Owner.Id, p1))
    return new_tray


def _break(doc, elem, point, direct_pairs=None):
    if isinstance(elem, CableTray):
        return _break_cable_tray(doc, elem, point, direct_pairs)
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


def _apply(doc, elem, entry, point, direct_pairs=None):
    """Trim or split ``elem`` at ``point``; return its open connectors there.

    A duct is never split: it stays whole and gets a tap ([] = join on its body).
    """
    if entry['action'] == 'split':
        if isinstance(elem, Duct):
            return []
        other = _break(doc, elem, point, direct_pairs)
        return [_end_connector(elem, point), _end_connector(other, point)]
    curve = _line(elem)
    keep = curve.GetEndPoint(entry['keep'])
    new = DB.Line.CreateBound(keep, point) if entry['keep'] == 0 else DB.Line.CreateBound(point, keep)
    elem.Location.Curve = new
    doc.Regenerate()
    return [_end_connector(elem, point)]


def _connected_fitting(fit):
    if fit is None or not fit.IsValidObject:
        return False
    ports = list(fit.MEPModel.ConnectorManager.Connectors)
    return bool(ports) and all(c.IsConnected for c in ports)


def _try_subtx(doc, fn):
    tx = DB.SubTransaction(doc)
    try:
        tx.Start()
        result = fn()
        doc.Regenerate()
        if result is True or (result and _connected_fitting(result)):
            if tx.Commit() == DB.TransactionStatus.Committed:
                return result
    except Exception:
        pass
    finally:
        if tx.GetStatus() == DB.TransactionStatus.Started:
            if tx.RollBack() != DB.TransactionStatus.RolledBack:
                raise RuntimeError(u"Không hoàn tác được lần thử nối.")
    return None


def _horizontal_bend(curve_type):
    for name in ('RBS_CABLETRAY_HORIZONTAL_BEND_PARAM', 'RBS_CURVETYPE_DEFAULT_HORIZONTAL_BEND_PARAM'):
        bip = getattr(DB.BuiltInParameter, name, None)
        param = curve_type.get_Parameter(bip) if bip is not None else None
        if param is not None and param.StorageType == DB.StorageType.ElementId and not param.IsReadOnly:
            return param
    return None


def _other_elbow_symbols(doc, elem, max_candidates=8):
    curve_type = doc.GetElement(elem.GetTypeId())
    parts = [int(DB.PartType.Elbow)]
    default = None
    if isinstance(elem, CableTray):
        category = DB.BuiltInCategory.OST_CableTrayFitting
        bend = _horizontal_bend(curve_type)
        if bend is not None:
            default = bend.AsElementId()
        parts.extend([int(DB.PartType.LadderCableTrayElbow), int(DB.PartType.ChannelCableTrayElbow)])
    else:
        category = (DB.BuiltInCategory.OST_DuctFitting if isinstance(elem, Duct)
                    else DB.BuiltInCategory.OST_PipeFitting)
        manager = curve_type.RoutingPreferenceManager
        group = DB.RoutingPreferenceRuleGroupType.Elbows
        if manager.GetNumberOfRules(group):
            default = manager.GetRule(group, 0).MEPPartId

    candidates = []
    for sym in DB.FilteredElementCollector(doc).OfCategory(category).OfClass(DB.FamilySymbol):
        if len(candidates) >= max_candidates:
            break
        if sym.Id == default:
            continue
        try:
            param = sym.Family.get_Parameter(DB.BuiltInParameter.FAMILY_CONTENT_PART_TYPE)
            part = param.AsInteger() if param else int(sym.Family.PartType)
        except Exception:
            continue
        if part in parts:
            candidates.append(sym)
    return candidates


def _rotate_to(doc, inst, pivot, v_from, v_to):
    axis = v_from.CrossProduct(v_to)
    dot = v_from.DotProduct(v_to)
    angle = math.atan2(axis.GetLength(), dot)
    if axis.GetLength() < 1e-9:
        if dot > 0:
            return None
        axis = v_from.CrossProduct(DB.XYZ.BasisZ)
        if axis.GetLength() < 1e-6:
            axis = v_from.CrossProduct(DB.XYZ.BasisX)
        angle = math.pi
    axis = axis.Normalize()
    DB.ElementTransformUtils.RotateElement(doc, inst.Id, DB.Line.CreateUnbound(pivot, axis), angle)
    return axis, angle


def _rot_vec(v, k, ang):
    c = math.cos(ang)
    return (v.Multiply(c).Add(k.CrossProduct(v).Multiply(math.sin(ang)))
            .Add(k.Multiply(k.DotProduct(v) * (1.0 - c))))


def _line_closest_xyz(p1, d1, p2, d2):
    w = p1.Subtract(p2)
    a, b, c = d1.DotProduct(d1), d1.DotProduct(d2), d2.DotProduct(d2)
    den = a * c - b * b
    if abs(den) < 1e-12:
        return None
    return p1.Add(d1.Multiply((b * d2.DotProduct(w) - c * d1.DotProduct(w)) / den))


def _same_profile(ca, cb, tol=0.5 / 304.8):
    if ca.Shape != cb.Shape:
        return False
    if ca.Shape == DB.ConnectorProfileType.Round:
        return abs(ca.Radius - cb.Radius) <= tol
    return (ca.Shape == DB.ConnectorProfileType.Rectangular and
            abs(ca.Width - cb.Width) <= tol and abs(ca.Height - cb.Height) <= tol)


def _profile_matches_conn(c_fit, c_curve, tol=0.5 / 304.8):
    return (_same_profile(c_fit, c_curve, tol) or
            (c_fit.Shape == c_curve.Shape == DB.ConnectorProfileType.Rectangular and
             abs(c_fit.Width - c_curve.Height) <= tol and abs(c_fit.Height - c_curve.Width) <= tol))


def _manual_elbow_candidates(doc, elem, conn, limit=3):
    curve_type = doc.GetElement(elem.GetTypeId())
    if isinstance(elem, CableTray):
        bend = _horizontal_bend(curve_type)
        sym = doc.GetElement(bend.AsElementId()) if bend is not None else None
        if isinstance(sym, DB.FamilySymbol) and sym.IsValidObject:
            return [sym][:limit]
        return _other_elbow_symbols(doc, elem, max_candidates=limit)

    size = (2.0 * conn.Radius if conn.Shape == DB.ConnectorProfileType.Round
            else max(conn.Width, conn.Height))
    manager = curve_type.RoutingPreferenceManager
    group = DB.RoutingPreferenceRuleGroupType.Elbows
    matched, others = [], []
    for i in range(manager.GetNumberOfRules(group)):
        try:
            rule = manager.GetRule(group, i)
            sym = doc.GetElement(rule.MEPPartId)
            if not isinstance(sym, DB.FamilySymbol):
                continue
            for j in range(rule.NumberOfCriteria):
                criterion = rule.GetCriterion(j)
                if isinstance(criterion, DB.PrimarySizeCriterion) and not (
                        criterion.MinimumSize - 1e-6 <= size <= criterion.MaximumSize + 1e-6):
                    others.append(sym)
                    break
            else:
                matched.append(sym)
        except Exception:
            continue
    # A later rule for the same symbol may match the requested size.
    result, seen = [], set()
    for sym in matched + others:
        if len(result) >= limit:
            break
        if sym.Id.Value not in seen:
            seen.add(sym.Id.Value)
            result.append(sym)
    return result


def _elbow_conn_pair(inst, elem):
    domain = (DB.Domain.DomainPiping if isinstance(elem, Pipe) else
              DB.Domain.DomainHvac if isinstance(elem, Duct) else DB.Domain.DomainCableTrayConduit)
    ports = [c for c in inst.MEPModel.ConnectorManager.Connectors if c.Domain == domain]
    return ports if len(ports) == 2 else None


def _set_manual_elbow_params(inst, conn, delta_rad):
    def set_values(names, value):
        success = False
        for name in names:
            try:
                param = inst.LookupParameter(name)
                if param and not param.IsReadOnly and param.StorageType == DB.StorageType.Double:
                    if param.Set(value):
                        success = True
            except Exception:
                continue
        return success

    if conn.Shape == DB.ConnectorProfileType.Round:
        set_values(('Nominal Diameter', 'DN', 'Diameter', 'Duct Diameter', 'Size'), 2.0 * conn.Radius)
        set_values(('Nominal Radius', 'Radius'), conn.Radius)
    else:
        set_values(('Duct Width', 'Tray Width', 'Cable Tray Width', 'Width',
                    'Nominal Width', 'Width 1', 'Width 2'), conn.Width)
        set_values(('Duct Height', 'Tray Height', 'Cable Tray Height', 'Height',
                    'Nominal Height', 'Height 1', 'Height 2'), conn.Height)
    return set_values(('Angle', 'Bend Angle', 'Elbow Angle', u'Góc'), delta_rad)


def _port_angle(port, direction):
    return math.acos(max(-1.0, min(1.0, port.CoordinateSystem.BasisZ.DotProduct(direction))))


def _orient_manual_elbow(doc, inst, elem, V, tA, tB, swap, tol_deg=0.3):
    def ports():
        first, second = _elbow_conn_pair(inst, elem)
        return (second, first) if swap else (first, second)

    pa, pb = ports()
    d2 = pb.CoordinateSystem.BasisZ
    rotation = _rotate_to(doc, inst, V, pa.CoordinateSystem.BasisZ, tA)
    if rotation:
        d2 = _rot_vec(d2, *rotation)
    p1 = d2.Subtract(tA.Multiply(d2.DotProduct(tA)))
    p2 = tB.Subtract(tA.Multiply(tB.DotProduct(tA)))
    a2 = math.atan2(tA.DotProduct(p1.CrossProduct(p2)), p1.DotProduct(p2))
    axis = DB.Line.CreateUnbound(V, tA)
    if abs(a2) > 1e-9:
        DB.ElementTransformUtils.RotateElement(doc, inst.Id, axis, a2)
    doc.Regenerate()
    pa, pb = ports()
    if abs(a2) > 1e-9 and _port_angle(pb, tB) > math.radians(tol_deg):
        DB.ElementTransformUtils.RotateElement(doc, inst.Id, axis, -2.0 * a2)
        doc.Regenerate()
        pa, pb = ports()
    return pa, pb, math.degrees(_port_angle(pa, tA)), math.degrees(_port_angle(pb, tB))


def _move_curve_end(elem, old_pt, new_pt, min_len=10.0 / 304.8):
    line = _line(elem)
    ends = [line.GetEndPoint(0), line.GetEndPoint(1)]
    index = 0 if ends[0].DistanceTo(old_pt) < ends[1].DistanceTo(old_pt) else 1
    ends[index] = new_pt
    if ends[0].DistanceTo(ends[1]) < min_len:
        raise RuntimeError(u"Đoạn còn lại quá ngắn để đặt co.")
    elem.Location.Curve = DB.Line.CreateBound(*ends)


def _sync_fitting_system(doc, inst, elem_a, elem_b):
    if isinstance(elem_a, CableTray):
        return
    sys_bip = (DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM if isinstance(elem_a, Duct)
               else DB.BuiltInParameter.RBS_PIPING_SYSTEM_TYPE_PARAM)

    def has_system():
        param = inst.get_Parameter(sys_bip)
        return param is not None and param.AsElementId() != DB.ElementId.InvalidElementId

    doc.Regenerate()
    if has_system():
        return
    mep_sys = getattr(elem_a, 'MEPSystem', None) or getattr(elem_b, 'MEPSystem', None)
    if mep_sys is not None:
        ports = _elbow_conn_pair(inst, elem_a)
        if ports:
            cset = DB.ConnectorSet()
            for port in ports:
                cset.Insert(port)
            try:
                mep_sys.Add(cset)
                doc.Regenerate()
            except Exception:
                pass
    if not has_system():
        src_param = elem_a.get_Parameter(sys_bip)
        dst_param = inst.get_Parameter(sys_bip)
        if (src_param is not None and dst_param is not None and not dst_param.IsReadOnly
                and src_param.AsElementId() != DB.ElementId.InvalidElementId):
            try:
                dst_param.Set(src_param.AsElementId())
                doc.Regenerate()
            except Exception:
                pass


def _try_manual_elbow(doc, elem_a, ca, elem_b, cb, angle_deg):
    if angle_deg is None or angle_deg <= 1e-4 or not _same_profile(ca, cb):
        return None
    V = ca.Origin
    uA, uB = ca.CoordinateSystem.BasisZ, cb.CoordinateSystem.BasisZ
    tA, tB = uA.Negate(), uB.Negate()
    delta = math.radians(angle_deg)
    ref_y_a = ca.CoordinateSystem.BasisY
    is_rect = ca.Shape == DB.ConnectorProfileType.Rectangular
    level = doc.GetElement(elem_a.ReferenceLevel.Id) if getattr(elem_a, 'ReferenceLevel', None) is not None else None

    def attempt():
        if not sym.IsActive:
            sym.Activate()
            doc.Regenerate()
        if level is not None:
            inst = doc.Create.NewFamilyInstance(V, sym, level, StructuralType.NonStructural)
        else:
            inst = doc.Create.NewFamilyInstance(V, sym, StructuralType.NonStructural)
        # Reacquire the curve port after any previous candidate rolled back.
        source = _end_connector(elem_a, V)
        for angle in (delta, math.pi - delta):
            if not _set_manual_elbow_params(inst, source, angle):
                return None
            doc.Regenerate()
            cs = _elbow_conn_pair(inst, elem_a)
            if cs is None:
                return None
            c1, c2 = cs
            if abs(_port_angle(c1, c2.CoordinateSystem.BasisZ) - (math.pi - delta)) <= math.radians(0.2):
                break
        else:
            return None
        if not _profile_matches_conn(c1, source):
            return None
        J = _line_closest_xyz(c1.Origin, c1.CoordinateSystem.BasisZ,
                              c2.Origin, c2.CoordinateSystem.BasisZ)
        if J is None:
            return None
        DB.ElementTransformUtils.MoveElement(doc, inst.Id, V.Subtract(J))
        doc.Regenerate()
        for swap in (False, True):
            pa, pb, ea, eb = _orient_manual_elbow(doc, inst, elem_a, V, tA, tB, swap)
            if ea > 0.3 or eb > 0.3:
                continue
            if is_rect and abs(pa.CoordinateSystem.BasisY.DotProduct(ref_y_a)) < math.cos(math.radians(2.0)):
                continue
            _move_curve_end(elem_a, V, pa.Origin)
            _move_curve_end(elem_b, V, pb.Origin)
            doc.Regenerate()
            left, right = _end_connector(elem_a, pa.Origin), _end_connector(elem_b, pb.Origin)
            if left.IsConnected or right.IsConnected:
                return None
            left.ConnectTo(pa)
            right.ConnectTo(pb)
            _sync_fitting_system(doc, inst, elem_a, elem_b)
            return inst
        return None

    for sym in _manual_elbow_candidates(doc, elem_a, ca):
        fit = _try_subtx(doc, attempt)
        if fit is not None:
            return fit
    return None


def _try_alt_elbow(doc, elem_a, ca, cb):
    point, elem_b = ca.Origin, cb.Owner
    curve_type = doc.GetElement(elem_a.GetTypeId())
    if isinstance(elem_a, CableTray) and _horizontal_bend(curve_type) is None:
        return None

    def attempt():
        if not sym.IsActive:
            sym.Activate()
            doc.Regenerate()
        # Reacquire ports after each rollback.
        left, right = _end_connector(elem_a, point), _end_connector(elem_b, point)
        if isinstance(elem_a, CableTray):
            bend = _horizontal_bend(curve_type)
            original = bend.AsElementId()
            try:
                if bend.Set(sym.Id):
                    return doc.Create.NewElbowFitting(left, right)
                return None
            finally:
                if not bend.Set(original):
                    raise RuntimeError(u"Không khôi phục được co ngang của máng cáp.")
        manager = curve_type.RoutingPreferenceManager
        group = DB.RoutingPreferenceRuleGroupType.Elbows
        manager.AddRule(group, DB.RoutingPreferenceRule(sym.Id, "PykhangSmallAngle"), 0)
        try:
            return doc.Create.NewElbowFitting(left, right)
        finally:
            manager.RemoveRule(group, 0)

    for sym in _other_elbow_symbols(doc, elem_a):
        fit = _try_subtx(doc, attempt)
        if fit is not None:
            return fit
    return None


def _tap(doc, branch, point, main):
    """Tap the open end of duct ``branch`` at ``point`` (on the main's axis) onto the body of ``main``."""
    fit = _try_subtx(doc, lambda: doc.Create.NewTakeoffFitting(_end_connector(branch, point), main))
    if fit is None:
        raise RuntimeError(u"Không đặt được Tap lên thân ống gió {}. Kiểm tra Junction trong Routing Preferences "
                           u"có Tap/Takeoff và nhánh vuông góc với ống chính, hoặc thử lệnh Tap Connect.".format(main.Id.Value))
    return fit


def _join(doc, elem_a, conns_a, elem_b, conns_b, angle_deg=None):
    if not conns_a:
        return _tap(doc, elem_b, conns_b[0].Origin, elem_a), None
    if not conns_b:
        return _tap(doc, elem_a, conns_a[0].Origin, elem_b), None
    is_tee = len(conns_a) + len(conns_b) == 3
    point = conns_a[0].Origin

    def direct():
        ca.ConnectTo(cb)
        return ca.IsConnectedTo(cb)

    same = is_tee or _same_profile(conns_a[0], conns_b[0])
    for strategy in trim_geometry.choose_join_strategies(is_tee, angle_deg, same_profile=same):
        if strategy == 'tee':
            run, branch = (conns_a, conns_b) if len(conns_a) == 2 else (conns_b, conns_a)
            fit = _try_subtx(doc, lambda: doc.Create.NewTeeFitting(run[0], run[1], branch[0]))
        else:
            ca, cb = _end_connector(elem_a, point), _end_connector(elem_b, point)
            if strategy == 'elbow':
                fit = _try_subtx(doc, lambda: doc.Create.NewElbowFitting(ca, cb))
            elif strategy == 'manual_elbow':
                fit = _try_manual_elbow(doc, elem_a, ca, elem_b, cb, angle_deg)
            elif strategy == 'alt_elbow':
                fit = _try_alt_elbow(doc, elem_a, ca, cb)
            elif strategy == 'union':
                fit = _try_subtx(doc, lambda: doc.Create.NewUnionFitting(ca, cb))
            elif strategy == 'transition':
                fit = _try_subtx(doc, lambda: doc.Create.NewTransitionFitting(ca, cb))
            else:
                if _try_subtx(doc, direct):
                    return None, (elem_a.Id, elem_b.Id, point)
                continue
        if fit is not None:
            return fit, None
    if not is_tee and angle_deg is not None and angle_deg <= trim_geometry.IN_LINE_MAX_DEG:
        raise RuntimeError(u"Không nối thẳng hàng được. Kiểm tra {} trong Type của ống/máng.".format(
            u"Union" if same else u"Transition"))
    if not is_tee and angle_deg is not None and angle_deg <= trim_geometry.SMALL_ANGLE_MAX_DEG:
        raise RuntimeError(u"Không nối được góc lệch {:.2f}°. Hãy bật Allow Slope Adjustments "
                           u"trên đầu nối của family Elbow/Union hoặc nạp family Elbow góc nhỏ.".format(angle_deg))
    raise RuntimeError(u"Revit không tạo được phụ kiện nối.")


def _check_pair(a, b):
    if not isinstance(b, type(a)):
        raise trim_geometry.TrimError(u"Hãy chọn cùng loại ống gió, ống nước hoặc máng cáp (Cable Tray).")
    if a.Id == b.Id:
        raise trim_geometry.TrimError(u"Hãy chọn hai ống khác nhau.")
    for e in (a, b):
        if e.Pinned:
            raise trim_geometry.TrimError(u"Ống {} đang bị ghim (Pin).".format(e.Id.Value))


def plan_pair(a, click_a, b, click_b, released=(), move_branch=None, align_tol=ALIGN_TOL, straight=False):
    """Pure plan for two Revit curves (no model change).

    ``released``: id phụ kiện/ống của mối nối cũ giữa a và b sẽ bị gỡ trước khi nối lại.
    """
    _check_pair(a, b)
    la, lb = _line(a), _line(b)
    plan = trim_geometry.plan_trim(
        _pt(la.GetEndPoint(0)), _pt(la.GetEndPoint(1)),
        _pt(lb.GetEndPoint(0)), _pt(lb.GetEndPoint(1)),
        _size(a), _size(b),
        _pt(click_a) if click_a is not None else None,
        _pt(click_b) if click_b is not None else None,
        align_tol=align_tol,
        movable=((move_branch == 'a', move_branch == 'b') if move_branch
                 else (_is_free(a, released), _is_free(b, released))),
        straight=straight)
    _check_movable(a, plan['a'], released)
    _check_movable(b, plan['b'], released)
    return plan


def _branch_ids(doc, elem, other, released):
    """Ids of ``elem`` and everything joined to it, not reaching ``other``.

    The old joint between the two (``released``) is removed first, so it is not a way back to ``other``.
    """
    eid, oid = elem.Id.Value, other.Id.Value
    joint = set(released) - set([eid, oid])
    linked = mep_graph.neighbors_fn(doc)

    def neighbors(i):
        direct = released and not joint and i == eid
        return [n for n in linked(i) if n not in joint and not (direct and n == oid)]

    status, ids = branch_walk.collect_branch(eid, neighbors, blocked_ids=[oid], limit=BRANCH_LIMIT)
    if status == branch_walk.LOOP:
        raise trim_geometry.TrimError(u"Nhánh của ống {} nối vòng về ống kia, không dời riêng được.".format(elem.Id.Value))
    if status == branch_walk.TOO_BIG:
        raise trim_geometry.TrimError(u"Nhánh của ống {} có hơn {} phần tử, không tự dời.".format(elem.Id.Value, BRANCH_LIMIT))
    for eid in ids:
        if doc.GetElement(DB.ElementId(eid)).Pinned:
            raise trim_geometry.TrimError(u"Phần tử {} trong nhánh đang bị ghim (Pin).".format(eid))
    return ids


def _joined_owner(conn):
    """Element physically joined to ``conn``, or None."""
    logical = int(DB.ConnectorType.Logical)
    if conn.IsConnected:
        for ref in conn.AllRefs:
            if ref.Owner.Id != conn.Owner.Id and not int(ref.ConnectorType) & logical:
                return ref.Owner
    return None


def _tray_tees(tray):
    """Tees on ``tray``'s ends where it is part of the run: [(tee, run port 1, run port 2, branch port)]."""
    found = []
    for conn in conn_utils.get_connectors(tray):
        tee = _joined_owner(conn)
        if not isinstance(tee, DB.FamilyInstance):
            continue
        ports = conn_utils.get_connectors(tee)
        if len(ports) != 3:
            continue
        for i in range(3):
            branch, r1, r2 = ports[i], ports[i - 2], ports[i - 1]
            if r1.CoordinateSystem.BasisZ.DotProduct(r2.CoordinateSystem.BasisZ) < -0.999:
                owner = _joined_owner(branch)
                if owner is None or owner.Id != tray.Id:
                    found.append((tee, r1, r2, branch))
                break
    return found


def _find_cross(a, click_a, b, click_b, align_tol):
    """(new tray, tee, ports, plan) when one tray aims at a tee on the other, else None."""
    for main, new, click in ((a, b, click_b), (b, a, click_a)):
        for tee, r1, r2, branch in _tray_tees(main):
            ports = (r1, r2, branch)
            owners = [_joined_owner(p) for p in ports]
            if any(o is not None and o.Id == new.Id for o in owners):
                continue
            line = _line(new)
            plan = trim_geometry.plan_cross(
                _pt(r1.Origin), _pt(r2.Origin), _pt(branch.Origin), _pt(branch.CoordinateSystem.BasisZ),
                _pt(line.GetEndPoint(0)), _pt(line.GetEndPoint(1)), _size(new),
                _pt(click) if click is not None else None, align_tol)
            if plan is None:
                continue
            for o in owners:
                if not isinstance(o, CableTray):
                    raise trim_geometry.TrimError(
                        u"Tê {} phải nối trực tiếp với 3 máng mới đổi được thành chữ thập.".format(tee.Id.Value))
                if o.Pinned:
                    raise trim_geometry.TrimError(u"Máng {} đang bị ghim (Pin).".format(o.Id.Value))
            if tee.Pinned:
                raise trim_geometry.TrimError(u"Tê {} đang bị ghim (Pin).".format(tee.Id.Value))
            _check_movable(new, {'action': 'trim', 'moved': plan['moved']})
            return new, tee, ports, plan
    return None


def _tee_to_cross(doc, cross, main, move, title):
    """Replace a cable tray tee by a cross fed by the new tray, in one Undo step.

    ``move``: how the new tray may be shifted onto the tee: 'branch' (with everything joined
    to it), 'free' (only when nothing is joined to it) or None (it must stay still).
    """
    new, tee, ports, plan = cross
    center = _xyz(plan['center'])
    moved_ids = []
    if plan['shift'] is not None:
        if move == 'branch':
            moved_ids = _branch_ids(doc, new, main, ())
        elif move == 'free' and _is_free(new):
            moved_ids = [new.Id.Value]
        else:
            raise trim_geometry.TrimError(
                u"Máng mới lệch trục với Tê nên phải dời. Hãy dùng Align + Trim, chọn máng có Tê trước.")
    trays = [(_joined_owner(p).Id, p.Origin) for p in ports]
    neighbors = mep_graph.neighbors_fn(doc)
    tee_id = tee.Id.Value
    kept_ids = [i for i, _ in trays] + [new.Id]
    before = dict((i.Value, set(neighbors(i.Value)) - set([tee_id])) for i in kept_ids)

    def action():
        if moved_ids:
            from System.Collections.Generic import List
            DB.ElementTransformUtils.MoveElements(
                doc, List[DB.ElementId]([DB.ElementId(i) for i in moved_ids]), _xyz(plan['shift']))
        doc.Delete(tee.Id)
        doc.Regenerate()
        for tray_id, old_end in trays:
            tray = doc.GetElement(tray_id)
            foot = conn_utils.project_on_line(_line(tray), center)
            if foot.DistanceTo(center) > CONN_TOL:
                raise RuntimeError(u"Trục máng {} không đi qua tâm Tê.".format(tray_id.Value))
            _move_curve_end(tray, old_end, foot)
        _apply(doc, new, {'action': 'trim', 'keep': plan['keep'], 'moved': plan['moved']},
               conn_utils.project_on_line(_line(new), center))
        run1, run2, branch = [doc.GetElement(i) for i, _ in trays]
        for order in ((run1, run2, branch, new), (run1, run2, new, branch)):
            fit = _try_subtx(doc, lambda: doc.Create.NewCrossFitting(*[_end_connector(e, center) for e in order]))
            if fit is not None:
                return [fit.Id]
        raise RuntimeError(u"Revit không tạo được chữ thập, đã giữ lại Tê cũ. "
                           u"Kiểm tra Cable Tray Type đã gán Cross và cỡ máng phù hợp.")

    def verify(ids):
        if not _connected_fitting(doc.GetElement(ids[0])):
            raise RuntimeError(u"Chữ thập bị xóa hoặc còn đầu chưa nối.")
        for eid, old in before.items():
            if doc.GetElement(DB.ElementId(eid)) is None or not old <= set(neighbors(eid)):
                raise RuntimeError(u"Máng {} bị mất kết nối sẵn có.".format(eid))

    return atomic(doc, title, action, verify)


def trim_pair(doc, a, click_a, b, click_b, move_branch=None, align_tol=ALIGN_TOL, title=TITLE, straight=False):
    """Join ``a`` and ``b`` in one Undo step. Returns list of new fitting ids.

    Giữa thân: ống gió đặt Tap, ống nước và máng đặt Tê. Máng nhắm vào Tê có sẵn, đối diện
    nhánh cũ, thì đổi Tê thành chữ thập.
    Hai ống đang nối sẵn với nhau (qua co/côn/đoạn ống) thì gỡ mối nối cũ rồi nối lại.
    Trục lệch nhau tới ``align_tol`` (30 mm): dời nguyên ống đang hở (ưu tiên ống thứ hai) cho trục
    gặp nhau; có ``move_branch`` ('a'/'b') thì dời ống đó cùng cả nhánh nối với nó.
    ``straight``: hai ống song song thì dời ``b`` về thẳng hàng rồi nối vào đầu ``a``.
    """
    _check_pair(a, b)
    chain = mep_graph.joint_chain(doc, a, b)
    if chain is None and isinstance(a, CableTray):
        cross = _find_cross(a, click_a, b, click_b, align_tol)
        if cross is not None:
            new_is_b = cross[0].Id == b.Id
            move = 'free' if move_branch is None else (
                'branch' if move_branch == ('b' if new_is_b else 'a') else None)
            return _tee_to_cross(doc, cross, a if new_is_b else b, move, title)
    released = set(chain or ()) | (set([a.Id.Value, b.Id.Value]) if chain is not None else set())
    plan = plan_pair(a, click_a, b, click_b, released, move_branch, align_tol, straight)
    if move_branch and plan['align'] is not None:
        mover, other = (a, b) if plan['align'][0] == 'a' else (b, a)
        branch = _branch_ids(doc, mover, other, released)
    else:
        branch = None

    direct_pairs = []

    def action():
        fittings = []

        def join(left, ports, right, other_ports, point, keep_left, keep_right):
            angle = None
            if len(ports) == len(other_ports) == 1:
                angle = trim_geometry.elbow_deflection_deg(_pt(keep_left), _pt(point), _pt(keep_right))
            fit, pair = _join(doc, left, ports, right, other_ports, angle)
            if pair:
                direct_pairs.append(pair)
            else:
                fittings.append(fit.Id)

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

        def kept(elem, entry):
            if entry['action'] == 'trim':
                return _line(elem).GetEndPoint(entry['keep'])

        keep_a, keep_b = kept(a, plan['a']), kept(b, plan['b'])
        riser = plan['riser']
        if riser is None:
            point = _xyz(plan['a']['point'])
            ca = _apply(doc, a, plan['a'], point, direct_pairs)
            cb = _apply(doc, b, plan['b'], point, direct_pairs)
            join(a, ca, b, cb, point, keep_a, keep_b)
        else:
            pa, pb = _xyz(riser[0]), _xyz(riser[1])
            riser_id = DB.ElementTransformUtils.CopyElement(doc, a.Id, DB.XYZ.Zero)[0]
            riser_elem = doc.GetElement(riser_id)
            riser_elem.Location.Curve = DB.Line.CreateBound(pa, pb)
            doc.Regenerate()
            ca = _apply(doc, a, plan['a'], pa, direct_pairs)
            cb = _apply(doc, b, plan['b'], pb, direct_pairs)
            join(a, ca, riser_elem, [_end_connector(riser_elem, pa)], pa, keep_a, pb)
            join(b, cb, riser_elem, [_end_connector(riser_elem, pb)], pb, keep_b, pa)
        return fittings

    def verify(ids):
        for fid in ids:
            if not _connected_fitting(doc.GetElement(fid)):
                raise RuntimeError(u"Phụ kiện {} bị xóa hoặc còn đầu chưa nối.".format(fid.Value))
        for aid, bid, pt in direct_pairs:
            left = _end_connector(doc.GetElement(aid), pt)
            right = _end_connector(doc.GetElement(bid), pt)
            if not left.IsConnectedTo(right):
                raise RuntimeError(u"Mất kết nối giữa {} và {}.".format(aid.Value, bid.Value))

    return atomic(doc, title, action, verify)


def _pick(uidoc, prompt, cls=None):
    ref = uidoc.Selection.PickObject(UI.Selection.ObjectType.Element, _CurveFilter(cls), prompt)
    return uidoc.Document.GetElement(ref.ElementId), ref.GlobalPoint


def align_trim_pair(doc, main, click_main, branch, click_branch):
    """Align Branch rồi Trim trong một Undo: ``main`` đứng yên, ``branch`` dời cùng cả nhánh nối với nó.

    Dời theo đoạn vuông góc chung của hai trục nên giữ nguyên góc và độ dốc, như Align Branch.
    Hai tuyến song song (vd chỉ khác cao độ): nhánh dời về thẳng hàng rồi nối vào đầu ``main``.
    """
    return trim_pair(doc, main, click_main, branch, click_branch,
                     move_branch='b', align_tol=ANY_GAP, title=ALIGN_TITLE, straight=True)


def _run_loop(uidoc, title, first_prompt, second_prompt, handle, retry=None):
    """Pick pairs until ESC; prompts are formatted with the live tally."""
    from pyrevit import forms
    counts = pick_loop.Counts()

    def pick_pair():
        tally = counts.text()
        a, click_a = _pick(uidoc, first_prompt.format(tally))
        b, click_b = _pick(uidoc, second_prompt.format(tally), type(a))
        return (a, click_a, b, click_b)

    def on_error(pair, ex):
        if isinstance(ex, trim_geometry.TrimError):
            forms.alert(u"{}".format(ex), title=title)
        else:
            forms.alert(u"Không nối được, đã hoàn tác.\n{}".format(ex), title=title)

    pick_loop.run_with_review(
        pick_pair, handle, OperationCanceledException,
        review=lambda queue: pick_review_ui.review(queue, title), retry=retry,
        on_error=on_error, counts=counts)
    pick_review_ui.summary(counts, title)


def run(uidoc):
    doc = uidoc.Document

    def handle(pair):
        try:
            trim_pair(doc, *pair)
        except trim_geometry.AlignBlocked as ex:
            raise pick_loop.Defer(u"ống {} – {}: lệch trục {:.0f} mm, cả hai ống đang nối".format(
                pair[0].Id.Value, pair[2].Id.Value, ex.gap * 304.8), MOVE_OPTIONS)

    def retry(pair, key):
        trim_pair(doc, *pair, move_branch=key)

    _run_loop(
        uidoc, TITLE,
        u"Trim [{}]: chọn ống gió, ống nước hoặc máng cáp (Cable Tray) thứ nhất (click phía cần giữ) — ESC để kết thúc",
        u"Trim [{}]: chọn ống hoặc máng cáp (Cable Tray) thứ hai cùng loại (click phía cần giữ)",
        handle, retry)


def run_align(uidoc):
    doc = uidoc.Document
    _run_loop(
        uidoc, ALIGN_TITLE,
        u"Align + Trim [{}]: chọn ống/máng CHÍNH đứng yên (click phía cần giữ) — ESC để kết thúc",
        u"Align + Trim [{}]: chọn ống/máng NHÁNH cùng loại cần dời và nối (click phía cần giữ)",
        lambda pair: align_trim_pair(doc, *pair))
