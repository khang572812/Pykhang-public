# -*- coding: utf-8 -*-
"""Apply a REEME BIM VIEW change set (``*.revit-changes.json``) to the open Revit model.

The logic is kept apart from the Revit API so it runs (and is tested) in CPython;
``RevitAdapter`` is the only part that needs Revit. Works in IronPython 2.7 and CPython 3.

Operations:
- ``setParameter``: written only when the parameter still holds the exported value (``old``).
- ``moveElement``: ``dx_mm/dy_mm/dz_mm`` along the project internal axes; checked against
  the exported "Middle Elevation" when there is one.
- ``changeType``: "Family: Type" name; checked against the exported type.

Each change is written in its own Transaction (see ``RevitAdapter.commit``): Revit warnings
are kept in the result message, and a change that Revit refuses (for example a broken
connection) is rolled back alone while the others stay.
"""
from __future__ import unicode_literals

import io
import json
import re

FORMAT = "reeme-revit-changes"
MM_PER_FOOT = 304.8

APPLIED = "applied"        # written (or would be written in a dry run)
UNCHANGED = "unchanged"    # Revit already holds the new value
CONFLICT = "conflict"      # Revit value differs from the exported one
MISSING = "missing"        # element, parameter or type not found
READONLY = "readonly"      # read-only parameter, pinned element or element owned by someone else
FAILED = "failed"          # Revit refused the change

STATUS_LABELS = {
    APPLIED: "Đã ghi",
    UNCHANGED: "Đã đúng sẵn",
    CONFLICT: "Xung đột",
    MISSING: "Không tìm thấy",
    READONLY: "Không sửa được",
    FAILED: "Lỗi",
}


class ChangeFailed(Exception):
    """Raised by ``adapter.commit`` when Revit rolls a change back."""


def load_change_set(path):
    with io.open(path, "r", encoding="utf-8") as handle:
        payload = json.load(handle)
    check_change_set(payload)
    return payload


def check_change_set(payload):
    if not isinstance(payload, dict) or payload.get("format") != FORMAT:
        raise ValueError("File không phải change set của REEME BIM VIEW.")
    if payload.get("version") != 1:
        raise ValueError("Phiên bản change set chưa hỗ trợ: {0}".format(payload.get("version")))
    if not isinstance(payload.get("changes"), list):
        raise ValueError("Change set thiếu danh sách changes.")


_NUMBER = re.compile(r"^\s*(-?\d+(?:[.,]\d+)?)\s*(.*?)\s*$")


def same_value(a, b):
    """Text equality, or numeric equality when both read as numbers with the same or no unit
    ("2750.0" == "2750", "50 mm" == "50")."""
    a = "" if a is None else ("%s" % a).strip()
    b = "" if b is None else ("%s" % b).strip()
    if a == b:
        return True
    x, y = _NUMBER.match(a), _NUMBER.match(b)
    if not x or not y:
        return False
    if x.group(2) and y.group(2) and x.group(2) != y.group(2):
        return False
    first, second = float(x.group(1).replace(",", ".")), float(y.group(1).replace(",", "."))
    return abs(first - second) <= 1e-6 * max(1.0, abs(first), abs(second))


def describe(change):
    """Short Vietnamese label of a change for reports."""
    op = change.get("op")
    if op == "moveElement":
        parts = ["{0} {1:+g}".format(axis, float(change.get(key) or 0))
                 for axis, key in (("X", "dx_mm"), ("Y", "dy_mm"), ("Z", "dz_mm")) if change.get(key)]
        return "Dời " + " · ".join(parts) + " mm"
    if op == "changeType":
        return "Type → {0}".format(change.get("newType"))
    return "{0} = {1}".format(change.get("parameter"), change.get("new"))


def apply_changes(payload, adapter, dry_run=False):
    """Return one result dict per change: the change plus ``status`` and ``message``."""
    check_change_set(payload)
    results = []
    for change in payload["changes"]:
        status, message, write = _check(change, adapter)
        if status == APPLIED and not dry_run:
            try:
                warnings = adapter.commit("REEME: " + describe(change), write)
            except ChangeFailed as error:
                status, message = FAILED, "{0}".format(error)
            except Exception as error:  # Revit raises its own exception types
                status, message = FAILED, "{0}".format(error)
            else:
                if warnings:
                    message += " · Cảnh báo: " + "; ".join(warnings)
        result = dict(change)
        result["status"] = status
        result["message"] = message
        results.append(result)
    return results


def _check(change, adapter):
    """Return ``(status, message, write)``; ``write`` performs the change when status is APPLIED."""
    op = change.get("op")
    checks = {"setParameter": _check_parameter, "moveElement": _check_move, "changeType": _check_type}
    if op not in checks:
        return FAILED, "Lệnh chưa hỗ trợ: {0}".format(op), None
    element = adapter.find(change.get("uniqueId"), change.get("elementId"))
    if element is None:
        return MISSING, "Không có cấu kiện UniqueId {0}".format(change.get("uniqueId")), None
    return checks[op](change, element, adapter)


