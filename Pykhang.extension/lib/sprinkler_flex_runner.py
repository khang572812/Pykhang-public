# -*- coding: utf-8 -*-
"""Sprinkler -> FlexPipe -> selected nipple -> rigid branch -> tee.

All mutations live in a caller-owned transaction. run_connection owns one Undo
group and verifies physical links again after Commit before assimilating it.
"""
from __future__ import division, unicode_literals

import traceback

from System.Collections.Generic import List
from pyrevit import DB
from Autodesk.Revit.DB.Plumbing import Pipe, FlexPipe, PlumbingUtils

import conn_utils as cu
import pipe_accessory_runner as accessory
import sprinkler_flex_rules as rules
from duct_split_taps import _geometry_points
from hvac_connection_revit import (RecordingFailurePreprocessor,
                                   verify_elements_connected,
                                   safe_rollback_tx, safe_rollback_tg)
from unit_converter import mm_to_feet


def _tuple(point):
    return (point.X, point.Y, point.Z)


def _xyz(point):
    return DB.XYZ(*point)


def _ports(elem, open_only=False):
    return cu.get_connectors(elem, domain=DB.Domain.DomainPiping, open_only=open_only)


def _nearest(elem, point, open_only=False):
    ports = _ports(elem, open_only)
    if not ports:
        raise ValueError("Phần tử {} không có connector ống phù hợp.".format(cu.get_id_val(elem.Id)))
    return min(ports, key=lambda c: c.Origin.DistanceTo(point))


def _id(elem):
    return elem.Id


def _link(pairs, a, b):
    pairs.append((_id(a), _id(b)))


def _pipe(doc, system, pipe_type, level, a, b, diameter):
    result = Pipe.Create(doc, system, pipe_type, level, a, b)
    cu.set_diameter(result, diameter)
    doc.Regenerate()
    return result


def _open_endpoint(main, point):
    port = _nearest(main, point)
    if port.Origin.DistanceTo(point) > mm_to_feet(0.5) or port.IsConnected:
        raise ValueError("Đầu ống đã kết nối hoặc không có connector hở; không thể tạo co tại đây.")
    return port


def _main_junction(doc, main, branch, point, endpoint):
    if endpoint is not None:
        junction = doc.Create.NewElbowFitting(_open_endpoint(main, point), _nearest(branch, point))
        segments = [main.Id]
    else:
        other_id = PlumbingUtils.BreakCurve(doc, main.Id, point)
        other = doc.GetElement(other_id)
        if other is None:
            raise ValueError("Không thể chia ống chính tại điểm chọn.")
        doc.Regenerate()
        junction = doc.Create.NewTeeFitting(_nearest(main, point), _nearest(other, point), _nearest(branch, point))
        segments = [main.Id, other.Id]
    doc.Regenerate()
    return junction, segments


def _far_connections(main):
    result = []
    for c in _ports(main):
        peers = []
        for peer in c.AllRefs:
            if (peer.Owner.Id != main.Id and peer.Domain == DB.Domain.DomainPiping
                    and peer.ConnectorType in (DB.ConnectorType.End, DB.ConnectorType.Curve, DB.ConnectorType.Physical)):
                if c.IsConnectedTo(peer):
                    peers.append(peer.Owner.Id)
        result.append((c.Origin, peers))
    return result


def _nipple_ends(nipple):
    ports = _ports(nipple)
    if len(ports) != 2:
        raise ValueError("Kép cần đúng hai connector ống.")
    options = DB.Options()
    options.DetailLevel = DB.ViewDetailLevel.Fine
    geometry = nipple.get_Geometry(options)
    if geometry is None:
        raise ValueError("Không đọc được hình học kép để xác định đầu đai ốc.")
    vertices = (_tuple(p) for p in _geometry_points(geometry))
    outlet_index = rules.nut_end_index(_tuple(ports[0].Origin), _tuple(ports[1].Origin), vertices)
    return ports[1 - outlet_index], ports[outlet_index]


