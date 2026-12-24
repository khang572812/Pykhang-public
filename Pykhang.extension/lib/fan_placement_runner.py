# -*- coding: utf-8 -*-
"""
[PYKHANG] Fan Placement & Dual Canvas Engine
============================================
Đặt Family Quạt lên tuyến ống gió hiện hữu trong Revit và tự động gắn Canvas 2 đầu.
Hỗ trợ 3 chế độ căn chỉnh cao độ so với ống gió:
  - Đồng tâm (Center)
  - Bằng đỉnh (Top)
  - Bằng đáy (Bottom)
Bọc trong TransactionGroup hoàn chỉnh với khả năng Rollback an toàn nếu có lỗi.
"""

import math
import os
import sys
import traceback

from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.DB.Mechanical import Duct, MechanicalUtils

import clr
clr.AddReference("PresentationFramework")
clr.AddReference("PresentationCore")
clr.AddReference("WindowsBase")
import System
from System.Windows.Input import Key, Cursors

from unit_converter import mm_to_feet, feet_to_mm
import conn_utils
import hvac_connection_revit as revit_utils
from hvac_connection_revit import ConnectionError
import hvac_equipment_runner

logger = script.get_logger()
uidoc = revit.uidoc
doc = revit.doc


class DuctSelectionFilter(UI.Selection.ISelectionFilter):
    """Bộ lọc chỉ cho phép chọn ống gió (Duct)."""
    def AllowElement(self, elem):
        return isinstance(elem, Duct)

    def AllowReference(self, ref, pos):
        return True


class FanInstanceSelectionFilter(UI.Selection.ISelectionFilter):
    """Allow only placed instances whose FamilySymbol is recognized as a Fan by Pykhang."""
    def __init__(self, symbol_ids):
        self.symbol_ids = set(symbol_ids or [])

    def AllowElement(self, elem):
        if elem is None or not isinstance(elem, DB.FamilyInstance):
            return False
        try:
            return revit_utils.get_id_val(elem.Symbol) in self.symbol_ids
        except Exception:
            return False

    def AllowReference(self, ref, pos):
        return True


def find_fan_symbols(doc):
    """
    Tìm danh sách FamilySymbol quạt từ Mechanical Equipment và Duct Accessories.
    Ưu tiên các symbol có tên chứa 'FAN' hoặc 'QUẠT'.
    """
    primary = []
    secondary = []
    categories = [
        DB.BuiltInCategory.OST_MechanicalEquipment,
        DB.BuiltInCategory.OST_DuctAccessory,
    ]
    for bic in categories:
        collector = DB.FilteredElementCollector(doc).OfCategory(bic).OfClass(DB.FamilySymbol).ToElements()
        for sym in collector:
            fname = getattr(sym, "FamilyName", "") or (sym.Family.Name if getattr(sym, "Family", None) else "")
            p = sym.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
            sname = p.AsString() if (p and p.HasValue) else getattr(sym, "Name", "")
            full = (fname + " " + sname).upper()
            if any(k in full for k in ("FAN", "QUAT", "QU\u1ea0T", "BLOWER")):
                primary.append(sym)
            else:
                secondary.append(sym)

    primary.sort(key=lambda s: getattr(s, "FamilyName", "") + " " + (s.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM).AsString() if s.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM) else ""))
    secondary.sort(key=lambda s: getattr(s, "FamilyName", "") + " " + (s.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM).AsString() if s.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM) else ""))
    return primary, secondary


def inspect_fan_geometry(doc, fan_sym):
    """
    Khảo sát hình học cổng kết nối của Quạt:
    Trả về: (l_fan_ft, w_fan_ft, h_fan_ft, shape, local_vec)
    """
    if not fan_sym.IsActive:
        fan_sym.Activate()
        doc.Regenerate()

    # Đo khoảng cách giữa 2 connector trong sub-transaction tạm thời
    t_inspect = DB.SubTransaction(doc)
    t_inspect.Start()
    try:
        levels = DB.FilteredElementCollector(doc).OfClass(DB.Level).ToElements()
        lvl = levels[0] if levels else None
        if lvl:
            inst = doc.Create.NewFamilyInstance(DB.XYZ.Zero, fan_sym, lvl, DB.Structure.StructuralType.NonStructural)
        else:
            inst = doc.Create.NewFamilyInstance(DB.XYZ.Zero, fan_sym, DB.Structure.StructuralType.NonStructural)
        doc.Regenerate()

        conns = [c for c in revit_utils.get_physical_connectors(inst, domain=DB.Domain.DomainHvac)]
        if len(conns) != 2:
            raise ConnectionError("Family quạt phải có đúng 2 cổng HVAC vật lý (Inlet & Outlet).")

        c1, c2 = conns[0], conns[1]
        if c1.Shape != DB.ConnectorProfileType.Round or c2.Shape != DB.ConnectorProfileType.Round:
            raise ConnectionError("Công cụ Fan trên ống chữ nhật yêu cầu cả hai cổng quạt tiết diện tròn.")
        if abs(c1.Radius - c2.Radius) > mm_to_feet(2.0):
            raise ConnectionError("Hai cổng HVAC của Family quạt có đường kính khác nhau; không thể dùng cùng một Canvas.")
        v_local = c2.Origin - c1.Origin
        l_fan = v_local.GetLength()
        if l_fan < mm_to_feet(10.0):
            raise ConnectionError(
                "Khoảng cách giữa 2 cổng HVAC của quạt không hợp lệ ({:.1f} mm < 10 mm); không thể xác định chiều dài quạt.".format(
                    feet_to_mm(l_fan)
                )
            )

        shape = c1.Shape
        if shape == DB.ConnectorProfileType.Round:
            h_fan = c1.Radius * 2.0
            w_fan = h_fan
        else:
            w_fan = c1.Width
            h_fan = c1.Height

        t_inspect.RollBack()
        return l_fan, w_fan, h_fan, shape, v_local
    except Exception:
        # shortcut removed: fallback sizes (500/400 mm) were invented and drove the cut length;
        # rethrow so the caller fails closed instead of placing with guessed geometry.
        if t_inspect.GetStatus() == DB.TransactionStatus.Started:
            t_inspect.RollBack()
        raise


def inspect_canvas_geometry(doc, canvas_sym):
    """Đo khoảng cách thực tế giữa 2 cổng của Family Cổ bạt Canvas trong sub-transaction tạm thời trước khi cắt ống."""
    if not canvas_sym.IsActive:
        canvas_sym.Activate()
        doc.Regenerate()

    t_inspect = DB.SubTransaction(doc)
    t_inspect.Start()
    try:
        levels = DB.FilteredElementCollector(doc).OfClass(DB.Level).ToElements()
        lvl = levels[0] if levels else None
        if lvl:
            inst = doc.Create.NewFamilyInstance(DB.XYZ.Zero, canvas_sym, lvl, DB.Structure.StructuralType.NonStructural)
        else:
            inst = doc.Create.NewFamilyInstance(DB.XYZ.Zero, canvas_sym, DB.Structure.StructuralType.NonStructural)
        doc.Regenerate()

        conns = [c for c in revit_utils.get_physical_connectors(inst, domain=DB.Domain.DomainHvac)]
        if len(conns) != 2:
            raise ConnectionError("Family Cổ bạt Canvas phải có đúng 2 cổng HVAC vật lý.")

        p_dist = conns[0].Origin.DistanceTo(conns[1].Origin)
        if p_dist < mm_to_feet(10.0):
            raise ConnectionError(
                "Khoảng cách giữa 2 cổng của Cổ bạt Canvas không hợp lệ ({:.1f} mm < 10 mm); không thể xác định chiều dài.".format(
                    feet_to_mm(p_dist)
                )
            )
        t_inspect.RollBack()
        return p_dist
    except Exception:
        if t_inspect.GetStatus() == DB.TransactionStatus.Started:
            t_inspect.RollBack()
        raise


