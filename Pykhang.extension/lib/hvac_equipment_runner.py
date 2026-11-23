# -*- coding: utf-8 -*-
"""
HVAC Equipment Runner - Attach Canvas / Flexible Joint to FCU / Fan Port
========================================================================
Provides native execution for attaching a chosen Canvas / Flexible Duct Joint
FamilySymbol to an explicitly selected HVAC port on a Mechanical Equipment
instance (FCU / AHU / Fan).
Never picks the first connector arbitrarily; validates open state, domain,
horizontal unrolled frame (`abs(BasisY.Z) >= 0.99` and `abs(BasisX.Z) <= 0.01`),
sizing parameters and actual post-regeneration connector dimensions, origin
coincidence, opposing BasisZ, aligned BasisY, and full unrelated port preservation.
"""

from pyrevit import DB
from conn_utils import get_all_connectors
import hvac_connection_rules as rules
import hvac_connection_revit as revit_utils
from hvac_connection_revit import ConnectionError, get_closest_connector


def find_canvas_symbols(doc):
    """
    Return list of FamilySymbols in DuctFitting or DuctAccessory that match
    Canvas / Flexible Joint / Khớp nối mềm naming, plus remaining DuctFitting symbols
    so user can explicitly choose a compatible fitting when custom-named.
    """
    primary = []
    secondary = []
    for bic in (DB.BuiltInCategory.OST_DuctFitting, DB.BuiltInCategory.OST_DuctAccessory):
        col = DB.FilteredElementCollector(doc).OfCategory(bic).OfClass(DB.FamilySymbol).ToElements()
        for sym in col:
            fname = getattr(sym, "FamilyName", "") or (sym.Family.Name if getattr(sym, "Family", None) else "")
            p = sym.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
            tname = p.AsString() if (p and p.HasValue) else getattr(sym, "Name", "")
            full = (fname + " " + tname).upper()
            if any(k in full for k in ("CANVAS", "FLEX", "JOINT", "MEM", "KHOP", "CONNECTOR")):
                primary.append(sym)
            else:
                secondary.append(sym)
    return primary, secondary


def get_equipment_hvac_ports_info(equip_inst):
    """
    Inspect all physical HVAC connectors on equip_inst and return a list of dicts
    describing each port (index, connector, label, shape, dims_mm, is_connected, origin, direction).
    """
    revit_utils.validate_editable_elements(equip_inst)
    hvac_conns = revit_utils.get_physical_connectors(equip_inst, domain=DB.Domain.DomainHvac)
    ports = []
    for idx, c in enumerate(hvac_conns):
        shape_str = "Round" if c.Shape == DB.ConnectorProfileType.Round else "Rect"
        if c.Shape == DB.ConnectorProfileType.Round:
            size_str = "D={:.0f}".format(c.Radius * 2.0 * 304.8)
        else:
            size_str = "{:.0f}x{:.0f}".format(c.Width * 304.8, c.Height * 304.8)

        flow_str = "Bidirectional"
        try:
            flow_str = str(c.Direction)
        except Exception:
            pass
        sys_str = ""
        try:
            sys_str = str(c.DuctSystemType)
        except Exception:
            pass

        status_str = "Đã nối" if c.IsConnected else "Mở"
        cid = getattr(c, "Id", idx)
        label = "Port #{id} [{st}] - {sh} {sz} mm ({sys} / {fl})".format(
            id=cid, st=status_str, sh=shape_str, sz=size_str, sys=sys_str, fl=flow_str
        )
        ports.append({
            "index": idx,
            "id": cid,
            "connector": c,
            "is_connected": c.IsConnected,
            "shape": c.Shape,
            "label": label,
        })
    return ports


def _get_connector_dims_ft(conn):
    """Return (shape, dim1_ft, dim2_ft) for a Round or Rectangular connector."""
    shape = getattr(conn, "Shape", None)
    if shape == DB.ConnectorProfileType.Round:
        d = float(conn.Radius) * 2.0
        return shape, d, d
    elif shape == DB.ConnectorProfileType.Rectangular:
        return shape, float(conn.Width), float(conn.Height)
    return shape, 0.0, 0.0


