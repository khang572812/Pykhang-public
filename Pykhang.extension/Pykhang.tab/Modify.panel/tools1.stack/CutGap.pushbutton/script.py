# -*- coding: utf-8 -*-
__title__ = "Cut\nGap"
__doc__ = "Chọn 2 điểm trên cùng một Ống / Ống gió / Máng cáp / Ống luồn dây, xóa đoạn nằm giữa 2 điểm."
__author__ = "FireProtectionTools"

from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.DB.Plumbing import Pipe, PlumbingUtils
from Autodesk.Revit.DB.Mechanical import Duct, MechanicalUtils
from Autodesk.Revit.DB.Electrical import CableTray, Conduit
import conn_utils
from unit_converter import mm_to_feet

logger = script.get_logger()
uidoc = revit.uidoc
doc = revit.doc

MIN_DIST_FROM_END_MM = 20.0  # khoảng cách tối thiểu tới 2 đầu
MIN_GAP_MM = 10.0  # khe hở nhỏ nhất giữa 2 điểm chọn


class CutGapSelectionFilter(UI.Selection.ISelectionFilter):
    """Chỉ cho chọn Pipe, Duct, CableTray, Conduit; có only_id thì khóa vào đúng phần tử đó."""

    def __init__(self, only_id=None):
        self.only_id = only_id

    def AllowElement(self, elem):
        if self.only_id is not None:
            return elem.Id == self.only_id
        return isinstance(elem, (Pipe, Duct, CableTray, Conduit))

    def AllowReference(self, reference, position):
        return True


def _station_on_axis(p0, p1, click_pt):
    """Khoảng cách từ p0 dọc đường tâm tới điểm click.

    Tuyến dốc tới 45 độ lấy theo mặt bằng để vết cắt nằm đúng chỗ click; dốc hơn thì chiếu vuông góc.
    """
    axis = p1 - p0
    flat = DB.XYZ(axis.X, axis.Y, 0.0)
    ref_dir = flat if flat.GetLength() >= abs(axis.Z) else axis
    return axis.GetLength() * (click_pt - p0).DotProduct(ref_dir) / ref_dir.DotProduct(ref_dir)


def compute_cut_points(p0, p1, click1, click2, min_seg_ft, min_gap_ft):
    """Đổi 2 điểm click (thứ tự bất kỳ) thành 2 điểm cắt trên đường tâm, xếp từ p0 tới p1."""
    total_len = p0.DistanceTo(p1)
    if total_len <= 1e-9:
        raise ValueError("Đoạn ống/máng quá ngắn để cắt.")
    s1, s2 = sorted((_station_on_axis(p0, p1, click1), _station_on_axis(p0, p1, click2)))
    if s2 - s1 < min_gap_ft:
        raise ValueError("Hai điểm chọn quá gần nhau (cần cách tối thiểu {:.0f} mm).".format(MIN_GAP_MM))
    if s1 < min_seg_ft or total_len - s2 < min_seg_ft:
        raise ValueError("Điểm cắt quá gần đầu tuyến (cần còn tối thiểu {:.0f} mm mỗi đầu).".format(
            MIN_DIST_FROM_END_MM))
    unit_dir = (p1 - p0).Multiply(1.0 / total_len)
    return p0 + unit_dir.Multiply(s1), p0 + unit_dir.Multiply(s2)


def _has_connected_branch(elem):
    """True nếu trên thân đoạn có nhánh (tap/takeoff) đang nối."""
    cm = conn_utils.get_manager(elem)
    if cm is None:
        return False
    return any(c.ConnectorType == DB.ConnectorType.Curve and c.IsConnected for c in cm.Connectors)


def _find_connector_at(elem, pt, tol_ft=None):
    """Tìm connector gần điểm pt nhất trên MEPCurve hoặc FamilyInstance (MEPModel)."""
    cm = conn_utils.get_manager(elem)
    if cm is None:
        return None
    best = None
    best_dist = float("inf")
    for conn in cm.Connectors:
        d = conn.Origin.DistanceTo(pt)
        if d < best_dist:
            best_dist = d
            best = conn
    if tol_ft is not None and best_dist > tol_ft:
        return None
    return best