def inspect_fan_canvas_compatibility(doc, fan_sym, canvas_sym, canvas_len_mm=None):
    """Prove both selected Canvas instances can match a temporary Fan before cutting any duct.

    This uses the same attachment helper as the standalone Canvas tool, including instance
    parameters and actual post-regeneration connector dimensions. The temporary Fan and both
    Canvas instances are always rolled back before this function returns. The optional final
    argument is retained only for compatibility with older callers; actual connector spacing is
    now the source of truth and no user-entered length is required.
    """
    sub = DB.SubTransaction(doc)
    status = sub.Start()
    if status != DB.TransactionStatus.Started:
        raise ConnectionError("Không thể mở SubTransaction để kiểm tra Family Fan/Canvas.")

    try:
        if not fan_sym.IsActive:
            fan_sym.Activate()
            doc.Regenerate()
        levels = DB.FilteredElementCollector(doc).OfClass(DB.Level).ToElements()
        level = levels[0] if levels else None
        if level:
            fan_inst = doc.Create.NewFamilyInstance(
                DB.XYZ.Zero, fan_sym, level, DB.Structure.StructuralType.NonStructural
            )
        else:
            fan_inst = doc.Create.NewFamilyInstance(
                DB.XYZ.Zero, fan_sym, DB.Structure.StructuralType.NonStructural
            )
        if fan_inst is None:
            raise ConnectionError("Không thể tạo Fan tạm để kiểm tra Family Canvas.")
        doc.Regenerate()

        ports = revit_utils.get_physical_connectors(fan_inst, domain=DB.Domain.DomainHvac)
        if len(ports) != 2 or any(c.Shape != DB.ConnectorProfileType.Round for c in ports):
            raise ConnectionError("Fan/Canvas yêu cầu đúng 2 cổng HVAC tròn trên Fan đã chọn.")
        port_ids = [c.Id for c in ports]

        measured_lengths = []
        for port_id in port_ids:
            live_fan = doc.GetElement(fan_inst.Id)
            target = next((
                c for c in revit_utils.get_physical_connectors(
                    live_fan, domain=DB.Domain.DomainHvac
                ) if str(c.Id) == str(port_id)
            ), None)
            if target is None:
                raise ConnectionError("Không tìm lại được cổng Fan tạm để kiểm tra Canvas thứ hai.")
            if target.IsConnected:
                raise ConnectionError("Cổng trên Fan tạm đã kết nối trước khi thử Canvas.")
            result = hvac_equipment_runner.execute_attach_canvas(
                doc, live_fan, canvas_sym, chosen_port_id=target.Id
            )
            canvas_inst = result.get("canvas_inst")
            if canvas_inst is None:
                raise ConnectionError("Không tạo được Canvas tạm để kiểm tra tương thích.")
            doc.Regenerate()

            canvas_ports = revit_utils.get_physical_connectors(
                canvas_inst, domain=DB.Domain.DomainHvac
            )
            if len(canvas_ports) != 2 or any(
                c.Shape != DB.ConnectorProfileType.Round for c in canvas_ports
            ):
                raise ConnectionError("Canvas dùng với Fan trên ống chữ nhật phải có đúng 2 cổng tròn.")
            if not revit_utils.verify_elements_connected(canvas_inst, fan_inst):
                raise ConnectionError("Canvas tạm không kết nối vật lý với Fan trong bước kiểm tra.")

            target_diameter = target.Radius * 2.0
            for c in canvas_ports:
                if abs(c.Radius * 2.0 - target_diameter) > mm_to_feet(2.0):
                    raise ConnectionError(
                        "Family Canvas không đồng nhất hai đầu theo cổng Fan (Fan Ø{:.0f} mm, Canvas Ø{:.0f} mm).".format(
                            feet_to_mm(target_diameter), feet_to_mm(c.Radius * 2.0)
                        )
                    )
            measured = canvas_ports[0].Origin.DistanceTo(canvas_ports[1].Origin)
            measured_lengths.append(measured)

        if abs(measured_lengths[0] - measured_lengths[1]) > mm_to_feet(2.0):
            raise ConnectionError("Hai Canvas tạm có chiều dài thực tế khác nhau.")
    except Exception as ex:
        try:
            current = sub.GetStatus()
            if current == DB.TransactionStatus.Started:
                sub.RollBack()
            if sub.GetStatus() != DB.TransactionStatus.RolledBack:
                raise ConnectionError("Không xác nhận được rollback bước kiểm tra Fan/Canvas.")
        except Exception as rollback_ex:
            raise ConnectionError(
                "Kiểm tra Fan/Canvas lỗi '{}'; rollback SubTransaction chưa xác nhận: {}".format(
                    ex, rollback_ex
                )
            )
        raise
    else:
        rollback_status = sub.RollBack()
        if rollback_status != DB.TransactionStatus.RolledBack or sub.GetStatus() != DB.TransactionStatus.RolledBack:
            raise ConnectionError("Không xác nhận được rollback bước kiểm tra Fan/Canvas.")
        return measured_lengths[0]
    finally:
        if sub.GetStatus() in (DB.TransactionStatus.RolledBack, DB.TransactionStatus.Committed,
                               DB.TransactionStatus.Uninitialized):
            sub.Dispose()


def _connector_peer_ids(conn):
    """Return connected physical owner IDs for one connector, excluding its owner."""
    owner_id = revit_utils.get_id_val(getattr(conn, "Owner", None))
    peer_ids = set()
    for ref in getattr(conn, "AllRefs", []):
        try:
            if ref.ConnectorType not in (
                DB.ConnectorType.End, DB.ConnectorType.Curve, DB.ConnectorType.Physical
            ):
                continue
        except Exception:
            pass
        peer_id = revit_utils.get_id_val(getattr(ref, "Owner", None))
        if peer_id is not None and peer_id != owner_id:
            peer_ids.add(peer_id)
    return peer_ids


def _get_connected_port(owner, peer_id):
    for conn in revit_utils.get_physical_connectors(owner, domain=DB.Domain.DomainHvac):
        if peer_id in _connector_peer_ids(conn):
            return conn
    return None


def _rect_dims_match(conn_a, conn_b, tol_ft):
    direct = abs(conn_a.Width - conn_b.Width) <= tol_ft and abs(conn_a.Height - conn_b.Height) <= tol_ft
    swapped = abs(conn_a.Width - conn_b.Height) <= tol_ft and abs(conn_a.Height - conn_b.Width) <= tol_ft
    return direct or swapped


