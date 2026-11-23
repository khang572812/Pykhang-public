# -*- coding: utf-8 -*-
"""
HVAC Transition Runner - Direct & Fitting Transition Logic
========================================================
Provides native execution for connecting two coaxial/parallel MEP elements:
  - Supports MEPCurve <-> MEPCurve, MEPCurve <-> FamilyInstance, and FamilyInstance <-> FamilyInstance.
  - Same-size collinear MEPCurves: direct ConnectTo (when coincident and union disabled) or Union fitting
    without deleting either curve, preserving insulation/lining and curve direction.
  - Different-size / offset / FamilyInstance connections: calls NewTransitionFitting in place
    (never moves elements vertically; always passes the MEPCurve connector first when paired with a FamilyInstance).
  - Includes post-Commit verification (`verify_transition_connection`) that freshly re-fetches elements
    and checks `AllRefs`/`IsConnectedTo`, insulation/lining, and preserved far-end peers.
"""

import math
from pyrevit import DB
from conn_utils import get_all_connectors
import hvac_connection_rules as rules
import hvac_connection_revit as revit_utils
from hvac_connection_revit import ConnectionError, get_closest_connector, is_same_size


def get_connector_shape_dims(conn):
    """Return (shape_str, width_ft, height_ft) from a Connector."""
    shape = getattr(conn, "Shape", None)
    if shape == DB.ConnectorProfileType.Round:
        d = conn.Radius * 2.0
        return "ROUND", d, d
    elif shape == DB.ConnectorProfileType.Rectangular:
        return "RECT", conn.Width, conn.Height
    elif shape == DB.ConnectorProfileType.Oval:
        return "OVAL", conn.Width, conn.Height
    return "UNKNOWN", 0.0, 0.0


def _is_mep_curve(elem):
    """Return True if elem is an MEPCurve (Duct/Pipe/etc.) rather than a FamilyInstance."""
    mep_curve_cls = getattr(DB, "MEPCurve", None)
    if mep_curve_cls is not None and isinstance(elem, mep_curve_cls):
        return True
    loc_curve_cls = getattr(DB, "LocationCurve", None)
    return loc_curve_cls is not None and isinstance(getattr(elem, "Location", None), loc_curve_cls)


def _get_curve_object(elem):
    """Return bound LocationCurve.Curve if elem is an MEPCurve with a valid Curve, else None."""
    if not _is_mep_curve(elem):
        return None
    loc = getattr(elem, "Location", None)
    return getattr(loc, "Curve", None)


def _get_connector_axis(elem, conn):
    """Return normalized outward axis vector from connector BasisZ or element LocationCurve."""
    cs = getattr(conn, "CoordinateSystem", None)
    bz = getattr(cs, "BasisZ", None) if cs is not None else None
    if bz is not None:
        length = bz.GetLength() if hasattr(bz, "GetLength") else math.sqrt(bz.X * bz.X + bz.Y * bz.Y + bz.Z * bz.Z)
        if length > 1e-9:
            return bz.Normalize() if hasattr(bz, "Normalize") else bz
    crv = _get_curve_object(elem)
    if crv is not None:
        vec = crv.GetEndPoint(1) - crv.GetEndPoint(0)
        if vec.GetLength() > 1e-9:
            return vec.Normalize()
    return None


def _rebound_curve_keeping_direction(crv, near_origin, new_near_pt):
    """Return DB.Line.CreateBound updating only the near endpoint and preserving curve direction."""
    p0, p1 = crv.GetEndPoint(0), crv.GetEndPoint(1)
    if p1.DistanceTo(near_origin) <= p0.DistanceTo(near_origin):
        return DB.Line.CreateBound(p0, new_near_pt), p0
    return DB.Line.CreateBound(new_near_pt, p1), p1


def _find_other_peer_ids(elem, near_pt):
    """Return distinct Owner integer IDs connected to elem on physical ports other than near_pt."""
    peer_ids = []
    seen = set()
    for c in get_all_connectors(elem):
        if c.Origin.DistanceTo(near_pt) < 1e-3:
            continue
        peer = revit_utils.find_connected_peer_connector(c)
        if peer is not None:
            pid = revit_utils.get_id_val(peer.Owner)
            if pid not in seen:
                seen.add(pid)
                peer_ids.append(pid)
    return peer_ids


def find_facing_open_connectors(elem1, elem2):
    """Find the closest pair of open connectors between elem1 and elem2."""
    c1_list = [c for c in get_all_connectors(elem1) if not c.IsConnected]
    c2_list = [c for c in get_all_connectors(elem2) if not c.IsConnected]
    if not c1_list or not c2_list:
        raise ConnectionError("Một trong hai đối tượng không còn đầu hở (Open Connector) để kết nối.")

    best_pair = None
    min_dist = float("inf")
    for c1 in c1_list:
        for c2 in c2_list:
            d = c1.Origin.DistanceTo(c2.Origin)
            if d < min_dist:
                min_dist = d
                best_pair = (c1, c2)
    return best_pair[0], best_pair[1], min_dist


