# -*- coding: utf-8 -*-
"""Move And Connect (kiểu MLabs):
1. Chọn cấu kiện TĨNH (gót giày, phụ kiện, thiết bị, ống...).
2. Chọn cấu kiện thứ hai:
   - Family: xóa đoạn ống đang kẹp ở cặp đầu nối gần nhau nhất (nếu có), dời + xoay family nối thẳng vào.
   - Ống thẳng còn đầu hở: kéo dài (hoặc rút ngắn) ống tới đầu nối rồi nối.
"""
import math
import clr

clr.AddReference('RevitAPI')
clr.AddReference('RevitAPIUI')

from Autodesk.Revit.DB import *
from Autodesk.Revit.UI import *
from Autodesk.Revit.UI.Selection import *
import Autodesk.Revit.Exceptions as RevitExceptions
from System.Collections.Generic import List

uidoc = __revit__.ActiveUIDocument
doc = uidoc.Document

SIZE_TOL = 0.5 / 304.8  # 0.5 mm
NEIGHBOR_RADIUS = 500 / 304.8  # 500 mm quanh điểm click
EXTEND_COS = math.cos(math.radians(1.0))  # ống lệch hướng quá 1° thì không kéo thẳng
MIN_LEN = 10 / 304.8  # ống sau khi kéo phải dài hơn 10 mm
PERP_TOL = 0.1 / 304.8  # lệch trục dưới 0.1 mm coi như thẳng hàng


def _is_physical(c):
    # Connector Logical ném lỗi khi đọc IsConnected: luôn lọc loại trước
    return c.ConnectorType in (ConnectorType.End, ConnectorType.Curve, ConnectorType.Physical)


def _elem_label(elem):
    try:
        cat = elem.Category.Name if elem.Category else ""
        name = elem.Symbol.Family.Name if isinstance(elem, FamilyInstance) else Element.Name.GetValue(elem)
        return u"{0} - {1} (Id {2})".format(cat, name, elem.Id.Value if hasattr(elem.Id, "Value") else elem.Id.IntegerValue)
    except Exception:
        return ""


# --- 1. Bộ Lọc Đối Tượng MEP ---
class MEPElementFilter(ISelectionFilter):
    def AllowElement(self, elem):
        if isinstance(elem, MEPCurve):
            return True
        if isinstance(elem, FamilyInstance) and elem.MEPModel is not None:
            return True
        return False

    def AllowReference(self, reference, position):
        return True


# --- 2. Tiện Ích Xử Lý Connector ---
class ConnUtils(object):
    last_error = ""
    last_pick = ""

    @staticmethod
    def get_connectors(elem):
        if isinstance(elem, MEPCurve) and elem.ConnectorManager is not None:
            return elem.ConnectorManager.Connectors
        elif isinstance(elem, FamilyInstance) and elem.MEPModel is not None:
            if elem.MEPModel.ConnectorManager is not None:
                return elem.MEPModel.ConnectorManager.Connectors
        return None

    @staticmethod
    def pick_element(uidoc_inst, prompt):
        ref = uidoc_inst.Selection.PickObject(
            ObjectType.PointOnElement, MEPElementFilter(), prompt
        )
        elem = uidoc_inst.Document.GetElement(ref.ElementId)
        ConnUtils.last_pick = _elem_label(elem)
        return _resolve_pick(elem, ref.GlobalPoint)

    @staticmethod
    def try_connect(doc_inst, c_fix, c_new, same_size=True):
        ConnUtils.last_error = ""
        if c_fix is None or c_new is None:
            ConnUtils.last_error = "Không tìm lại được connector sau khi dời."
            return None

        fix_curve = isinstance(c_fix.Owner, MEPCurve)
        new_curve = isinstance(c_new.Owner, MEPCurve)

        # Côn thu/măng xông chỉ tạo được khi có ống; phụ kiện-phụ kiện (VD van vào gót giày) nối thẳng
        if not same_size and (fix_curve or new_curve):
            try:
                doc_inst.Create.NewTransitionFitting(c_fix, c_new)
                return "Côn thu (Transition)"
            except Exception as ex:
                ConnUtils.last_error = "Không tạo được côn thu: {0}".format(ex)
                return None

        if same_size and fix_curve and new_curve:
            try:
                doc_inst.Create.NewUnionFitting(c_fix, c_new)
                return "Măng xông (Union)"
            except Exception as ex:
                ConnUtils.last_error = "Không tạo được măng xông: {0}".format(ex)

        try:
            c_fix.ConnectTo(c_new)
            return "Kết nối trực tiếp (Direct Connect)"
        except Exception as ex:
            ConnUtils.last_error = "Không nối trực tiếp được: {0}".format(ex)

        return None