def _get_external_peer_at(elem, end_pt):
    """Lấy (connector_của_elem, (peer_owner_id, peer_origin)) tại đầu end_pt trước khi xóa/cắt."""
    tol_ft = mm_to_feet(5.0)
    conn = _find_connector_at(elem, end_pt, tol_ft=tol_ft)
    if conn is None or not getattr(conn, "IsConnected", False):
        return None, None
    for ref in conn.AllRefs:
        owner = getattr(ref, "Owner", None)
        if owner is None or owner.Id == elem.Id:
            continue
        if hasattr(DB, "ConnectorType") and getattr(ref, "ConnectorType", None) == DB.ConnectorType.Logical:
            continue
        return conn, (owner.Id, ref.Origin)
    return conn, None


def _reconnect_peer_at(new_elem, end_pt, peer_info):
    """Khôi phục kết nối giữa đầu end_pt của new_elem với peer tươi từ (owner_id, origin)."""
    if peer_info is None:
        return True
    peer_owner_id, peer_origin = peer_info
    peer_elem = doc.GetElement(peer_owner_id)
    if peer_elem is None:
        return False
    tol_ft = mm_to_feet(5.0)
    new_conn = _find_connector_at(new_elem, end_pt, tol_ft=tol_ft)
    peer_conn = _find_connector_at(peer_elem, peer_origin, tol_ft=tol_ft)
    if new_conn is None or peer_conn is None:
        return False
    try:
        if not new_conn.IsConnectedTo(peer_conn):
            new_conn.ConnectTo(peer_conn)
        return bool(new_conn.IsConnectedTo(peer_conn))
    except Exception:
        return False


def _find_segment_at_endpoint(segments, pt, tol_ft):
    """Tìm đoạn MEP có một đầu mút nằm tại pt (trong dung sai tol_ft)."""
    for seg in segments:
        if seg is None or getattr(seg, "Location", None) is None:
            continue
        curve = getattr(seg.Location, "Curve", None)
        if curve is None:
            continue
        a = curve.GetEndPoint(0)
        b = curve.GetEndPoint(1)
        if a.DistanceTo(pt) <= tol_ft or b.DistanceTo(pt) <= tol_ft:
            return seg
    return None


def _find_segment_containing(segments, pt, tol_ft):
    """Tìm đoạn MEP có đường tim đi qua điểm nằm trong pt (không trùng sát đầu mút)."""
    for seg in segments:
        if seg is None or getattr(seg, "Location", None) is None:
            continue
        curve = getattr(seg.Location, "Curve", None)
        if curve is None:
            continue
        a = curve.GetEndPoint(0)
        b = curve.GetEndPoint(1)
        seg_len = a.DistanceTo(b)
        da = pt.DistanceTo(a)
        db = pt.DistanceTo(b)
        if da > tol_ft and db > tol_ft and abs((da + db) - seg_len) <= tol_ft:
            return seg
    return None


def _find_center_gap_segment(segments, p_cut1, p_cut2, gap_ft, tol_ft):
    """Tìm đoạn giữa nằm gọn giữa p_cut1 và p_cut2 để xóa tạo khe hở."""
    mid_gap = (p_cut1 + p_cut2).Multiply(0.5)
    for seg in segments:
        if seg is None or getattr(seg, "Location", None) is None:
            continue
        curve = getattr(seg.Location, "Curve", None)
        if curve is None:
            continue
        a = curve.GetEndPoint(0)
        b = curve.GetEndPoint(1)
        seg_len = a.DistanceTo(b)
        seg_mid = (a + b).Multiply(0.5)
        if seg_mid.DistanceTo(mid_gap) <= tol_ft and abs(seg_len - gap_ft) <= tol_ft * 2.0:
            return seg
    return None


