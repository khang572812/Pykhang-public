# -*- coding: utf-8 -*-
"""pyRevit Routes handlers for «Gửi thẳng vào Revit» (see ../startup.py).

The viewer does not call Revit itself: viewer/server.py relays its requests to
``http://127.0.0.1:<routes port>/reeme/...`` with the ``X-REEME`` header. A web page cannot
send that header to another origin without a CORS preflight, which the Routes server never
grants, so other pages cannot reach these handlers. ``apply`` also always asks in Revit
before writing.

The functions take plain values (headers dict, body, callables) so they run in CPython tests.
"""
from __future__ import unicode_literals

import json

import reeme_apply

HEADER = "x-reeme"
HEADER_VALUE = "1"


def header(headers, name):
    """Case-insensitive header lookup."""
    for key, value in (headers or {}).items():
        if key.lower() == name:
            return value
    return None


def authorize(headers, body):
    """Return ``(status, error)`` for a refused request, or None."""
    if header(headers, HEADER) != HEADER_VALUE:
        return 403, "Thiếu header X-REEME: chỉ nhận yêu cầu từ REEME BIM VIEW."
    # pyRevit posts the response to "callbackUrl" when the body has one; never allow that.
    if isinstance(body, dict) and "callbackUrl" in body:
        return 400, "Không hỗ trợ callbackUrl."
    return None


def read_body(body):
    """Request body (dict when sent as application/json, else text/bytes) → change set dict."""
    if isinstance(body, bytes):
        body = body.decode("utf-8")
    if not isinstance(body, dict):
        body = json.loads(body or "{}")
    reeme_apply.check_change_set(body)
    return body


def status(doc, revit_version=None):
    if doc is None:
        return {"connected": True, "document": None}
    return {
        "connected": True,
        "document": doc.Title,
        "path": doc.PathName or None,
        "workshared": bool(doc.IsWorkshared),
        "revit": revit_version,
    }


def confirm_text(doc_title, payload, preview):
    lines = [
        "Mô hình đang mở: {0}".format(doc_title),
        "Change set từ: {0}".format(payload.get("model", {}).get("source", "?")),
        "",
        "Kiểm tra: {0}".format(reeme_apply.summarize(preview).replace(
            reeme_apply.STATUS_LABELS[reeme_apply.APPLIED], "Sẽ ghi")),
        "",
    ]
    ready = [item for item in preview if item["status"] == reeme_apply.APPLIED]
    for item in ready[:12]:
        lines.append("• {0} · {1}".format(item.get("name") or item.get("elementId"), reeme_apply.describe(item)))
    if len(ready) > 12:
        lines.append("… và {0} thay đổi khác".format(len(ready) - 12))
    return "\n".join(lines)


def apply(doc, payload, run, confirm):
    """Check, ask, then apply.

    ``run(payload, dry_run)`` applies in Revit and returns results;
    ``confirm(text)`` asks the user in Revit and returns True to go on.
    Returns ``{"state": "applied"|"cancelled"|"nothing", "summary", "results"}``.
    """
    if doc is None:
        return {"state": "nothing", "summary": "Revit chưa mở mô hình nào.", "results": []}
    preview = run(payload, True)
    if not any(item["status"] == reeme_apply.APPLIED for item in preview):
        return {"state": "nothing", "summary": reeme_apply.summarize(preview) or "Không có thay đổi", "results": preview}
    if not confirm(confirm_text(doc.Title, payload, preview)):
        return {"state": "cancelled", "summary": "Đã hủy trong Revit", "results": preview}
    results = run(payload, False)
    return {"state": "applied", "summary": reeme_apply.summarize(results), "results": results}


def revit_confirm(text):
    """Yes/No TaskDialog in Revit."""
    from Autodesk.Revit import UI
    dialog = UI.TaskDialog("REEME BIM VIEW")
    dialog.MainInstruction = "Áp thay đổi từ REEME BIM VIEW vào mô hình?"
    dialog.MainContent = text
    dialog.CommonButtons = UI.TaskDialogCommonButtons.Yes | UI.TaskDialogCommonButtons.No
    dialog.DefaultButton = UI.TaskDialogResult.No
    return dialog.Show() == UI.TaskDialogResult.Yes