def _flex_target(doc, owner, system, pipe_type, level, diameter, axis=None):
    """Use pipe routing to create a reducer, then replace the temporary pipe with flex."""
    port = _ports(owner, True)[0]
    head_diameter = port.Radius * 2
    if abs(head_diameter - diameter) <= mm_to_feet(0.5):
        return owner
    origin = port.Origin
    temporary = _pipe(doc, system, pipe_type, level, origin,
                      origin + port.CoordinateSystem.BasisZ * mm_to_feet(300), diameter)
    try:
        reducer = doc.Create.NewTransitionFitting(_nearest(temporary, origin, True),
                                                 _ports(owner, True)[0])
    except Exception as exc:
        raise ValueError("Không tạo được côn chuyển từ ống mềm {:.1f} mm sang đầu nối {:.1f} mm. "
                         "Kiểm tra Transitions trong Routing Preferences của Pipe Type. Chi tiết: {}".format(
                             diameter * 304.8, head_diameter * 304.8, exc))
    if reducer is None:
        raise ValueError("Revit không trả về côn chuyển cho đầu nối.")
    reducer_id = reducer.Id
    doc.Regenerate()
    doc.Delete(temporary.Id)
    doc.Regenerate()
    reducer = doc.GetElement(reducer_id)
    if reducer is None or not verify_elements_connected(reducer, owner):
        raise ValueError("Côn chuyển chưa nối vật lý vào đầu nối.")
    ports = _ports(reducer)
    free = _ports(reducer, True)
    if (len(ports) != 2 or len(free) != 1
            or any(c.Shape != DB.ConnectorProfileType.Round for c in ports)
            or abs(free[0].Radius * 2 - diameter) > mm_to_feet(0.5)
            or (free[0].CoordinateSystem.BasisZ.Z if axis is None
                else free[0].CoordinateSystem.BasisZ.DotProduct(axis)) < 0.99):
        raise ValueError("Côn chuyển không có đầu ra tròn đúng hướng, đúng cỡ ống mềm.")
    return reducer


def verify(doc, result):
    for a_id, b_id in result["pairs"]:
        if not verify_elements_connected(doc.GetElement(a_id), doc.GetElement(b_id)):
            raise ValueError("Chuỗi nối bị hở giữa {} và {}.".format(cu.get_id_val(a_id), cu.get_id_val(b_id)))
    for eid in result["closed"]:
        elem = doc.GetElement(eid)
        if elem is None or not _ports(elem) or any(not c.IsConnected for c in _ports(elem)):
            raise ValueError("Cụm mới tạo còn đầu nối hở.")
    for eid, port_id, peer_id in result.get("port_links", []):
        ports = [c for c in _ports(doc.GetElement(eid)) if c.Id == port_id]
        if len(ports) != 1 or not any(ref.Owner.Id == peer_id and ports[0].IsConnectedTo(ref)
                                      for ref in ports[0].AllRefs):
            raise ValueError("Kép bị đảo đầu: đầu đai ốc phải nối ống mềm, đầu ren nối tê/co.")
    # BreakCurve must preserve the original far-end peers, on either new segment.
    segments = [doc.GetElement(eid) for eid in result["main_segments"]]
    for segment in segments:
        if segment is None or abs(cu.get_diameter(segment) - result["main_diameter"]) > mm_to_feet(0.5):
            raise ValueError("Đường kính ống chính bị thay đổi khi tạo fitting.")
    for point, peers in result["far"]:
        matches = [(seg, c) for seg in segments if seg is not None
                   for c in _ports(seg) if c.Origin.DistanceTo(point) < mm_to_feet(0.5)]
        if len(matches) != 1:
            raise ValueError("Đầu xa của ống chính đã bị dịch chuyển.")
        for peer_id in peers:
            if not verify_elements_connected(matches[0][0], doc.GetElement(peer_id)):
                raise ValueError("Kết nối đầu xa của ống chính bị thay đổi.")
    for eid in result["sized"]:
        for c in _ports(doc.GetElement(eid)):
            if c.Shape != DB.ConnectorProfileType.Round or abs(c.Radius * 2 - result["diameter"]) > mm_to_feet(0.5):
                raise ValueError("Đường kính connector không khớp đường kính đã chọn.")
    spr = doc.GetElement(result["sprinkler_id"])
    matching = [c for c in _ports(spr) if c.Origin.DistanceTo(result["sprinkler_origin"]) < mm_to_feet(0.5)]
    if (len(matching) != 1
            or matching[0].CoordinateSystem.BasisZ.DotProduct(result["sprinkler_direction"]) < 0.999
            or abs(matching[0].Radius * 2 - result["sprinkler_diameter"]) > mm_to_feet(0.5)):
        raise ValueError("Đầu phun bị dịch chuyển, xoay hoặc đổi cỡ khi nối.")


