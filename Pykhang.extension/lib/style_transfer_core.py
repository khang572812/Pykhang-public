# -*- coding: utf-8 -*-
"""Style Transfer — phần thuần (CPython + IronPython, không import Revit).

Hợp nhất kiểu: chuyển mọi đối tượng đang dùng các kiểu nguồn sang một kiểu đích, tuỳ chọn xoá
kiểu nguồn. Ý tưởng theo OneTools 1.3.9 Style Transfer.
item = {'id', 'name', 'sub', 'info', 'usage', 'builtin'}; 'sub' = loại con phải trùng
(loại kích thước, loại view) với kiểu đích, '' nếu không phân loại.
"""
from __future__ import unicode_literals

KINDS = ("dim", "text", "line", "template")
KIND_LABELS = {"dim": "Kích thước (Dimension)", "text": "Chữ (Text)", "line": "Kiểu nét (Line Style)",
               "template": "View Template"}
HAS_SUB = ("dim", "template")


def plan_merge(items, source_ids, target_id, kind):
    """(nguồn hợp lệ, nguồn khác loại con, lỗi). Bỏ chính kiểu đích khỏi nguồn."""
    by_id = dict((it["id"], it) for it in items)
    target = by_id.get(target_id)
    if target is None:
        return [], [], "Chưa chọn kiểu đích."
    sources = [by_id[i] for i in source_ids if i in by_id and i != target_id]
    if not sources:
        return [], [], "Chưa tích kiểu nguồn nào (khác kiểu đích)."
    if kind not in HAS_SUB:
        return sources, [], None
    ok = [s for s in sources if s["sub"] == target["sub"]]
    bad = [s for s in sources if s["sub"] != target["sub"]]
    return ok, bad, None


def summary_text(sources, target):
    used = sum(s["usage"] for s in sources)
    return "{} kiểu nguồn ({} đối tượng) → {}".format(len(sources), used, target["name"])


def result_lines(stats):
    lines = ["Đã chuyển sang kiểu đích: {} đối tượng".format(stats.get("moved", 0))]
    if stats.get("purge"):
        lines.append("Đã xoá (Purge): {} kiểu".format(stats.get("purged", 0)))
    labels = [("skipped_group", "Bỏ qua {} đối tượng nằm trong Group"),
              ("skipped_owned", "Bỏ qua {} đối tượng do người khác đang giữ (Workshared)"),
              ("skipped_invalid", "Bỏ qua {} đối tượng không nhận kiểu đích"),
              ("skipped_mismatch", "Bỏ qua {} kiểu khác loại với kiểu đích"),
              ("failed", "Lỗi {} đối tượng")]
    for key, text in labels:
        if stats.get(key):
            lines.append(text.format(stats[key]))
    not_purged = stats.get("not_purged") or []
    if not_purged:
        lines.append("Không xoá được:")
        lines.extend("  • " + t for t in not_purged[:8])
        if len(not_purged) > 8:
            lines.append("  … và {} kiểu khác".format(len(not_purged) - 8))
    return lines


def filter_items(items, sub=None, text="", unused_only=False):
    key = (text or "").strip().lower()
    out = []
    for it in items:
        if sub and it["sub"] != sub:
            continue
        if key and key not in it["name"].lower():
            continue
        if unused_only and it["usage"]:
            continue
        out.append(it)
    return out
