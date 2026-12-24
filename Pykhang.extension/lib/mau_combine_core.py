# -*- coding: utf-8 -*-
"""Mẫu combine: gói một đoạn hành lang đã combine thành một file để xem lại, duyệt và học (thuần, mm).

Một mẫu = chỗ đứng của từng tuyến + điều kiện của khu + các cách xếp máy đã tính + chỗ còn vướng + ghi chú.
Tuyến và hành lang giữ nguyên dạng của ``goi_y_tuyen_core`` nên mở lại là tính lại được ngay.
Không ghi tên người. Mẫu mới luôn chờ duyệt; chỉ mẫu đã duyệt mới được dùng để gợi ý và để học.
"""
from __future__ import division

import codecs
import os
import re

from settings_manager import _read_json_file, _write_json_file

VERSION = 1
WAIT, OK, DROP = "cho_duyet", "duyet", "bo"
STATUS_TEXT = {WAIT: u"chờ duyệt", OK: u"đã duyệt", DROP: u"không dùng"}
SYS_TEXT = {"duct": u"ống gió", "tray": u"máng cáp", "busway": u"busway", "pipe": u"ống nước", "fire": u"PCCC"}
RUN_KEYS = ("k", "ids", "uids", "sys", "system", "label", "big", "locked", "w", "h", "y", "z0", "z1", "s0", "s1",
            "turns", "through", "mate", "segs")
OPTION_KEYS = ("name", "ok", "reason", "count", "cuts", "layers", "width", "place")
NAME = re.compile(r"^MCDH-(\d+)\.json$", re.I)
SAME = 1.0  # mm


class SampleError(Exception):
    """Lỗi có câu giải thích cho người dùng."""


# ---------------------------------------------------------------- tạo mẫu
def conditions(runs, corridor, base, length):
    """Điều kiện dùng lại, tính từ mặt sàn để so được giữa các tầng, các dự án."""
    floor, trades = corridor["floor"], {}
    for r in runs:
        t = trades.setdefault(r["sys"], dict(count=0, w=0.0, h=0.0))
        t["count"] += 1
        if r["w"] * r["h"] > t["w"] * t["h"]:
            t["w"], t["h"] = r["w"], r["h"]
    return dict(wide=corridor["hi"] - corridor["lo"], beam=corridor["beam"] - base,
                clear=None if floor is None else floor - base,
                height=None if floor is None else corridor["beam"] - floor, length=length, trades=trades)


def _runs(runs):
    return [dict((k, r.get(k)) for k in RUN_KEYS) for r in runs]


def build(data, options, check, meta, note=u"", before=None):
    """data: kết quả đọc hành lang; options: các cách xếp, mục đầu là «Đang có»; check: kết quả soát va chạm.

    before: các tuyến lúc chưa combine, nếu có bản chụp trước.
    """
    corridor = dict((k, data["corridor"][k]) for k in ("lo", "hi", "beam", "floor", "fcl", "tray_gap") if k in data["corridor"])
    return dict(version=VERSION, code=None, status=WAIT, meta=dict(meta), note=(note or u"").strip(),
                notes=list(data.get("notes") or []), base=data["base"], length=data["length"], corridor=corridor,
                path=[list(p) for p in data["path"].points], runs=_runs(data["runs"]),
                before=_runs(before) if before else None,
                options=[dict((k, o[k]) for k in OPTION_KEYS) for o in options], check=dict(check),
                conditions=conditions(data["runs"], corridor, data["base"], data["length"]))


def moved(old, new):
    """Các tuyến đã đổi chỗ, đổi cỡ, thêm hoặc mất so với lúc đọc."""
    a, b = [dict((r["k"], r) for r in runs) for runs in (old, new)]
    return sorted(k for k in set(a) | set(b) if k not in a or k not in b or len(a[k]["segs"]) != len(b[k]["segs"]) or
                  any(abs(p - q) > SAME for m, n in zip(a[k]["segs"], b[k]["segs"]) for p, q in zip(m, n)))


# ---------------------------------------------------------------- lưu, mở
def _pack(sample):
    """JSON không giữ được khóa số: place đổi thành danh sách [k, y, z0, z1]."""
    options = [dict(o, place=[[k] + list(v) for k, v in sorted(o["place"].items())]) for o in sample["options"]]
    return dict((k, v) for k, v in dict(sample, options=options).items() if k != "file")