# --- 3. Chọn cặp đầu nối ---
def _end_conns(elem):
    return [
        c for c in ConnUtils.get_connectors(elem) or []
        if c.ConnectorType in (ConnectorType.End, ConnectorType.Physical)
        and c.Domain != Domain.DomainElectrical
    ]


def _conn_by_id(elem, cid):
    for c in ConnUtils.get_connectors(elem) or []:
        if c.Id == cid:
            return c
    return None


def _stub_of(c):
    """Đoạn ống nối thẳng (qua đầu End) vào connector c của family: ứng viên để xóa."""
    if isinstance(c.Owner, MEPCurve) or not c.IsConnected:
        return None
    for r in c.AllRefs:
        if (r.ConnectorType == ConnectorType.End and r.Owner.Id != c.Owner.Id
                and isinstance(r.Owner, MEPCurve)):
            return r.Owner
    return None


def _candidates(elem):
    """[(connector, ống sẽ xóa hoặc None)]. Ống chỉ nhận đầu hở; family nhận đầu hở hoặc đầu nối 1 ống."""
    res = []
    for c in _end_conns(elem):
        if not c.IsConnected:
            res.append((c, None))
            continue
        stub = _stub_of(c)
        if stub is not None:
            res.append((c, stub))
    return res


def _stub_ok(stub, keep_ids):
    """Chỉ xóa ống 'kẹp giữa': đầu còn lại hở hoặc nối vào một trong hai cấu kiện đã chọn."""
    if stub.Id in keep_ids:
        return False
    for c in _end_conns(stub):
        if not c.IsConnected:
            continue
        for r in c.AllRefs:
            if not _is_physical(r) or r.Owner.Id == stub.Id:
                continue
            if r.Owner.Id not in keep_ids:
                return False
    return True


def _best_pair(fix, mov):
    keep = set([fix.Id, mov.Id])
    best, best_d = None, float('inf')
    mov_cands = [
        (cb, sb) for cb, sb in _candidates(mov) if sb is None or _stub_ok(sb, keep)
    ]
    for ca, sa in _candidates(fix):
        if sa is not None and not _stub_ok(sa, keep):
            continue
        for cb, sb in mov_cands:
            if ca.Domain != cb.Domain:
                continue
            d = ca.Origin.DistanceTo(cb.Origin)
            if d < best_d:
                best, best_d = (ca, sa, cb, sb), d
    return best


def _already_connected(a, b):
    for c in ConnUtils.get_connectors(a) or []:
        if _is_physical(c) and c.IsConnected:
            for r in c.AllRefs:
                if r.Owner.Id == b.Id:
                    return True
    return False


def _resolve_pick(elem, pt, radius=NEIGHBOR_RADIUS):
    """Click trúng ống chính không còn đầu dùng được (VD dưới gót giày đứng): lấy cấu kiện nối trực tiếp
    với nó có đầu hở gần chỗ click nhất trong bán kính."""
    if _candidates(elem):
        return elem
    best, best_d = elem, radius
    for c in ConnUtils.get_connectors(elem) or []:
        if not _is_physical(c) or not c.IsConnected:
            continue
        for r in c.AllRefs:
            if not _is_physical(r) or r.Owner.Id == elem.Id:
                continue
            for oc in _end_conns(r.Owner):
                if oc.IsConnected:
                    continue
                d = oc.Origin.DistanceTo(pt)
                if d < best_d:
                    best, best_d = r.Owner, d
    return best


