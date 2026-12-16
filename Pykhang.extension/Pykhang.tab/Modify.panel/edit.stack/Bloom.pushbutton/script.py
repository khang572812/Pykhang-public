# -*- coding: utf-8 -*-
__title__ = "Bloom"
__doc__ = ("Vẽ đoạn Ống / Ống gió / Ống luồn dây / Máng cáp dài 500 mm từ đầu hở gần điểm click, "
           "hỗ trợ cả Equipment, Accessory và tự nhận diện DuctType theo hình dạng.")
__author__ = "FireProtectionTools"

import math
from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.DB.Plumbing import Pipe, PipeType, PipingSystemType
from Autodesk.Revit.DB.Mechanical import Duct, DuctType, MechanicalSystemType
from Autodesk.Revit.DB.Electrical import CableTray, CableTrayType, Conduit, ConduitType
from unit_converter import mm_to_feet
from bloom_core import classify_connector, choose_duct_type_id, choose_system_type_id, enum_name
import conn_utils

logger = script.get_logger()
uidoc = revit.uidoc
doc = revit.doc

BLOOM_LENGTH_MM = 500.0


class BloomSelectionFilter(UI.Selection.ISelectionFilter):
    """Cho phép chọn Pipe, Duct, CableTray, Conduit hoặc Equipment/Accessory/Fitting có Connector."""

    def AllowElement(self, elem):
        return conn_utils.get_manager(elem) is not None

    def AllowReference(self, reference, position):
        return True


def _connector_kind(conn):
    return classify_connector(getattr(conn, "Domain", None), getattr(conn, "Shape", None))


def _set_param(elem, bip, value):
    if value is None or value <= 0:
        return
    p = elem.get_Parameter(bip)
    if p is not None and not p.IsReadOnly:
        p.Set(value)


def _match_duct_dimensions(duct, tmpl):
    if tmpl.Shape == DB.ConnectorProfileType.Round:
        _set_param(duct, DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM, tmpl.Radius * 2.0)
    elif tmpl.Shape in (DB.ConnectorProfileType.Rectangular, DB.ConnectorProfileType.Oval):
        _set_param(duct, DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM, tmpl.Width)
        _set_param(duct, DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM, tmpl.Height)


def _same_connector_system(conn_a, conn_b, kind):
    if kind == "duct":
        sa = getattr(conn_a, "DuctSystemType", None)
        sb = getattr(conn_b, "DuctSystemType", None)
        return sa is None or sb is None or sa == sb
    if kind == "pipe":
        sa = getattr(conn_a, "PipeSystemType", None)
        sb = getattr(conn_b, "PipeSystemType", None)
        return sa is None or sb is None or sa == sb
    return True


def _find_connected_peer_type_id(elem, conn, kind):
    cm = conn_utils.get_manager(elem)
    if cm is None:
        return None
    target_shape = enum_name(getattr(conn, "Shape", None))
    class_map = {
        "pipe": Pipe,
        "duct": Duct,
        "conduit": Conduit,
        "cable_tray": CableTray,
    }
    expected_cls = class_map.get(kind)
    if expected_cls is None:
        return None

    # Duyet BFS qua phu kien/fitting (toi da 4 lop) de tim MEPCurve gan nhat.
    # Uu tien lop dau co loc cung he; neu khong co thi bo loc he (connector
    # fitting hay bao PipeSystemType khac/undefined lam bo sot ong ke ben).
    for strict in (True, False):
        seen = set([conn_utils.get_id_val(elem.Id)])
        frontier = [(elem, conn)]
        for _depth in range(4):
            nxt = []
            for cur, ref_conn in frontier:
                mgr = conn_utils.get_manager(cur)
                if mgr is None:
                    continue
                for c in mgr.Connectors:
                    if not c.IsConnected:
                        continue
                    if strict and not _same_connector_system(ref_conn, c, kind):
                        continue
                    for r in c.AllRefs:
                        owner = getattr(r, "Owner", None)
                        if owner is None or conn_utils.get_id_val(owner.Id) in seen:
                            continue
                        seen.add(conn_utils.get_id_val(owner.Id))
                        if isinstance(owner, expected_cls):
                            if kind == "duct" and enum_name(getattr(r, "Shape", None)) != target_shape:
                                continue
                            return owner.GetTypeId()
                        if isinstance(owner, DB.FamilyInstance):
                            nxt.append((owner, ref_conn))
            frontier = nxt
            if not frontier:
                break
    return None