def _verify_transition_fitting(doc, fitting, duct, canvas):
    """Require a real connected rectangular/round transition with the expected owner on each side."""
    fit_ports = revit_utils.get_physical_connectors(fitting, domain=DB.Domain.DomainHvac)
    rect_ports = [c for c in fit_ports if c.Shape == DB.ConnectorProfileType.Rectangular]
    round_ports = [c for c in fit_ports if c.Shape == DB.ConnectorProfileType.Round]
    if len(fit_ports) != 2 or len(rect_ports) != 1 or len(round_ports) != 1:
        raise ConnectionError("Transition phải có đúng một cổng chữ nhật và một cổng tròn HVAC.")

    duct_id = revit_utils.get_id_val(duct)
    canvas_id = revit_utils.get_id_val(canvas)
    if _connector_peer_ids(rect_ports[0]) != set([duct_id]):
        raise ConnectionError("Cổng chữ nhật của Transition không nối vật lý đúng với đoạn ống gió.")
    if _connector_peer_ids(round_ports[0]) != set([canvas_id]):
        raise ConnectionError("Cổng tròn của Transition không nối vật lý đúng với Canvas.")
    if not revit_utils.verify_elements_connected(duct, fitting):
        raise ConnectionError("Transition không nối vật lý với đoạn ống gió.")
    if not revit_utils.verify_elements_connected(fitting, canvas):
        raise ConnectionError("Transition không nối vật lý với Canvas.")

    duct_port = _get_connected_port(duct, revit_utils.get_id_val(fitting))
    canvas_port = _get_connected_port(canvas, revit_utils.get_id_val(fitting))
    if duct_port is None or duct_port.Shape != DB.ConnectorProfileType.Rectangular:
        raise ConnectionError("Không xác nhận được cổng chữ nhật của ống nối với Transition.")
    if canvas_port is None or canvas_port.Shape != DB.ConnectorProfileType.Round:
        raise ConnectionError("Không xác nhận được cổng tròn của Canvas nối với Transition.")

    tol_ft = mm_to_feet(2.0)
    if not _rect_dims_match(rect_ports[0], duct_port, tol_ft):
        raise ConnectionError("Kích thước cổng chữ nhật của Transition không khớp với ống gió.")
    if abs(round_ports[0].Radius - canvas_port.Radius) > tol_ft / 2.0:
        raise ConnectionError("Đường kính cổng tròn của Transition không khớp với Canvas.")
    return True


def _get_transition_type_ids(doc, duct):
    duct_type = doc.GetElement(duct.GetTypeId())
    if duct_type is None or not getattr(duct_type, "RoutingPreferenceManager", None):
        raise ConnectionError("Không đọc được Routing Preference của loại ống gió.")
    group = DB.RoutingPreferenceRuleGroupType.TransitionsRectangularToRound
    manager = duct_type.RoutingPreferenceManager
    type_ids = []
    for index in range(manager.GetNumberOfRules(group)):
        rule = manager.GetRule(group, index)
        if rule is not None and rule.MEPPartId != DB.ElementId.InvalidElementId:
            type_ids.append(revit_utils.get_id_val(rule.MEPPartId))
    if not type_ids:
        raise ConnectionError("Loại ống gió chưa cấu hình Transition chữ nhật sang tròn trong Routing Preference.")
    return type_ids


def _create_transition_connections(doc, ducts, canvases, allowed_type_ids):
    """Create both transitions using Revit's routing preference and verify each physical edge."""
    remaining_duct_ids = [revit_utils.get_id_val(d) for d in ducts]
    remaining_canvas_ids = [revit_utils.get_id_val(c) for c in canvases]
    created = []

    for _ in range(2):
        candidates = []
        for duct_id in remaining_duct_ids:
            duct = doc.GetElement(DB.ElementId(int(duct_id)))
            if duct is None:
                continue
            duct_ports = [
                c for c in revit_utils.get_open_connectors(duct, domain=DB.Domain.DomainHvac)
                if c.Shape == DB.ConnectorProfileType.Rectangular
            ]
            for canvas_id in remaining_canvas_ids:
                canvas = doc.GetElement(DB.ElementId(int(canvas_id)))
                if canvas is None:
                    continue
                canvas_ports = [
                    c for c in revit_utils.get_open_connectors(canvas, domain=DB.Domain.DomainHvac)
                    if c.Shape == DB.ConnectorProfileType.Round
                ]
                for duct_port in duct_ports:
                    for canvas_port in canvas_ports:
                        facing = duct_port.CoordinateSystem.BasisZ.DotProduct(
                            canvas_port.CoordinateSystem.BasisZ
                        )
                        if facing > -0.98:
                            continue
                        candidates.append((
                            duct_port.Origin.DistanceTo(canvas_port.Origin),
                            duct_id, canvas_id, duct_port, canvas_port
                        ))
        if not candidates:
            raise ConnectionError("Không tìm được cặp cổng ống chữ nhật/Canvas tròn đang mở và đối diện nhau.")

        candidates.sort(key=lambda item: item[0])
        _, duct_id, canvas_id, duct_port, canvas_port = candidates[0]
        duct = doc.GetElement(DB.ElementId(int(duct_id)))
        canvas = doc.GetElement(DB.ElementId(int(canvas_id)))
        fitting = doc.Create.NewTransitionFitting(duct_port, canvas_port)
        if fitting is None:
            raise ConnectionError("Revit không tạo được Transition chữ nhật sang tròn.")
        doc.Regenerate()

        type_id = revit_utils.get_id_val(fitting.GetTypeId())
        if type_id not in allowed_type_ids:
            raise ConnectionError(
                "Revit tạo Transition type ID={} ngoài Routing Preference của ống gió đã chọn.".format(type_id)
            )
        _verify_transition_fitting(doc, fitting, duct, canvas)
        created.append((fitting, duct, canvas))
        remaining_duct_ids.remove(duct_id)
        remaining_canvas_ids.remove(canvas_id)

    if remaining_duct_ids or remaining_canvas_ids:
        raise ConnectionError("Không tạo đủ đúng hai Transition cho cụm Fan.")
    return created