def is_open_fitting(elem):
    return (isinstance(elem, DB.FamilyInstance) and elem.Category is not None
            and cu.get_id_val(elem.Category.Id) == int(DB.BuiltInCategory.OST_PipeFitting)
            and len(_ports(elem, True)) == 1)


def _is_vertical_open(elem):
    if not isinstance(elem, Pipe) or not isinstance(elem.Location.Curve, DB.Line):
        return False
    return abs(elem.Location.Curve.Direction.Z) > 0.99 and len(_ports(elem, True)) > 0


def _elbow_on_vertical(doc, pipe, system, pick_point, sprinkler_origin):
    """Open end of a vertical pipe -> elbow turned horizontally toward the head."""
    port = min(_ports(pipe, True), key=lambda c: c.Origin.DistanceTo(pick_point))
    origin = port.Origin
    flat = DB.XYZ(sprinkler_origin.X - origin.X, sprinkler_origin.Y - origin.Y, 0)
    if flat.GetLength() < mm_to_feet(10):
        raise ValueError("Đầu phun nằm ngay dưới ống đứng; không xác định được hướng co.")
    direction = flat.Normalize()
    temporary = _pipe(doc, system, pipe.GetTypeId(), pipe.ReferenceLevel.Id, origin,
                      origin + direction * mm_to_feet(300), cu.get_diameter(pipe))
    elbow = doc.Create.NewElbowFitting(port, _nearest(temporary, origin))
    doc.Regenerate()
    elbow_id = elbow.Id
    doc.Delete(temporary.Id)
    doc.Regenerate()
    elbow = doc.GetElement(elbow_id)
    if elbow is None or len(_ports(elbow, True)) != 1:
        raise ValueError("Không tạo được co ngang tại đầu ống đứng.")
    if _ports(elbow, True)[0].CoordinateSystem.BasisZ.DotProduct(direction) < 0.99:
        raise ValueError("Co tạo ra không quay đúng hướng đầu phun.")
    return elbow