def _break_curve_with_gap(elem, p0, p1, p_cut1, p_cut2, break_fn):
    """Cắt Pipe/Duct tại 2 điểm tạo khe hở thực tế và xóa đoạn giữa, bảo toàn kết nối 2 đầu ngoài."""
    gap_len = p_cut1.DistanceTo(p_cut2)
    tol_ft = mm_to_feet(5.0)
    _, peer0 = _get_external_peer_at(elem, p0)
    _, peer1 = _get_external_peer_at(elem, p1)

    id_a = break_fn(doc, elem.Id, p_cut1)
    doc.Regenerate()
    candidates = [elem]
    if id_a is not None and id_a != DB.ElementId.InvalidElementId:
        seg_a = doc.GetElement(id_a)
        if seg_a is not None:
            candidates.append(seg_a)

    seg_for_cut2 = _find_segment_containing(candidates, p_cut2, tol_ft)
    if seg_for_cut2 is None:
        raise ValueError("Không xác định được đoạn chứa điểm cắt thứ hai.")

    id_b = break_fn(doc, seg_for_cut2.Id, p_cut2)
    doc.Regenerate()
    all_segs = list(candidates)
    if id_b is not None and id_b != DB.ElementId.InvalidElementId:
        seg_b = doc.GetElement(id_b)
        if seg_b is not None:
            all_segs.append(seg_b)

    mid_seg = _find_center_gap_segment(all_segs, p_cut1, p_cut2, gap_len, tol_ft)
    if mid_seg is None:
        raise ValueError("Không xác định được đoạn khe hở ở giữa để xóa.")
    if _has_connected_branch(mid_seg):
        raise ValueError("Đoạn giữa 2 điểm đang có nhánh nối vào. Chọn lại 2 điểm không chứa nhánh.")
    mid_seg_id = mid_seg.Id
    kept_ids = [seg.Id for seg in all_segs if seg is not None and seg.Id != mid_seg_id]
    doc.Delete(mid_seg_id)
    doc.Regenerate()

    remaining = [doc.GetElement(eid) for eid in kept_ids]
    remaining = [seg for seg in remaining if seg is not None and getattr(seg, "IsValidObject", True)]
    if peer0 is not None:
        seg0 = _find_segment_at_endpoint(remaining, p0, tol_ft)
        if seg0 is None or not _reconnect_peer_at(seg0, p0, peer0):
            raise RuntimeError("Mất kết nối đầu ngoài 1 sau khi cắt khe hở.")
    if peer1 is not None:
        seg1 = _find_segment_at_endpoint(remaining, p1, tol_ft)
        if seg1 is None or not _reconnect_peer_at(seg1, p1, peer1):
            raise RuntimeError("Mất kết nối đầu ngoài 2 sau khi cắt khe hở.")
    return True


def _split_cable_tray(tray, p_cut1, p_cut2):
    """CableTray/Conduit không có BreakCurve: phần tử gốc giữ đoạn đầu, bản copy là đoạn sau; nối lại 2 đầu ngoài."""
    curve = tray.Location.Curve
    p0 = curve.GetEndPoint(0)
    p1 = curve.GetEndPoint(1)

    old_c0, peer0 = _get_external_peer_at(tray, p0)
    old_c1, peer1 = _get_external_peer_at(tray, p1)
    for old_c, peer_info in ((old_c0, peer0), (old_c1, peer1)):
        if old_c is not None and peer_info is not None:
            peer_elem = doc.GetElement(peer_info[0])
            peer_conn = _find_connector_at(peer_elem, peer_info[1], tol_ft=mm_to_feet(5.0)) if peer_elem is not None else None
            if peer_conn is None:
                continue
            try:
                if old_c.IsConnectedTo(peer_conn):
                    old_c.DisconnectFrom(peer_conn)
            except Exception as ex:
                raise RuntimeError("Không thể ngắt kết nối đầu ngoài của phần tử gốc: {}".format(ex))
            if old_c.IsConnectedTo(peer_conn):
                raise RuntimeError("Không thể ngắt kết nối đầu ngoài của phần tử gốc trước khi cắt.")

    copy_id = list(DB.ElementTransformUtils.CopyElement(doc, tray.Id, DB.XYZ.Zero))[0]
    far_part = doc.GetElement(copy_id)
    tray.Location.Curve = DB.Line.CreateBound(p0, p_cut1)
    far_part.Location.Curve = DB.Line.CreateBound(p_cut2, p1)
    doc.Regenerate()

    if peer0 is not None and not _reconnect_peer_at(tray, p0, peer0):
        raise RuntimeError("Không thể khôi phục kết nối đầu ngoài 1 của phần tử sau khi cắt.")
    if peer1 is not None and not _reconnect_peer_at(far_part, p1, peer1):
        raise RuntimeError("Không thể khôi phục kết nối đầu ngoài 2 của phần tử sau khi cắt.")
    return tray, far_part