def execute_attach_canvas(doc, equip_inst, canvas_sym, chosen_port_id=None, click_pt=None):
    """
    Place and attach canvas_sym onto the explicitly selected open HVAC port of equip_inst.
    - Rejects ambiguous multiple open HVAC ports when neither `chosen_port_id` nor `click_pt` disambiguates them.
    - Rejects vertical or rolled ports (`abs(BasisZ.Z) > 0.01`, `abs(BasisY.Z) < 0.99`, or `abs(BasisX.Z) > 0.01`).
    - Sets dimensions and verifies actual post-regeneration connector dimensions on the canvas instance.
    - Rotates and translates canvas_inst so its matched inlet connector coincides with `target_conn.Origin`
      with opposing `BasisZ` and aligned `BasisY`.
    - Snapshots and verifies that all other equipment ports remain completely unchanged.
    """
    revit_utils.validate_editable_elements(equip_inst)
    if canvas_sym is None:
        raise ConnectionError("Chưa chọn Family/Type cổ bạt (Canvas).")

    hvac_conns = revit_utils.get_physical_connectors(equip_inst, domain=DB.Domain.DomainHvac)
    if not hvac_conns:
        raise ConnectionError("Thiết bị được chọn không có cổng kết nối ống gió (DomainHvac).")

    target_conn = None
    if chosen_port_id is not None:
        for c in hvac_conns:
            if getattr(c, "Id", None) == chosen_port_id:
                target_conn = c
                break
        if target_conn is None:
            raise ConnectionError("Không tìm thấy cổng HVAC có ID={} trên thiết bị.".format(chosen_port_id))
    elif click_pt is not None:
        open_conns = [c for c in hvac_conns if not c.IsConnected]
        if not open_conns:
            raise ConnectionError("Tất cả các cổng HVAC trên thiết bị đều đã được kết nối.")
        open_conns.sort(key=lambda c: c.Origin.DistanceTo(click_pt))
        if len(open_conns) > 1:
            d0 = open_conns[0].Origin.DistanceTo(click_pt)
            d1 = open_conns[1].Origin.DistanceTo(click_pt)
            if abs(d0 - d1) < 1e-4:
                raise ConnectionError(
                    "Thiết bị có nhiều cổng HVAC mở cách đều điểm chọn; vui lòng chọn cổng cụ thể."
                )
        target_conn = open_conns[0]
    else:
        open_conns = [c for c in hvac_conns if not c.IsConnected]
        if len(open_conns) == 1:
            target_conn = open_conns[0]
        elif len(open_conns) == 0:
            raise ConnectionError("Tất cả các cổng HVAC trên thiết bị đều đã được kết nối.")
        else:
            raise ConnectionError("Thiết bị có nhiều cổng HVAC đang mở; vui lòng chỉ định rõ cổng cần gắn cổ bạt.")

    if target_conn.IsConnected:
        raise ConnectionError("Cổng HVAC được chọn (ID={}) đã được kết nối với đối tượng khác.".format(getattr(target_conn, "Id", -1)))

    # Validate horizontal outward direction and unrolled coordinate frame on target_conn
    out_dir = target_conn.CoordinateSystem.BasisZ
    if abs(out_dir.Z) > 0.01:
        raise ConnectionError(
            "Hiện tại chỉ hỗ trợ gắn cổ bạt cho cổng thiết bị thổi/hồi nằm ngang (|BasisZ.Z|={:.3f} > 0.01).".format(
                abs(out_dir.Z)
            )
        )
    if abs(target_conn.CoordinateSystem.BasisY.Z) < 0.99 or abs(target_conn.CoordinateSystem.BasisX.Z) > 0.01:
        raise ConnectionError("Cổng thiết bị đang bị xoay nghiêng (Roll != 0). Không hỗ trợ tự động gắn cổ bạt.")

    target_conn_id = getattr(target_conn, "Id", None)
    target_conn_key = (str(getattr(target_conn, "Domain", "")), target_conn_id)
    pre_equip_snap = revit_utils.snapshot_connector_states(equip_inst, domain=None)
    other_conn_states = [(getattr(c, "Id", i), c.IsConnected) for i, c in enumerate(hvac_conns) if c != target_conn]

    if not canvas_sym.IsActive:
        canvas_sym.Activate()
        doc.Regenerate()

    lvl_id = equip_inst.LevelId
    lvl = doc.GetElement(lvl_id) if (lvl_id and lvl_id != DB.ElementId.InvalidElementId) else None
    if lvl is None:
        levels = DB.FilteredElementCollector(doc).OfClass(DB.Level).ToElements()
        lvl = levels[0] if levels else None

    p_port = target_conn.Origin
    if lvl is not None:
        canvas_inst = doc.Create.NewFamilyInstance(p_port, canvas_sym, lvl, DB.Structure.StructuralType.NonStructural)
    else:
        canvas_inst = doc.Create.NewFamilyInstance(p_port, canvas_sym, DB.Structure.StructuralType.NonStructural)

    if canvas_inst is None:
        raise ConnectionError("Không thể khởi tạo FamilyInstance cho cổ bạt (Canvas).")

    doc.Regenerate()

    canvas_conns = revit_utils.get_physical_connectors(canvas_inst, domain=DB.Domain.DomainHvac)
    if not canvas_conns:
        raise ConnectionError("Family được chọn không có cổng kết nối ống gió (DomainHvac).")

    matching_shape_conns = [c for c in canvas_conns if c.Shape == target_conn.Shape]
    if not matching_shape_conns:
        raise ConnectionError(
            "Family cổ bạt không có cổng nào cùng hình dạng tiết diện ({}) với cổng thiết bị.".format(target_conn.Shape)
        )

    # Match dimensions on canvas_inst parameters
    def set_dim_param(inst, names, val):
        for n in names:
            p = inst.LookupParameter(n)
            if p and not p.IsReadOnly and p.StorageType == DB.StorageType.Double:
                p.Set(val)
                return True
        return False

    if target_conn.Shape == DB.ConnectorProfileType.Rectangular:
        set_dim_param(canvas_inst, ["Duct Width", "Width", "Chiều rộng", "W", "w", "b", "Width 1", "Duct Width 1"], target_conn.Width)
        set_dim_param(canvas_inst, ["Duct Height", "Height", "Chiều cao", "H", "h", "a", "Height 1", "Duct Height 1"], target_conn.Height)
    elif target_conn.Shape == DB.ConnectorProfileType.Round:
        d_val = target_conn.Radius * 2.0
        if not set_dim_param(canvas_inst, ["Duct Diameter", "Diameter", "Đường kính", "D", "d", "Diameter 1", "ROD_Diameter"], d_val):
            set_dim_param(canvas_inst, ["Duct Radius", "Radius", "Bán kính", "R", "r", "Radius 1"], target_conn.Radius)

    doc.Regenerate()

    # Re-fetch connector on canvas_inst and align orientation
    matching_shape_conns = [
        c for c in revit_utils.get_physical_connectors(canvas_inst, domain=DB.Domain.DomainHvac)
        if c.Shape == target_conn.Shape
    ]
    c_match = matching_shape_conns[0]
    c_match_id = getattr(c_match, "Id", None)

    c_dir = c_match.CoordinateSystem.BasisZ
    angle_rad = rules.compute_connector_alignment_angle((c_dir.X, c_dir.Y), (out_dir.X, out_dir.Y))
    if abs(angle_rad) > 1e-5:
        rot_axis = DB.Line.CreateBound(p_port, p_port + DB.XYZ.BasisZ * 10.0)
        DB.ElementTransformUtils.RotateElement(doc, canvas_inst.Id, rot_axis, angle_rad)
        doc.Regenerate()

    # Re-acquire the exact matched connector by Id after rotation and translate so c_match.Origin == target_conn.Origin
    canvas_conns_after = [
        c for c in revit_utils.get_physical_connectors(canvas_inst, domain=DB.Domain.DomainHvac)
        if c.Shape == target_conn.Shape
    ]
    c_match = None
    for c in canvas_conns_after:
        if c_match_id is not None and getattr(c, "Id", None) == c_match_id:
            c_match = c
            break
    if c_match is None:
        c_match = canvas_conns_after[0]

    move_vec = target_conn.Origin - c_match.Origin
    if move_vec.GetLength() > 1e-6:
        DB.ElementTransformUtils.MoveElement(doc, canvas_inst.Id, move_vec)
        doc.Regenerate()

    # Re-acquire c_match after translation and verify actual dimensions and frame before ConnectTo
    canvas_conns_final = [
        c for c in revit_utils.get_physical_connectors(canvas_inst, domain=DB.Domain.DomainHvac)
        if c.Shape == target_conn.Shape
    ]
    c_match = None
    for c in canvas_conns_final:
        if c_match_id is not None and getattr(c, "Id", None) == c_match_id:
            c_match = c
            break
    if c_match is None:
        c_match = get_closest_connector(canvas_inst, target_conn.Origin)

    _, t_d1, t_d2 = _get_connector_dims_ft(target_conn)
    _, c_d1, c_d2 = _get_connector_dims_ft(c_match)
    dim_tol_ft = 2.0 / 304.8
    if abs(t_d1 - c_d1) > dim_tol_ft or abs(t_d2 - c_d2) > dim_tol_ft:
        raise ConnectionError(
            "Kích thước cổng cổ bạt sau khi gán tham số ({:.0f}x{:.0f} mm) không khớp với cổng thiết bị ({:.0f}x{:.0f} mm).".format(
                c_d1 * 304.8, c_d2 * 304.8, t_d1 * 304.8, t_d2 * 304.8
            )
        )

    if c_match.Origin.DistanceTo(target_conn.Origin) > (2.0 / 304.8):
        raise ConnectionError("Tâm cổng cổ bạt không trùng với tâm cổng thiết bị sau khi dịch chuyển.")

    dot_z = c_match.CoordinateSystem.BasisZ.DotProduct(target_conn.CoordinateSystem.BasisZ)
    if dot_z > -0.99:
        raise ConnectionError("Hướng pháp tuyến cổng cổ bạt không ngược chiều đối diện với cổng thiết bị (dot_z={:.3f}).".format(dot_z))

    if target_conn.Shape == DB.ConnectorProfileType.Rectangular:
        dot_y = abs(c_match.CoordinateSystem.BasisY.DotProduct(target_conn.CoordinateSystem.BasisY))
        if dot_y < 0.99:
            raise ConnectionError("Trục đứng mặt cắt cổ bạt (BasisY) không thẳng hàng với cổng thiết bị (|dot_y|={:.3f}).".format(dot_y))

    c_match.ConnectTo(target_conn)
    doc.Regenerate()

    if not revit_utils.verify_elements_connected(canvas_inst, equip_inst):
        raise ConnectionError("Cổ bạt đã được đặt nhưng không kết nối vật lý thành công với cổng thiết bị.")

    # Verify unrelated ports on equip_inst (all domains: HVAC + Piping) were not disturbed
    excl_keys = [target_conn_id, target_conn_key] if target_conn_id is not None else ()
    revit_utils.verify_unrelated_connectors_unchanged(
        equip_inst, pre_equip_snap, excluded_conn_ids=excl_keys, domain=None
    )
    for cid, was_conn in other_conn_states:
        for c in revit_utils.get_physical_connectors(equip_inst, domain=DB.Domain.DomainHvac):
            if getattr(c, "Id", None) == cid and c.IsConnected != was_conn:
                raise ConnectionError("Cổng không liên quan (ID={}) trên thiết bị đã bị thay đổi trạng thái kết nối.".format(cid))

    return {
        "canvas_inst": canvas_inst,
        "canvas_id": revit_utils.get_id_val(canvas_inst),
        "equip_id": revit_utils.get_id_val(equip_inst),
        "connected_port_id": target_conn_id,
        "canvas_port_id": getattr(c_match, "Id", None),
        "target_dims_ft": (t_d1, t_d2),
        "pre_equip_snap": pre_equip_snap,
    }