def _element_name(elem):
    try:
        return DB.Element.Name.__get__(elem)
    except Exception:
        return getattr(elem, "Name", "")


def _find_type_id(active_doc, elem, conn, kind):
    """Lấy Type của MEPCurve gốc/đang nối cùng dạng; fallback chọn Type đúng Domain & Shape."""
    if isinstance(elem, DB.MEPCurve):
        return elem.GetTypeId()

    peer_type_id = _find_connected_peer_type_id(elem, conn, kind)
    if peer_type_id is not None and peer_type_id != DB.ElementId.InvalidElementId:
        return peer_type_id

    if kind == "pipe":
        return DB.FilteredElementCollector(active_doc).OfClass(PipeType).FirstElementId()
    if kind == "conduit":
        return DB.FilteredElementCollector(active_doc).OfClass(ConduitType).FirstElementId()
    if kind == "cable_tray":
        return DB.FilteredElementCollector(active_doc).OfClass(CableTrayType).FirstElementId()
    if kind == "duct":
        rows = []
        for dt in DB.FilteredElementCollector(active_doc).OfClass(DuctType):
            rows.append((
                dt.Id,
                getattr(dt, "Shape", None),
                getattr(dt, "FamilyName", ""),
                _element_name(dt),
            ))
        return choose_duct_type_id(rows, getattr(conn, "Shape", None), DB.ElementId.InvalidElementId)
    return DB.ElementId.InvalidElementId


def _find_system_type_id(active_doc, conn, kind):
    if kind not in ("pipe", "duct"):
        return DB.ElementId.InvalidElementId

    sys_id = conn_utils.get_system_type_id(conn)
    if sys_id is not None and sys_id != DB.ElementId.InvalidElementId:
        return sys_id

    if kind == "duct":
        target_sys = getattr(conn, "DuctSystemType", None)
        sys_cls = MechanicalSystemType
    else:
        target_sys = getattr(conn, "PipeSystemType", None)
        sys_cls = PipingSystemType

    rows = []
    for st in DB.FilteredElementCollector(active_doc).OfClass(sys_cls):
        param = st.get_Parameter(DB.BuiltInParameter.RBS_SYSTEM_CLASSIFICATION_PARAM)
        param_text = param.AsString() if param is not None and param.HasValue else ""
        rows.append((st.Id, getattr(st, "SystemClassification", None), param_text, _element_name(st)))
    return choose_system_type_id(rows, target_sys, DB.ElementId.InvalidElementId)


def _find_level_id(active_doc, elem, origin):
    level_id = getattr(elem, "LevelId", DB.ElementId.InvalidElementId)
    if level_id is not None and level_id != DB.ElementId.InvalidElementId:
        return level_id
    ref_level = getattr(elem, "ReferenceLevel", None)
    if ref_level is not None:
        return ref_level.Id
    return conn_utils.get_nearest_level_id(active_doc, origin.Z)


def _extend_mep_curve(elem, conn, direction, length_ft):
    """Kéo dài trực tiếp MEPCurve thay vì tạo đoạn mới nối đối đầu không có Union."""
    loc = getattr(elem, "Location", None)
    curve = getattr(loc, "Curve", None) if loc is not None else None
    if not isinstance(elem, DB.MEPCurve) or not isinstance(curve, DB.Line):
        return False
    e0, e1 = curve.GetEndPoint(0), curve.GetEndPoint(1)
    delta = direction.Multiply(length_ft)
    if conn.Origin.DistanceTo(e0) <= conn.Origin.DistanceTo(e1):
        loc.Curve = DB.Line.CreateBound(e0 + delta, e1)
    else:
        loc.Curve = DB.Line.CreateBound(e0, e1 + delta)
    return True


