# -*- coding: utf-8 -*-
"""
[PYKHANG] Flip Takeoff - Đảo chiều nhánh Takeoff / Tap trên ống gió.
Pykhang Extension - HVAC Toolset.
"""
__title__ = "Flip\nTakeoff"
__doc__ = "Chọn phụ kiện Takeoff (Tap) trên ống gió để đảo chiều hướng kết nối."
__author__ = "Pykhang"

import math

from pyrevit import revit, DB, UI, script
from Autodesk.Revit.Exceptions import OperationCanceledException
from pick_loop import run_until_cancel
from flip_takeoff_core import (choose_flip_mode, is_supported_tap as is_supported_tap_shape,
                               orientation_changed, part_type_name, peer_links_preserved)

uidoc = revit.uidoc
doc = revit.doc


def _part_type(elem):
    try:
        model = getattr(elem, "MEPModel", None)
        return part_type_name(getattr(model, "PartType", None))
    except Exception:
        return ""


def _is_supported_tap(elem):
    try:
        category = getattr(elem, "Category", None)
        category_id = category.Id.Value if category else None
        return is_supported_tap_shape(
            isinstance(elem, DB.FamilyInstance), category_id,
            int(DB.BuiltInCategory.OST_DuctFitting), _part_type(elem))
    except Exception:
        return False


class TakeoffSelectionFilter(UI.Selection.ISelectionFilter):
    """Chỉ cho chọn Duct Tap có PartType được hỗ trợ."""
    def AllowElement(self, elem):
        return _is_supported_tap(elem)

    def AllowReference(self, ref, pos):
        return True


def _rotation_axis(elem):
    """Trục kiểu KEYBIM: từ connector nằm dọc hướng nhánh về điểm đặt Tap; None nếu không xác định."""
    location = getattr(elem, "Location", None)
    location_point_type = getattr(DB, "LocationPoint", None)
    if location_point_type is None or not isinstance(location, location_point_type):
        return None
    manager = getattr(getattr(elem, "MEPModel", None), "ConnectorManager", None)
    if manager is None:
        return None
    center = location.Point
    for connector in manager.Connectors:
        offset = connector.Origin - center
        if offset.GetLength() < 1e-6:
            continue
        direction = offset.Normalize()
        normal = connector.CoordinateSystem.BasisZ.Normalize()
        if direction.IsAlmostEqualTo(normal) or direction.IsAlmostEqualTo(normal.Negate()):
            return DB.Line.CreateBound(connector.Origin, center)
    return None


def _flip_mode(elem):
    can_facing = elem.CanFlipFacing
    can_hand = elem.CanFlipHand
    can_rotate = False if (can_facing or can_hand) else (_rotation_axis(elem) is not None)
    return choose_flip_mode(can_facing, can_hand, can_rotate)


def flip_takeoff(doc, fi):
    """Flip theo API Revit; nếu không có thì xoay 180° quanh trục nhánh (KEYBIM). Trả mode hoặc None."""
    if not _is_supported_tap(fi):
        return None
    mode = _flip_mode(fi)
    if mode == "facing":
        fi.flipFacing()
    elif mode == "hand":
        fi.flipHand()
    elif mode == "rotate":
        DB.ElementTransformUtils.RotateElement(doc, fi.Id, _rotation_axis(fi), math.pi)
    return mode


class FlipTakeoffFailures(DB.IFailuresPreprocessor):
    """Rollback Revit errors at Commit; retain warnings for normal Revit handling."""
    def __init__(self):
        self.errors = []

    def PreprocessFailures(self, accessor):
        for failure in accessor.GetFailureMessages():
            if failure.GetSeverity() == DB.FailureSeverity.Error:
                self.errors.append(failure.GetDescriptionText())
        if self.errors:
            return DB.FailureProcessingResult.ProceedWithRollBack
        return DB.FailureProcessingResult.Continue


class TransactionSafetyError(RuntimeError):
    pass


def _element_id(elem):
    return elem.Id.Value if elem is not None else None