def _build_from_fitting(doc, sprinkler, fitting, options, pick_point=None):
    """Type 1 on an existing elbow (or a vertical pipe's open end, which gets a new
    horizontal elbow): nipple on the open port, then flex to the head."""
    if fitting.Pinned or fitting.GroupId != DB.ElementId.InvalidElementId:
        raise ValueError("Co đang ghim hoặc nằm trong Group.")
    if sprinkler.Category is None or cu.get_id_val(sprinkler.Category.Id) != int(DB.BuiltInCategory.OST_Sprinklers):
        raise ValueError("Chọn đúng đầu phun Sprinkler.")
    ports = _ports(sprinkler, True)
    if len(ports) != 1:
        raise ValueError("Đầu phun cần đúng một connector ống đang hở.")
    spr_port = ports[0]
    if spr_port.Shape != DB.ConnectorProfileType.Round or spr_port.CoordinateSystem.BasisZ.Z < 0.99:
        raise ValueError("Chỉ hỗ trợ đầu phun có connector tròn hướng lên.")
    host = fitting if isinstance(fitting, Pipe) else None
    for c in _ports(fitting) if host is None else ():
        for ref in c.AllRefs:
            if isinstance(ref.Owner, Pipe) and c.IsConnectedTo(ref):
                host = ref.Owner
    if host is None:
        raise ValueError("Co cần nối với ít nhất một ống để lấy System/Type/Level.")
    system = cu.get_system_type_id_strict(host)
    system_type = doc.GetElement(system)
    if system_type is None or not str(system_type.SystemClassification).startswith("FireProtect"):
        raise ValueError("Ống nối với co cần có System Type chữa cháy (Fire Protection).")
    level = host.ReferenceLevel.Id
    diameter = mm_to_feet(rules.positive_mm(options["diameter_mm"], "Đường kính"))
    symbol = doc.GetElement(options["nipple_id"])
    flex_type = doc.GetElement(options["flex_id"])
    if not isinstance(symbol, DB.FamilySymbol) or symbol.Category is None or cu.get_id_val(symbol.Category.Id) != int(DB.BuiltInCategory.OST_PipeFitting):
        raise ValueError("Type kép đã chọn không còn hợp lệ.")
    if not isinstance(flex_type, DB.Plumbing.FlexPipeType):
        raise ValueError("Type ống mềm đã chọn không còn hợp lệ.")
    extra = {"far": [], "main_segments": [], "main_diameter": 0.0,
             "sprinkler_origin": spr_port.Origin, "sprinkler_direction": spr_port.CoordinateSystem.BasisZ,
             "sprinkler_diameter": spr_port.Radius * 2}
    target = _flex_target(doc, sprinkler, system, host.GetTypeId(), level, diameter)
    pairs, closed = [], []
    if pick_point is not None:
        elbow = _elbow_on_vertical(doc, host, system, pick_point, extra["sprinkler_origin"])
        _link(pairs, host, elbow)
        closed.append(elbow.Id)
        fitting = elbow
    open_port = _ports(fitting, True)[0]
    direction = open_port.CoordinateSystem.BasisZ
    anchor = _flex_target(doc, fitting, system, host.GetTypeId(), level, diameter, direction)
    if anchor.Id != fitting.Id:
        _link(pairs, fitting, anchor)
        closed.append(anchor.Id)
    start = _ports(anchor, True)[0].Origin
    return _attach(doc, anchor, start, direction, target, sprinkler, symbol, flex_type, system, level,
                   diameter, options, pairs, closed, extra)


