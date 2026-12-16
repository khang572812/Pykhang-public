# -*- coding: utf-8 -*-
"""Set Distance: dàn tuyến MEP song song theo khoảng cách ngang hoặc đứng."""
from __future__ import unicode_literals

__title__ = "Set\nDistance"
__doc__ = "Dàn tuyến MEP ngang/đứng theo khoảng cách tim–tim hoặc mép–mép (mm)."
__author__ = "Pykhang"

import math
import os

from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.DB.Plumbing import Pipe
from Autodesk.Revit.DB.Mechanical import Duct
from Autodesk.Revit.DB.Electrical import CableTray, Conduit
from unit_converter import mm_to_feet
from settings_manager import load_with_legacy_ini, save_settings

TITLE = "Set Distance"
SETTINGS_KEY = "HorizonGaps"
LEGACY_INI_SECTION = "HorizonGaps_config"
DEFAULT_SETTINGS = {
    "distance_mm": 100.0,
    "vertical": False,
    "between_axes": False,
    "repeat": False,
}
POSITION_TOL = mm_to_feet(0.1)
PARALLEL_TOL = 0.0001
VALID_TYPES = (Pipe, Duct, CableTray, Conduit)

doc = revit.doc
uidoc = revit.uidoc
logger = script.get_logger()


class MepCurveFilter(UI.Selection.ISelectionFilter):
    def __init__(self, allow_pinned=False):
        self.allow_pinned = allow_pinned

    def AllowElement(self, elem):
        return isinstance(elem, VALID_TYPES) and (self.allow_pinned or not elem.Pinned)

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
        between_axes = bool(settings.get("between_axes", False))
        distance_mm = settings.get("distance_mm", 100.0)
        if between_axes and distance_mm <= 0:
            distance_mm = 100.0
        self.distance_box.Text = str(distance_mm)
        self.direction_box.SelectedIndex = 1 if settings.get("vertical", False) else 0
        self.measure_box.SelectedIndex = 1 if between_axes else 0
        self.repeat_box.IsChecked = bool(settings.get("repeat", False))

    def run_click(self, sender, args):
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
        }
        try:
            save_settings(SETTINGS_KEY, self.result)
        except Exception as ex:
            logger.warning("Không lưu được thiết lập Set Distance: {}".format(ex))
        self.Close()

    def cancel_click(self, sender, args):
        self.Close()


def _line_info(elem):
    if elem is None:
        raise ValueError("Một tuyến đã bị Revit xóa trong lúc xử lý.")
    loc = elem.Location
    if not isinstance(loc, DB.LocationCurve) or not isinstance(loc.Curve, DB.Line):
        raise ValueError("Phần tử {} không phải tuyến thẳng.".format(elem.Id.Value))
    line = loc.Curve
    start, end = line.GetEndPoint(0), line.GetEndPoint(1)
    delta = end.Subtract(start)
    if delta.GetLength() <= POSITION_TOL:
        raise ValueError("Tuyến {} quá ngắn.".format(elem.Id.Value))
    return {"start": start, "end": end,
            "middle": start.Add(end).Multiply(0.5),
            "direction": delta.Normalize()}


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


def _positive_param(elem, names):
    for name in names:
        bip = getattr(DB.BuiltInParameter, name, None)
        if bip is None:
            continue
        param = elem.get_Parameter(bip)
        if param is not None and param.HasValue:
            value = param.AsDouble()
            if value > 0:
                return value
    return None


def _section_connector(elem):
    for connector in elem.ConnectorManager.Connectors:
        if connector.ConnectorType == DB.ConnectorType.End:
            return connector
    raise ValueError("Không đọc được tiết diện tuyến {}.".format(elem.Id.Value))