def _orientation_value(elem, mode):
    if mode == "facing":
        return bool(elem.FacingFlipped)
    if mode == "hand":
        return bool(elem.HandFlipped)
    if mode == "rotate":
        transform = elem.GetTransform()
        return tuple(round(v, 6) for basis in (transform.BasisX, transform.BasisY, transform.BasisZ)
                     for v in (basis.X, basis.Y, basis.Z))
    raise ValueError("Không có chế độ Flip hợp lệ.")


def _connected_peer_signature(elem):
    model = getattr(elem, "MEPModel", None)
    manager = getattr(model, "ConnectorManager", None)
    if manager is None:
        raise ValueError("Không đọc được ConnectorManager của Tap.")

    physical_mask = int(DB.ConnectorType.Physical) | int(DB.ConnectorType.End)
    peers = set()
    for connector in manager.Connectors:
        if not (int(connector.ConnectorType) & physical_mask):
            continue
        for peer in connector.AllRefs:
            owner = peer.Owner
            if owner is None or owner.Id.Value == elem.Id.Value:
                continue
            if isinstance(owner, DB.InsulationLiningBase):
                continue
            if not (int(peer.ConnectorType) & physical_mask):
                continue
            if connector.IsConnectedTo(peer) and peer.IsConnectedTo(connector):
                peers.add((int(connector.Id), str(owner.UniqueId), int(peer.Id)))
    return tuple(sorted(peers))


def _make_result(status, identifier, part_type, detail):
    return {"status": status, "element_id": identifier,
            "part_type": part_type or "không xác định", "detail": detail}


def _report_results(results, note=None):
    counts = dict(success=0, skipped=0, failed=0, unverified=0)
    for item in results:
        counts[item["status"]] += 1

    if not note and counts["skipped"] == 0 and counts["failed"] == 0 and counts["unverified"] == 0:
        return

    lines = ["**Flip Takeoff:** {} thành công · {} bỏ qua · {} lỗi · {} chưa xác minh".format(
        counts["success"], counts["skipped"], counts["failed"], counts["unverified"])]
    if note:
        lines.append(note)
    for item in results:
        lines.append("- **{}** — ElementId {} · PartType {}: {}".format(
            item["status"].upper(), item["element_id"], item["part_type"], item["detail"]))
    script.get_output().print_md("\n".join(lines))


def _rollback_open(handle, label):
    status = handle.GetStatus()
    if status == DB.TransactionStatus.RolledBack:
        return
    if status != DB.TransactionStatus.Started:
        raise TransactionSafetyError(
            "Không thể rollback {} ở trạng thái {}.".format(label, status))
    rollback_status = handle.RollBack()
    actual_status = handle.GetStatus()
    if rollback_status != DB.TransactionStatus.RolledBack or actual_status != DB.TransactionStatus.RolledBack:
        raise TransactionSafetyError(
            "Rollback {} trả về {}, GetStatus()={}.".format(label, rollback_status, actual_status))


def _dispose_terminal_handles(handles):
    terminal = (DB.TransactionStatus.Uninitialized, DB.TransactionStatus.Committed,
                DB.TransactionStatus.RolledBack)
    notes = []
    for label, handle in handles:
        if handle is None:
            continue
        status = handle.GetStatus()
        if status not in terminal:
            raise TransactionSafetyError(
                "Không giải phóng {} khi trạng thái chưa kết thúc: {}.".format(label, status))
        try:
            handle.Dispose()
        except Exception as exc:
            notes.append("{} Dispose lỗi: {}".format(label, exc))
    return notes


def _mark_batch_failed(results, successful_items, reason):
    for item in successful_items:
        results.append(_make_result(
            "failed", item["element_id"], item["part_type"], reason))