# --- 4. Hình học ---
def _resolve_antiparallel_axis(c_fix, src_dir):
    try:
        basis_y = c_fix.CoordinateSystem.BasisY
        if basis_y is not None and basis_y.GetLength() > 1e-9:
            return basis_y.Normalize()
    except Exception:
        pass
    return XYZ.BasisX if abs(src_dir.Z) > 0.99 else XYZ.BasisZ


def _extend_line(duct, c_m, c_f):
    """Đường tâm mới để đầu hở c_m của ống thẳng chạm c_f. Trả về (Line, None) hoặc (None, lý do)."""
    line = duct.Location.Curve
    p0, p1 = line.GetEndPoint(0), line.GetEndPoint(1)
    open_is_p1 = p1.DistanceTo(c_m.Origin) <= p0.DistanceTo(c_m.Origin)
    open_pt, other = (p1, p0) if open_is_p1 else (p0, p1)
    axis = (open_pt - other).Normalize()
    want = -c_f.CoordinateSystem.BasisZ.Normalize()
    if axis.DotProduct(want) < EXTEND_COS:
        return None, u"Ống không song song với hướng đầu nối cần nối vào, không kéo dài thẳng được."
    target = c_f.Origin
    d = target - open_pt
    perp = d - axis.Multiply(d.DotProduct(axis))
    if perp.GetLength() > PERP_TOL:
        other_connected = any(c.IsConnected for c in _end_conns(duct) if c.Id != c_m.Id)
        if other_connected:
            return None, (
                u"Ống lệch {0:.0f} mm khỏi trục đầu nối và đầu kia đang nối, "
                u"không kéo dài thẳng được.".format(perp.GetLength() * 304.8)
            )
        other = other + perp
    if (target - other).DotProduct(axis) < MIN_LEN:
        return None, u"Ống sau khi kéo còn quá ngắn."
    if open_is_p1:
        return Line.CreateBound(other, target), None
    return Line.CreateBound(target, other), None


def _is_tap(elem):
    """Tap/gót giày gắn vào thân ống chính (nối với connector loại Curve): không được dời."""
    if not isinstance(elem, FamilyInstance):
        return False
    connectors = ConnUtils.get_connectors(elem)
    if connectors is None:
        return False
    for c in connectors:
        if not _is_physical(c) or not c.IsConnected:
            continue
        for r in c.AllRefs:
            if r.Owner.Id != elem.Id and r.ConnectorType == ConnectorType.Curve:
                return True
    return False


def _size_text(c):
    try:
        if c.Shape == ConnectorProfileType.Round:
            return "D{0:.0f}".format(c.Radius * 2 * 304.8)
        return "{0:.0f}x{1:.0f}".format(c.Width * 304.8, c.Height * 304.8)
    except Exception:
        return "?"


def _same_size(a, b):
    try:
        if a.Shape != b.Shape:
            return False
        if a.Shape == ConnectorProfileType.Round:
            return abs(a.Radius - b.Radius) < SIZE_TOL
        return abs(a.Width - b.Width) < SIZE_TOL and abs(a.Height - b.Height) < SIZE_TOL
    except Exception:
        return True  # Không đọc được cỡ (máng cáp...) thì để Revit tự quyết


def _outside_connections(mov_el, c_mov, move_id_set):
    """Trả về (có nối ra ngoài, có nối vào phần tử không phải ống) cho cấu kiện động."""
    any_outside = False
    rigid_outside = False
    connectors = ConnUtils.get_connectors(mov_el) or []
    for c in connectors:
        if c.Id == c_mov.Id or not _is_physical(c) or not c.IsConnected:
            continue
        refs = [r for r in c.AllRefs if _is_physical(r)]
        if not refs:
            any_outside = rigid_outside = True
            continue
        for r in refs:
            if r.Owner.Id == mov_el.Id or r.Owner.Id in move_id_set:
                continue
            any_outside = True
            # Ống/ống mềm nối phía sau sẽ tự kéo dài theo; phụ kiện/thiết bị thì có thể vỡ
            if not isinstance(r.Owner, MEPCurve):
                rigid_outside = True
    return any_outside, rigid_outside