def build(doc, sprinkler, main, pick_point, mode, options):
    """Build one assembly. Inputs are model elements from the current selection."""
    if mode == 1 and is_open_fitting(main):
        return _build_from_fitting(doc, sprinkler, main, options)
    if mode == 1 and _is_vertical_open(main):
        return _build_from_fitting(doc, sprinkler, main, options, pick_point)
    if not isinstance(main, Pipe) or not isinstance(main.Location.Curve, DB.Line):
        raise ValueError("Chọn ống chính Pipe thẳng.")
    if main.Pinned or main.GroupId != DB.ElementId.InvalidElementId:
        raise ValueError("Ống chính đang ghim hoặc nằm trong Group.")
    if sprinkler.Category is None or cu.get_id_val(sprinkler.Category.Id) != int(DB.BuiltInCategory.OST_Sprinklers):
        raise ValueError("Chọn đúng đầu phun Sprinkler.")
    ports = _ports(sprinkler, True)
    if len(ports) != 1:
        raise ValueError("Đầu phun cần đúng một connector ống đang hở.")
    spr_port = ports[0]
    sprinkler_origin = spr_port.Origin
    sprinkler_direction = spr_port.CoordinateSystem.BasisZ
    if spr_port.Shape != DB.ConnectorProfileType.Round or spr_port.CoordinateSystem.BasisZ.Z < 0.99:
        raise ValueError("Chỉ hỗ trợ đầu phun có connector tròn hướng lên.")
    sprinkler_diameter = spr_port.Radius * 2
    diameter = mm_to_feet(rules.positive_mm(options["diameter_mm"], "Đường kính"))
    system = cu.get_system_type_id_strict(main)
    system_type = doc.GetElement(system)
    if system_type is None or not str(system_type.SystemClassification).startswith("FireProtect"):
        raise ValueError("Ống chính cần có System Type chữa cháy (Fire Protection).")
    level = main.ReferenceLevel.Id
    pipe_type = main.GetTypeId()
    main_diameter = cu.get_diameter(main)
    curve = main.Location.Curve
    route = rules.layout(_tuple(curve.GetEndPoint(0)), _tuple(curve.GetEndPoint(1)),
                         _tuple(pick_point), _tuple(spr_port.Origin), mode,
                         options["rise_mm"], options["branch_mm"], allow_endpoint=(mode == 1),
                         open_ends=tuple(not _nearest(main, curve.GetEndPoint(i)).IsConnected for i in (0, 1)),
                         clamp=True)
    q = _xyz(route["tee"])
    endpoint = route.get("endpoint")
    if endpoint is not None:
        _open_endpoint(main, q)
    symbol = doc.GetElement(options["nipple_id"])
    flex_type = doc.GetElement(options["flex_id"])
    if not isinstance(symbol, DB.FamilySymbol) or symbol.Category is None or cu.get_id_val(symbol.Category.Id) != int(DB.BuiltInCategory.OST_PipeFitting):
        raise ValueError("Type kép đã chọn không còn hợp lệ.")
    if not isinstance(flex_type, DB.Plumbing.FlexPipeType):
        raise ValueError("Type ống mềm đã chọn không còn hợp lệ.")
    target = _flex_target(doc, sprinkler, system, pipe_type, level, diameter)

    direction = _xyz(route["direction"])
    corners = [_xyz(p) for p in route["corners"]]
    path = [q] + corners
    # Temporary last leg lets Revit determine the actual tee/elbow port position.
    path.append(path[-1] + direction * mm_to_feet(300))
    far = _far_connections(main)
    if endpoint is not None:
        # An elbow trims the clicked end; only the untouched far end must stay fixed.
        far = [(point, peers) for point, peers in far if point.DistanceTo(q) > mm_to_feet(0.5)]
    legs = [_pipe(doc, system, pipe_type, level, a, b, main_diameter if endpoint is not None else diameter)
            for a, b in zip(path, path[1:])]
    pairs = []
    fittings = []
    for index in range(len(legs) - 1, 0, -1):
        point = path[index]
        elbow = doc.Create.NewElbowFitting(_nearest(legs[index - 1], point),
                                           _nearest(legs[index], point))
        doc.Regenerate()
        fittings.append(elbow)
        _link(pairs, legs[index - 1], elbow)
        if index != len(legs) - 1:
            _link(pairs, elbow, legs[index])
    junction, main_segments = _main_junction(doc, main, legs[0], q, endpoint)
    for identifier in main_segments:
        pairs.append((identifier, junction.Id))
    if corners:
        _link(pairs, junction, legs[0])
    anchor = fittings[0] if fittings else junction
    temporary = legs[-1]
    # Keep only the fitting port which was physically connected to the temporary leg.
    anchor_port = None
    for c in _ports(anchor):
        if any(ref.Owner.Id == temporary.Id and c.IsConnectedTo(ref) for ref in c.AllRefs):
            anchor_port = c
            break
    if anchor_port is None:
        raise ValueError("Không tìm được đầu fitting để đặt kép.")
    start = anchor_port.Origin
    if anchor_port.CoordinateSystem.BasisZ.DotProduct(direction) < 0.99:
        raise ValueError("Routing fitting không tạo được hướng đầu ra yêu cầu.")
    doc.Delete(temporary.Id)
    doc.Regenerate()
    if doc.GetElement(anchor.Id) is None:
        raise ValueError("Fitting bị mất khi bỏ đoạn ống tạm.")
    if endpoint is not None:
        adapter = _flex_target(doc, anchor, system, pipe_type, level, diameter)
        if adapter.Id != anchor.Id:
            _link(pairs, anchor, adapter)
            fittings.append(adapter)
            anchor = adapter
            start = _ports(anchor, True)[0].Origin

    closed = [junction.Id] + [f.Id for f in fittings] + [p.Id for p in legs[:-1]]
    return _attach(doc, anchor, start, direction, target, sprinkler, symbol, flex_type, system, level,
                   diameter, options, pairs, closed,
                   {"far": far, "main_segments": main_segments, "main_diameter": main_diameter,
                    "sprinkler_origin": sprinkler_origin, "sprinkler_direction": sprinkler_direction,
                    "sprinkler_diameter": sprinkler_diameter})