def verify_attach_canvas(doc, res, excluded_equip_port_ids=None):
    """
    Post-Commit verification for Attach Canvas: freshly re-fetches equip_inst and canvas_inst,
    verifies AllRefs and IsConnectedTo between target_conn and c_match, verifies post-Commit
    connector dimensions, Origin coincidence, opposing BasisZ, aligned BasisY, and verifies
    all unrelated equipment ports remain completely unchanged. For an atomic dual-end operation,
    ``excluded_equip_port_ids`` may name the second intentionally changed HVAC port.
    """
    if not isinstance(res, dict):
        raise ConnectionError("Kết quả gắn cổ bạt không hợp lệ để hậu kiểm.")

    equip = doc.GetElement(DB.ElementId(int(res["equip_id"])))
    canvas = doc.GetElement(DB.ElementId(int(res["canvas_id"])))
    if equip is None or canvas is None:
        raise ConnectionError("Thiết bị hoặc cổ bạt không tồn tại sau khi Commit.")

    if not revit_utils.verify_elements_connected(canvas, equip):
        raise ConnectionError("Hậu kiểm sau Commit thất bại: Cổ bạt không kết nối vật lý với thiết bị.")

    target_conn_id = res.get("connected_port_id")
    canvas_port_id = res.get("canvas_port_id")

    target_conn = None
    for c in revit_utils.get_physical_connectors(equip, domain=DB.Domain.DomainHvac):
        if getattr(c, "Id", None) == target_conn_id:
            target_conn = c
            break
    if target_conn is None or not target_conn.IsConnected:
        raise ConnectionError("Cổng thiết bị (ID={}) không ở trạng thái kết nối sau khi Commit.".format(target_conn_id))

    c_match = None
    for c in revit_utils.get_physical_connectors(canvas, domain=DB.Domain.DomainHvac):
        if canvas_port_id is not None and getattr(c, "Id", None) == canvas_port_id:
            c_match = c
            break
    if c_match is None:
        c_match = get_closest_connector(canvas, target_conn.Origin)

    if c_match is None or not c_match.IsConnected:
        raise ConnectionError("Cổng cổ bạt không ở trạng thái kết nối sau khi Commit.")

    if hasattr(c_match, "IsConnectedTo") and not c_match.IsConnectedTo(target_conn):
        raise ConnectionError("Hậu kiểm sau Commit thất bại: c_match.IsConnectedTo(target_conn) == False.")

    _, t_d1, t_d2 = _get_connector_dims_ft(target_conn)
    _, c_d1, c_d2 = _get_connector_dims_ft(c_match)
    if abs(t_d1 - c_d1) > (2.0 / 304.8) or abs(t_d2 - c_d2) > (2.0 / 304.8):
        raise ConnectionError("Hậu kiểm sau Commit thất bại: Kích thước cổ bạt không khớp cổng thiết bị.")

    if c_match.Origin.DistanceTo(target_conn.Origin) > (2.0 / 304.8):
        raise ConnectionError("Hậu kiểm sau Commit thất bại: Tâm cổng cổ bạt lệch khỏi tâm cổng thiết bị.")

    if c_match.CoordinateSystem.BasisZ.DotProduct(target_conn.CoordinateSystem.BasisZ) > -0.99:
        raise ConnectionError("Hậu kiểm sau Commit thất bại: Pháp tuyến cổ bạt không ngược hướng cổng thiết bị.")

    if target_conn.Shape == DB.ConnectorProfileType.Rectangular:
        if abs(c_match.CoordinateSystem.BasisY.DotProduct(target_conn.CoordinateSystem.BasisY)) < 0.99:
            raise ConnectionError("Hậu kiểm sau Commit thất bại: Mặt cắt cổ bạt bị xoay so với cổng thiết bị.")

    excl = list(excluded_equip_port_ids or [])
    if target_conn_id is not None:
        excl.extend([target_conn_id, (str(getattr(target_conn, "Domain", "")), target_conn_id)])
    revit_utils.verify_unrelated_connectors_unchanged(
        equip, res.get("pre_equip_snap"), excluded_conn_ids=excl, domain=None
    )
    return True