def _report_unverified_batch(results, candidates, successful_items, current_elem=None, detail=None):
    """Report every selected Tap when Revit leaves a transaction nonterminal."""
    by_id = {item["element_id"]: item for item in results}
    successful_ids = set()
    for item in successful_items:
        identifier = item["element_id"]
        successful_ids.add(identifier)
        by_id[identifier] = _make_result(
            "unverified", identifier, item["part_type"],
            "Batch chưa kết thúc an toàn; chưa thể xác nhận kết quả.")

    current_id = _element_id(current_elem) if current_elem is not None else None
    for elem in candidates:
        identifier = _element_id(elem)
        if identifier in successful_ids:
            continue
        if identifier == current_id:
            reason = detail or "Transaction của phần tử chưa kết thúc an toàn."
            by_id[identifier] = _make_result("unverified", identifier, _part_type(elem), reason)
        elif identifier not in by_id:
            by_id[identifier] = _make_result(
                "unverified", identifier, _part_type(elem),
                detail if current_elem is None and detail else
                "Chưa xử lý vì transaction của batch chưa kết thúc an toàn.")

    _report_results(list(by_id.values()))


def _rollback_group_or_stop(group, label):
    _rollback_open(group, label)


def _rollback_setup_or_stop(tx, group):
    if tx is not None:
        tx_status = tx.GetStatus()
        if tx_status == DB.TransactionStatus.Started:
            _rollback_open(tx, "Transaction")
        elif tx_status not in (DB.TransactionStatus.Uninitialized, DB.TransactionStatus.RolledBack):
            raise TransactionSafetyError(
                "Transaction khởi tạo lỗi ở trạng thái {}; không thể tiếp tục.".format(tx_status))
    group_status = group.GetStatus()
    if group_status == DB.TransactionStatus.Started:
        _rollback_group_or_stop(group, "TransactionGroup")
    elif group_status != DB.TransactionStatus.RolledBack:
        raise TransactionSafetyError(
            "TransactionGroup khởi tạo lỗi ở trạng thái {}; không thể tiếp tục.".format(group_status))
    return _dispose_terminal_handles((("Transaction", tx), ("TransactionGroup", group)))


def _handle_group_start_failure(group, results, candidates, reason):
    try:
        status = group.GetStatus()
    except Exception as exc:
        _report_unverified_batch(results, candidates, [], detail="{} GetStatus lỗi: {}".format(reason, exc))
        raise TransactionSafetyError("Không đọc được trạng thái TransactionGroup.")

    if status == DB.TransactionStatus.Started:
        try:
            _rollback_group_or_stop(group, "TransactionGroup sau lỗi khởi động")
            status = group.GetStatus()
        except Exception as exc:
            _report_unverified_batch(
                results, candidates, [], detail="{}; rollback group chưa xác minh: {}".format(reason, exc))
            raise TransactionSafetyError("Không thể kết thúc TransactionGroup an toàn.")

    terminal = (DB.TransactionStatus.Uninitialized, DB.TransactionStatus.Committed,
                DB.TransactionStatus.RolledBack)
    if status in terminal:
        _mark_batch_failed(
            results, [dict(element_id=_element_id(elem), part_type=_part_type(elem))
                      for elem in candidates], reason)
        for note in _dispose_terminal_handles((("TransactionGroup", group),)):
            results.append(_make_result("failed", "batch", "không xác định", note))
        _report_results(results)
    else:
        _report_unverified_batch(
            results, candidates, [], detail="{}; TransactionGroup ở trạng thái {}.".format(reason, status))
    raise TransactionSafetyError(reason)


