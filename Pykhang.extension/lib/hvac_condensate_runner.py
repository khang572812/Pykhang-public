# -*- coding: utf-8 -*-
"""
HVAC Condensate Runner - Equipment Drain to Sloped Condensate Route
===================================================================
Native execution for routing a sloped condensate drain pipe from an explicitly
selected Mechanical Equipment piping drain connector through user-picked waypoints.
Rejects hydronic/domestic/fire connectors and system types, requires explicit
port selection when multiple open drain ports exist, propagates inlet fitting errors,
and verifies every link (`equip <-> [inlet <->] pipe[0] <-> elbow[0] <-> pipe[1] ...`),
continuous downward fall, and unchanged unrelated equipment ports after Commit.
"""

from pyrevit import DB
from conn_utils import get_all_connectors
import hvac_connection_rules as rules
import hvac_connection_revit as revit_utils
from hvac_connection_revit import ConnectionError, get_closest_connector


_NON_DRAIN_ROLE_KEYWORDS = (
    "HYDRONIC",
    "DOMESTIC",
    "FIRE",
    "WET",
    "DRY",
    "PREACTION",
    "VENT",
    "UNDEFINED",
    "CHILLED",
    "HEATING",
    "STEAM",
    "GAS",
    "COMPRESSED",
    "COMPRESSOR",
    "FLUSHING",
)

_DRAIN_ROLE_KEYWORDS = (
    "SANITARY",
    "CONDENSATE",
    "DRAIN",
    "OTHERPIPE",
    "FITTING",
    "WASTE",
    "SEWAGE",
    "STORMWATER",
    "NGUNG",
    "THOAT",
)


def is_drain_role_connector(c):
    """
    Return True ONLY if connector `c` has an explicit drain/sanitary/condensate/otherpipe
    PipingSystemType or Classification.
    Returns False if connector has any hydronic/domestic/fire/vent/undefined role OR if its role is unknown.
    """
    if c is None:
        return False
    role_tokens = []
    for attr in ("PipeSystemType", "ConnectorSystemType", "SystemClassification", "classification"):
        try:
            val = getattr(c, attr, None)
            if val is not None:
                role_tokens.append(str(val).upper())
        except Exception:
            pass
    try:
        desc = getattr(c, "Description", None)
        if desc:
            role_tokens.append(str(desc).upper())
    except Exception:
        pass

    if not role_tokens:
        return False

    combined = " ".join(role_tokens)
    for bad in ("HYDRONIC", "DOMESTIC", "FIRE", "WET", "DRY", "PREACTION", "VENT", "UNDEFINED", "CHILLED", "HEATING", "STEAM", "GAS"):
        if bad in combined:
            return False

    for good in ("SANITARY", "CONDENSATE", "DRAIN", "OTHERPIPE", "FITTING", "WASTE", "SEWAGE", "STORMWATER"):
        if good in combined:
            return True

    return False


def is_compatible_condensate_system_type(sys_type_elem):
    """
    Validate that the chosen PipingSystemType element is positively suitable for
    condensate/sanitary/drainage.
    - Rejects any Hydronic, Domestic, Fire Protection, Vent, Undefined, Steam, or Gas system.
    - Requires an explicit positive drainage classification or name token (`SANITARY`,
      `CONDENSATE`, `DRAIN`, `OTHERPIPE`, `WASTE`, `SEWAGE`, `STORMWATER`, `OTHER`).
    - Returns `(False, reason)` when classification/name is unknown or unclassified.
    """
    if sys_type_elem is None:
        return False, "Không tìm thấy PipingSystemType được chọn."
    tokens = []
    for attr in ("SystemClassification", "classification", "Name"):
        try:
            val = getattr(sys_type_elem, attr, None)
            if val is not None:
                tokens.append(str(val).upper())
        except Exception:
            pass
    try:
        p_name = sys_type_elem.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
        if p_name and p_name.HasValue:
            tokens.append(str(p_name.AsString()).upper())
    except Exception:
        pass

    if not tokens:
        return False, "PipingSystemType không có thông tin phân loại (SystemClassification)."

    combined = " ".join(tokens)
    for bad in (
        "HYDRONIC",
        "DOMESTIC",
        "FIRE",
        "WET",
        "DRY",
        "PREACTION",
        "VENT",
        "UNDEFINED",
        "CHILLED",
        "HEATING",
        "STEAM",
        "GAS",
        "COMPRESSOR",
        "FLUSHING",
    ):
        if bad in combined:
            return False, "PipingSystemType '{}' không phải hệ thống thoát nước ngưng / thoát nước (Sanitary/OtherPipe).".format(
                getattr(sys_type_elem, "Name", "")
            )

    for good in ("SANITARY", "CONDENSATE", "DRAIN", "OTHERPIPE", "WASTE", "SEWAGE", "STORMWATER", "OTHER"):
        if good in combined:
            return True, "OK"

    return False, "PipingSystemType '{}' chưa được xác định thuộc hệ thống thoát nước ngưng (Sanitary/Drain/OtherPipe).".format(
        getattr(sys_type_elem, "Name", "")
    )