def execute_attach_canvas_to_both_ends(doc, equip_inst, canvas_sym, required_shape=None):
    """Attach two separate Canvas instances to exactly two open HVAC ports atomically.

    Transaction ownership stays with the caller. ``required_shape`` lets a feature such as FCU
    fail closed unless both equipment ports use the intended rectangular profile.
    """
    revit_utils.validate_editable_elements(equip_inst)
    if canvas_sym is None:
        raise ConnectionError("Chưa chọn Family/Type cổ bạt (Canvas).")

    ports = revit_utils.get_physical_connectors(equip_inst, domain=DB.Domain.DomainHvac)
    if len(ports) != 2:
        raise ConnectionError("Thiết bị được chọn phải có đúng 2 cổng HVAC vật lý.")
    if required_shape is not None and any(port.Shape != required_shape for port in ports):
        raise ConnectionError("Hai cổng HVAC của thiết bị không đúng hình dạng tiết diện yêu cầu.")
    if any(port.IsConnected for port in ports):
        raise ConnectionError("Cả hai cổng HVAC của thiết bị phải đang mở trước khi gắn Canvas 2 đầu.")

    equip_id = revit_utils.get_id_val(equip_inst)
    port_ids = [port.Id for port in ports]
    results = []
    for port_id in port_ids:
        live_equip = doc.GetElement(DB.ElementId(int(equip_id)))
        if live_equip is None:
            raise ConnectionError("Không tìm lại được thiết bị trong khi gắn Canvas 2 đầu.")
        results.append(
            execute_attach_canvas(
                doc, live_equip, canvas_sym, chosen_port_id=port_id
            )
        )

    return {
        "equip_id": equip_id,
        "equip_port_ids": port_ids,
        "canvas_results": results,
    }


