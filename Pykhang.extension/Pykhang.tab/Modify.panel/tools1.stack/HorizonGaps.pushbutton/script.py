# -*- coding: utf-8 -*-
"""Set Distance: dàn tuyến MEP song song theo khoảng cách ngang hoặc đứng."""
from __future__ import unicode_literals

__title__ = "Set\nDistance"
__doc__ = "Dàn tuyến MEP ngang/đứng theo khoảng cách (mm), hoặc đặt tuyến cách trục, tường, dầm, line, tuyến khác."
__author__ = "Pykhang"

import os

from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException
from System.Windows import Visibility
from unit_converter import mm_to_feet
from settings_manager import load_with_legacy_ini, save_settings
from spacing_copy import align_segment, plan_copy, source_pattern
import spacing_mark_runner
from spacing_mark_runner import PARALLEL_TOL, POSITION_TOL, RUNS, check_movable, half_size, line_info

TITLE = "Set Distance"
SETTINGS_KEY = "HorizonGaps"
LEGACY_INI_SECTION = "HorizonGaps_config"
DEFAULT_SETTINGS = {
    "distance_mm": 100.0,
    "vertical": False,
    "between_axes": False,
    "repeat": False,
    "copy_mode": False,
    "by_mark": False,
}
# Tuyến lệch quá góc này không coi là ống vệ tinh của tuyến mốc nên không tự nắn.
MAX_ALIGN_DEG = 15.0

doc = revit.doc
uidoc = revit.uidoc
logger = script.get_logger()


class MepCurveFilter(UI.Selection.ISelectionFilter):
    def __init__(self, allow_pinned=False):
        self.allow_pinned = allow_pinned

    def AllowElement(self, elem):
        return isinstance(elem, RUNS) and (self.allow_pinned or not elem.Pinned)

    def AllowReference(self, reference, position):
        return False


class RollbackErrors(DB.IFailuresPreprocessor):
    def PreprocessFailures(self, accessor):
        for failure in accessor.GetFailureMessages():
            if failure.GetSeverity() == DB.FailureSeverity.Error:
                return DB.FailureProcessingResult.ProceedWithRollBack
        return DB.FailureProcessingResult.Continue


def _parse_distance_mm(value, between_axes):
    text = value.strip().replace(" ", "")
    try:
        if "," in text and "." in text:
            raise ValueError()
        distance = float(text.replace(",", "."))
    except (ValueError, TypeError):
        raise ValueError("Nhập khoảng cách bằng số mm, ví dụ 100 hoặc 100,5.")
    # Tương thích cả IronPython 2.7 và CPython; không dùng math.isfinite.
    if distance != distance or distance in (float("inf"), float("-inf")):
        raise ValueError("Khoảng cách phải là số hữu hạn.")
    if distance < 0 or (between_axes and distance == 0):
        raise ValueError("Tim–tim phải lớn hơn 0 mm; mép–mép có thể bằng 0 mm.")
    return distance


class DistanceWindow(forms.WPFWindow):
    def __init__(self):
        forms.WPFWindow.__init__(self, os.path.join(
            os.path.dirname(__file__), "SetDistance.xaml"))
        self.result = None
        migration_status = {}
        settings = load_with_legacy_ini(
            SETTINGS_KEY,
            DEFAULT_SETTINGS,
            LEGACY_INI_SECTION,
            validators={"distance_mm": lambda v: v >= 0},
            status_out=migration_status,
        )
        if migration_status.get("state") == "corrupt_json_preserved":
            logger.warning(
                "File cấu hình đang lỗi JSON nên giữ nguyên không ghi đè ({}): {}".format(
                    migration_status.get("settings_file", ""),
                    migration_status.get("error", ""),
                )
            )
        self._settings = settings
        between_axes = bool(settings.get("between_axes", False))
        distance_mm = settings.get("distance_mm", 100.0)
        if between_axes and distance_mm <= 0:
            distance_mm = 100.0
        self.distance_box.Text = str(distance_mm)
        self.direction_box.SelectedIndex = 1 if settings.get("vertical", False) else 0
        self.measure_box.SelectedIndex = 1 if between_axes else 0
        self.repeat_box.IsChecked = bool(settings.get("repeat", False))
        self.mode_box.SelectedIndex = 2 if settings.get("by_mark") else 1 if settings.get("copy_mode") else 0
        self.mode_changed(None, None)

    def mode_changed(self, sender, args):
        mode = self.mode_box.SelectedIndex
        for box in (self.direction_box, self.measure_box, self.distance_box):
            box.IsEnabled = mode == 0
        self.repeat_box.IsEnabled = mode != 2
        self.help_spacing.Visibility = Visibility.Collapsed if mode == 2 else Visibility.Visible
        self.help_mark.Visibility = Visibility.Visible if mode == 2 else Visibility.Collapsed

    def run_click(self, sender, args):
        mode = self.mode_box.SelectedIndex
        if mode:
            # Giữ nguyên khoảng cách đã nhớ cho chế độ nhập tay.
            self.result = dict(DEFAULT_SETTINGS)
            self.result.update(self._settings)
            self.result.update(copy_mode=mode == 1, by_mark=mode == 2, repeat=bool(self.repeat_box.IsChecked))
            self._save_and_close()
            return
        between_axes = self.measure_box.SelectedIndex == 1
        try:
            distance = _parse_distance_mm(self.distance_box.Text, between_axes)
        except ValueError as ex:
            forms.alert("{}".format(ex), title=TITLE)
            return
        self.result = {
            "distance_mm": distance,
            "vertical": self.direction_box.SelectedIndex == 1,
            "between_axes": between_axes,
            "repeat": bool(self.repeat_box.IsChecked),
            "copy_mode": False,
            "by_mark": False,
        }
        self._save_and_close()

    def _save_and_close(self):
        try:
            save_settings(SETTINGS_KEY, self.result)
        except Exception as ex:
            logger.warning("Không lưu được thiết lập Set Distance: {}".format(ex))
        self.Close()

    def cancel_click(self, sender, args):
        self.Close()