def _verify_committed_chain(doc, res):
    """Post-Commit: verify both complete duct-transition-canvas-fan chains and preserved duct peers."""
    if not isinstance(res, dict):
        raise ConnectionError("Kết quả đặt quạt không hợp lệ để hậu kiểm.")
    fan = doc.GetElement(res["fan_inst"].Id)
    cans = [doc.GetElement(res["canvas1_inst"].Id), doc.GetElement(res["canvas2_inst"].Id)]
    ducts = [doc.GetElement(res["duct1"].Id), doc.GetElement(res["duct2"].Id)]
    transition_links = []
    for link in res["transition_links"]:
        transition_links.append((
            doc.GetElement(link["fitting"].Id),
            doc.GetElement(link["duct"].Id),
            doc.GetElement(link["canvas"].Id),
        ))
    if fan is None or any(c is None for c in cans) or any(d is None for d in ducts) or any(
        f is None or d is None or c is None for f, d, c in transition_links
    ):
        raise ConnectionError("Thiếu phần tử quạt/Canvas/Transition/ống sau Commit; không xác nhận được kết nối.")

    for can in cans:
        if not revit_utils.verify_elements_connected(can, fan):
            raise ConnectionError("Thiếu kết nối vật lý Canvas–Fan sau Commit.")
    for fitting, duct, can in transition_links:
        if revit_utils.get_id_val(fitting.GetTypeId()) not in res["transition_type_ids"]:
            raise ConnectionError("Transition sau Commit không dùng đúng Routing Preference đã chụp trước khi cắt ống.")
        _verify_transition_fitting(doc, fitting, duct, can)

    fan_ports = revit_utils.get_physical_connectors(fan, domain=DB.Domain.DomainHvac)
    if len(fan_ports) != 2:
        raise ConnectionError("Fan sau Commit không còn đúng hai cổng HVAC vật lý.")
    fan_mid = (fan_ports[0].Origin + fan_ports[1].Origin) * 0.5
    if fan_mid.DistanceTo(res["expected_fan_center"]) > mm_to_feet(2.0):
        raise ConnectionError("Cao độ/tâm Fan sau Commit lệch khỏi lựa chọn Center/Top/Bottom.")

    # Verify original outer connections are preserved on remaining ducts
    # Each original physical pair is checked at its own connector origin (outer ends are not cut), so a
    # neighbor that owns several connections cannot mask the loss of one of them.
    for orig in res.get("original_outer_connections") or []:
        live = [
            c for d in ducts for c in revit_utils.get_physical_connectors(d, domain=DB.Domain.DomainHvac)
            if c.Origin.DistanceTo(orig["origin"]) < mm_to_feet(1.0)
        ]
        live_peer_ids = set()
        for c in live:
            live_peer_ids.update(_connector_peer_ids(c))
        for nid in orig["neighbor_ids"]:
            if nid not in live_peer_ids:
                raise ConnectionError("Kết nối ngoài ban đầu của ống gió (ID {}) bị mất sau khi đặt cụm quạt.".format(nid))


def execute_place_fan_on_duct(doc, duct, pick_point, fan_sym, canvas_sym, align_mode="center", canvas_len_mm=None,
                              preflight=None):
    """
    Insert a Fan into a straight rectangular duct with Canvas joints and two routed transitions.

    ``canvas_len_mm`` is accepted only so older integrations keep loading; the command measures
    the selected Canvas Family directly and uses that actual connector spacing for the duct cut.
    ``preflight``: a dict shared by one batch of the same Fan and Canvas types, so the temporary
    instances are measured once instead of before every fan. Only a passed check is kept in it.
    """
    revit_utils.validate_editable_elements(duct)
    curve = duct.Location.Curve
    if not isinstance(curve, DB.Line):
        raise ConnectionError("Chỉ hỗ trợ đặt quạt trên đoạn ống gió thẳng.")

    p0 = curve.GetEndPoint(0)
    p1 = curve.GetEndPoint(1)
    duct_vec = p1 - p0
    duct_len = duct_vec.GetLength()
    u_dir = duct_vec.Normalize()

    if abs(u_dir.Z) > 1e-3:
        raise ConnectionError("Chỉ hỗ trợ đặt quạt trên đoạn ống gió nằm ngang (độ dốc = 0).")

    # This workflow intentionally supports rectangular duct only.
    p_dia = duct.get_Parameter(DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM)
    if p_dia and p_dia.HasValue and p_dia.AsDouble() > 0:
        raise ConnectionError("Lệnh Fan hiện chỉ hỗ trợ ống gió chữ nhật để tạo hai Transition chữ nhật sang tròn.")
    p_w = duct.get_Parameter(DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM)
    p_h = duct.get_Parameter(DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM)
    if not (p_w and p_w.HasValue and p_w.AsDouble() > 0) or not (p_h and p_h.HasValue and p_h.AsDouble() > 0):
        raise ConnectionError(
            "Không đọc được kích thước chiều rộng/chiều cao hợp lệ của ống gió chữ nhật; từ chối đặt quạt với kích thước giả định."
        )
    w_duct = p_w.AsDouble()
    h_duct = p_h.AsDouble()

    # Preflight Fan, Canvas and the Duct Type routing rule before any destructive cut.
    if preflight:
        l_fan, w_fan, h_fan, fan_shape, v_local = preflight["fan"]
        l_canvas_actual = preflight["canvas"]
    else:
        l_fan, w_fan, h_fan, fan_shape, v_local = inspect_fan_geometry(doc, fan_sym)
        l_canvas_actual = inspect_fan_canvas_compatibility(doc, fan_sym, canvas_sym)
        if preflight is not None:
            preflight.update(fan=(l_fan, w_fan, h_fan, fan_shape, v_local), canvas=l_canvas_actual)
    l_canvas = l_canvas_actual
    delta_l = l_fan + 2.0 * l_canvas
    transition_type_ids = _get_transition_type_ids(doc, duct)

    margin = mm_to_feet(100.0)
    if duct_len < delta_l + margin * 2.0:
        raise ConnectionError(
            "Đoạn ống gió dài {:.0f} mm không đủ chỗ để chèn cụm Quạt + Canvas dài {:.0f} mm (Cần tối thiểu {:.0f} mm).".format(
                feet_to_mm(duct_len), feet_to_mm(delta_l), feet_to_mm(delta_l + margin * 2.0)
            )
        )

    # Kiểm tra tính tương thích căn chỉnh cao độ
    delta_z = 0.0
    if align_mode == "top":
        delta_z = (h_duct - h_fan) / 2.0
    elif align_mode == "bottom":
        delta_z = -(h_duct - h_fan) / 2.0
    elif align_mode == "center":
        delta_z = 0.0
    else:
        raise ConnectionError("Chế độ căn chỉnh '{}' không được hỗ trợ (chỉ hỗ trợ center, top, bottom).".format(align_mode))

    # Lưu vết các kết nối ngoài ban đầu của ống gió để hậu kiểm sau khi cắt
    original_outer_connections = []
    if hasattr(duct, "ConnectorManager") and duct.ConnectorManager:
        for c in duct.ConnectorManager.Connectors:
            if getattr(c, "IsConnected", False):
                neighbor_ids = _connector_peer_ids(c)
                if neighbor_ids:
                    original_outer_connections.append({"origin": c.Origin, "neighbor_ids": neighbor_ids})

    # 2. Xác định vị trí cắt trên ống gió
    proj = (pick_point - p0).DotProduct(u_dir)
    s_min = (delta_l / 2.0) + margin
    s_max = duct_len - (delta_l / 2.0) - margin
    s = max(s_min, min(proj, s_max))

    p_center = p0 + u_dir * s
    pt_cut1 = p_center - u_dir * (delta_l / 2.0)
    pt_cut2 = p_center + u_dir * (delta_l / 2.0)

    # 3. Cắt ống gió tại 2 điểm bằng MechanicalUtils.BreakCurve
    duct1_id = MechanicalUtils.BreakCurve(doc, duct.Id, pt_cut1)
    doc.Regenerate()
    gap_id = MechanicalUtils.BreakCurve(doc, duct.Id, pt_cut2)
    doc.Regenerate()
    doc.Delete(gap_id)
    doc.Regenerate()

    # 4. Tính toán độ lệch cao độ (Alignment Offset)
    delta_z = 0.0
    if align_mode == "top":
        delta_z = (h_duct - h_fan) / 2.0
    elif align_mode == "bottom":
        delta_z = -(h_duct - h_fan) / 2.0

    p_fan_pos = p_center + DB.XYZ(0, 0, delta_z)

    # 5. Đặt Family Quạt
    if not fan_sym.IsActive:
        fan_sym.Activate()
        doc.Regenerate()

    lvl_id = duct.LevelId
    lvl = doc.GetElement(lvl_id) if (lvl_id and lvl_id != DB.ElementId.InvalidElementId) else None
    if lvl is None:
        levels = DB.FilteredElementCollector(doc).OfClass(DB.Level).ToElements()
        lvl = levels[0] if levels else None

    if lvl:
        fan_inst = doc.Create.NewFamilyInstance(p_fan_pos, fan_sym, lvl, DB.Structure.StructuralType.NonStructural)
    else:
        fan_inst = doc.Create.NewFamilyInstance(p_fan_pos, fan_sym, DB.Structure.StructuralType.NonStructural)

    if fan_inst is None:
        raise ConnectionError("Không thể tạo FamilyInstance cho Quạt.")
    doc.Regenerate()

    # 6. Xoay Quạt theo hướng ống gió
    f_conns = [c for c in revit_utils.get_physical_connectors(fan_inst, domain=DB.Domain.DomainHvac)]
    if len(f_conns) >= 2:
        curr_vec = (f_conns[1].Origin - f_conns[0].Origin).Normalize()
        # Tính góc xoay trong mặt phẳng XY
        a1 = math.atan2(curr_vec.Y, curr_vec.X)
        a2 = math.atan2(u_dir.Y, u_dir.X)
        rot_ang = a2 - a1
        if abs(rot_ang) > 1e-5:
            axis = DB.Line.CreateBound(p_fan_pos, p_fan_pos + DB.XYZ.BasisZ * 10.0)
            DB.ElementTransformUtils.RotateElement(doc, fan_inst.Id, axis, rot_ang)
            doc.Regenerate()

        # Dịch chuyển quạt để tâm 2 connector trùng với p_fan_pos
        f_conns_after = [c for c in revit_utils.get_physical_connectors(fan_inst, domain=DB.Domain.DomainHvac)]
        mid_conns = (f_conns_after[0].Origin + f_conns_after[1].Origin) * 0.5
        shift_vec = p_fan_pos - mid_conns
        if shift_vec.GetLength() > 1e-5:
            DB.ElementTransformUtils.MoveElement(doc, fan_inst.Id, shift_vec)
            doc.Regenerate()

    # 7. Attach one round Canvas to each Fan port.
    f_conns_final = [c for c in revit_utils.get_physical_connectors(fan_inst, domain=DB.Domain.DomainHvac)]
    if len(f_conns_final) != 2 or any(c.Shape != DB.ConnectorProfileType.Round for c in f_conns_final):
        raise ConnectionError("Fan vừa đặt không có đúng hai cổng HVAC tròn để gắn Canvas.")
    fan_port_ids = [c.Id for c in f_conns_final]

    def _attach(port_id):
        try:
            return hvac_equipment_runner.execute_attach_canvas(
                doc, fan_inst, canvas_sym, chosen_port_id=port_id
            )
        except Exception as ex:
            raise ConnectionError(
                "Family Quạt/Canvas đã chọn không tương thích; không ép kết nối hoặc đổi Family/Type. Chi tiết: {}".format(ex)
            )

    res1 = _attach(fan_port_ids[0])
    res2 = _attach(fan_port_ids[1])
    doc.Regenerate()

    c1_inst = res1["canvas_inst"]
    c2_inst = res2["canvas_inst"]

    # 8. Insert actual rectangular-to-round fittings; never ConnectTo across profile shapes.
    duct1 = doc.GetElement(duct1_id)
    duct2 = duct
    if duct1 is None or duct2 is None:
        raise ConnectionError("Không tìm lại được hai đoạn ống sau khi cắt.")
    transition_links = _create_transition_connections(
        doc, [duct1, duct2], [c1_inst, c2_inst], transition_type_ids
    )

    doc.Regenerate()
    # The committed instances must retain the connector spacing measured during preflight.
    for can in (c1_inst, c2_inst):
        ports = [c for c in revit_utils.get_physical_connectors(can, domain=DB.Domain.DomainHvac)]
        if len(ports) != 2:
            raise ConnectionError("Cổ bạt không có đúng 2 cổng để đo chiều dài thực tế; đã hủy thao tác.")
        actual_length = ports[0].Origin.DistanceTo(ports[1].Origin)
        if abs(actual_length - l_canvas_actual) > mm_to_feet(2.0):
            raise ConnectionError(
                "Chiều dài cổ bạt sau khi đặt ({:.1f} mm) khác kết quả đo trước khi cắt ({:.1f} mm); đã hủy để không cắt sai.".format(
                    feet_to_mm(actual_length), feet_to_mm(l_canvas_actual)))

    return {
        "fan_inst": fan_inst,
        "canvas1_inst": c1_inst,
        "canvas2_inst": c2_inst,
        "duct1": duct1,
        "duct2": duct2,
        "transition_links": [
            {"fitting": fitting, "duct": link_duct, "canvas": link_canvas}
            for fitting, link_duct, link_canvas in transition_links
        ],
        "transition_type_ids": transition_type_ids,
        "canvas_length_mm": feet_to_mm(l_canvas_actual),
        "expected_fan_center": p_fan_pos,
        "original_outer_connections": original_outer_connections,
    }