def verify_attach_canvas_to_both_ends(doc, res, required_shape=None):
    """Post-Commit proof for both exact equipment-port to Canvas-port connections."""
    if not isinstance(res, dict) or len(res.get("canvas_results") or []) != 2:
        raise ConnectionError("Kết quả gắn Canvas 2 đầu không hợp lệ để hậu kiểm.")

    equip = doc.GetElement(DB.ElementId(int(res["equip_id"])))
    if equip is None:
        raise ConnectionError("Không tìm lại được thiết bị sau Commit.")
    ports = revit_utils.get_physical_connectors(equip, domain=DB.Domain.DomainHvac)
    if len(ports) != 2:
        raise ConnectionError("Thiết bị sau Commit không còn đúng hai cổng HVAC vật lý.")
    if required_shape is not None and any(port.Shape != required_shape for port in ports):
        raise ConnectionError("Cổng HVAC của thiết bị đổi hình dạng ngoài dự kiến sau Commit.")

    expected_port_ids = set(str(port_id) for port_id in (res.get("equip_port_ids") or []))
    canvas_ids = set()
    connected_port_ids = set()
    for item in res["canvas_results"]:
        canvas_id = int(item["canvas_id"])
        target_id = item.get("connected_port_id")
        canvas_ids.add(canvas_id)
        connected_port_ids.add(str(target_id))

        verify_attach_canvas(
            doc,
            item,
            excluded_equip_port_ids=res.get("equip_port_ids") or [],
        )

        canvas = doc.GetElement(DB.ElementId(canvas_id))
        canvas_ports = revit_utils.get_physical_connectors(canvas, domain=DB.Domain.DomainHvac)
        if len(canvas_ports) != 2:
            raise ConnectionError("Mỗi Canvas sau Commit phải có đúng hai cổng HVAC vật lý.")
        if required_shape is not None and any(port.Shape != required_shape for port in canvas_ports):
            raise ConnectionError("Canvas được tạo không có hai cổng đúng hình dạng tiết diện yêu cầu.")
        connected_canvas_port_id = item.get("canvas_port_id")
        free_ports = [
            port for port in canvas_ports
            if str(port.Id) != str(connected_canvas_port_id) and not port.IsConnected
        ]
        if len(free_ports) != 1:
            raise ConnectionError("Mỗi Canvas phải còn đúng một đầu mở sau khi gắn vào thiết bị.")

        target = next((port for port in ports if str(port.Id) == str(target_id)), None)
        peer = revit_utils.find_connected_peer_connector(target)
        if target is None or peer is None or revit_utils.get_id_val(peer.Owner) != canvas_id:
            raise ConnectionError("Cổng thiết bị không nối đúng với Canvas tương ứng sau Commit.")

    if len(canvas_ids) != 2:
        raise ConnectionError("Hai đầu thiết bị không tạo ra hai Canvas riêng biệt.")
    if connected_port_ids != expected_port_ids or len(expected_port_ids) != 2:
        raise ConnectionError("Hai Canvas không phủ đúng hai cổng HVAC của thiết bị.")
    return True