def _unpack(raw):
    if raw.get("version") != VERSION or raw.get("status") not in STATUS_TEXT:
        raise SampleError(u"không phải mẫu combine hoặc khác phiên bản")
    options = [dict(o, place=dict((p[0], tuple(p[1:])) for p in o["place"])) for o in raw["options"]]
    return dict(raw, options=options)


def next_code(names):
    used = [int(m.group(1)) for m in (NAME.match(n) for n in names) if m]
    return u"MCDH-{:02d}".format(max(used or [0]) + 1)


def save(folder, sample):
    """Ghi mẫu mới, không bao giờ đè mẫu cũ. Trả về mẫu kèm mã và đường dẫn."""
    if not os.path.isdir(folder):
        raise SampleError(u"Không thấy thư mục mẫu: {}".format(folder))
    code = sample.get("code") or next_code(os.listdir(folder))
    path = os.path.join(folder, code + u".json")
    if os.path.exists(path):
        raise SampleError(u"Đã có mẫu {}.".format(code))
    sample = dict(sample, code=code)
    _write_json_file(path, _pack(sample))
    _draw_file(path, sample)
    return dict(sample, file=path)


def load(path):
    return dict(_unpack(_read_json_file(path)), file=path)


def load_all(folder):
    """(các mẫu, [tên file hỏng])."""
    samples, broken = [], []
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        if NAME.match(name):
            try:
                samples.append(load(os.path.join(folder, name)))
            except (SampleError, ValueError, KeyError, TypeError, IndexError):
                broken.append(name)
    return samples, broken


def set_status(path, status):
    if status not in STATUS_TEXT:
        raise SampleError(u"Trạng thái không hợp lệ.")
    sample = dict(load(path), status=status)
    _write_json_file(path, _pack(sample))
    _draw_file(path, sample)
    return sample


def approved(samples):
    return [s for s in samples if s["status"] == OK]


# ---------------------------------------------------------------- hình mặt cắt
COLOR = {"duct": ("#8FB3C9", "#3F6479"), "tray": ("#A9C79B", "#4F7A3F"), "busway": ("#E3C27A", "#8A6500"),
         "pipe": ("#A9A3CF", "#4F4796"), "fire": ("#E0A3A0", "#A83A36")}
PANEL, LINE = 620.0, 17.0


def cut(runs, s):
    """Mặt cắt tại s: [(tuyến, y, đáy, đỉnh, bề ngang)], lấy theo từng đoạn ống chứ không theo cả tuyến."""
    result = []
    for r in runs:
        for s0, y0, c0, s1, y1, c1, w, h in r["segs"]:
            if min(s0, s1) <= s <= max(s0, s1):
                t = (s - s0) / (s1 - s0) if abs(s1 - s0) > 1.0 else 0.0
                z = c0 + (c1 - c0) * t
                result.append((r, y0 + (y1 - y0) * t, z - h / 2.0, z + h / 2.0, w))
                break
    return result


def _esc(text):
    return text.replace(u"&", u"&amp;").replace(u"<", u"&lt;").replace(u">", u"&gt;")


def _panel(title, items, sample, lo, hi, x0, y0):
    """(các dòng SVG, chiều cao). Nhìn theo chiều đi: bên trái chiều đi nằm bên trái hình."""
    base, corridor = sample["base"], sample["corridor"]
    low = min([corridor["floor"] or base] + [i[2] for i in items]) - 80.0
    high = max([corridor["beam"]] + [i[3] for i in items]) + 130.0
    k = (PANEL - 60.0) / (hi - lo)
    X, Z = (lambda y: x0 + 50.0 + (hi - y) * k), (lambda z: y0 + 24.0 + (high - z) * k)
    text = u'<text x="{:.1f}" y="{:.1f}" font-size="{}" fill="{}">{}</text>'
    rows = [text.format(x0, y0 + 12, 14, "#1E293B", _esc(title)),
            u'<rect x="{:.1f}" y="{:.1f}" width="{:.1f}" height="{:.1f}" fill="#CFCCC2"/>'.format(
                X(hi), Z(corridor["beam"]) - 110.0 * k, (hi - lo) * k, 110.0 * k),
            text.format(x0, Z(corridor["beam"]) + 4, 11, "#475569", u"{:.2f}".format((corridor["beam"] - base) / 1000.0))]
    if corridor["floor"] is not None:
        rows += [u'<line x1="{:.1f}" y1="{:.1f}" x2="{:.1f}" y2="{:.1f}" stroke="#334155" stroke-dasharray="5 4"/>'.format(
            X(hi), Z(corridor["floor"]), X(lo), Z(corridor["floor"])),
            text.format(x0, Z(corridor["floor"]) + 4, 11, "#475569", u"{:.2f}".format((corridor["floor"] - base) / 1000.0))]
    legend = Z(low) + 16.0
    for n, (r, y, z0, z1, w) in enumerate(sorted(items, key=lambda i: (-i[3], -i[1])), 1):
        fill, line = COLOR[r["sys"]]
        wide, tall = max(w * k, 7.0), max((z1 - z0) * k, 7.0)
        rows.append(u'<rect x="{:.1f}" y="{:.1f}" width="{:.1f}" height="{:.1f}" rx="{}" fill="{}" stroke="{}"/>'.format(
            X(y) - wide / 2.0, Z(z1), wide, tall, 3 if r["sys"] in ("pipe", "fire") else 0, fill, line))
        inside = wide >= 14 and tall >= 10
        rows.append(text.format(X(y) - 3 if inside else X(y) + wide / 2.0 + 2, Z((z0 + z1) / 2.0) + 4, 10, "#0F172A", n))
        rows.append(text.format(x0 + 50 + (n - 1) % 2 * (PANEL - 60.0) / 2.0, legend + (n - 1) // 2 * LINE, 12, "#1E293B",
                                _esc(u"{}. {} · đáy {:.2f}".format(n, r["label"], (z0 - base) / 1000.0))))
    return rows, legend + (len(items) + 1) // 2 * LINE - y0