class FanOptionsWindow(forms.WPFWindow):
    """Giao diện Dark Mode chuẩn Pykhang cho tùy chọn Đặt Quạt."""

    def __init__(self, xaml_path, fan_symbols, canvas_symbols):
        forms.WPFWindow.__init__(self, xaml_path)
        self.fan_symbols = fan_symbols
        self.canvas_symbols = canvas_symbols
        self.is_confirmed = False
        self.selected_fan = None
        self.selected_canvas = None
        self.align_mode = "center"

        # Title bar & Window drag
        self.HeaderBar.MouseDown += self.on_drag_window
        self.btnClose.Click += self.on_close_click
        self.btnCancel.Click += self.on_close_click
        self.btnRun.Click += self.on_run_click
        self.KeyDown += self.on_window_key_down

        # Populate Fan ComboBox
        self.fan_items = []
        for s in fan_symbols:
            fname = getattr(s, "FamilyName", "") or (s.Family.Name if getattr(s, "Family", None) else "")
            p = s.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
            sname = p.AsString() if (p and p.HasValue) else getattr(s, "Name", "")
            disp = "{} : {}".format(fname, sname)
            self.fan_items.append((disp, s))
            self.cbbFanSymbol.Items.Add(disp)

        if self.fan_items:
            self.cbbFanSymbol.SelectedIndex = 0

        # Populate Canvas ComboBox
        self.canvas_items = []
        for s in canvas_symbols:
            fname = getattr(s, "FamilyName", "") or (s.Family.Name if getattr(s, "Family", None) else "")
            p = s.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
            sname = p.AsString() if (p and p.HasValue) else getattr(s, "Name", "")
            disp = "{} : {}".format(fname, sname)
            self.canvas_items.append((disp, s))
            self.cbbCanvasSymbol.Items.Add(disp)

        if self.canvas_items:
            self.cbbCanvasSymbol.SelectedIndex = 0

    def on_drag_window(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass

    def on_close_click(self, sender, args):
        self.is_confirmed = False
        self.Close()

    def on_window_key_down(self, sender, args):
        if args.Key == Key.Escape:
            self.is_confirmed = False
            self.Close()
        elif args.Key == Key.Enter:
            self.on_run_click(sender, args)

    def on_run_click(self, sender, args):
        idx_fan = self.cbbFanSymbol.SelectedIndex
        if idx_fan < 0 or idx_fan >= len(self.fan_items):
            forms.alert("Vui lòng chọn Family Quạt.", title="[PYKHANG] Fan")
            return
        self.selected_fan = self.fan_items[idx_fan][1]

        idx_can = self.cbbCanvasSymbol.SelectedIndex
        if idx_can < 0 or idx_can >= len(self.canvas_items):
            forms.alert("Vui lòng chọn Family Canvas.", title="[PYKHANG] Fan")
            return
        self.selected_canvas = self.canvas_items[idx_can][1]

        if self.rbTop.IsChecked:
            self.align_mode = "top"
        elif self.rbBottom.IsChecked:
            self.align_mode = "bottom"
        else:
            self.align_mode = "center"

        self.is_confirmed = True
        self.Close()


class FanFailuresPreprocessor(DB.IFailuresPreprocessor):
    """FailuresPreprocessor cho giao dịch đặt quạt: bất kỳ lỗi (Error) nào cũng kích hoạt RollBack.

    Ghi lại câu lỗi của Revit vào `errors` để báo cáo nói được vì sao quạt không đặt được."""
    def __init__(self):
        self.errors = []

    def PreprocessFailures(self, failuresAccessor):
        msgs = failuresAccessor.GetFailureMessages()
        errs = [m for m in msgs if m.GetSeverity() == DB.FailureSeverity.Error]
        if errs:
            for m in errs:
                try:
                    text = m.GetDescriptionText()
                except Exception:
                    text = None
                if text and text not in self.errors:
                    self.errors.append(text)
            return DB.FailureProcessingResult.ProceedWithRollBack
        failuresAccessor.DeleteAllWarnings()
        return DB.FailureProcessingResult.Continue


def _apply_failure_options(txn, preprocessor):
    """Autodesk: Transaction.Start resets FailureHandlingOptions, so call this after a verified Start and
    before Commit/RollBack. Reads the options back and fails closed (child is then rolled back) if not active."""
    opts = txn.GetFailureHandlingOptions()
    opts.SetClearAfterRollback(True)
    opts.SetForcedModalHandling(True)  # synchronous Commit/RollBack; Pending only occurs for modeless handling
    opts.SetFailuresPreprocessor(preprocessor)
    txn.SetFailureHandlingOptions(opts)
    got = txn.GetFailureHandlingOptions()
    if not (got.GetClearAfterRollback() and got.GetForcedModalHandling() and got.GetFailuresPreprocessor() is not None):
        raise RuntimeError("Không kích hoạt được FailureHandlingOptions sau Start.")


def _safe_status(obj):
    try:
        return obj.GetStatus()
    except Exception:
        return None


def _finish_handle(obj, label, notes):
    """Bring the transaction/group handle to a verified terminal state.
    Autodesk contract: RollBack requires Started. Pending (failure processing unfinished) or unreadable
    status is never retried; ForcedModalHandling(True) keeps Commit/RollBack synchronous so it should not occur.
    Returns True if terminal (RolledBack, Committed, Uninitialized), False otherwise.
    """
    TS = DB.TransactionStatus
    terminal = (TS.RolledBack, TS.Committed, TS.Uninitialized)
    status = _safe_status(obj)
    if status in terminal:
        return True
    if status == TS.Started:
        try:
            notes.append("{} RollBack returned {}".format(label, obj.RollBack()))
        except Exception:
            notes.append("{} RollBack raised: {}".format(label, traceback.format_exc().strip().splitlines()[-1]))
        status = _safe_status(obj)
        if status in terminal:
            return True
    notes.append("{} unresolved, status {} (no RollBack attempted unless Started)".format(label, status))
    return False


def _run_fan_transactions(doc, duct, pick_pt, fan_sym, canvas_sym, align_mode, canvas_len_mm=None, preflight=None):
    """Run placement in TransactionGroup > Transaction with verified, ordered cleanup.

    Returns (outcome, traceback_text, notes); outcome is one of
      "committed"  - Commit and Assimilate both returned Committed,
      "reverted"   - failure and rollback COMPLETION confirmed by re-read status,
      "unresolved" - a handle is Pending/Started/unreadable: bounded rollback failed to reach terminal state.
    Never shows UI.
    """
    TS = DB.TransactionStatus
    tg = None
    t = None
    res = None
    outcome = None
    error_text = None
    notes = []
    try:
        tg = DB.TransactionGroup(doc, "Pykhang - Đặt Quạt Lên Ống Gió")
        st = tg.Start()
        if st != TS.Started:
            raise RuntimeError("TransactionGroup.Start trả về {}".format(st))
        t = DB.Transaction(doc, "Đặt Quạt và Gắn 2 Canvas")
        st = t.Start()
        if st != TS.Started:
            raise RuntimeError("Transaction.Start trả về {}".format(st))
        failures = FanFailuresPreprocessor()
        _apply_failure_options(t, failures)  # Start resets options: apply AFTER it
        res = execute_place_fan_on_duct(
            doc, duct, pick_pt, fan_sym, canvas_sym, align_mode=align_mode, preflight=preflight
        )
        st = t.Commit()
        if st != TS.Committed:
            why = u"; ".join(u" ".join(msg.split()) for msg in failures.errors)
            raise RuntimeError(u"Transaction.Commit không thành công: {}{}".format(
                st, u" ({})".format(why) if why else u""))
        # Post-Commit: re-read elements and verify all four links before the group is assimilated.
        _verify_committed_chain(doc, res)
        st = tg.Assimilate()
        if st != TS.Committed:
            raise RuntimeError("TransactionGroup.Assimilate không thành công: {}".format(st))
        outcome = "committed"
    except Exception:
        error_text = traceback.format_exc()

    if outcome != "committed":
        # Child must be verified terminal BEFORE the group is touched.
        child_ok = True if t is None else _finish_handle(t, "transaction", notes)
        if not child_ok:
            outcome = "unresolved"
        elif tg is None:
            outcome = "reverted"
        else:
            group_status = _safe_status(tg)
            if group_status == TS.Committed:
                outcome = "unresolved"
                notes.append("group already committed; model changes persist")
            elif _finish_handle(tg, "group", notes):
                outcome = "reverted"
            else:
                outcome = "unresolved"

    if outcome != "unresolved":
        # Both handles are terminal: dispose and report (never swallow) disposal failures.
        for label, obj in (("transaction", t), ("group", tg)):
            if obj is not None:
                try:
                    obj.Dispose()
                except Exception:
                    notes.append("{} Dispose raised: {}".format(label, traceback.format_exc().strip().splitlines()[-1]))
    if outcome == "committed" and isinstance(res, dict) and all(
        key in res for key in ("fan_inst", "canvas1_inst", "canvas2_inst", "transition_links")
    ):
        transition_ids = [str(conn_utils.get_id_val(item["fitting"].Id)) for item in res.get("transition_links", [])]
        notes.append(
            "Fan ID={}; Canvas IDs={},{}; Transition IDs={}; Canvas thực tế={:.1f} mm".format(
                conn_utils.get_id_val(res["fan_inst"].Id),
                conn_utils.get_id_val(res["canvas1_inst"].Id),
                conn_utils.get_id_val(res["canvas2_inst"].Id),
                ",".join(transition_ids),
                res.get("canvas_length_mm", 0.0),
            )
        )
    return outcome, error_text, notes


def execute_attach_canvas_to_both_ends(doc, fan_inst, canvas_sym):
    """Attach one selected Canvas to each of exactly two open physical HVAC ports on a Fan."""
    revit_utils.validate_editable_elements(fan_inst)
    if canvas_sym is None:
        raise ConnectionError("Chưa chọn Family/Type Canvas.")
    ports = revit_utils.get_physical_connectors(fan_inst, domain=DB.Domain.DomainHvac)
    if len(ports) != 2:
        raise ConnectionError("Fan được chọn phải có đúng 2 cổng HVAC vật lý; thao tác bị từ chối.")
    if any(port.IsConnected for port in ports):
        raise ConnectionError("Cả hai cổng HVAC của Fan phải đang mở trước khi gắn Canvas 2 đầu.")

    fan_id = revit_utils.get_id_val(fan_inst)
    port_ids = [port.Id for port in ports]
    results = []
    for port_id in port_ids:
        live_fan = doc.GetElement(DB.ElementId(int(fan_id)))
        if live_fan is None:
            raise ConnectionError("Không tìm lại được Fan trong khi gắn Canvas.")
        result = hvac_equipment_runner.execute_attach_canvas(
            doc, live_fan, canvas_sym, chosen_port_id=port_id
        )
        results.append(result)
    return {"fan_id": fan_id, "canvas_results": results}


def _verify_dual_canvas_committed(doc, res):
    """Verify both specific Fan-port ↔ Canvas-port links after Commit."""
    if not isinstance(res, dict) or len(res.get("canvas_results") or []) != 2:
        raise ConnectionError("Kết quả gắn Canvas 2 đầu không hợp lệ để hậu kiểm.")
    fan_id = int(res["fan_id"])
    fan = doc.GetElement(DB.ElementId(fan_id))
    if fan is None:
        raise ConnectionError("Không tìm lại được Fan sau Commit.")
    fan_ports = revit_utils.get_physical_connectors(fan, domain=DB.Domain.DomainHvac)
    if len(fan_ports) != 2:
        raise ConnectionError("Fan sau Commit không còn đúng hai cổng HVAC vật lý.")

    expected_canvas_ids = set()
    expected_fan_port_ids = set()
    for result in res["canvas_results"]:
        canvas_id = int(result["canvas_id"])
        expected_canvas_ids.add(canvas_id)
        canvas = doc.GetElement(DB.ElementId(canvas_id))
        if canvas is None:
            raise ConnectionError("Không tìm lại được một Canvas sau Commit.")
        target_id = result["connected_port_id"]
        expected_fan_port_ids.add(str(target_id))
        target = None
        for port in revit_utils.get_physical_connectors(fan, domain=DB.Domain.DomainHvac):
            if str(port.Id) == str(target_id):
                target = port
                break
        if target is None or not target.IsConnected:
            raise ConnectionError("Không tìm lại được đúng cổng Fan đã chọn sau Commit.")
        if _connector_peer_ids(target) != set([canvas_id]):
            raise ConnectionError("Cổng Fan sau Commit không nối đúng với Canvas đã chọn.")

        canvas_ports = revit_utils.get_physical_connectors(canvas, domain=DB.Domain.DomainHvac)
        if len(canvas_ports) != 2:
            raise ConnectionError("Canvas sau Commit không còn đúng hai cổng HVAC vật lý.")
        canvas_port_id = result.get("canvas_port_id")
        connected = [
            c for c in canvas_ports
            if canvas_port_id is not None and str(c.Id) == str(canvas_port_id)
            and fan_id in _connector_peer_ids(c)
        ]
        if len(connected) != 1 or not connected[0].IsConnected:
            raise ConnectionError("Không xác nhận được cổng Canvas nối vào Fan sau Commit.")
        if _connector_peer_ids(connected[0]) != set([fan_id]):
            raise ConnectionError("Cổng Canvas sau Commit có peer khác Fan đã chọn.")
        free_ports = [c for c in canvas_ports if c != connected[0] and not c.IsConnected]
        if len(free_ports) != 1:
            raise ConnectionError("Canvas sau Commit phải còn đúng một đầu mở.")

    if len(expected_canvas_ids) != 2 or len(expected_fan_port_ids) != 2:
        raise ConnectionError("Hai đầu Fan không tạo ra hai Canvas riêng biệt.")
    return True


def _run_dual_canvas_transactions(doc, fan_inst, canvas_sym):
    """Commit both Canvas attachments as one Undo unit with state-verified rollback."""
    TS = DB.TransactionStatus
    tg = None
    tx = None
    result = None
    error = None
    notes = []
    outcome = None
    try:
        tg = DB.TransactionGroup(doc, "Pykhang - Gắn Canvas 2 đầu Fan")
        if tg.Start() != TS.Started:
            raise RuntimeError("TransactionGroup.Start không trả về Started.")
        tx = DB.Transaction(doc, "Gắn Canvas vào hai đầu Fan")
        if tx.Start() != TS.Started:
            raise RuntimeError("Transaction.Start không trả về Started.")
        _apply_failure_options(tx, FanFailuresPreprocessor())
        result = execute_attach_canvas_to_both_ends(doc, fan_inst, canvas_sym)
        if tx.Commit() != TS.Committed:
            raise RuntimeError("Transaction.Commit không trả về Committed.")
        _verify_dual_canvas_committed(doc, result)
        if tg.Assimilate() != TS.Committed:
            raise RuntimeError("TransactionGroup.Assimilate không trả về Committed.")
        outcome = "committed"
    except Exception:
        error = traceback.format_exc()

    if outcome != "committed":
        child_ok = True if tx is None else _finish_handle(tx, "transaction", notes)
        if not child_ok:
            outcome = "unresolved"
        elif tg is None:
            outcome = "reverted"
        else:
            group_status = _safe_status(tg)
            if group_status == TS.Committed:
                outcome = "unresolved"
                notes.append("group already committed; model changes persist")
            elif _finish_handle(tg, "group", notes):
                outcome = "reverted"
            else:
                outcome = "unresolved"

    if outcome != "unresolved":
        for label, obj in (("transaction", tx), ("group", tg)):
            if obj is not None:
                try:
                    obj.Dispose()
                except Exception:
                    notes.append("{} Dispose raised: {}".format(label, traceback.format_exc().strip().splitlines()[-1]))
    return outcome, result, error, notes


def _symbol_label(symbol):
    family_name = getattr(symbol, "FamilyName", "") or ""
    parameter = symbol.get_Parameter(DB.BuiltInParameter.SYMBOL_NAME_PARAM)
    type_name = parameter.AsString() if parameter and parameter.HasValue else ""
    return "{} : {}".format(family_name, type_name)


def run_dual_canvas_command():
    """Ribbon entry: choose a Canvas, select a placed Fan, and attach both open ends atomically."""
    fan_symbols, _ = find_fan_symbols(doc)
    if not fan_symbols:
        forms.alert("Không tìm thấy Family Quạt hợp lệ đã nạp trong dự án.", title="[PYKHANG] Canvas 2 đầu")
        return
    canvas_primary, canvas_secondary = hvac_equipment_runner.find_canvas_symbols(doc)
    if not canvas_primary and not canvas_secondary:
        forms.alert("Không tìm thấy Family Canvas nào trong dự án.", title="[PYKHANG] Canvas 2 đầu")
        return

    import hvac_connection_ui
    win = hvac_connection_ui.HVACConnectionsWindow(mode="CANVAS")
    if win.txtTitle is not None:
        win.txtTitle.Text = "Gắn Canvas vào hai đầu Quạt"
    if win.txtPromptHelp is not None:
        win.txtPromptHelp.Text = "Chọn Family/Type Canvas, bấm Bắt đầu rồi chọn một Fan có đúng hai cổng HVAC đang mở."
    win.ShowDialog()
    if not getattr(win, "confirmed", False) or win.canvas_sym is None:
        return

    symbol_ids = set(revit_utils.get_id_val(symbol) for symbol in fan_symbols)
    try:
        pick_ref = uidoc.Selection.PickObject(
            UI.Selection.ObjectType.Element,
            FanInstanceSelectionFilter(symbol_ids),
            "Chọn Family Quạt đã đặt có hai cổng HVAC đang mở (ESC để hủy):"
        )
    except OperationCanceledException:
        return
    except Exception as ex:
        forms.alert("Lỗi khi chọn Fan: {}".format(ex), title="[PYKHANG] Canvas 2 đầu")
        return

    fan_inst = doc.GetElement(pick_ref.ElementId) if pick_ref else None
    if fan_inst is None:
        return
    ports = revit_utils.get_physical_connectors(fan_inst, domain=DB.Domain.DomainHvac)
    if len(ports) != 2 or any(port.IsConnected for port in ports):
        forms.alert(
            "Fan phải có đúng hai cổng HVAC vật lý và cả hai cổng đang mở. Mô hình chưa bị thay đổi.",
            title="[PYKHANG] Canvas 2 đầu"
        )
        return

    outcome, result, error, notes = _run_dual_canvas_transactions(doc, fan_inst, win.canvas_sym)
    if outcome == "committed":
        ids = [str(item.get("canvas_id")) for item in result.get("canvas_results", [])]
        forms.alert(
            "Đã gắn Canvas ở cả hai đầu Fan.\n- Canvas: {}\n- Element ID: {}\n- Undo một lần sẽ hoàn tác cả hai đầu.".format(
                _symbol_label(win.canvas_sym), ", ".join(ids)
            ),
            title="[PYKHANG] Canvas 2 đầu",
            warn_icon=False
        )
        return

    try:
        logger.error("Dual Canvas attach failed (%s): %s | %s", outcome, error, "; ".join(notes))
    except Exception:
        pass
    last_line = (error or "").strip().splitlines()[-1] if (error or "").strip() else "Lỗi không xác định"
    if outcome == "reverted":
        forms.alert("Không thể gắn đủ hai Canvas; đã xác nhận hoàn tác:\n{}".format(last_line), title="[PYKHANG] Canvas 2 đầu")
        return
    raise RuntimeError(
        "Giao dịch gắn Canvas 2 đầu chưa về trạng thái terminal an toàn: {}".format("; ".join(notes))
    )


def run_fan_command():
    """Điểm kích hoạt chính của lệnh Đặt Quạt."""
    fan_primary, fan_sec = find_fan_symbols(doc)
    all_fans = fan_primary + fan_sec
    if not all_fans:
        forms.alert(
            "Không tìm thấy Family Quạt nào trong dự án.\nVui lòng tải Family Quạt (Mechanical Equipment hoặc Duct Accessory) vào dự án trước.",
            title="[PYKHANG] Fan"
        )
        return

    can_primary, can_sec = hvac_equipment_runner.find_canvas_symbols(doc)
    all_canvases = can_primary + can_sec
    if not all_canvases:
        forms.alert(
            "Không tìm thấy Family Cổ bạt Canvas nào trong dự án.\nVui lòng tải Family Canvas vào dự án trước.",
            title="[PYKHANG] Fan"
        )
        return

    xaml_path = os.path.join(
        os.path.dirname(__file__), "FanOptions.xaml"
    )
    if not os.path.isfile(xaml_path):
        raise IOError("Không tìm thấy giao diện FanOptions.xaml tại: {}".format(xaml_path))

    win = FanOptionsWindow(xaml_path, all_fans, all_canvases)
    win.ShowDialog()

    if not win.is_confirmed:
        return

    fan_sym = win.selected_fan
    canvas_sym = win.selected_canvas
    align_mode = win.align_mode

    # Pick ống gió trên Revit
    try:
        filt = DuctSelectionFilter()
        pick_ref = uidoc.Selection.PickObject(
            UI.Selection.ObjectType.PointOnElement, filt, "Chọn vị trí trên ống gió cần đặt Quạt:"
        )
    except OperationCanceledException:
        return
    except Exception as ex:
        forms.alert("Lỗi khi chọn ống gió: {}".format(ex), title="[PYKHANG] Fan")
        return

    duct = doc.GetElement(pick_ref.ElementId)
    pick_pt = pick_ref.GlobalPoint

    outcome, error_text, cleanup_notes = _run_fan_transactions(
        doc, duct, pick_pt, fan_sym, canvas_sym, align_mode
    )

    if outcome == "committed":
        mode_text = "Đồng tâm"
        if align_mode == "top":
            mode_text = "Bằng đỉnh"
        elif align_mode == "bottom":
            mode_text = "Bằng đáy"

        forms.alert(
            "Đặt Quạt, hai Canvas và hai Transition thành công!\n- Căn chỉnh: {}\n- Chiều dài Canvas: tự đọc theo Family\n- Element IDs: {}".format(
                mode_text, "; ".join(cleanup_notes)
            ),
            title="[PYKHANG] Fan"
        )
        return

    try:
        logger.error("Fan placement failed (%s):\n%s\nCleanup: %s", outcome, error_text, "; ".join(cleanup_notes))
    except Exception:
        pass
    last_line = (error_text or "").strip().splitlines()[-1] if (error_text or "").strip() else "Lỗi không xác định"

    if outcome == "reverted":
        # Rollback completion was verified by re-reading transaction status.
        forms.alert(
            "Lỗi khi thực hiện đặt quạt (đã hoàn tác, xác nhận hoàn tất):\n{}".format(last_line),
            title="[PYKHANG] Fan"
        )
        return

    # outcome == "unresolved": Bounded rollback could not reach terminal state.
    # Command MUST NOT return normally with open handles.
    logger.error("[PYKHANG] Fan UNRESOLVED - KHÔNG xác nhận được hoàn tác terminal: %s", "; ".join(cleanup_notes))
    raise RuntimeError("Giao dịch đặt quạt không thể đưa về trạng thái terminal an toàn ({}). Lệnh dừng khẩn cấp.".format("; ".join(cleanup_notes)))