def flip_refs(refs):
    """Một batch chọn là một Undo; lỗi từng phần tử được cô lập khi API cho phép."""
    results = []
    candidates = []
    seen = set()
    for ref in refs:
        try:
            elem = doc.GetElement(ref.ElementId)
        except Exception as exc:
            results.append(_make_result("failed", getattr(ref.ElementId, "Value", "?"),
                                        "không xác định", "Không đọc được phần tử: {}".format(exc)))
            continue

        if elem is None:
            results.append(_make_result("failed", getattr(ref.ElementId, "Value", "?"),
                                        "không xác định", "ElementId không còn tồn tại trong model."))
            continue

        identifier = _element_id(elem)
        part_type = _part_type(elem)
        if identifier in seen:
            results.append(_make_result("skipped", identifier, part_type, "Phần tử bị chọn lặp."))
            continue
        seen.add(identifier)

        if not _is_supported_tap(elem):
            results.append(_make_result("skipped", identifier, part_type,
                                        "Chỉ hỗ trợ Duct TapPerpendicular/TapAdjustable."))
            continue
        try:
            mode = _flip_mode(elem)
        except Exception as exc:
            results.append(_make_result("failed", identifier, part_type,
                                        "Không đọc được khả năng Flip của Revit: {}".format(exc)))
            continue
        if mode is None:
            results.append(_make_result("skipped", identifier, part_type,
                                        "Family không hỗ trợ FlipFacing/FlipHand và không xác định được trục nhánh để xoay."))
            continue
        candidates.append(elem)

    if not candidates:
        _report_results(results)
        return

    group = DB.TransactionGroup(doc, "[PYKHANG] Flip Takeoff")
    try:
        group_start = group.Start()
        group_status = group.GetStatus()
    except Exception as exc:
        _handle_group_start_failure(
            group, results, candidates, "Không khởi động được TransactionGroup: {}".format(exc))
    if group_start != DB.TransactionStatus.Started or group_status != DB.TransactionStatus.Started:
        _handle_group_start_failure(
            group, results, candidates, "TransactionGroup không vào trạng thái Started.")

    tx = None
    failures = FlipTakeoffFailures()
    try:
        tx = DB.Transaction(doc, "Đảo chiều Takeoff")
        tx_start = tx.Start()
        tx_status = tx.GetStatus()
        if tx_start != DB.TransactionStatus.Started or tx_status != DB.TransactionStatus.Started:
            _rollback_setup_or_stop(tx, group)
            _mark_batch_failed(results, [dict(element_id=_element_id(e), part_type=_part_type(e))
                                         for e in candidates], "Transaction không vào trạng thái Started.")
            _report_results(results)
            raise TransactionSafetyError("Transaction không vào trạng thái Started.")
        # Revit resets FailureHandlingOptions on Start; install them afterward.
        options = tx.GetFailureHandlingOptions()
        options.SetFailuresPreprocessor(failures)
        options.SetClearAfterRollback(True)
        options.SetForcedModalHandling(True)
        tx.SetFailureHandlingOptions(options)
        active_options = tx.GetFailureHandlingOptions()
        if not (active_options.GetClearAfterRollback()
                and active_options.GetForcedModalHandling()
                and active_options.GetFailuresPreprocessor() is not None):
            raise RuntimeError("FailureHandlingOptions không được áp dụng sau Start.")
    except TransactionSafetyError:
        raise
    except Exception as exc:
        try:
            cleanup_notes = _rollback_setup_or_stop(tx, group)
        except TransactionSafetyError as state_error:
            _report_unverified_batch(
                results, candidates, [],
                detail="Khởi tạo lỗi ({}); trạng thái transaction chưa kết thúc ({}).".format(
                    exc, state_error))
            raise
        _mark_batch_failed(results, [dict(element_id=_element_id(e), part_type=_part_type(e))
                                     for e in candidates], "Không khởi tạo được transaction: {}".format(exc))
        for note in cleanup_notes:
            results.append(_make_result("failed", "batch", "không xác định", note))
        _report_results(results)
        raise

    successful_items = []
    for elem in candidates:
        subtx = DB.SubTransaction(doc)
        try:
            sub_start = subtx.Start()
            sub_status_after_start = subtx.GetStatus()
        except Exception as exc:
            sub_status = subtx.GetStatus()
            if sub_status == DB.TransactionStatus.Started:
                _rollback_open(subtx, "SubTransaction ElementId {}".format(_element_id(elem)))
                sub_status = subtx.GetStatus()
            if (sub_status in (DB.TransactionStatus.RolledBack, DB.TransactionStatus.Uninitialized)
                    and tx.GetStatus() == DB.TransactionStatus.Started):
                results.append(_make_result("failed", _element_id(elem), _part_type(elem),
                                            "Không khởi động được SubTransaction: {}".format(exc)))
                _dispose_terminal_handles((("SubTransaction", subtx),))
                continue
            _report_unverified_batch(
                results, candidates, successful_items, elem,
                "SubTransaction Start phát sinh lỗi ở trạng thái {}.".format(sub_status))
            raise TransactionSafetyError("SubTransaction Start không thể phục hồi an toàn.")
        if sub_start != DB.TransactionStatus.Started or sub_status_after_start != DB.TransactionStatus.Started:
            results.append(_make_result("failed", _element_id(elem), _part_type(elem),
                                        "SubTransaction không vào trạng thái Started."))
            sub_status = subtx.GetStatus()
            if sub_status == DB.TransactionStatus.Started:
                _rollback_open(subtx, "SubTransaction ElementId {}".format(_element_id(elem)))
                sub_status = subtx.GetStatus()
            elif sub_status not in (DB.TransactionStatus.RolledBack, DB.TransactionStatus.Uninitialized):
                _report_unverified_batch(
                    results, candidates, successful_items, elem,
                    "SubTransaction ở trạng thái {}; đã dừng batch.".format(sub_status))
                raise TransactionSafetyError("SubTransaction Start không về trạng thái kết thúc.")
            if tx.GetStatus() != DB.TransactionStatus.Started:
                _report_unverified_batch(
                    results, candidates, successful_items, elem,
                    "Transaction cha không còn Started; đã dừng batch.")
                raise TransactionSafetyError("Transaction cha không còn Started.")
            _dispose_terminal_handles((("SubTransaction", subtx),))
            continue

        try:
            mode = _flip_mode(elem)
            if not _is_supported_tap(elem) or mode is None:
                raise ValueError("Tap không còn được hỗ trợ hoặc không có khả năng Flip.")
            before_orientation = _orientation_value(elem, mode)
            before_peers = _connected_peer_signature(elem)

            applied_mode = flip_takeoff(doc, elem)
            if applied_mode != mode:
                raise ValueError("Khả năng Flip của Tap thay đổi trước khi thực thi.")
            doc.Regenerate()

            after_orientation = _orientation_value(elem, mode)
            after_peers = _connected_peer_signature(elem)
            if not orientation_changed(mode, before_orientation, after_orientation):
                raise ValueError("Revit không đổi trạng thái {} sau lệnh Flip.".format(mode))
            if not peer_links_preserved(before_peers, after_peers):
                raise ValueError("Kết nối vật lý với ống chủ/nhánh thay đổi sau lệnh Flip.")

            sub_status = subtx.Commit()
            sub_actual_status = subtx.GetStatus()
            if sub_status == DB.TransactionStatus.Committed and sub_actual_status == DB.TransactionStatus.Committed:
                successful_items.append(dict(
                    element_id=_element_id(elem), part_type=_part_type(elem), mode=mode,
                    orientation=after_orientation, peers=before_peers))
                _dispose_terminal_handles((("SubTransaction", subtx),))
            elif sub_status == DB.TransactionStatus.RolledBack and sub_actual_status == DB.TransactionStatus.RolledBack:
                detail = "; ".join(str(x) for x in failures.errors) or "Revit rollback SubTransaction."
                results.append(_make_result("failed", _element_id(elem), _part_type(elem), detail))
                _dispose_terminal_handles((("SubTransaction", subtx),))
                if tx.GetStatus() != DB.TransactionStatus.Started:
                    raise TransactionSafetyError("Transaction cha không còn Started sau rollback phần tử.")
            else:
                raise TransactionSafetyError(
                    "SubTransaction trả về {}, GetStatus()={}.".format(sub_status, sub_actual_status))
        except TransactionSafetyError:
            _report_unverified_batch(
                results, candidates, successful_items, elem,
                "Trạng thái transaction chưa an toàn để tiếp tục.")
            raise
        except Exception as exc:
            sub_status = subtx.GetStatus()
            if sub_status == DB.TransactionStatus.Started:
                _rollback_open(subtx, "SubTransaction ElementId {}".format(_element_id(elem)))
            elif sub_status not in (DB.TransactionStatus.RolledBack, DB.TransactionStatus.Uninitialized):
                _report_unverified_batch(
                    results, candidates, successful_items, elem,
                    "SubTransaction ở trạng thái {}; đã dừng batch.".format(sub_status))
                raise TransactionSafetyError("Không thể cô lập lỗi phần tử ở trạng thái {}.".format(sub_status))
            _dispose_terminal_handles((("SubTransaction", subtx),))

            if tx.GetStatus() != DB.TransactionStatus.Started:
                _report_unverified_batch(
                    results, candidates, successful_items, elem,
                    "Transaction cha không còn Started; đã dừng batch.")
                raise TransactionSafetyError("Transaction cha không còn Started sau lỗi phần tử.")
            results.append(_make_result("failed", _element_id(elem), _part_type(elem), str(exc)))

    if not successful_items:
        _rollback_open(tx, "Transaction")
        _rollback_group_or_stop(group, "TransactionGroup")
        for note in _dispose_terminal_handles((("Transaction", tx), ("TransactionGroup", group))):
            results.append(_make_result("failed", "batch", "không xác định", note))
        _report_results(results)
        return

    try:
        commit_status = tx.Commit()
        commit_actual_status = tx.GetStatus()
    except Exception as exc:
        commit_status = tx.GetStatus()
        commit_actual_status = commit_status
        if commit_status not in (DB.TransactionStatus.Committed, DB.TransactionStatus.RolledBack):
            _report_unverified_batch(
                results, candidates, successful_items,
                detail="Commit lỗi, trạng thái {}: {}".format(commit_status, exc))
            raise TransactionSafetyError("Commit chưa về trạng thái kết thúc.")

    if commit_status != commit_actual_status:
        if commit_actual_status in (DB.TransactionStatus.Committed, DB.TransactionStatus.RolledBack):
            _rollback_group_or_stop(group, "TransactionGroup sau Commit trả/GetStatus lệch")
            _mark_batch_failed(results, successful_items,
                               "Commit trả về {} nhưng GetStatus() là {}; batch đã rollback.".format(
                                   commit_status, commit_actual_status))
            _dispose_terminal_handles((("Transaction", tx), ("TransactionGroup", group)))
            _report_results(results)
            return
        _report_unverified_batch(
            results, candidates, successful_items,
            detail="Commit trả về {}, GetStatus()={}.".format(commit_status, commit_actual_status))
        raise TransactionSafetyError("Commit return/GetStatus chưa thống nhất.")

    if commit_status == DB.TransactionStatus.RolledBack:
        _rollback_group_or_stop(group, "TransactionGroup")
        reason = "; ".join(str(x) for x in failures.errors) or "Revit rollback toàn batch tại Commit."
        _mark_batch_failed(results, successful_items, reason)
        for note in _dispose_terminal_handles((("Transaction", tx), ("TransactionGroup", group))):
            results.append(_make_result("failed", "batch", "không xác định", note))
        _report_results(results)
        return
    if commit_status != DB.TransactionStatus.Committed:
        _report_unverified_batch(
            results, candidates, successful_items,
            detail="Transaction Commit ở trạng thái {}.".format(commit_status))
        raise TransactionSafetyError("Transaction Commit chưa về trạng thái Committed.")

    post_commit_errors = []
    for item in successful_items:
        try:
            live_elem = doc.GetElement(DB.ElementId(item["element_id"]))
            if live_elem is None:
                raise ValueError("Tap không còn trong model sau Commit.")
            if not _is_supported_tap(live_elem):
                raise ValueError("PartType Tap không còn hợp lệ sau Commit.")
            if _orientation_value(live_elem, item["mode"]) != item["orientation"]:
                raise ValueError("Trạng thái hướng Flip thay đổi sau Commit.")
            if not peer_links_preserved(item["peers"], _connected_peer_signature(live_elem)):
                raise ValueError("Kết nối vật lý không còn nguyên sau Commit.")
        except Exception as exc:
            post_commit_errors.append((item, str(exc)))

    if post_commit_errors:
        try:
            _rollback_group_or_stop(group, "TransactionGroup sau hậu kiểm")
        except TransactionSafetyError:
            _report_unverified_batch(
                results, candidates, successful_items,
                detail="Hậu kiểm lỗi ({}); trạng thái group chưa kết thúc.".format(
                    "; ".join(reason for _, reason in post_commit_errors)))
            raise
        failed_ids = set(item["element_id"] for item, reason in post_commit_errors)
        for item in successful_items:
            detail = next((reason for bad, reason in post_commit_errors
                           if bad["element_id"] == item["element_id"]), None)
            if detail is None:
                detail = "Batch đã rollback vì hậu kiểm ElementId {} thất bại.".format(
                    next(iter(failed_ids)))
            results.append(_make_result("failed", item["element_id"], item["part_type"], detail))
        for note in _dispose_terminal_handles((("Transaction", tx), ("TransactionGroup", group))):
            results.append(_make_result("failed", "batch", "không xác định", note))
        _report_results(results)
        return

    try:
        group_status = group.Assimilate()
        group_actual_status = group.GetStatus()
    except Exception as exc:
        group_status = group.GetStatus()
        group_actual_status = group_status
        if group_status == DB.TransactionStatus.Started:
            _rollback_group_or_stop(group, "TransactionGroup sau lỗi Assimilate")
            group_status = DB.TransactionStatus.RolledBack
            group_actual_status = group.GetStatus()
        elif group_status not in (DB.TransactionStatus.Committed, DB.TransactionStatus.RolledBack):
            _report_unverified_batch(
                results, candidates, successful_items,
                detail="Assimilate lỗi, trạng thái {}: {}".format(group_status, exc))
            raise TransactionSafetyError("TransactionGroup chưa về trạng thái kết thúc.")

    if group_status != group_actual_status:
        if group_actual_status == DB.TransactionStatus.Started:
            _rollback_group_or_stop(group, "TransactionGroup sau Assimilate return/GetStatus lệch")
            group_actual_status = DB.TransactionStatus.RolledBack
        if group_actual_status == DB.TransactionStatus.RolledBack:
            _mark_batch_failed(results, successful_items,
                               "Assimilate trả về {} nhưng GetStatus() là {}; group đã rollback.".format(
                                   group_status, group_actual_status))
            _dispose_terminal_handles((("Transaction", tx), ("TransactionGroup", group)))
            _report_results(results)
            return
        _report_unverified_batch(
            results, candidates, successful_items,
            detail="Assimilate trả về {}, GetStatus()={}.".format(group_status, group_actual_status))
        raise TransactionSafetyError("Assimilate return/GetStatus chưa thống nhất.")
    group_status = group_actual_status

    if group_status == DB.TransactionStatus.Committed:
        for item in successful_items:
            results.append(_make_result("success", item["element_id"], item["part_type"],
                                        "Flip {} thành công; hướng và kết nối đã xác minh.".format(item["mode"])))
    elif group_status == DB.TransactionStatus.RolledBack:
        _mark_batch_failed(results, successful_items, "TransactionGroup đã rollback batch.")
    elif group_status == DB.TransactionStatus.Started:
        try:
            _rollback_group_or_stop(group, "TransactionGroup còn Started sau Assimilate")
        except TransactionSafetyError:
            _report_unverified_batch(
                results, candidates, successful_items,
                detail="Assimilate chưa kết thúc group; chưa thể xác nhận commit/rollback.")
            raise
        _mark_batch_failed(results, successful_items, "TransactionGroup được rollback sau Assimilate.")
    else:
        _report_unverified_batch(
            results, candidates, successful_items,
            detail="TransactionGroup ở trạng thái {}.".format(group_status))
        raise TransactionSafetyError("TransactionGroup chưa về trạng thái kết thúc.")

    dispose_notes = _dispose_terminal_handles((("Transaction", tx), ("TransactionGroup", group)))
    if dispose_notes:
        for item in results:
            if item["status"] == "success":
                item["detail"] += " (Đã commit/xác minh; {}.)".format("; ".join(dispose_notes))

    _report_results(results)


def pick_refs():
    return uidoc.Selection.PickObjects(
        UI.Selection.ObjectType.Element,
        TakeoffSelectionFilter(),
        "Pykhang: Chọn phụ kiện Takeoff cần đảo chiều (Esc để kết thúc)"
    )


def main():
    run_until_cancel(pick_refs, flip_refs, OperationCanceledException)


if __name__ == "__main__":
    main()