def main():
    while True:
        try:
            ref1 = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element,
                CutGapSelectionFilter(),
                "Chọn điểm thứ nhất trên Ống / Ống gió / Máng cáp / Ống luồn dây (ESC để kết thúc):")
            ref2 = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element,
                CutGapSelectionFilter(ref1.ElementId),
                "Chọn điểm thứ hai trên cùng phần tử (ESC để kết thúc):")
        except OperationCanceledException:
            break

        elem = doc.GetElement(ref1.ElementId)

        loc = elem.Location
        if not isinstance(loc, DB.LocationCurve):
            forms.alert("Phần tử chọn không có đường tâm tuyến tính để cắt.", title="Cut Gap")
            continue

        center = loc.Curve
        p0 = center.GetEndPoint(0)
        p1 = center.GetEndPoint(1)
        try:
            p_cut1, p_cut2 = compute_cut_points(
                p0, p1, ref1.GlobalPoint, ref2.GlobalPoint,
                mm_to_feet(MIN_DIST_FROM_END_MM), mm_to_feet(MIN_GAP_MM))
        except ValueError as vex:
            forms.alert(str(vex), title="Cut Gap")
            continue

        tx = DB.Transaction(doc, "[GEN] Cut Gap")
        try:
            start_status = tx.Start()
            if hasattr(DB, "TransactionStatus") and start_status is not None and start_status != DB.TransactionStatus.Started:
                raise RuntimeError("Không thể khởi tạo giao dịch Revit ({}).".format(start_status))
            conn_utils.apply_sync_failure_options(tx)

            if isinstance(elem, Pipe):
                _break_curve_with_gap(elem, p0, p1, p_cut1, p_cut2, PlumbingUtils.BreakCurve)
            elif isinstance(elem, Duct):
                _break_curve_with_gap(elem, p0, p1, p_cut1, p_cut2, MechanicalUtils.BreakCurve)
            else:
                _split_cable_tray(elem, p_cut1, p_cut2)

            commit_status = tx.Commit()
            if hasattr(DB, "TransactionStatus") and commit_status is not None and commit_status != DB.TransactionStatus.Committed:
                raise RuntimeError("Giao dịch Revit không được xác nhận ({}).".format(commit_status))

            logger.info("Cut Gap: đã cắt {} từ {} tới {}.".format(type(elem).__name__, p_cut1, p_cut2))
        except Exception as ex:
            outcome, notes = conn_utils.finish_tx_handles(tx, db_mod=DB)
            if outcome == "unresolved":
                msg = "Giao dịch Cut Gap không thể hoàn tác an toàn ({}).".format("; ".join(notes) or ex)
                logger.error("Cut Gap unresolved: %s | %s", ex, "; ".join(notes))
                forms.alert("Lỗi nghiêm trọng: {}".format(msg), title="Cut Gap")
                raise RuntimeError(msg)
            logger.error("Cut Gap lỗi: {}".format(ex))
            forms.alert("Lỗi: {}".format(ex), title="Cut Gap")


try:
    main()
except OperationCanceledException:
    pass  # người dùng bấm Esc
except Exception as ex:
    logger.error("Cut Gap lỗi: {}".format(ex))
    forms.alert("Lỗi: {}".format(ex), title="Cut Gap")