def _attach(doc, anchor, start, direction, target, sprinkler, symbol, flex_type, system, level,
            diameter, options, pairs, closed, extra):
    """Nipple on anchor's open port along direction, then flex to the sprinkler target."""
    piece = accessory._drop_piece(doc, symbol, start, diameter)
    nipple = piece["fi"]
    dn = nipple.LookupParameter("DN")
    if dn is not None and not dn.IsReadOnly and dn.StorageType == DB.StorageType.Double:
        if dn.Definition.GetDataType() == DB.SpecTypeId.Length:
            dn.Set(diameter)
            doc.Regenerate()
            piece = accessory._read_two_end_geometry(nipple)
    nipple_ports = _ports(nipple)
    if len(nipple_ports) != 2 or any(c.Shape != DB.ConnectorProfileType.Round for c in nipple_ports):
        raise ValueError("Family kép cần hai connector ống tròn.")
    if nipple_ports[0].CoordinateSystem.BasisZ.DotProduct(nipple_ports[1].CoordinateSystem.BasisZ) > -0.999:
        raise ValueError("Hai connector kép phải thẳng hàng, ngược hướng.")
    if abs(nipple_ports[0].CoordinateSystem.BasisZ.DotProduct(piece["dir"])) < 0.999:
        raise ValueError("Trục connector kép không trùng với trục nối hai đầu.")
    inlet, outlet = _nipple_ends(nipple)
    inlet_id, outlet_id = inlet.Id, outlet.Id
    # Use the actual threaded-to-nut axis, never ConnectorSet iteration order.
    piece["dir"] = (outlet.Origin - inlet.Origin).Normalize()
    piece = accessory._aim_piece(doc, piece, direction,
                                 start + direction * (piece["len"] / 2), 0.0, direction)
    inlet = next(c for c in _ports(nipple) if c.Id == inlet_id)
    if inlet.Origin.DistanceTo(start) > mm_to_feet(0.5) or inlet.CoordinateSystem.BasisZ.DotProduct(direction) > -0.99:
        raise ValueError("Không căn được connector đầu vào của kép.")
    _nearest(anchor, start, True).ConnectTo(inlet)
    doc.Regenerate()
    outlet_ports = _ports(nipple, True)
    if len(outlet_ports) != 1:
        raise ValueError("Kép không còn đúng một đầu ra hở.")
    outlet = outlet_ports[0]
    if outlet.Id != outlet_id:
        raise ValueError("Đầu ra kép không phải connector phía đai ốc.")
    spr_port = _ports(target, True)[0]
    points = rules.flex_points(_tuple(outlet.Origin), _tuple(spr_port.Origin),
                               _tuple(direction), options["arch_mm"])
    flex = FlexPipe.Create(doc, system, flex_type.Id, level, direction,
                           -spr_port.CoordinateSystem.BasisZ,
                           List[DB.XYZ]([_xyz(p) for p in points]))
    if flex is None:
        raise ValueError("Revit không tạo được FlexPipe.")
    cu.set_diameter(flex, diameter)
    doc.Regenerate()
    _nearest(flex, outlet.Origin, True).ConnectTo(outlet)
    doc.Regenerate()
    _nearest(flex, spr_port.Origin, True).ConnectTo(spr_port)
    doc.Regenerate()
    _link(pairs, anchor, nipple)
    _link(pairs, nipple, flex)
    _link(pairs, flex, target)
    closed = closed + [nipple.Id, flex.Id]
    if target.Id != sprinkler.Id:
        _link(pairs, target, sprinkler)
        closed.append(target.Id)
    result = dict(extra)
    result.update({"pairs": pairs, "closed": closed, "diameter": diameter,
              "sized": [nipple.Id, flex.Id], "sprinkler_id": sprinkler.Id,
              "port_links": [(nipple.Id, inlet_id, anchor.Id), (nipple.Id, outlet_id, flex.Id)]})
    verify(doc, result)
    return result


