# -*- coding: utf-8 -*-
"""Pure logic for 'Máng cáp từ CAD' (no Revit imports; CPython + IronPython 2.7).

Detection reuses the duct reader of ``cad_auto_route_core`` (two edge lines,
closed rectangles or one centre line + size text). This module turns those
runs into cable tray runs and finds branch ends that meet a main tray's body.
Points are (x, y) or (x, y, z) tuples in feet; sizes are mm.
"""
import re

FT_MM = 304.8
TRAY_WORDS = ("tray", "mang", "cable", "thang cap", "ladder", "trunking", "mcap", "m_cap", "ct_", "e-ct")


def _strip(text):
    try:
        import mep_tools_core
        return mep_tools_core.strip_vi_accents(text or u"")
    except Exception:
        return (text or u"").lower()


def looks_like_tray_layer(layer):
    """CAD layer names that usually hold cable trays (máng cáp, thang cáp, cable tray)."""
    low = _strip(layer).lower()
    return any(w in low for w in TRAY_WORDS)


def parse_mm(raw, fallback=None):
    """'300' / '300 mm' / ' 1,5 ' -> float; blank or junk -> fallback."""
    m = re.search(r"-?\d+(?:[.,]\d+)?", u"{}".format(raw or u""))
    if not m:
        return fallback
    return float(m.group(0).replace(u",", u"."))


def tray_runs(runs, default_w_mm, default_h_mm):
    """Duct-style runs -> tray runs: every run rectangular with w_mm / h_mm > 0.

    A round label (Ø) on a tray drawing is read as the width. ``elev_mm`` and the
    rest of the run are kept.
    """
    out = []
    for r in runs or ():
        t = dict(r)
        w = t.get("w_mm") or 0.0
        if w <= 0.0:
            w = t.get("d_mm") or 0.0
        if w <= 0.0:
            w = default_w_mm
        h = t.get("h_mm") or 0.0
        if h <= 0.0:
            h = default_h_mm
        t["w_mm"] = float(max(w, 25.0))
        t["h_mm"] = float(max(h, 25.0))
        t["d_mm"] = 0.0
        out.append(t)
    return out


def center_z_mm(bottom_mm, h_mm):
    """Tray location line sits at mid height: bottom + h / 2 (mm above the level)."""
    return float(bottom_mm) + float(h_mm) / 2.0


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1])


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1]


def body_hits(ends, mains, max_dist_mm=1200.0, end_clear_mm=150.0, max_dot=0.2):
    """Open ends whose ray meets another tray's body -> tee by splitting that tray.

    * ``ends``: [{'pt': (x, y), 'out': unit (x, y), 'layer', 'run', 'w_mm'}]
    * ``mains``: [{'a': (x, y), 'b': (x, y), 'layer', 'run', 'w_mm'}]
    The main must be on the same layer, roughly perpendicular (|cos| <= ``max_dot``),
    ahead of the end within ``max_dist_mm``, and the foot point must stay half the
    branch width + ``end_clear_mm`` away from the main's ends (room for the tee).
    Returns [(end_index, main_index, foot (x, y), distance_ft)], nearest first per end,
    each end used once.
    """
    max_d = max_dist_mm / FT_MM
    hits = []
    for i, e in enumerate(ends):
        best = None
        for j, m in enumerate(mains):
            if m.get("run") == e.get("run") or m.get("layer") != e.get("layer"):
                continue
            ab = _sub(m["b"], m["a"])
            length = _dot(ab, ab) ** 0.5
            if length < 1e-9:
                continue
            u = (ab[0] / length, ab[1] / length)
            if abs(_dot(u, e["out"])) > max_dot:
                continue
            t = _dot(_sub(e["pt"], m["a"]), u)
            clear = (e.get("w_mm", 0.0) / 2.0 + end_clear_mm) / FT_MM
            if t < clear or t > length - clear:
                continue
            foot = (m["a"][0] + u[0] * t, m["a"][1] + u[1] * t)
            v = _sub(foot, e["pt"])
            ahead = _dot(v, e["out"])
            dist = _dot(v, v) ** 0.5
            if ahead < -100.0 / FT_MM or dist > max_d:
                continue
            if best is None or dist < best[3]:
                best = (i, j, foot, dist)
        if best is not None:
            hits.append(best)
    return hits


def summary_text(stats):
    """Vietnamese end-of-build report."""
    lines = [u"Đã dựng {} đoạn máng · {:.1f} m".format(stats.get("trays", 0), stats.get("total_m", 0.0))]
    fits = []
    for key, name in (("elbows", u"co"), ("tees", u"tê"), ("crosses", u"chữ thập"),
                      ("transitions", u"côn thu"), ("straight", u"nối thẳng")):
        if stats.get(key):
            fits.append(u"{} {}".format(stats[key], name))
    lines.append(u"Phụ kiện tự nối: " + (u", ".join(fits) if fits else u"không có"))
    if stats.get("duplicates"):
        lines.append(u"Bỏ qua {} đoạn đã có máng trong model.".format(stats["duplicates"]))
    if stats.get("join_failed"):
        lines.append(u"{} chỗ nối Revit không tạo được (để hở, kiểm tra tay).".format(stats["join_failed"]))
    if stats.get("skipped_short"):
        lines.append(u"Bỏ qua {} đoạn ngắn hơn 50 mm.".format(stats["skipped_short"]))
    return u"\n".join(lines)