def _rotation(c_fix, c_mov):
    src_dir = c_mov.CoordinateSystem.BasisZ.Normalize()
    want = -c_fix.CoordinateSystem.BasisZ.Normalize()
    cross = src_dir.CrossProduct(want)
    if cross.GetLength() < 1e-9:
        if src_dir.DotProduct(want) > 0:
            return XYZ.BasisZ, 0.0
        return _resolve_antiparallel_axis(c_fix, src_dir), math.pi
    return cross.Normalize(), src_dir.AngleTo(want)


# --- 5. Hàm thực thi chính ---
def main():
    pre_selected_ids = list(uidoc.Selection.GetElementIds())
    while True:
        try:
            fix_el = ConnUtils.pick_element(
                uidoc, "Chọn cấu kiện TĨNH: gót giày, phụ kiện, thiết bị, ống... (ESC để kết thúc)"
            )
            fix_pick = ConnUtils.last_pick
            mov_el = ConnUtils.pick_element(
                uidoc, "Chọn family sẽ dời vào, hoặc ống thẳng có đầu hở sẽ kéo dài vào (ESC để kết thúc)"
            )
        except RevitExceptions.OperationCanceledException:
            break

        if fix_el.Id == mov_el.Id:
            TaskDialog.Show("Move And Connect", "Bạn đã chọn cùng một cấu kiện hai lần.")
            continue

        # Tap/gót giày gắn trên thân ống chính luôn giữ cố định: tự đổi vai nếu chọn nó ở bước 2
        if _is_tap(mov_el):
            if _is_tap(fix_el):
                TaskDialog.Show(
                    "Move And Connect",
                    "Cả hai cấu kiện đều là Tap gắn trên thân ống chính; Tap không dời được."
                )
                continue
            fix_el, mov_el = mov_el, fix_el

        pair = _best_pair(fix_el, mov_el)
        if pair is None and _already_connected(fix_el, mov_el):
            TaskDialog.Show("Move And Connect", "Hai cấu kiện đã nối trực tiếp với nhau.")
            continue
        if pair is None:
            TaskDialog.Show(
                "Move And Connect",
                u"Không tìm được cặp đầu nối phù hợp giữa hai cấu kiện.\n"
                u"Đầu nối phải còn hở, hoặc chỉ nối với một đoạn ống có đầu kia hở / nối vào cấu kiện còn lại; "
                u"hai đầu phải cùng loại hệ. Ống chỉ dùng được đầu hở.\n"
                u"Đã chọn: {0}\n        {1}".format(fix_pick or "?", ConnUtils.last_pick or "?")
            )
            continue
        c_fix, stub_fix, c_mov, stub_mov = pair
        delete_ids = []
        for stub in (stub_fix, stub_mov):
            if stub is not None and stub.Id not in delete_ids:
                delete_ids.append(stub.Id)

        extend = isinstance(mov_el, MEPCurve)
        same_size = _same_size(c_fix, c_mov)
        has_curve = isinstance(fix_el, MEPCurve) or extend
        if not same_size and not has_curve:
            res = TaskDialog.Show(
                "Move And Connect",
                "Hai đầu lệch cỡ ({0} / {1}) và đều là phụ kiện/thiết bị nên không chèn được côn thu.\n"
                "Vẫn nối thẳng hai đầu?".format(_size_text(c_fix), _size_text(c_mov)),
                TaskDialogCommonButtons.Yes | TaskDialogCommonButtons.No
            )
            if res == TaskDialogResult.No:
                continue

        new_line = None
        axis, angle = XYZ.BasisZ, 0.0
        if extend:
            move_ids = [mov_el.Id]
            new_line, reason = _extend_line(mov_el, c_mov, c_fix)
            if new_line is None:
                TaskDialog.Show("Move And Connect", reason)
                continue
        else:
            if pre_selected_ids and mov_el.Id in pre_selected_ids:
                move_ids = [
                    eid for eid in pre_selected_ids
                    if eid != fix_el.Id and eid not in delete_ids and doc.GetElement(eid) is not None
                ]
            else:
                move_ids = [mov_el.Id]
            axis, angle = _rotation(c_fix, c_mov)

        if any(doc.GetElement(eid).Pinned for eid in move_ids + delete_ids):
            TaskDialog.Show("Lỗi", "Cấu kiện cần dời hoặc đoạn ống cần xóa đang bị ghim (Pinned). Hãy Unpin trước.")
            continue

        if not extend:
            # Cảnh báo khi cấu kiện động còn nối ra ngoài: luôn cảnh báo nếu nối vào phụ kiện/thiết bị;
            # nối vào ống thì chỉ cảnh báo khi phải xoay (dời thẳng thì ống tự kéo theo)
            any_outside, rigid_outside = _outside_connections(
                mov_el, c_mov, set(move_ids) | set(delete_ids)
            )
            if rigid_outside or (any_outside and angle > 1e-6):
                res = TaskDialog.Show(
                    "Cảnh báo",
                    "Cấu kiện động đang nối với các thành phần khác trong hệ thống.\n"
                    "Di chuyển có thể làm vỡ mô hình lân cận. Bạn có muốn tiếp tục?",
                    TaskDialogCommonButtons.Yes | TaskDialogCommonButtons.No
                )
                if res == TaskDialogResult.No:
                    continue

        fix_cid, mov_cid = c_fix.Id, c_mov.Id
        target_pt, src_pt = c_fix.Origin, c_mov.Origin

        # Xóa ống kẹp giữa, dời/kéo và nối nguyên tử trong một Transaction: lỗi ở bước nào cũng RollBack
        try:
            with Transaction(doc, "[MEP] Move And Connect") as t:
                if t.Start() != TransactionStatus.Started:
                    raise RuntimeError("Không thể khởi tạo giao dịch Revit.")
                try:
                    if delete_ids:
                        doc.Delete(List[ElementId](delete_ids))
                        doc.Regenerate()

                    if extend:
                        mov_el.Location.Curve = new_line
                        doc.Regenerate()
                    else:
                        move_col = List[ElementId](move_ids) if len(move_ids) > 1 else None
                        # Xoay trước — không nuốt lỗi để tránh dời sai góc
                        if angle > 1e-9:
                            rot_axis = Line.CreateBound(src_pt, src_pt + axis)
                            if move_col is not None:
                                ElementTransformUtils.RotateElements(doc, move_col, rot_axis, angle)
                            else:
                                ElementTransformUtils.RotateElement(doc, mov_el.Id, rot_axis, angle)
                            doc.Regenerate()
                        translation = target_pt - src_pt
                        if translation.GetLength() > 1e-9:
                            if move_col is not None:
                                ElementTransformUtils.MoveElements(doc, move_col, translation)
                            else:
                                ElementTransformUtils.MoveElement(doc, mov_el.Id, translation)
                        doc.Regenerate()

                    # Lấy lại đúng connector đã chọn (theo Id) và ghép nối; nối hỏng thì RollBack
                    fitted = ConnUtils.try_connect(
                        doc, _conn_by_id(fix_el, fix_cid), _conn_by_id(mov_el, mov_cid), same_size
                    )
                    if fitted is None:
                        if t.GetStatus() == TransactionStatus.Started:
                            t.RollBack()
                        TaskDialog.Show(
                            "Move And Connect",
                            "Không nối được hai đầu; đã hoàn tác.\n" + (ConnUtils.last_error or "")
                        )
                    else:
                        commit_status = t.Commit()
                        if commit_status != TransactionStatus.Committed:
                            raise RuntimeError(
                                "Giao dịch Revit không được xác nhận ({0}).".format(commit_status)
                            )
                except Exception as ex_trans:
                    if t.GetStatus() == TransactionStatus.Started:
                        t.RollBack()
                    raise ex_trans
        except Exception as ex:
            TaskDialog.Show("Move And Connect", "Lỗi: " + str(ex))


if __name__ == '__main__':
    main()