def _xyz_tuple(point):
    return (point.X, point.Y, point.Z)


def _aligned_info(elem, info, direction):
    """Nắn tuyến vệ tinh song song tuyến mốc (giữ trung điểm, station hai đầu)."""
    if direction.CrossProduct(info["direction"]).GetLength() <= PARALLEL_TOL:
        return info
    start, end, angle = align_segment(
        _xyz_tuple(info["start"]), _xyz_tuple(info["end"]), _xyz_tuple(direction))
    if angle > MAX_ALIGN_DEG:
        raise ValueError("Tuyến {} lệch {:.1f}° so với tuyến mốc (tự nắn song song tối đa {:.0f}°)."
                         .format(elem.Id.Value, angle, MAX_ALIGN_DEG))
    start, end = DB.XYZ(*start), DB.XYZ(*end)
    delta = end.Subtract(start)
    if delta.GetLength() <= POSITION_TOL:
        raise ValueError("Tuyến {} quá ngắn sau khi nắn song song.".format(elem.Id.Value))
    new_direction = delta.Normalize()
    # Xoay hệ trục tiết diện theo tuyến đã nắn để đo mép duct/tray đúng sau khi nắn.
    axis = info["direction"].CrossProduct(new_direction)
    rotation = DB.Transform.CreateRotation(
        axis.Normalize(), info["direction"].AngleTo(new_direction))
    return {"start": start, "end": end,
            "middle": start.Add(end).Multiply(0.5),
            "direction": new_direction, "aligned": True, "rotation": rotation}


def _plan_item(elem, info, vector):
    return {"id": elem.Id, "vector": vector, "aligned": bool(info.get("aligned")),
            "start": info["start"].Add(vector), "end": info["end"].Add(vector)}


def _spacing_axes(direction, vertical):
    if vertical:
        move_axis = DB.XYZ.BasisZ
    else:
        move_axis = DB.XYZ(-direction.Y, direction.X, 0.0)
        if move_axis.GetLength() <= PARALLEL_TOL:
            raise ValueError("Tuyến mốc thẳng đứng không xác định được phương ngang.")
        move_axis = move_axis.Normalize()
    perpendicular = move_axis.Subtract(direction.Multiply(move_axis.DotProduct(direction)))
    scale = perpendicular.GetLength()
    if scale <= PARALLEL_TOL:
        raise ValueError("Không thể dàn theo phương đứng đối với tuyến thẳng đứng.")
    # Đo tại cùng vị trí dọc tuyến, kể cả khi midpoint lệch nhau dọc tuyến dốc.
    measure_axis = perpendicular.Multiply(1.0 / (scale * scale))
    return move_axis, measure_axis, perpendicular.Normalize(), scale


