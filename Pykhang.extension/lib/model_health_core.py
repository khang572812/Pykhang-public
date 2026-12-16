# -*- coding: utf-8 -*-
"""Model Health Check — phần thuần (CPython + IronPython, không import Revit).

Danh mục hạng mục, ngưỡng Cảnh báo / Nghiêm trọng, điểm 0-100 và hạng. Ngưỡng chung lấy theo
OneTools 1.3.9 (ModelHealthCheckService); các hạng mục MEP là của Pykhang.

Điểm: mỗi hạng mục chạm ngưỡng Cảnh báo bị trừ nửa ``penalty``, chạm Nghiêm trọng trừ đủ;
điểm = 100 * (1 - tổng trừ / tổng penalty có thể trừ) của các hạng mục áp dụng.
"""
from __future__ import division, unicode_literals

OK = "ok"
WARNING = "warning"
CRITICAL = "critical"
NA = "na"

SEVERITY_TEXT = {OK: "Đạt", WARNING: "Cảnh báo", CRITICAL: "Nghiêm trọng", NA: "Không áp dụng"}

# key, nhóm, tiêu đề, mô tả, khuyến nghị, ngưỡng cảnh báo, ngưỡng nghiêm trọng, điểm trừ tối đa,
# thao tác sửa được ("pin" / "delete" / ""), chọn được trên vùng vẽ.
CHECKS = [
    ("warnings", "Cảnh báo", "Cảnh báo Revit (Warnings)",
     "Toàn bộ warning trong model, gom theo loại - loại nhiều nhất lên đầu.",
     "Xử lý các loại warning nhiều nhất trước (trùng đối tượng, đối tượng chồng nhau, phòng/không gian...).",
     50, 200, 15, "", True),
    ("filesize", "Hiệu năng", "Dung lượng file (MB)",
     "Dung lượng file model trên ổ đĩa (model Workshared: file Local).",
     "Purge, xoá CAD Import và View thừa rồi Save As có Compact; model quá lớn nên tách thành nhiều file Link.",
     200, 400, 5, "", False),
    ("cad_imports", "Hiệu năng", "CAD Import (không phải Link)",
     "File DWG/DXF được Import thẳng vào model, kéo theo Layer, Line Pattern và hình học nặng.",
     "Xoá Import, dùng Link CAD thay thế.",
     1, 5, 10, "delete", True),
    ("inplace", "Hiệu năng", "Family In-place",
     "Đối tượng dựng bằng Family In-place: khó thống kê, copy nặng, không tái sử dụng được.",
     "Thay bằng Family tải ngoài (.rfa).",
     5, 20, 8, "", True),
    ("model_groups", "Hiệu năng", "Model Group đang đặt",
     "Số Model Group đang đặt; nhiều Group làm chậm chỉnh sửa và Regenerate.",
     "Ungroup các Group không cần thiết.",
     100, 300, 4, "", True),
    ("rvt_links_unpinned", "Phối hợp", "RVT Link chưa Pin",
     "Link Revit chưa Pin, dễ bị kéo lệch làm sai phối hợp giữa các bộ môn.",
     "Pin toàn bộ Link Revit.",
     1, 3, 5, "pin", True),
    ("cad_links_unpinned", "Phối hợp", "CAD Link chưa Pin",
     "File DWG/DXF đã Link nhưng chưa Pin.",
     "Pin các CAD Link nền.",
     1, 5, 3, "pin", True),
    ("gridlevel_unpinned", "Phối hợp", "Grid / Level chưa Pin",
     "Kéo nhầm một trục / cao độ sẽ làm lệch mọi đối tượng bám theo.",
     "Pin toàn bộ Grid và Level.",
     1, 10, 5, "pin", True),
    ("link_worksets", "Phối hợp", "RVT Link chung Workset với đối tượng",
     "Link nằm trên Workset có cả đối tượng mô hình: không đóng Workset để tắt Link được.",
     "Đưa mỗi Link vào Workset riêng.",
     1, 3, 3, "", True),
    ("mep_open_ends", "MEP", "Đầu ống / ống gió / máng hở",
     "Đầu ống, ống gió, máng cáp, ống luồn chưa nối với gì (không tính đầu đã bịt nắp).",
     "Nối tiếp, đặt nắp bịt hoặc nối vào thiết bị; đầu chờ có chủ ý thì bỏ qua.",
     20, 100, 10, "", True),
    ("mep_open_fittings", "MEP", "Phụ kiện còn đầu chưa nối",
     "Co, tê, côn, chân rẽ... còn ít nhất một đầu nối hở - thường do ống bị xoá hoặc dời.",
     "Nối lại hoặc xoá phụ kiện thừa.",
     1, 10, 10, "delete", True),
    ("mep_no_system", "MEP", "Ống / ống gió không thuộc hệ nào",
     "Đoạn ống hoặc ống gió không nằm trong MEP System (System = Undefined).",
     "Nối vào mạng có thiết bị/hệ, hoặc gán lại System Type.",
     1, 20, 6, "", True),
    ("mep_tiny_segments", "MEP", "Đoạn ống quá ngắn (< 20 mm)",
     "Đoạn ống / ống gió / máng dài dưới 20 mm, thường là rác khi nối hoặc chia đốt.",
     "Xoá đoạn rác rồi nối lại phụ kiện.",
     1, 10, 4, "delete", True),
    ("views_not_on_sheet", "View", "View chưa đặt lên Sheet",
     "Mặt bằng, mặt cắt, mặt đứng, 3D, Drafting, Detail chưa đặt lên Sheet (bỏ qua View có Dependent).",
     "Xoá View làm việc tạm không còn dùng.",
     50, 150, 8, "delete", False),
    ("views_no_template", "View", "View trên Sheet chưa gán Template",
     "View đã lên Sheet nhưng chưa gán View Template, hiển thị dễ lệch tiêu chuẩn.",
     "Gán View Template cho các View xuất bản.",
     20, 60, 4, "", False),
    ("templates_unused", "View", "View Template không dùng",
     "View Template không gán cho View nào và không là mặc định của loại View nào.",
     "Xoá Template thừa.",
     10, 30, 3, "delete", False),
    ("purgeable", "Dọn dẹp", "Đối tượng Purge được",
     "Family, Type, vật liệu, Pattern, Style không dùng (như Purge Unused một lượt).",
     "Chạy Purge Unused (có thể vài lượt).",
     100, 500, 8, "delete", False),
    ("import_linepatterns", "Dọn dẹp", "Line Pattern \"IMPORT-\"",
     "Line Pattern kéo vào từ CAD (tên bắt đầu IMPORT-), làm rối danh sách và bị copy theo khi dán.",
     "Xoá các Pattern IMPORT- không dùng.",
     10, 50, 3, "delete", False),
    ("groups_unused", "Dọn dẹp", "Group không dùng",
     "Model Group / Detail Group có định nghĩa nhưng không có bản nào đặt trong model.",
     "Purge các Group thừa.",
     5, 20, 3, "delete", False),
]

