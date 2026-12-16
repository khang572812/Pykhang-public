# -*- coding: utf-8 -*-
"""Shared Revit failure recorder (IronPython 2.7; pure part runs on CPython).

``FailureRecorder`` replaces the per-runner ``WarningSwallower`` copies: it
deletes warnings like before, but keeps the text and element ids of every
warning and error so a failed command can tell the user what Revit refused.
On an error it rolls the transaction back (no modal Revit dialog).
"""
try:
    from Autodesk.Revit import DB
except ImportError:  # CPython tests
    try:
        from pyrevit import DB
    except ImportError:
        DB = None

MAX_LINES = 5


def _id_value(element_id):
    if hasattr(element_id, "Value"):
        return int(element_id.Value)
    return int(getattr(element_id, "IntegerValue"))


class FailureLog(object):
    """Ordered, de-duplicated list of (severity, text, ids)."""

    def __init__(self):
        self.items = []
        self._seen = set()

    def add(self, severity, text, ids=()):
        ids = tuple(sorted(set(int(i) for i in ids)))
        key = (severity, text or u"", ids)
        if key in self._seen:
            return
        self._seen.add(key)
        self.items.append(key)

    def of(self, severity):
        return [it for it in self.items if it[0] == severity]

    @property
    def errors(self):
        return self.of("error")

    @property
    def warnings(self):
        return self.of("warning")

    def text(self, severity="error", limit=MAX_LINES):
        """Lines like ``- <text> (ID 1, 2)``; empty string when nothing logged."""
        rows = self.of(severity)
        lines = []
        for _, text, ids in rows[:limit]:
            line = u"- " + (text or u"(Revit không ghi nội dung)")
            if ids:
                shown = u", ".join(str(i) for i in ids[:6])
                more = u"…" if len(ids) > 6 else u""
                line += u" (ID {}{})".format(shown, more)
            lines.append(line)
        if len(rows) > limit:
            lines.append(u"- … và {} lỗi khác".format(len(rows) - limit))
        return u"\n".join(lines)


def error_suffix(preprocessor):
    """Text to append to a failure message, from a recorder (or '' for others)."""
    log = getattr(preprocessor, "log", None)
    if not isinstance(log, FailureLog) or not log.errors:
        return u""
    return u"\nRevit báo:\n" + log.text("error")


_BASE = getattr(DB, "IFailuresPreprocessor", object) if DB is not None else object


class FailureRecorder(_BASE):
    """Record every failure, delete warnings, roll back on errors."""

    def __init__(self, rollback_on_error=True, delete_warnings=True):
        self.log = FailureLog()
        self.rollback_on_error = rollback_on_error
        self.delete_warnings = delete_warnings

    def PreprocessFailures(self, accessor):
        has_error = False
        for msg in accessor.GetFailureMessages():
            try:
                ids = [_id_value(i) for i in msg.GetFailingElementIds()]
            except Exception:
                ids = []
            if msg.GetSeverity() == DB.FailureSeverity.Warning:
                self.log.add("warning", msg.GetDescriptionText(), ids)
            else:
                has_error = True
                self.log.add("error", msg.GetDescriptionText(), ids)
        if self.delete_warnings:
            accessor.DeleteAllWarnings()
        if has_error and self.rollback_on_error:
            return DB.FailureProcessingResult.ProceedWithRollBack
        return DB.FailureProcessingResult.Continue