def _build_plan(reference, targets, options):
    ref_info = line_info(reference)
    direction = ref_info["direction"]
    move_axis, measure_axis, section_axis, scale = _spacing_axes(direction, options["vertical"])
    between_axes = options["between_axes"]
    reference_half = 0.0 if between_axes else half_size(reference, section_axis, scale)
    sides = {-1: [], 1: []}
    for elem in targets:
        check_movable(elem)
        info = _aligned_info(elem, line_info(elem), direction)
        offset = info["middle"].Subtract(ref_info["middle"]).DotProduct(measure_axis)
        side = -1 if offset < -POSITION_TOL else 1
        half = 0.0 if between_axes else half_size(
            elem, section_axis, scale, info.get("rotation"))
        sides[side].append((max(0.0, side * offset), elem.Id.Value, elem, info, half, offset))

    plan = []
    distance = mm_to_feet(options["distance_mm"])
    for side in (-1, 1):
        previous_half = reference_half
        desired = 0.0
        for _, _, elem, info, half, offset in sorted(sides[side], key=lambda row: (row[0], row[1])):
            desired += distance + previous_half + half
            vector = move_axis.Multiply(side * desired - offset)
            plan.append(_plan_item(elem, info, vector))
            previous_half = half
    return ref_info, plan


def _section_frame(direction):
    # Chuẩn hóa chiều tuyến để hai cụm vẽ ngược chiều vẫn có cùng trái/phải.
    if direction.X < -PARALLEL_TOL or (abs(direction.X) <= PARALLEL_TOL and direction.Y < 0):
        direction = direction.Negate()
    horizontal = DB.XYZ(-direction.Y, direction.X, 0.0)
    if horizontal.GetLength() <= PARALLEL_TOL:
        raise ValueError("Copy khoảng cách chưa hỗ trợ tuyến thẳng đứng.")
    horizontal = horizontal.Normalize()
    upward = direction.CrossProduct(horizontal).Normalize()
    if upward.Z < 0:
        upward = upward.Negate()
    return horizontal, upward


def _cluster_items(elements, check_movable_except=None):
    """Tọa độ mặt cắt (u, v) và nửa kích thước của một cụm tuyến song song."""
    first = line_info(elements[0])["direction"]
    horizontal, upward = _section_frame(first)
    items, infos = [], {}
    for elem in elements:
        if check_movable_except is not None and elem.Id.Value != check_movable_except:
            check_movable(elem)
        # Tuyến đầu (tuyến mốc khi dàn) giữ nguyên; tuyến hơi xiên được nắn theo nó.
        info = _aligned_info(elem, line_info(elem), first)
        middle = info["middle"]
        items.append({"id": elem.Id.Value,
                      "u": middle.DotProduct(horizontal), "v": middle.DotProduct(upward),
                      "hu": half_size(elem, horizontal, 1.0, info.get("rotation")),
                      "hv": half_size(elem, upward, 1.0, info.get("rotation"))})
        infos[elem.Id.Value] = info
    return items, infos, horizontal, upward


def _build_copy_plan(reference, targets, pattern):
    elements = [reference] + list(targets)
    items, infos, horizontal, upward = _cluster_items(elements, reference.Id.Value)
    moves = plan_copy(pattern, items, reference.Id.Value)
    plan = []
    for elem in targets:
        du, dv = moves[elem.Id.Value]
        info = infos[elem.Id.Value]
        vector = horizontal.Multiply(du).Add(upward.Multiply(dv))
        plan.append(_plan_item(elem, info, vector))
    return infos[reference.Id.Value], plan


def _pick_pattern(preselected):
    if len(preselected) >= 2:
        elements = preselected
    else:
        references = uidoc.Selection.PickObjects(
            UI.Selection.ObjectType.Element, MepCurveFilter(allow_pinned=True),
            "Chọn cụm tuyến MẪU để copy khoảng cách, rồi bấm Finish (ESC để thoát)")
        elements = [doc.GetElement(item.ElementId) for item in references]
    items = _cluster_items(elements)[0]
    return source_pattern(items)


def _assert_endpoints(elem, start, end):
    actual = line_info(elem)
    direct_error = max(actual["start"].DistanceTo(start), actual["end"].DistanceTo(end))
    reverse_error = max(actual["start"].DistanceTo(end), actual["end"].DistanceTo(start))
    if min(direct_error, reverse_error) > POSITION_TOL:
        raise ValueError("Tuyến {} bị Revit tự điều chỉnh do liên kết/ràng buộc. "
                         "Đã hủy lượt dàn khoảng cách này.".format(elem.Id.Value))


def _validate_result(reference, ref_info, plan):
    _assert_endpoints(reference, ref_info["start"], ref_info["end"])
    for item in plan:
        _assert_endpoints(doc.GetElement(item["id"]), item["start"], item["end"])