def run_connection(doc, sprinkler, main, point, mode, options):
    group = DB.TransactionGroup(doc, "Pykhang: Nối ống mềm PCCC kiểu {}".format(mode))
    tx = DB.Transaction(doc, "Sprinkler flex + nipple")
    failures = RecordingFailurePreprocessor()
    try:
        group.Start()
        tx.Start()
        failure_options = tx.GetFailureHandlingOptions()
        failure_options.SetFailuresPreprocessor(failures)
        failure_options.SetClearAfterRollback(True)
        tx.SetFailureHandlingOptions(failure_options)
        result = build(doc, sprinkler, main, point, mode, options)
        if tx.Commit() != DB.TransactionStatus.Committed:
            raise ValueError("Không Commit được cụm nối. {}".format("; ".join(failures.recorded_errors)))
        verify(doc, result)
        if group.Assimilate() != DB.TransactionStatus.Committed:
            raise ValueError("Không hoàn tất được nhóm Undo.")
        return result
    except Exception:
        safe_rollback_tx(tx)
        safe_rollback_tg(group)
        raise
    finally:
        tx.Dispose()
        group.Dispose()


def _batch_pipes(doc, pool):
    """Re-read current surviving main pieces; never collect new branch legs."""
    records = []
    for root, identifiers in pool.items():
        for identifier in identifiers:
            pipe = doc.GetElement(identifier)
            if not isinstance(pipe, Pipe) or pipe.Pinned or pipe.GroupId != DB.ElementId.InvalidElementId:
                continue
            curve = pipe.Location.Curve
            if not isinstance(curve, DB.Line):
                continue
            system = doc.GetElement(cu.get_system_type_id_strict(pipe))
            if system is None or not str(system.SystemClassification).startswith("FireProtect"):
                continue
            records.append({"id": cu.get_id_val(pipe.Id), "element_id": pipe.Id, "root": root,
                            "start": _tuple(curve.GetEndPoint(0)), "end": _tuple(curve.GetEndPoint(1))})
    return records


def run_batch(doc, sprinkler_ids, pipe_ids, mode, options, progress=None):
    """Independent per-head Undo groups; report skips/errors without stopping peers."""
    pool = {cu.get_id_val(eid): [eid] for eid in pipe_ids}
    rows = []
    total = len(sprinkler_ids)
    for index, sprinkler_id in enumerate(sprinkler_ids):
        if progress is not None and not progress(index, total):
            break
        row = {"head": cu.get_id_val(sprinkler_id), "pipe": None, "status": "Bỏ qua", "reason": ""}
        try:
            head = doc.GetElement(sprinkler_id)
            if head is None:
                row["reason"] = "Đầu phun không còn tồn tại."
            else:
                ports = _ports(head)
                if any(c.IsConnected for c in ports):
                    row["reason"] = "Đầu phun đã có kết nối."
                elif len(ports) != 1:
                    row["reason"] = "Đầu phun cần đúng một connector ống."
                else:
                    choice = rules.batch_target(_tuple(ports[0].Origin), _batch_pipes(doc, pool),
                                                mode, options["rise_mm"], options["branch_mm"],
                                                options["radius_mm"])
                    if choice["match"] is None:
                        row["reason"] = choice["reason"]
                        if choice["candidates"]:
                            row["reason"] += " ID tuyến: " + ", ".join(str(eid) for eid in choice["candidates"])
                    else:
                        match = choice["match"]
                        pipe = match["pipe"]
                        row["pipe"] = pipe["id"]
                        # Each call reuses the host's own type/system/size and owns its rollback.
                        result = run_connection(doc, head, doc.GetElement(pipe["element_id"]),
                                                _xyz(match["point"]), mode, options)
                        identifiers = pool[pipe["root"]]
                        known = set(cu.get_id_val(eid) for eid in identifiers)
                        for eid in result["main_segments"]:
                            if cu.get_id_val(eid) not in known:
                                identifiers.append(eid)
                                known.add(cu.get_id_val(eid))
                        row["status"] = "Đã nối"
        except Exception as exc:
            row["status"] = "Lỗi"
            row["reason"] = "{}".format(exc)
            row["traceback"] = traceback.format_exc()
        rows.append(row)
    return {"rows": rows, "remaining": total - len(rows)}