def get_drain_connector(equip_inst, click_pt=None, chosen_conn_id=None):
    """
    Find a suitable open Piping drain connector on equip_inst.
    - Rejects hydronic/domestic/fire/unknown-role connectors both with and without click_pt.
    - Rejects already-connected connectors.
    - Requires explicit `chosen_conn_id` or `click_pt` when multiple open drain connectors exist.
    """
    if "revit_utils" in globals() and hasattr(revit_utils, "validate_editable_elements"):
        revit_utils.validate_editable_elements(equip_inst)
        piping_conns = revit_utils.get_physical_connectors(equip_inst, domain=DB.Domain.DomainPiping)
    else:
        if getattr(equip_inst, "Pinned", False):
            raise ConnectionError("Thiết bị đang bị ghim (Pinned).")
        all_c = get_all_connectors(equip_inst)
        piping_conns = [c for c in all_c if getattr(c, "Domain", DB.Domain.DomainPiping) == DB.Domain.DomainPiping]

    if not piping_conns:
        raise ConnectionError("Thiết bị không có cổng kết nối ống nước (DomainPiping).")

    drain_conns = [c for c in piping_conns if is_drain_role_connector(c)]
    if not drain_conns:
        raise ConnectionError(
            "Thiết bị chỉ có cổng nước lạnh/nóng (Hydronic/Domestic) hoặc chưa phân loại cổng thoát nước ngưng (Sanitary/Drain/OtherPipe)."
        )

    if chosen_conn_id is not None:
        for c in drain_conns:
            if getattr(c, "Id", None) == chosen_conn_id:
                if c.IsConnected:
                    raise ConnectionError("Cổng thoát nước ngưng được chọn (Id={}) đã kết nối với ống khác.".format(chosen_conn_id))
                return c
        raise ConnectionError("Không tìm thấy cổng thoát nước ngưng Id={} trên thiết bị.".format(chosen_conn_id))

    open_drain_conns = [c for c in drain_conns if not c.IsConnected]
    if not open_drain_conns:
        raise ConnectionError("Tất cả cổng thoát nước ngưng trên thiết bị đều đã được kết nối.")

    if click_pt is not None:
        open_drain_conns.sort(key=lambda c: c.Origin.DistanceTo(click_pt))
        if len(open_drain_conns) > 1:
            d0 = open_drain_conns[0].Origin.DistanceTo(click_pt)
            d1 = open_drain_conns[1].Origin.DistanceTo(click_pt)
            if abs(d0 - d1) < 1e-4:
                raise ConnectionError(
                    "Thiết bị có nhiều cổng thoát nước ngưng đang mở cách đều điểm chọn; vui lòng chọn chính xác cổng cần kết nối."
                )
        return open_drain_conns[0]

    if len(open_drain_conns) > 1:
        raise ConnectionError(
            "Thiết bị có {} cổng thoát nước ngưng đang mở. Vui lòng chỉ định điểm chọn (click_pt) hoặc chọn cổng cụ thể.".format(
                len(open_drain_conns)
            )
        )

    return open_drain_conns[0]


