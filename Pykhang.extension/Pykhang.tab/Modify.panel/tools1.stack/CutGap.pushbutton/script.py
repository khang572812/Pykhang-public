# -*- coding: utf-8 -*-
__title__ = "Cut\nGap"
__doc__ = "Cắt Ống / Ống gió / Máng cáp tại điểm click, xóa coupling/union tự sinh để tạo khe hở."
__author__ = "FireProtectionTools"

from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.DB.Plumbing import Pipe, PlumbingUtils
from Autodesk.Revit.DB.Mechanical import Duct, MechanicalUtils, MechanicalFitting
from Autodesk.Revit.DB.Electrical import CableTray
import conn_utils
from unit_converter import mm_to_feet

logger = script.get_logger()
uidoc = revit.uidoc
doc = revit.doc

MIN_DIST_FROM_END_MM = 20.0  # khoảng cách tối thiểu tới 2 đầu
DEFAULT_GAP_MM = 50.0  # khe hở mặc định giữa 2 đoạn sau khi cắt


class CutGapSelectionFilter(UI.Selection.ISelectionFilter):
    """Chỉ cho phép chọn Pipe, Duct, CableTray."""

    def AllowElement(self, elem):
        return isinstance(elem, (Pipe, Duct, CableTray))

    def AllowReference(self, reference, position):
        return True


def _is_mep_fitting(elem):
    return isinstance(elem, DB.FamilyInstance) and isinstance(elem.MEPModel, MechanicalFitting)


def compute_gap_points(p0, p1, cut_pt, gap_ft, min_seg_ft):
    """Tính 2 điểm cắt đối xứng quanh cut_pt tạo khe hở gap_ft, giữ 2 đầu còn tối thiểu min_seg_ft."""
    total_len = p0.DistanceTo(p1)
    if total_len <= 1e-9:
        raise ValueError("Đoạn ống/máng quá ngắn để cắt.")
    unit_dir = (p1 - p0).Multiply(1.0 / total_len)
    t_dist = (cut_pt - p0).DotProduct(unit_dir)
    half_gap = gap_ft * 0.5
    left_len = t_dist - half_gap
    right_len = total_len - (t_dist + half_gap)
    if left_len < min_seg_ft or right_len < min_seg_ft:
        raise ValueError("Điểm cắt quá gần đầu hoặc đoạn quá ngắn (cần còn tối thiểu {:.0f} mm mỗi đầu).".format(
            MIN_DIST_FROM_END_MM))
    p_cut1 = p0 + unit_dir.Multiply(left_len)
    p_cut2 = p0 + unit_dir.Multiply(t_dist + half_gap)
    return p_cut1, p_cut2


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


def _break_curve_with_gap(elem, p0, p1, cut_pt, break_fn, gap_ft=None):
    """Cắt Pipe/Duct tại 2 điểm tạo khe hở thực tế và xóa đoạn giữa, bảo toàn kết nối 2 đầu ngoài."""
    gap_len = mm_to_feet(DEFAULT_GAP_MM) if gap_ft is None else gap_ft
    min_seg = mm_to_feet(MIN_DIST_FROM_END_MM)
    tol_ft = mm_to_feet(5.0)
    _, peer0 = _get_external_peer_at(elem, p0)
    _, peer1 = _get_external_peer_at(elem, p1)
    p_cut1, p_cut2 = compute_gap_points(p0, p1, cut_pt, gap_len, min_seg)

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


def _split_cable_tray(tray, cut_pt, gap_ft=None):
    """CableTray không có BreakCurve: tách 2 đoạn với khe hở gap_ft và khôi phục kết nối 2 đầu ngoài."""
    curve = tray.Location.Curve
    p0 = curve.GetEndPoint(0)
    p1 = curve.GetEndPoint(1)
    gap_len = mm_to_feet(DEFAULT_GAP_MM) if gap_ft is None else gap_ft
    min_seg = mm_to_feet(MIN_DIST_FROM_END_MM)
    p_cut1, p_cut2 = compute_gap_points(p0, p1, cut_pt, gap_len, min_seg)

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
                raise RuntimeError("Không thể ngắt kết nối đầu ngoài của máng cáp gốc: {}".format(ex))
            if old_c.IsConnectedTo(peer_conn):
                raise RuntimeError("Không thể ngắt kết nối đầu ngoài của máng cáp gốc trước khi cắt.")

    copy1_id = list(DB.ElementTransformUtils.CopyElement(doc, tray.Id, DB.XYZ.Zero))[0]
    copy2_id = list(DB.ElementTransformUtils.CopyElement(doc, tray.Id, DB.XYZ.Zero))[0]

    copy1 = doc.GetElement(copy1_id)
    copy2 = doc.GetElement(copy2_id)
    copy1.Location.Curve = DB.Line.CreateBound(p0, p_cut1)
    copy2.Location.Curve = DB.Line.CreateBound(p_cut2, p1)

    doc.Delete(tray.Id)
    doc.Regenerate()

    if peer0 is not None and not _reconnect_peer_at(copy1, p0, peer0):
        raise RuntimeError("Không thể khôi phục kết nối đầu ngoài 1 của máng cáp sau khi cắt.")
    if peer1 is not None and not _reconnect_peer_at(copy2, p1, peer1):
        raise RuntimeError("Không thể khôi phục kết nối đầu ngoài 2 của máng cáp sau khi cắt.")
    return copy1, copy2


def main():
    while True:
        try:
            ref = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.PointOnElement,
                CutGapSelectionFilter(),
                "Click vào vị trí cần cắt trên Ống / Ống gió / Máng cáp (Bấm ESC để hoàn tất):")
        except OperationCanceledException:
            break

        elem = doc.GetElement(ref.ElementId)

        loc = elem.Location
        if not isinstance(loc, DB.LocationCurve):
            forms.alert("Phần tử chọn không có đường tâm tuyến tính để cắt.", title="Cut Gap")
            continue

        center = loc.Curve
        projection = center.Project(ref.GlobalPoint)
        if projection is None:
            forms.alert("Không chiếu được điểm click lên đường tâm.", title="Cut Gap")
            continue
        cut_pt = projection.XYZPoint

        p0 = center.GetEndPoint(0)
        p1 = center.GetEndPoint(1)
        gap_ft = mm_to_feet(DEFAULT_GAP_MM)
        min_dist = mm_to_feet(MIN_DIST_FROM_END_MM)
        try:
            compute_gap_points(p0, p1, cut_pt, gap_ft, min_dist)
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
                _break_curve_with_gap(elem, p0, p1, cut_pt, PlumbingUtils.BreakCurve, gap_ft=gap_ft)
            elif isinstance(elem, Duct):
                _break_curve_with_gap(elem, p0, p1, cut_pt, MechanicalUtils.BreakCurve, gap_ft=gap_ft)
            else:
                _split_cable_tray(elem, cut_pt, gap_ft=gap_ft)

            commit_status = tx.Commit()
            if hasattr(DB, "TransactionStatus") and commit_status is not None and commit_status != DB.TransactionStatus.Committed:
                raise RuntimeError("Giao dịch Revit không được xác nhận ({}).".format(commit_status))

            logger.info("Cut Gap: đã cắt {} tại {}.".format(type(elem).__name__, cut_pt))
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