def execute_transition_connection(
    doc,
    elem1,
    elem2,
    conn1=None,
    conn2=None,
    alignment_mode="CURRENT",
    alignment=None,
    use_union_for_same_size=True,
):
    """
    Execute transition or non-deleting same-size Union/Direct connection between
    two MEP elements (MEPCurve or FamilyInstance) at their current positions.
    """
    if isinstance(conn1, str) and alignment is None:
        conn1 = None

    revit_utils.validate_editable_elements(elem1, elem2)
    if revit_utils.get_id_val(elem1) == revit_utils.get_id_val(elem2):
        raise ConnectionError("Vui lòng chọn 2 đối tượng khác nhau.")

    if not get_all_connectors(elem1) or not get_all_connectors(elem2):
        raise ConnectionError("Đối tượng được chọn không có cổng kết nối MEP hợp lệ.")

    if conn1 is not None and conn2 is not None and hasattr(conn1, "Origin") and hasattr(conn2, "Origin"):
        if getattr(conn1, "IsConnected", False) or getattr(conn2, "IsConnected", False):
            c1, c2, gap_ft = find_facing_open_connectors(elem1, elem2)
        else:
            c1, c2, gap_ft = conn1, conn2, conn1.Origin.DistanceTo(conn2.Origin)
    else:
        c1, c2, gap_ft = find_facing_open_connectors(elem1, elem2)

    if c1.Domain != c2.Domain:
        raise ConnectionError("Hai đối tượng không cùng hệ thống (Domain khác nhau).")

    far_peers_1 = _find_other_peer_ids(elem1, c1.Origin)
    far_peers_2 = _find_other_peer_ids(elem2, c2.Origin)
    ins_1 = revit_utils.capture_duct_insulation_and_lining(doc, elem1)
    ins_2 = revit_utils.capture_duct_insulation_and_lining(doc, elem2)

    v1 = _get_connector_axis(elem1, c1)
    v2 = _get_connector_axis(elem2, c2)
    if v1 is not None and v2 is not None and abs(v1.DotProduct(v2)) < 0.985:
        raise ConnectionError("Hai đầu kết nối không song song với nhau (|dot|={:.3f}).".format(abs(v1.DotProduct(v2))))

    s1, _, _ = get_connector_shape_dims(c1)
    s2, _, _ = get_connector_shape_dims(c2)
    if s1 == "UNKNOWN" or s2 == "UNKNOWN":
        raise ConnectionError("Không hỗ trợ hình dạng tiết diện không xác định cho Transition.")

    crv1 = _get_curve_object(elem1)
    crv2 = _get_curve_object(elem2)
    is_curve_1 = crv1 is not None
    is_curve_2 = crv2 is not None

    # Non-deleting same-size check when both elements are coaxial MEPCurves
    if is_curve_1 and is_curve_2:
        dir1 = (crv1.GetEndPoint(1) - crv1.GetEndPoint(0)).Normalize()
        line1_unbounded = DB.Line.CreateUnbound(crv1.GetEndPoint(0), dir1)
        proj_c2_on_1 = line1_unbounded.Project(c2.Origin).XYZPoint
        lateral_offset_ft = c2.Origin.DistanceTo(proj_c2_on_1)

        if is_same_size(c1, c2) and lateral_offset_ft < 1e-3:
            if gap_ft < 1e-3 and not use_union_for_same_size:
                c1.ConnectTo(c2)
                doc.Regenerate()
                if not revit_utils.verify_elements_connected(elem1, elem2):
                    raise ConnectionError("Không thể kết nối trực tiếp hai đầu ống đồng trục cùng kích thước.")
                return {
                    "type": "direct",
                    "mode": "DIRECT",
                    "fitting": None,
                    "fitting_id": None,
                    "elem1_id": revit_utils.get_id_val(elem1),
                    "elem2_id": revit_utils.get_id_val(elem2),
                    "alignment": "CURRENT",
                    "far_peer_1_ids": far_peers_1,
                    "far_peer_2_ids": far_peers_2,
                    "ins_1": ins_1,
                    "ins_2": ins_2,
                }

            if gap_ft >= 1e-3:
                mid_pt = (c1.Origin + c2.Origin) * 0.5
                new_crv1, p1_far = _rebound_curve_keeping_direction(crv1, c1.Origin, mid_pt)
                new_crv2, p2_far = _rebound_curve_keeping_direction(crv2, c2.Origin, mid_pt)
                if p1_far.DistanceTo(mid_pt) < 1e-3 or p2_far.DistanceTo(mid_pt) < 1e-3:
                    raise ConnectionError("Đoạn ống quá ngắn hoặc chồng lấn để tạo Union Fitting.")
                elem1.Location.Curve = new_crv1
                elem2.Location.Curve = new_crv2
                revit_utils.apply_duct_insulation_and_lining(doc, elem1, ins_1)
                revit_utils.apply_duct_insulation_and_lining(doc, elem2, ins_2)
                doc.Regenerate()
                c1_new = get_closest_connector(elem1, mid_pt)
                c2_new = get_closest_connector(elem2, mid_pt)
            else:
                c1_new, c2_new = c1, c2

            union_fit = doc.Create.NewUnionFitting(c1_new, c2_new)
            if union_fit is None:
                raise ConnectionError("Revit không thể tạo Union Fitting.")
            doc.Regenerate()
            return {
                "type": "union",
                "mode": "UNION",
                "fitting": union_fit,
                "fitting_id": revit_utils.get_id_val(union_fit),
                "elem1_id": revit_utils.get_id_val(elem1),
                "elem2_id": revit_utils.get_id_val(elem2),
                "alignment": "CURRENT",
                "far_peer_1_ids": far_peers_1,
                "far_peer_2_ids": far_peers_2,
                "ins_1": ins_1,
                "ins_2": ins_2,
            }

    c_first, c_second = rules.order_transition_connectors(
        _is_mep_curve(elem1), _is_mep_curve(elem2), c1, c2
    )
    fitting = doc.Create.NewTransitionFitting(c_first, c_second)
    if fitting is None:
        raise ConnectionError("Revit không thể tạo phụ kiện Côn thu (NewTransitionFitting trả về None).")

    doc.Regenerate()

    if not (revit_utils.verify_elements_connected(fitting, elem1) and revit_utils.verify_elements_connected(fitting, elem2)):
        raise ConnectionError("Phụ kiện Transition đã tạo nhưng không kết nối vật lý hoàn chỉnh với cả 2 đối tượng.")

    return {
        "type": "transition_rectangular" if (s1 == "RECT" and s2 == "RECT") else "transition",
        "mode": "TRANSITION",
        "fitting": fitting,
        "fitting_id": revit_utils.get_id_val(fitting),
        "elem1_id": revit_utils.get_id_val(elem1),
        "elem2_id": revit_utils.get_id_val(elem2),
        "alignment": "CURRENT",
        "far_peer_1_ids": far_peers_1,
        "far_peer_2_ids": far_peers_2,
        "ins_1": ins_1,
        "ins_2": ins_2,
    }