def _align_stub_orientation(active_doc, new_el, conn, origin, direction):
    """Xoay đoạn ống gió chữ nhật/oval hoặc máng cáp mới khớp BasisX của đầu nối gốc."""
    stub_conn = conn_utils.find_nearest_connector(new_el, origin, True)
    if stub_conn is None:
        return None
    src_raw = conn.CoordinateSystem.BasisX
    dst_raw = stub_conn.CoordinateSystem.BasisX
    src_x = src_raw - direction.Multiply(src_raw.DotProduct(direction))
    dst_x = dst_raw - direction.Multiply(dst_raw.DotProduct(direction))
    if src_x.GetLength() < 1e-6 or dst_x.GetLength() < 1e-6:
        return stub_conn
    angle = dst_x.Normalize().AngleOnPlaneTo(src_x.Normalize(), direction)
    if abs(angle) > 1e-4 and abs(abs(angle) - 2.0 * math.pi) > 1e-4:
        axis = DB.Line.CreateBound(origin, origin + direction)
        DB.ElementTransformUtils.RotateElement(active_doc, new_el.Id, axis, angle)
        active_doc.Regenerate()
        stub_conn = conn_utils.find_nearest_connector(new_el, origin, True)
    return stub_conn


def _verify_bloom_connection(conn, stub_conn):
    if not (conn.IsConnected and stub_conn.IsConnected and conn.IsConnectedTo(stub_conn)):
        raise RuntimeError("Kết nối Bloom chưa nối kín sau khi Commit.")
    tol = mm_to_feet(0.5)
    shape = getattr(conn, "Shape", None)
    if shape == DB.ConnectorProfileType.Round:
        if abs(conn.Radius - stub_conn.Radius) > tol:
            raise RuntimeError("Kích thước ống tròn sau Bloom không khớp đầu nối gốc.")
    elif shape in (DB.ConnectorProfileType.Rectangular, DB.ConnectorProfileType.Oval):
        if abs(conn.Width - stub_conn.Width) > tol or abs(conn.Height - stub_conn.Height) > tol:
            raise RuntimeError("Kích thước WxH sau Bloom không khớp đầu nối gốc.")