def _not_editable(element, adapter):
    if adapter.owned_by_other(element):
        return "Cấu kiện đang do người khác giữ (workset)"
    return None


def _check_parameter(change, element, adapter):
    name = change.get("parameter")
    parameter = adapter.parameter(element, name)
    if parameter is None:
        return MISSING, "Cấu kiện không có tham số «{0}»".format(name), None
    current = adapter.read(parameter)
    new = change.get("new")
    if same_value(current, new):
        return UNCHANGED, "Revit đã là «{0}»".format(current), None
    old = change.get("old")
    if old is not None and not same_value(current, old):
        return CONFLICT, "Revit đang là «{0}», lúc xuất GLB là «{1}»".format(current, old), None
    if adapter.is_read_only(parameter):
        return READONLY, "Tham số chỉ đọc", None
    reason = _not_editable(element, adapter)
    if reason:
        return READONLY, reason, None
    return APPLIED, "«{0}» → «{1}»".format(current, new), lambda: adapter.write(parameter, new)


def _check_move(change, element, adapter):
    try:
        offset = [float(change.get(key) or 0) for key in ("dx_mm", "dy_mm", "dz_mm")]
    except (TypeError, ValueError):
        return FAILED, "Khoảng dời không phải số", None
    if not any(offset):
        return UNCHANGED, "Khoảng dời bằng 0", None
    old = change.get("oldMiddleElevation")
    current = adapter.middle_elevation(element)
    if old is not None and current is not None and not same_value(current, old):
        return CONFLICT, "Middle Elevation đang là «{0}», lúc xuất GLB là «{1}»".format(current, old), None
    if adapter.is_pinned(element):
        return READONLY, "Cấu kiện đang bị ghim (pin)", None
    reason = _not_editable(element, adapter)
    if reason:
        return READONLY, reason, None
    message = describe(change)
    if current is not None:
        message += " (Middle Elevation lúc kiểm tra: {0})".format(current)
    return APPLIED, message, lambda: adapter.move(element, offset[0], offset[1], offset[2])


def _check_type(change, element, adapter):
    new = (change.get("newType") or "").strip()
    if not new:
        return FAILED, "Thiếu tên type mới", None
    current = adapter.type_name(element)
    if current is not None and current == new:
        return UNCHANGED, "Revit đã là type «{0}»".format(current), None
    old = change.get("oldType")
    if old is not None and current is not None and current != old:
        return CONFLICT, "Type đang là «{0}», lúc xuất GLB là «{1}»".format(current, old), None
    new_type = adapter.find_type(element, new)
    if new_type is None:
        return MISSING, "Không có type «{0}» dùng được cho cấu kiện này".format(new), None
    if adapter.is_pinned(element):
        return READONLY, "Cấu kiện đang bị ghim (pin)", None
    reason = _not_editable(element, adapter)
    if reason:
        return READONLY, reason, None
    return APPLIED, "«{0}» → «{1}»".format(current, new), lambda: adapter.change_type(element, new_type)


def summarize(results):
    counts = {}
    for result in results:
        counts[result["status"]] = counts.get(result["status"], 0) + 1
    return ", ".join("{0}: {1}".format(STATUS_LABELS[key], counts[key])
                     for key in [APPLIED, UNCHANGED, CONFLICT, MISSING, READONLY, FAILED] if key in counts)


def _element_name(element):
    try:
        return element.Name
    except Exception:
        from Autodesk.Revit import DB
        return DB.Element.Name.GetValue(element)