def execute_condensate_route(doc, equip_inst, drain_conn, route_xy_points, sys_type_id, pipe_type_id, level_id, diameter_mm=25.0, slope_percent=1.0):
    """
    Create a continuous downward-sloped condensate pipe route starting at drain_conn.Origin
    and passing through the XY coordinates in route_xy_points.
    slope_percent: e.g. 1.0 for 1% slope (0.01 ratio).
    Connects the first segment to drain_conn and inserts Elbow fittings at each bend.
    """
    revit_utils.validate_editable_elements(equip_inst)
    if drain_conn is None:
        raise ConnectionError("Cổng thoát nước ngưng (drain_conn) không hợp lệ.")
    if getattr(drain_conn, "Domain", None) != DB.Domain.DomainPiping:
        raise ConnectionError("Cổng được chọn không thuộc hệ thống ống nước (DomainPiping).")
    if getattr(drain_conn, "IsConnected", False):
        raise ConnectionError("Cổng thoát nước ngưng đã được kết nối với đối tượng khác.")
    if not is_drain_role_connector(drain_conn):
        raise ConnectionError("Cổng được chọn không phải cổng thoát nước ngưng (Sanitary/Drain/OtherPipe).")

    if not route_xy_points or len(route_xy_points) < 1:
        raise ConnectionError("Cần ít nhất 1 điểm dẫn hướng để vẽ tuyến ống nước ngưng.")

    sys_type_elem = doc.GetElement(sys_type_id) if sys_type_id is not None else None
    ok_sys, sys_msg = is_compatible_condensate_system_type(sys_type_elem)
    if not ok_sys:
        raise ConnectionError(sys_msg)

    pipe_type_elem = doc.GetElement(pipe_type_id) if pipe_type_id is not None else None
    if pipe_type_elem is None:
        raise ConnectionError("Không tìm thấy PipeType được chọn.")

    dia_mm = rules.validate_finite_positive(diameter_mm, "diameter_mm", min_val=15.0, max_val=500.0)
    slope_pct = rules.validate_finite_positive(slope_percent, "slope_percent", min_val=0.1, max_val=20.0)
    slope_ratio = slope_pct / 100.0

    pre_equip_snap = revit_utils.snapshot_connector_states(equip_inst, domain=None)
    drain_conn_id = getattr(drain_conn, "Id", None)

    p0 = drain_conn.Origin
    xy_nodes = [(p0.X, p0.Y)]
    seg_lengths_ft = []

    for idx, pt in enumerate(route_xy_points):
        px, py = float(pt.X), float(pt.Y)
        prev_x, prev_y = xy_nodes[-1]
        dx = px - prev_x
        dy = py - prev_y
        horiz_len_ft = (dx * dx + dy * dy) ** 0.5
        if horiz_len_ft < (100.0 / 304.8):
            raise ConnectionError("Phân đoạn thứ {} quá ngắn (< 100 mm).".format(idx + 1))
        xy_nodes.append((px, py))
        seg_lengths_ft.append(horiz_len_ft)

    elevations_ft = rules.calculate_condensate_elevations(p0.Z, seg_lengths_ft, slope_ratio)
    ok_fall, fall_msg = rules.verify_continuous_downward_fall(elevations_ft)
    if not ok_fall:
        raise ConnectionError("Tuyến ống nước ngưng không đảm bảo độ dốc thoát nước: {}".format(fall_msg))

    nodes_3d = [DB.XYZ(xy_nodes[i][0], xy_nodes[i][1], elevations_ft[i]) for i in range(len(xy_nodes))]

    created_pipes = []
    dia_ft = dia_mm / 304.8
    for i in range(len(nodes_3d) - 1):
        pa = nodes_3d[i]
        pb = nodes_3d[i + 1]
        pipe = DB.Plumbing.Pipe.Create(doc, sys_type_id, pipe_type_id, level_id, pa, pb)
        if pipe is None:
            raise ConnectionError("Không thể tạo đoạn ống nước ngưng thứ {}.".format(i + 1))
        p_dia = pipe.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM)
        if p_dia and not p_dia.IsReadOnly:
            p_dia.Set(dia_ft)
        created_pipes.append(pipe)

    doc.Regenerate()

    # Connect first pipe to equipment drain connector
    c_pipe0_start = get_closest_connector(created_pipes[0], nodes_3d[0])
    if c_pipe0_start is None:
        raise ConnectionError("Không tìm thấy Connector đầu tuyến ống nước ngưng.")

    inlet_fitting = None
    inlet_errors = []
    if abs(drain_conn.Radius * 2.0 - dia_ft) < 1e-3:
        try:
            drain_conn.ConnectTo(c_pipe0_start)
        except Exception as e:
            inlet_errors.append(str(e))
            try:
                inlet_fitting = doc.Create.NewElbowFitting(drain_conn, c_pipe0_start)
            except Exception as e2:
                inlet_errors.append(str(e2))
    else:
        try:
            inlet_fitting = doc.Create.NewTransitionFitting(drain_conn, c_pipe0_start)
        except Exception as e:
            inlet_errors.append(str(e))
            try:
                drain_conn.ConnectTo(c_pipe0_start)
            except Exception as e2:
                inlet_errors.append(str(e2))

    # Connect intermediate elbows
    created_elbows = []
    for i in range(len(created_pipes) - 1):
        node_pt = nodes_3d[i + 1]
        c_prev_end = get_closest_connector(created_pipes[i], node_pt)
        c_next_start = get_closest_connector(created_pipes[i + 1], node_pt)
        if not c_prev_end or not c_next_start:
            raise ConnectionError("Không tìm thấy Connector tại nút chuyển hướng thứ {}.".format(i + 1))
        elbow = doc.Create.NewElbowFitting(c_prev_end, c_next_start)
        if elbow is None:
            raise ConnectionError("Không thể tạo cút (Elbow) tại nút chuyển hướng thứ {}.".format(i + 1))
        created_elbows.append(elbow)

    doc.Regenerate()

    # Post-regeneration verification: equipment drain connector MUST be physically connected
    drain_conn_post = get_closest_connector(equip_inst, nodes_3d[0])
    if drain_conn_post is None or not drain_conn_post.IsConnected:
        detail = "; ".join(inlet_errors) if inlet_errors else "Cổng thoát nước ngưng chưa liên kết với đoạn ống đầu tiên."
        raise ConnectionError("Không thể kết nối vật lý tuyến ống nước ngưng vào thiết bị: {}".format(detail))

    actual_elevs = [nodes_3d[0].Z]
    prev_out_pt = nodes_3d[0]
    for idx, p in enumerate(created_pipes):
        crv = p.Location.Curve
        ep0 = crv.GetEndPoint(0)
        ep1 = crv.GetEndPoint(1)
        if ep0.DistanceTo(prev_out_pt) <= ep1.DistanceTo(prev_out_pt):
            p_in, p_out = ep0, ep1
        else:
            p_in, p_out = ep1, ep0
        z_in = float(p_in.Z)
        z_out = float(p_out.Z)
        if (z_in - z_out) < 1e-5:
            raise ConnectionError("Đoạn ống thứ {} không dốc xuống theo chiều dòng chảy (z_in={:.4f}, z_out={:.4f}).".format(idx + 1, z_in, z_out))
        horiz_len = ((float(p_out.X) - float(p_in.X)) ** 2 + (float(p_out.Y) - float(p_in.Y)) ** 2) ** 0.5
        if horiz_len > 1e-4:
            act_slope = (z_in - z_out) / horiz_len
            if abs(act_slope - slope_ratio) > max(0.002, slope_ratio * 0.25):
                raise ConnectionError(
                    "Đoạn ống thứ {} có độ dốc thực tế ({:.2f}%) sai lệch so với yêu cầu ({:.2f}%).".format(
                        idx + 1, act_slope * 100.0, slope_pct
                    )
                )
        actual_elevs.append(z_out)
        prev_out_pt = p_out

    ok_post, post_msg = rules.verify_continuous_downward_fall(actual_elevs)
    if not ok_post:
        raise ConnectionError("Kiểm tra độ dốc sau khi tạo ống thất bại: {}".format(post_msg))

    return {
        "equip_id": revit_utils.get_id_val(equip_inst),
        "drain_conn_id": drain_conn_id,
        "drain_origin": (float(p0.X), float(p0.Y), float(p0.Z)),
        "inlet_fitting": inlet_fitting,
        "inlet_fitting_id": revit_utils.get_id_val(inlet_fitting) if inlet_fitting is not None else None,
        "pipes": created_pipes,
        "pipe_ids": [revit_utils.get_id_val(p) for p in created_pipes],
        "elbows": created_elbows,
        "elbow_ids": [revit_utils.get_id_val(e) for e in created_elbows],
        "elevations_ft": actual_elevs,
        "slope_percent": slope_pct,
        "diameter_mm": dia_mm,
        "pre_equip_snap": pre_equip_snap,
    }