def _collect_expected_peer_ids(res, ids_key, single_key):
    peer_ids = list(res.get(ids_key) or [])
    single = res.get(single_key)
    if single is not None and single not in peer_ids:
        peer_ids.append(single)
    return peer_ids


def verify_transition_connection(doc, res):
    """
    Post-Commit verification for TransitionFitting: freshly re-fetches elem1, elem2, and fitting
    from `doc`, verifies AllRefs / IsConnectedTo connectivity, preserved insulation/lining,
    and preserved non-target peer connections on BOTH elements.
    """
    if not isinstance(res, dict):
        raise ConnectionError("Kết quả Transition không hợp lệ để hậu kiểm.")

    mode = res.get("mode")
    el1 = doc.GetElement(DB.ElementId(int(res["elem1_id"]))) if res.get("elem1_id") is not None else None
    el2 = doc.GetElement(DB.ElementId(int(res["elem2_id"]))) if res.get("elem2_id") is not None else None
    if el1 is None or el2 is None:
        raise ConnectionError("Một trong hai đối tượng không tồn tại sau khi Commit (không được xóa đối tượng khi nối).")

    if mode == "DIRECT":
        if not revit_utils.verify_elements_connected(el1, el2):
            raise ConnectionError("Hậu kiểm sau Commit thất bại: Hai đối tượng không kết nối trực tiếp với nhau.")
    else:
        fit = doc.GetElement(DB.ElementId(int(res["fitting_id"]))) if res.get("fitting_id") is not None else None
        if fit is None:
            raise ConnectionError("Phụ kiện Transition/Union không tồn tại sau khi Commit.")
        if not (revit_utils.verify_elements_connected(fit, el1) and revit_utils.verify_elements_connected(fit, el2)):
            raise ConnectionError("Hậu kiểm sau Commit thất bại: Phụ kiện không kết nối vật lý với cả 2 đối tượng.")

    if res.get("ins_1"):
        revit_utils.verify_duct_insulation_and_lining(doc, el1, res["ins_1"])
    if res.get("ins_2"):
        revit_utils.verify_duct_insulation_and_lining(doc, el2, res["ins_2"])

    for pid in _collect_expected_peer_ids(res, "far_peer_1_ids", "far_peer_1_id"):
        p1 = doc.GetElement(DB.ElementId(int(pid)))
        if p1 is not None and not revit_utils.verify_elements_connected(el1, p1):
            raise ConnectionError("Kết nối đầu khác của đối tượng thứ nhất bị mất sau khi tạo Transition/Union.")
    for pid in _collect_expected_peer_ids(res, "far_peer_2_ids", "far_peer_2_id"):
        p2 = doc.GetElement(DB.ElementId(int(pid)))
        if p2 is not None and not revit_utils.verify_elements_connected(el2, p2):
            raise ConnectionError("Kết nối đầu khác của đối tượng thứ hai bị mất sau khi tạo Transition/Union.")
    return True