def bloom_from_ref(active_doc, ref):
    elem = active_doc.GetElement(ref.ElementId)
    if elem is None:
        forms.alert("Không đọc được phần tử được chọn.", title="Bloom")
        return False

    open_conns = conn_utils.get_all_connectors(elem, ends_only=True, open_only=True)
    if not open_conns:
        forms.alert("Không tìm thấy đầu nối hở (Open Connector) nào ở gần vị trí click. "
                    "Hãy đảm bảo đầu nối chưa bị nối với vật khác.", title="Bloom")
        return False

    supported_conns = [c for c in open_conns if _connector_kind(c) is not None]
    if not supported_conns:
        forms.alert("Chỉ hỗ trợ đầu nối thuộc hệ Ống nước (Piping), Ống gió (HVAC), "
                    "Ống luồn dây (Conduit) hoặc Máng cáp (CableTray).", title="Bloom")
        return False

    conn = min(supported_conns, key=lambda c: c.Origin.DistanceTo(ref.GlobalPoint))
    kind = _connector_kind(conn)
    origin = conn.Origin
    raw_dir = conn.CoordinateSystem.BasisZ
    if raw_dir.GetLength() < 1e-9:
        forms.alert("Đầu nối không có hướng (BasisZ) hợp lệ.", title="Bloom")
        return False
    direction = raw_dir.Normalize()
    length_ft = mm_to_feet(BLOOM_LENGTH_MM)

    # Với MEPCurve thẳng: kéo dài trực tiếp để không sinh 2 đoạn nối đối đầu không Union.
    if isinstance(elem, DB.MEPCurve) and isinstance(getattr(elem.Location, "Curve", None), DB.Line):
        try:
            with revit.Transaction("[GEN] Bloom"):
                _extend_mep_curve(elem, conn, direction, length_ft)
                active_doc.Regenerate()
            logger.info("Bloom: đã kéo dài {} thêm {} mm.".format(elem.Id, BLOOM_LENGTH_MM))
            return True
        except Exception as ex:
            logger.error("Bloom lỗi: {}".format(ex))
            forms.alert("Lỗi: {}".format(ex), title="Bloom")
            return False

    type_id = _find_type_id(active_doc, elem, conn, kind)
    if type_id is None or type_id == DB.ElementId.InvalidElementId:
        if kind == "duct":
            forms.alert("Không tìm thấy DuctType phù hợp với tiết diện {} trong dự án.".format(
                enum_name(getattr(conn, "Shape", None)) or "đầu nối"), title="Bloom")
        else:
            forms.alert("Không thể xác định được loại vật liệu (Type) phù hợp trong dự án.", title="Bloom")
        return False

    sys_id = _find_system_type_id(active_doc, conn, kind)
    if kind in ("pipe", "duct") and (sys_id is None or sys_id == DB.ElementId.InvalidElementId):
        forms.alert("Không tìm thấy System Type phù hợp trong dự án cho đầu nối này.", title="Bloom")
        return False

    level_id = _find_level_id(active_doc, elem, origin)
    if level_id is None or level_id == DB.ElementId.InvalidElementId:
        forms.alert("Không xác định được Level phù hợp trong dự án.", title="Bloom")
        return False

    end_pt = origin + direction.Multiply(length_ft)

    try:
        with revit.Transaction("[GEN] Bloom"):
            if kind == "pipe":
                new_el = Pipe.Create(active_doc, sys_id, type_id, level_id, origin, end_pt)
                _set_param(new_el, DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM, getattr(conn, "Radius", 0.0) * 2.0)
            elif kind == "duct":
                new_el = Duct.Create(active_doc, sys_id, type_id, level_id, origin, end_pt)
                _match_duct_dimensions(new_el, conn)
            elif kind == "conduit":
                new_el = Conduit.Create(active_doc, type_id, origin, end_pt, level_id)
                _set_param(new_el, DB.BuiltInParameter.RBS_CONDUIT_DIAMETER_PARAM,
                           getattr(conn, "Radius", 0.0) * 2.0)
            else:
                new_el = CableTray.Create(active_doc, type_id, origin, end_pt, level_id)
                _set_param(new_el, DB.BuiltInParameter.RBS_CABLETRAY_WIDTH_PARAM, getattr(conn, "Width", 0.0))
                _set_param(new_el, DB.BuiltInParameter.RBS_CABLETRAY_HEIGHT_PARAM, getattr(conn, "Height", 0.0))

            active_doc.Regenerate()

            if kind in ("duct", "cable_tray"):
                stub_conn = _align_stub_orientation(active_doc, new_el, conn, origin, direction)
            else:
                stub_conn = conn_utils.find_nearest_connector(new_el, origin, True)
            if stub_conn is None:
                raise RuntimeError("Không tìm thấy đầu nối hở trên đoạn mới tạo để kết nối.")
            conn.ConnectTo(stub_conn)
            active_doc.Regenerate()
            _verify_bloom_connection(conn, stub_conn)

        logger.info("Bloom: đã tạo đoạn {} dài {} mm.".format(new_el.Id, BLOOM_LENGTH_MM))
        return True
    except Exception as ex:
        logger.error("Bloom lỗi: {}".format(ex))
        forms.alert("Lỗi: {}".format(ex), title="Bloom")
        return False


def main():
    while True:
        try:
            ref = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.PointOnElement,
                BloomSelectionFilter(),
                "Click vào gần đầu hở của Ống, Phụ kiện, Thiết bị hoặc Máng cáp/Conduit để Bloom (Bấm ESC để hoàn tất):"
            )
        except OperationCanceledException:
            break
        bloom_from_ref(doc, ref)


if __name__ == "__main__":
    try:
        main()
    except OperationCanceledException:
        pass
    except Exception as ex:
        logger.error("Bloom lỗi: {}".format(ex))
        forms.alert("Lỗi: {}".format(ex), title="Bloom")