def verify_condensate_route(doc, res):
    """
    Post-Commit verification for Condensate Route: freshly re-fetches equipment, optional inlet_fitting,
    all pipes, and all elbows from `doc`, verifies every consecutive graph edge via AllRefs and IsConnectedTo,
    orients every pipe from upstream to downstream starting from the equipment drain connector,
    verifies strict downward drop (`z_in > z_out`) and requested slope on every segment,
    and verifies unrelated equipment ports are unchanged.
    """
    if not isinstance(res, dict):
        raise ConnectionError("Kết quả vẽ ống nước ngưng không hợp lệ để hậu kiểm.")

    equip = doc.GetElement(DB.ElementId(int(res["equip_id"])))
    if equip is None:
        raise ConnectionError("Thiết bị không tồn tại sau khi Commit.")

    pipes = [doc.GetElement(DB.ElementId(int(pid))) for pid in res.get("pipe_ids", [])]
    if not pipes or any(p is None for p in pipes):
        raise ConnectionError("Một hoặc nhiều đoạn ống nước ngưng không tồn tại sau khi Commit.")

    elbows = [doc.GetElement(DB.ElementId(int(eid))) for eid in res.get("elbow_ids", [])]
    if any(e is None for e in elbows):
        raise ConnectionError("Một hoặc nhiều phụ kiện Elbow nước ngưng không tồn tại sau khi Commit.")

    inlet_id = res.get("inlet_fitting_id")
    if inlet_id is not None:
        inlet_el = doc.GetElement(DB.ElementId(int(inlet_id)))
        if inlet_el is None:
            raise ConnectionError("Phụ kiện nối đầu vào thiết bị không tồn tại sau khi Commit.")
        if not (revit_utils.verify_elements_connected(equip, inlet_el) and revit_utils.verify_elements_connected(inlet_el, pipes[0])):
            raise ConnectionError("Hậu kiểm sau Commit thất bại: Thiết bị <-> Phụ kiện đầu vào <-> Ống số 1 không liên kết vật lý.")
    else:
        if not revit_utils.verify_elements_connected(equip, pipes[0]):
            raise ConnectionError("Hậu kiểm sau Commit thất bại: Thiết bị không liên kết vật lý với đoạn ống nước ngưng đầu tiên.")

    for i in range(len(pipes) - 1):
        if i >= len(elbows):
            raise ConnectionError("Thiếu Elbow giữa đoạn ống {} và {}.".format(i + 1, i + 2))
        eb = elbows[i]
        if not (revit_utils.verify_elements_connected(pipes[i], eb) and revit_utils.verify_elements_connected(eb, pipes[i + 1])):
            raise ConnectionError(
                "Hậu kiểm sau Commit thất bại: Ống {} <-> Elbow {} <-> Ống {} không liên kết vật lý.".format(
                    i + 1, i + 1, i + 2
                )
            )

    def _pt_dist(a, b):
        dx = float(a.X) - float(b.X)
        dy = float(a.Y) - float(b.Y)
        dz = float(a.Z) - float(b.Z)
        return (dx * dx + dy * dy + dz * dz) ** 0.5

    # Determine upstream reference point at equipment drain port
    upstream_pt = None
    drain_cid = res.get("drain_conn_id")
    try:
        for c in revit_utils.get_physical_connectors(equip, domain=DB.Domain.DomainPiping):
            if getattr(c, "Id", None) == drain_cid:
                upstream_pt = c.Origin
                if res.get("drain_origin") is not None:
                    do = res["drain_origin"]
                    if ((float(upstream_pt.X) - do[0]) ** 2 + (float(upstream_pt.Y) - do[1]) ** 2 + (float(upstream_pt.Z) - do[2]) ** 2) ** 0.5 > 1e-2:
                        raise ConnectionError("Vị trí cổng thoát nước ngưng trên thiết bị đã bị dịch chuyển sau khi Commit.")
                break
    except ConnectionError:
        raise
    except Exception:
        pass

    if upstream_pt is None and res.get("drain_origin") is not None:
        do = res["drain_origin"]
        class _Pt(object):
            def __init__(self, x, y, z):
                self.X, self.Y, self.Z = x, y, z
        upstream_pt = _Pt(do[0], do[1], do[2])

    req_slope_pct = res.get("slope_percent")
    req_slope_ratio = (float(req_slope_pct) / 100.0) if req_slope_pct is not None else None

    committed_elevs = []
    for idx, p in enumerate(pipes):
        crv = p.Location.Curve
        ep0 = crv.GetEndPoint(0)
        ep1 = crv.GetEndPoint(1)

        if upstream_pt is not None:
            if _pt_dist(ep0, upstream_pt) <= _pt_dist(ep1, upstream_pt):
                p_in, p_out = ep0, ep1
            else:
                p_in, p_out = ep1, ep0
        elif idx + 1 < len(pipes):
            nxt_crv = pipes[idx + 1].Location.Curve
            nep0 = nxt_crv.GetEndPoint(0)
            nep1 = nxt_crv.GetEndPoint(1)
            d0_to_nxt = min(_pt_dist(ep0, nep0), _pt_dist(ep0, nep1))
            d1_to_nxt = min(_pt_dist(ep1, nep0), _pt_dist(ep1, nep1))
            if d1_to_nxt <= d0_to_nxt:
                p_in, p_out = ep0, ep1
            else:
                p_in, p_out = ep1, ep0
        else:
            p_in, p_out = ep0, ep1

        z_in = float(p_in.Z)
        z_out = float(p_out.Z)
        if idx == 0:
            committed_elevs.append(z_in)
        if (z_in - z_out) < 1e-5:
            raise ConnectionError(
                "Hậu kiểm cao độ sau Commit thất bại: Đoạn ống thứ {} không dốc xuống theo chiều từ thiết bị (z_in={:.4f}, z_out={:.4f}).".format(
                    idx + 1, z_in, z_out
                )
            )
        if req_slope_ratio is not None:
            horiz_len = ((float(p_out.X) - float(p_in.X)) ** 2 + (float(p_out.Y) - float(p_in.Y)) ** 2) ** 0.5
            if horiz_len > 1e-4:
                act_slope = (z_in - z_out) / horiz_len
                if abs(act_slope - req_slope_ratio) > max(0.002, req_slope_ratio * 0.25):
                    raise ConnectionError(
                        "Hậu kiểm độ dốc sau Commit thất bại: Đoạn ống {} có độ dốc {:.2f}% (yêu cầu {:.2f}%).".format(
                            idx + 1, act_slope * 100.0, float(req_slope_pct)
                        )
                    )
        committed_elevs.append(z_out)
        upstream_pt = p_out

    ok_fall, msg = rules.verify_continuous_downward_fall(committed_elevs)
    if not ok_fall:
        raise ConnectionError("Hậu kiểm cao độ sau Commit thất bại: {}".format(msg))

    excl = [res["drain_conn_id"]] if res.get("drain_conn_id") is not None else []
    revit_utils.verify_unrelated_connectors_unchanged(
        equip, res.get("pre_equip_snap"), excluded_conn_ids=excl, domain=None
    )
    return True