def drawing(sample):
    """Hình SVG: mặt cắt gần hai đầu đoạn; có bản trước thì đặt trước bên trái, sau bên phải."""
    sets = ([(u"Trước", sample["before"])] if sample["before"] else []) + [(u"Sau", sample["runs"])]
    spots = [sample["length"] * t for t in (0.25, 0.75)]
    every = [i for _t, runs in sets for s in spots for i in cut(runs, s)]
    lo = min([sample["corridor"]["lo"]] + [i[1] - i[4] / 2.0 - 50.0 for i in every])
    hi = max([sample["corridor"]["hi"]] + [i[1] + i[4] / 2.0 + 50.0 for i in every])
    rows, y = [], 62.0
    for s in spots:
        tall = 0.0
        for n, (name, runs) in enumerate(sets):
            part, size = _panel(u"{} · mặt cắt cách đầu đoạn {:.1f} m".format(name, s / 1000.0), cut(runs, s), sample, lo, hi,
                                16.0 + n * (PANEL + 24.0), y)
            rows += part
            tall = max(tall, size)
        y += tall + 26.0
    head = [u"{} · {}".format(sample["code"] or u"Mẫu mới", sample["meta"].get("place") or sample["meta"].get("level") or u""),
            u"{} · {}".format(STATUS_TEXT[sample["status"]], check_text(sample["check"]))]
    width = 32.0 + len(sets) * PANEL + (len(sets) - 1) * 24.0
    return u"\n".join(
        [u'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {0:.0f} {1:.0f}" width="{0:.0f}" height="{1:.0f}" '
         u'font-family="Segoe UI, Arial, sans-serif">'.format(width, y), u'<rect width="100%" height="100%" fill="#FFFFFF"/>',
         u'<text x="16" y="24" font-size="17" font-weight="600" fill="#0F172A">{}</text>'.format(_esc(head[0])),
         u'<text x="16" y="44" font-size="13" fill="#475569">{}</text>'.format(_esc(head[1]))] + rows + [u"</svg>"])


def _draw_file(path, sample):
    with codecs.open(os.path.splitext(path)[0] + u".svg", "w", encoding="utf-8") as f:
        f.write(drawing(sample))


# ---------------------------------------------------------------- câu tóm tắt
def check_text(check):
    parts = [u"{} chỗ {}".format(check[k], t) for k, t in (("beam", u"đâm dầm, cột"), ("mep", u"MEP vướng nhau"))
             if check[k]]
    if check["unsure"]:
        parts.append(u"{} cặp chưa tính được".format(check["unsure"]))
    text = u"còn " + u", ".join(parts) if parts else u"không thấy va chạm"
    return text if check["complete"] else text + u" (chưa soát đủ)"


def summary(sample):
    c = sample["conditions"]
    parts = [sample["code"] or u"mẫu mới", sample["meta"].get("level") or u"", u"{} tuyến".format(len(sample["runs"])),
             u"rộng {:.1f} m".format(c["wide"] / 1000.0), u"đáy dầm {:.2f}".format(c["beam"] / 1000.0),
             check_text(sample["check"]), sample["note"]]
    return u" · ".join(p for p in parts if p)