def _apply_plan(reference, ref_info, plan):
    changes = [item for item in plan
               if item["aligned"] or item["vector"].GetLength() > POSITION_TOL]
    if not changes:
        return 0
    with revit.TransactionGroup("[GEN] Set Distance"):
        tx = DB.Transaction(doc, "[GEN] Dàn khoảng cách MEP")
        try:
            if tx.Start() != DB.TransactionStatus.Started:
                raise ValueError("Không mở được Transaction.")
            failure_options = tx.GetFailureHandlingOptions()
            failure_options.SetFailuresPreprocessor(RollbackErrors())
            failure_options.SetClearAfterRollback(True)
            tx.SetFailureHandlingOptions(failure_options)
            for item in changes:
                if item["aligned"]:
                    # Nắn + dời trong một bước: đặt lại trục; phụ kiện nối hai đầu tự theo.
                    doc.GetElement(item["id"]).Location.Curve = DB.Line.CreateBound(
                        item["start"], item["end"])
                else:
                    DB.ElementTransformUtils.MoveElement(doc, item["id"], item["vector"])
            doc.Regenerate()
            _validate_result(reference, ref_info, plan)
            if tx.Commit() != DB.TransactionStatus.Committed:
                raise ValueError("Revit không thể hoàn tất Transaction.")
            # Commit có thể kích hoạt solver/updater; vẫn nằm trong TransactionGroup.
            _validate_result(reference, ref_info, plan)
        except Exception:
            if tx.GetStatus() == DB.TransactionStatus.Started:
                tx.RollBack()
            raise
        finally:
            tx.Dispose()
    return len(changes)


def _pick_targets(reference_id, preselected):
    if preselected:
        elements = preselected
    else:
        references = uidoc.Selection.PickObjects(
            UI.Selection.ObjectType.Element, MepCurveFilter(),
            "Chọn các tuyến song song cần dàn, rồi bấm Finish (ESC để thoát)")
        elements = [doc.GetElement(item.ElementId) for item in references]
    result = []
    seen = {reference_id.Value}
    for elem in elements:
        if elem is not None and elem.Id.Value not in seen:
            result.append(elem)
            seen.add(elem.Id.Value)
    return result


def _run():
    if doc is None or uidoc is None or doc.IsFamilyDocument:
        forms.alert("Hãy mở một project Revit để chạy lệnh.", title=TITLE)
        return
    preselected = [doc.GetElement(item) for item in uidoc.Selection.GetElementIds()]
    preselected = [item for item in preselected if isinstance(item, RUNS)]
    window = DistanceWindow()
    window.ShowDialog()
    options = window.result
    if options is None:
        return
    if options["by_mark"]:
        spacing_mark_runner.run(uidoc, preselected)
        return

    pattern = None
    if options.get("copy_mode"):
        try:
            pattern = _pick_pattern(preselected)
        except OperationCanceledException:
            return
        except Exception as ex:
            forms.alert("{}".format(ex), title=TITLE)
            return
        # Nhóm chọn sẵn (nếu có) là cụm mẫu, không dùng lại làm cụm đích.
        preselected = []

    while True:
        try:
            reference_id = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element, MepCurveFilter(allow_pinned=True),
                "Chọn tuyến mốc giữ nguyên (ESC để thoát)").ElementId
            reference = doc.GetElement(reference_id)
            # Preselection chỉ áp dụng lượt đầu, tránh dùng lại nhóm cũ khi lặp.
            selected = preselected
            preselected = []
            targets = _pick_targets(reference_id, selected)
            if not targets:
                raise ValueError("Chưa chọn tuyến cần dịch chuyển ngoài tuyến mốc.")
            if pattern is not None:
                ref_info, plan = _build_copy_plan(reference, targets, pattern)
            else:
                ref_info, plan = _build_plan(reference, targets, options)
            count = _apply_plan(reference, ref_info, plan)
            aligned = sum(1 for item in plan if item["aligned"])
            if pattern is not None:
                message = "Đã dàn {} tuyến theo khoảng cách cụm mẫu.".format(count)
            else:
                direction = "đứng" if options["vertical"] else "ngang"
                measure = "tim–tim" if options["between_axes"] else "mép–mép"
                message = "Đã dàn {} tuyến: {} mm, {}, {}.".format(
                    count, options["distance_mm"], direction, measure)
            if count == 0:
                message = "Các tuyến đã đúng khoảng cách yêu cầu (sai số dưới 0,1 mm)."
            elif aligned:
                message += " Đã nắn {} tuyến xiên cho song song tuyến mốc.".format(aligned)
            logger.info(message)
            if not options["repeat"]:
                forms.alert(message, title=TITLE)
                return
        except OperationCanceledException:
            return
        except Exception as ex:
            logger.error("Set Distance: {}".format(ex))
            forms.alert("{}".format(ex), title=TITLE)
            if not options["repeat"]:
                return


if __name__ == "__main__":
    _run()