FIELDS = ("key", "group", "title", "description", "recommendation", "warn_at", "crit_at", "penalty",
          "fix", "selectable")


def definitions():
    """Danh sách hạng mục dạng dict (thứ tự hiển thị)."""
    return [dict(zip(FIELDS, row)) for row in CHECKS]


def grade(metric, warn_at, crit_at, penalty, applicable=True):
    """(mức độ, điểm trừ) của một hạng mục."""
    if not applicable or warn_at <= 0:
        return NA, 0.0
    if metric >= crit_at:
        return CRITICAL, float(penalty)
    if metric >= warn_at:
        return WARNING, penalty * 0.5
    return OK, 0.0


def score(results):
    """results: [{'severity', 'penalty', 'max_penalty'}] -> điểm 0-100."""
    total = sum(r["max_penalty"] for r in results if r["severity"] != NA)
    lost = sum(r["penalty"] for r in results)
    if total <= 0:
        return 100
    return max(0, min(100, int(round(100.0 * (1.0 - lost / total)))))


def grade_label(points):
    if points >= 90:
        return "A", "Tốt"
    if points >= 75:
        return "B", "Khá"
    if points >= 60:
        return "C", "Trung bình"
    return "D", "Kém"


def evaluate(check, metric, applicable=True):
    """Gắn mức độ và điểm trừ cho một hạng mục đã đo."""
    severity, penalty = grade(metric, check["warn_at"], check["crit_at"], check["penalty"], applicable)
    out = dict(check)
    out.update(metric=metric, severity=severity, penalty=penalty, max_penalty=float(check["penalty"]))
    return out


def push_history(history, model_key, stamp, points, keep=20):
    """Thêm điểm lần quét vào lịch sử theo model. Trả (lịch sử mới, lần quét trước hoặc None)."""
    history = dict(history or {})
    runs = list(history.get(model_key) or [])
    previous = runs[-1] if runs else None
    runs.append({"date": stamp, "score": int(points)})
    history[model_key] = runs[-keep:]
    return history, previous


def trend_text(points, previous):
    if not previous:
        return "Chưa có lần quét trước của model này trên máy."
    diff = int(points) - int(previous.get("score", 0))
    arrow = "▲" if diff > 0 else ("▼" if diff < 0 else "=")
    return "Lần quét trước ({}): {} điểm  {} {:+d}".format(previous.get("date", "?"), previous.get("score"), arrow, diff)


def warning_groups(descriptions):
    """Gom warning theo mô tả, nhiều nhất trước: [(mô tả, số lượng)]."""
    counts = {}
    for text in descriptions:
        counts[text] = counts.get(text, 0) + 1
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