def _half_size(elem, section_axis, scale):
    """Nửa kích thước thân tuyến chiếu theo phương đo; không gồm bảo ôn."""
    if isinstance(elem, Pipe):
        diameter = _positive_param(elem, ("RBS_PIPE_OUTER_DIAMETER", "RBS_PIPE_DIAMETER_PARAM"))
    elif isinstance(elem, Conduit):
        diameter = _positive_param(elem, ("RBS_CONDUIT_OUTER_DIAM_PARAM", "RBS_CONDUIT_DIAMETER_PARAM"))
    elif isinstance(elem, Duct):
        diameter = _positive_param(elem, ("RBS_CURVE_DIAMETER_PARAM",))
    else:
        diameter = None
    if diameter is not None:
        return diameter / (2.0 * scale)
    if isinstance(elem, (Pipe, Conduit)):
        raise ValueError("Không đọc được đường kính tuyến {}.".format(elem.Id.Value))
    if isinstance(elem, CableTray):
        width = _positive_param(elem, ("RBS_CABLETRAY_WIDTH_PARAM",))
        height = _positive_param(elem, ("RBS_CABLETRAY_HEIGHT_PARAM",))
    else:
        width = _positive_param(elem, ("RBS_CURVE_WIDTH_PARAM",))
        height = _positive_param(elem, ("RBS_CURVE_HEIGHT_PARAM",))
    if width is None or height is None:
        raise ValueError("Không đọc được rộng/cao tuyến {}.".format(elem.Id.Value))

    connector = _section_connector(elem)
    system = connector.CoordinateSystem
    projected_width = width * abs(section_axis.DotProduct(system.BasisX))
    projected_height = height * abs(section_axis.DotProduct(system.BasisY))
    if connector.Shape == DB.ConnectorProfileType.Oval:
        span = math.hypot(projected_width, projected_height)
    else:
        span = projected_width + projected_height
    if span <= POSITION_TOL:
        raise ValueError("Không xác định được hướng tiết diện tuyến {}.".format(elem.Id.Value))
    return span / (2.0 * scale)


def _build_plan(reference, targets, options):
    ref_info = _line_info(reference)
    direction = ref_info["direction"]
    move_axis, measure_axis, section_axis, scale = _spacing_axes(direction, options["vertical"])
    between_axes = options["between_axes"]
    reference_half = 0.0 if between_axes else _half_size(reference, section_axis, scale)
    sides = {-1: [], 1: []}
    for elem in targets:
        if elem.Pinned:
            raise ValueError("Tuyến {} đang Pin; hãy bỏ Pin trước.".format(elem.Id.Value))
        if elem.GroupId.Value != DB.ElementId.InvalidElementId.Value:
            raise ValueError("Tuyến {} thuộc Group; không thể dịch riêng.".format(elem.Id.Value))
        info = _line_info(elem)
        if direction.CrossProduct(info["direction"]).GetLength() > PARALLEL_TOL:
            raise ValueError("Tuyến {} không song song trong 3D với tuyến mốc.".format(elem.Id.Value))
        offset = info["middle"].Subtract(ref_info["middle"]).DotProduct(measure_axis)
        side = -1 if offset < -POSITION_TOL else 1
        half = 0.0 if between_axes else _half_size(elem, section_axis, scale)
        sides[side].append((max(0.0, side * offset), elem.Id.Value, elem, info, half, offset))

    plan = []
    distance = mm_to_feet(options["distance_mm"])
    for side in (-1, 1):
        previous_half = reference_half
        desired = 0.0
        for _, _, elem, info, half, offset in sorted(sides[side], key=lambda row: (row[0], row[1])):
            desired += distance + previous_half + half
            vector = move_axis.Multiply(side * desired - offset)
            plan.append({"id": elem.Id, "vector": vector,
                         "start": info["start"].Add(vector),
                         "end": info["end"].Add(vector)})
            previous_half = half
    return ref_info, plan


def _assert_endpoints(elem, start, end):
    actual = _line_info(elem)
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
    changes = [item for item in plan if item["vector"].GetLength() > POSITION_TOL]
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
    preselected = [item for item in preselected if isinstance(item, VALID_TYPES)]
    window = DistanceWindow()
    window.ShowDialog()
    options = window.result
    if options is None:
        return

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
            ref_info, plan = _build_plan(reference, targets, options)
            count = _apply_plan(reference, ref_info, plan)
            direction = "đứng" if options["vertical"] else "ngang"
            measure = "tim–tim" if options["between_axes"] else "mép–mép"
            message = "Đã dàn {} tuyến: {} mm, {}, {}.".format(
                count, options["distance_mm"], direction, measure)
            if count == 0:
                message = "Các tuyến đã đúng khoảng cách yêu cầu (sai số dưới 0,1 mm)."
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