class RevitAdapter(object):
    """Revit API access for ``apply_changes``. ``commit`` opens one Transaction per change."""

    def __init__(self, doc):
        from Autodesk.Revit import DB  # noqa: imported inside Revit only
        self.DB = DB
        self.doc = doc

    def find(self, unique_id, element_id):
        element = self.doc.GetElement(unique_id) if unique_id else None
        if element is None and element_id:
            try:
                element = self.doc.GetElement(self.DB.ElementId(int(element_id)))
            except Exception:
                element = None
            # An ElementId alone may point at another element after a model change.
            if element is not None and unique_id and element.UniqueId != unique_id:
                element = None
        return element

    def parameter(self, element, name):
        parameter = element.LookupParameter(name)
        if parameter is None:
            # Built-in names in English work whatever the Revit language is.
            builtin = {
                "Comments": "ALL_MODEL_INSTANCE_COMMENTS", "Mark": "ALL_MODEL_MARK",
                "Middle Elevation": "RBS_OFFSET_PARAM",
            }.get(name)
            if builtin and hasattr(self.DB.BuiltInParameter, builtin):
                parameter = element.get_Parameter(getattr(self.DB.BuiltInParameter, builtin))
        return parameter

    def read(self, parameter):
        if parameter.StorageType == self.DB.StorageType.String:
            return parameter.AsString() or ""
        return parameter.AsValueString() or ""

    def is_read_only(self, parameter):
        return parameter.IsReadOnly

    def is_pinned(self, element):
        return bool(element.Pinned)

    def owned_by_other(self, element):
        if not self.doc.IsWorkshared:
            return False
        status = self.DB.WorksharingUtils.GetCheckoutStatus(self.doc, element.Id)
        return status == self.DB.CheckoutStatus.OwnedByOtherUser

    def middle_elevation(self, element):
        parameter = self.parameter(element, "Middle Elevation")
        return self.read(parameter) if parameter is not None else None

    def write(self, parameter, value):
        storage = parameter.StorageType
        value = "" if value is None else value
        if storage == self.DB.StorageType.String:
            ok = parameter.Set(value)
        elif storage in (self.DB.StorageType.Double, self.DB.StorageType.Integer):
            # SetValueString reads the text in the project's display units, as exported.
            ok = parameter.SetValueString(value)
            if not ok and storage == self.DB.StorageType.Integer:
                ok = parameter.Set(int(value))
        else:
            raise ValueError("Chưa hỗ trợ tham số kiểu {0}".format(storage))
        if not ok:
            raise ValueError("Revit không nhận giá trị «{0}»".format(value))

    def move(self, element, dx_mm, dy_mm, dz_mm):
        # Internal units are feet; Revit drags connected MEP elements like the Move tool does.
        vector = self.DB.XYZ(dx_mm / MM_PER_FOOT, dy_mm / MM_PER_FOOT, dz_mm / MM_PER_FOOT)
        self.DB.ElementTransformUtils.MoveElement(self.doc, element.Id, vector)

    def type_name(self, element):
        type_id = element.GetTypeId()
        if type_id == self.DB.ElementId.InvalidElementId:
            return None
        return self._type_label(self.doc.GetElement(type_id))

    def _type_label(self, element_type):
        family = getattr(element_type, "FamilyName", None) or ""
        name = _element_name(element_type)
        return "{0}: {1}".format(family, name) if family else name

    def find_type(self, element, name):
        try:
            candidates = list(element.GetValidTypes())
        except Exception:
            candidates = []
        if not candidates and element.Category is not None:
            collector = self.DB.FilteredElementCollector(self.doc).OfClass(self.DB.ElementType)
            candidates = [item.Id for item in collector.OfCategoryId(element.Category.Id)]
        for type_id in candidates:
            element_type = self.doc.GetElement(type_id)
            if element_type is not None and self._type_label(element_type) == name:
                return element_type
        return None

    def change_type(self, element, element_type):
        element.ChangeTypeId(element_type.Id)

    def commit(self, name, write):
        """Run ``write`` in its own Transaction. Warnings are deleted and returned; errors roll
        the Transaction back and raise ``ChangeFailed``."""
        DB = self.DB
        collector = _failure_collector(DB)
        transaction = DB.Transaction(self.doc, name[:200])
        options = transaction.GetFailureHandlingOptions()
        options.SetFailuresPreprocessor(collector)
        options.SetClearAfterRollback(True)
        transaction.SetFailureHandlingOptions(options)
        transaction.Start()
        try:
            write()
        except Exception as error:
            transaction.RollBack()
            raise ChangeFailed("{0}".format(error))
        if transaction.Commit() != DB.TransactionStatus.Committed:
            raise ChangeFailed("; ".join(collector.errors) or "Revit hủy thay đổi")
        return list(collector.warnings)


def _failure_collector(DB):
    """IFailuresPreprocessor that deletes warnings and asks Revit to roll back on errors."""

    class Collector(DB.IFailuresPreprocessor):
        def __init__(self):
            self.warnings = []
            self.errors = []

        def PreprocessFailures(self, accessor):
            for failure in accessor.GetFailureMessages():
                text = failure.GetDescriptionText()
                if failure.GetSeverity() == DB.FailureSeverity.Warning:
                    self.warnings.append(text)
                    accessor.DeleteWarning(failure)
                else:
                    self.errors.append(text)
            if self.errors:
                return DB.FailureProcessingResult.ProceedWithRollBack
            return DB.FailureProcessingResult.Continue

    return Collector()


def apply_in_revit(doc, payload, dry_run=False):
    """Apply every change in a TransactionGroup (one undo step); nothing is kept when no change
    could be written."""
    from Autodesk.Revit import DB
    adapter = RevitAdapter(doc)
    if dry_run:
        return apply_changes(payload, adapter, dry_run=True)
    group = DB.TransactionGroup(doc, "REEME: áp thay đổi từ viewer")
    group.Start()
    try:
        results = apply_changes(payload, adapter)
        if any(result["status"] == APPLIED for result in results):
            group.Assimilate()
        else:
            group.RollBack()
    except Exception:
        if group.HasStarted() and not group.HasEnded():
            group.RollBack()
        raise
    return results
