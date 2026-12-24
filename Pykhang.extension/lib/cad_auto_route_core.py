# -*- coding: utf-8 -*-
"""Pure-Python geometry & graph helpers for CAD-to-Pipe and CAD-to-Duct auto-routing.

Compatible with IronPython 2.7 (pyRevit) and CPython 3.12+ (pytest).
No Revit API imports at module level.
"""
from __future__ import division

import math
import re

import mep_tools_core
from unit_converter import feet_to_mm, mm_to_feet


DEFAULT_PIPE_SIZES_MM = (
    15.0, 20.0, 25.0, 32.0, 40.0, 50.0, 65.0, 75.0,
    80.0, 90.0, 100.0, 110.0, 125.0, 150.0, 160.0,
    200.0, 225.0, 250.0, 300.0,
)

DUCT_SKIP_LAYER_KEYWORDS = (
    "grid", "axis", "truc", "dim", "kich thuoc", "text", "chu", "note",
    "ghi chu", "title", "khung", "border", "viewport", "defpoints",
    "hatch", "arch", "wall", "tuong", "door", "cua", "window", "column",
    "cot", "beam", "dam", "slab", "san", "stair", "cau thang", "furniture",
    "noi that", "toilet", "wc", "xref", "center", "hidden", "net khuat",
)

RECT_SIZE_RE = re.compile(r"(?<!\d)(\d{2,4})\s*[xX\u00d7\*]\s*(\d{2,4})(?!\d)")
ROUND_SIZE_RE = re.compile(
    r"(?:[\u00d8\u00f8\u03a6\u03c6]|(?:(?<![A-Za-z])|(?<=\dx)|(?<=\dX))(?:DN|PHI)|(?<![A-Za-z0-9])D)\s*[-:=]?\s*(\d{2,4})(?!\d)",
    re.IGNORECASE,
)

STEEL_OD_TO_DN_MM = {
    21: 15.0, 27: 20.0, 34: 25.0, 42: 32.0, 48: 40.0, 49: 40.0,
    60: 50.0, 76: 65.0, 89: 80.0, 90: 80.0, 114: 100.0, 140: 125.0,
    141: 125.0, 168: 150.0, 219: 200.0, 273: 250.0, 324: 300.0,
}
KNOWN_PIPE_SIZES_MM = frozenset(
    list(int(x) for x in DEFAULT_PIPE_SIZES_MM)
    + list(STEEL_OD_TO_DN_MM.keys())
    + [140, 160, 200, 250, 300, 350, 400]
)
_NON_PIPE_TEXT_WORDS = (
    "flex", "ong gio", "duct", "sad", "rad", "ead", "sed", "fad", "pad",
    "cua", "door", "dam", "beam", "cot", "column",
)
_NON_PIPE_NOTE_LAYERS = (
    "arch", "wall", "tuong", "door", "cua", "window", "column", "cot",
    "beam", "dam", "slab", "san", "stair", "furniture", "grid", "axis",
    "truc", "duct", "gio",
)


# Pipe-from-CAD presets per Automation button. Keywords are matched on the
# accent-stripped lowercase name; they only pre-select, the user can change all.
PIPE_DISCIPLINES = {
    "hvac_piping": {
        "label": u"HVAC Piping",
        "layer_keywords": ("chw", "chilled", "chiller", "condens", "ngung", "refrig", "gas lanh", "hvac"),
        "system_keywords": ("chw", "chilled", "chiller", "hydronic", "condens"),
        "pipe_type_keywords": ("steel", "thep", "standard"),
        "dia_mm": 50.0,
    },
    "pccc": {
        "label": u"PCCC",
        "layer_keywords": (
            "pccc", "fire", "sprink", "chua chay", "hydrant",
            "fp-", "fp_", "f-p", "sp-", "sp_", "cc-", "cc_",
            "vach tuong", "hong nuoc", "drencher", "foam", "standpipe",
        ),
        "exclude_layer_keywords": (
            "bao chay", "alarm", "fa-", "fa_", "detector", "extinguisher",
            "binh chua chay", "exit", "den su co", "chieu sang", "loa",
            "speaker", "tu bao chay", "head", "dau phun", "symbol", "ky hieu",
        ),
        "system_keywords": (
            "fire", "sprink", "pccc", "chua chay", "hydrant",
            "vach tuong", "drencher", "standpipe", "fp", "wet", "dry",
        ),
        "pipe_type_keywords": ("pccc", "fire", "kem", "galv", "bs1387", "sch40", "steel", "thep", "standard"),
        "dia_mm": 50.0,
        "bridge_valves": False,
    },
    "pl_supply": {
        "label": u"PL Supply",
        "layer_keywords": ("cap nuoc", "nuoc cap", "supply", "domestic", "p-cw", "p-hw", "p-dw"),
        "system_keywords": ("domestic", "cap", "supply", "water"),
        "pipe_type_keywords": ("ppr", "hdpe", "standard"),
        "dia_mm": 25.0,
    },
    "pl_sanitary": {
        "label": u"PL Sanitary",
        "layer_keywords": ("thoat", "sanitary", "drain", "waste", "soil", "vent", "thong hoi", "nuoc mua", "storm"),
        "system_keywords": ("sanitary", "thoat", "drain", "waste", "vent"),
        "pipe_type_keywords": ("upvc", "pvc", "standard"),
        "dia_mm": 100.0,
        "slope_pct": 1.0,   # confirmed by Khang 2026-11-24
        "wye": True,
    },
}

PIPE_SYSTEM_HINTS = {
    "pccc": (
        (("hydrant", "vach tuong", "hong nuoc", "standpipe", "hy", "fh", "vt"),
         ("hydrant", "vach tuong", "hong nuoc", "standpipe", "fire", "chua chay")),
        (("drencher", "man nuoc", "curtain", "dr"),
         ("drencher", "man nuoc", "curtain", "sprink", "fire")),
        (("foam", "bot"), ("foam", "bot", "fire")),
        (("drain", "test", "xa"), ("drain", "xa", "test")),
        (("sprink", "sp", "spr", "wet", "dry", "fire", "pccc", "fp"),
         ("sprink", "wet", "fire", "pccc", "chua chay")),
    ),
}


def match_layer_keywords(layer_name, keywords):
    """True when the accent-stripped layer name contains any keyword."""
    norm = mep_tools_core.strip_vi_accents(layer_name or "")
    return bool(norm) and any(kw in norm for kw in keywords or ())


def match_discipline_layer(layer_name, preset):
    """True when layer_name matches a discipline preset and is not an annotation/device layer."""
    if not preset:
        return False
    excl = preset.get("exclude_layer_keywords")
    if excl and match_layer_keywords(layer_name, excl):
        return False
    if not match_layer_keywords(layer_name, preset.get("layer_keywords")):
        return False
    # Strip matched multi-word discipline phrases (e.g. 'vach tuong') before checking generic skip words ('tuong').
    norm = mep_tools_core.strip_vi_accents(layer_name or "")
    for kw in preset.get("layer_keywords") or ():
        if " " in kw:
            norm = norm.replace(kw, " ")
    return not is_ignored_cad_layer(norm)


def guess_pipe_system_name(layer_name, system_names, discipline=None):
    """Pick the Revit PipingSystemType name that best matches a CAD layer for a discipline."""
    hints = PIPE_SYSTEM_HINTS.get(discipline)
    if not hints or not system_names:
        return None
    s = mep_tools_core.strip_vi_accents(layer_name)
    if not s:
        return None
    tokens = set(t for t in re.split(r"[^a-z0-9]+", s) if t)
    names = [(n, mep_tools_core.strip_vi_accents(n)) for n in system_names]
    for layer_keys, name_keys in hints:
        if not any(k in tokens or (len(k) > 3 and k in s) for k in layer_keys):
            continue
        for nk in name_keys:
            for n, low in names:
                if nk in low:
                    return n
    return None


def is_ignored_cad_layer(layer_name):
    """Return True if layer_name is an architectural/annotation layer to skip for duct detection."""
    norm = mep_tools_core.strip_vi_accents(layer_name or "")
    if not norm:
        return True
    for kw in DUCT_SKIP_LAYER_KEYWORDS:
        if kw in norm:
            return True
    return False


def guess_duct_system_kind(layer_name, text_hint=""):
    """Classify CAD layer or text hint into 'supply', 'return', or 'exhaust'."""
    s = mep_tools_core.strip_vi_accents((layer_name or "") + " " + (text_hint or ""))
    if any(k in s for k in ("exhaust", "ea", "ead", "hut", "thai", "khoi", "smoke", "toilet")):
        return "exhaust"
    if any(k in s for k in ("return", "ra", "rad", "hoi")):
        return "return"
    if any(k in s for k in ("fresh", "oa", "oad", "pa", "pad", "tuoi", "cap", "supply", "sa", "sad")):
        return "supply"
    return "supply"


def parse_duct_size_text(raw_text):
    """Parse CAD text for rectangular (W, H) or round (D) duct dimensions in mm.

    Returns dict:
      - {'shape': 'round', 'd_mm': float, 'w_mm': float, 'h_mm': float}
      - {'shape': 'rect', 'w_mm': float, 'h_mm': float, 'd_mm': 0.0}
      - None if no valid size is found (50 <= dim <= 4000).
    """
    if not raw_text:
        return None
    try:
        txt = unicode(raw_text)
    except NameError:
        txt = str(raw_text)

    m_rect = RECT_SIZE_RE.search(txt)
    if m_rect:
        a = float(m_rect.group(1))
        b = float(m_rect.group(2))
        if 50.0 <= a <= 5000.0 and 50.0 <= b <= 5000.0:
            return {"shape": "rect", "w_mm": a, "h_mm": b, "d_mm": 0.0}

    m_round = ROUND_SIZE_RE.search(txt)
    if m_round:
        d_val = float(m_round.group(1))
        if 50.0 <= d_val <= 4000.0:
            return {"shape": "round", "d_mm": d_val, "w_mm": d_val, "h_mm": d_val}

    return None


def parse_pipe_size_text(raw_text, strict_text=False):
    """Parse nominal pipe diameter in mm from text or layer name (e.g. 'DN50', 'Ø32', 'D110')."""
    if not raw_text:
        return None
    try:
        txt = unicode(raw_text)
    except NameError:
        txt = str(raw_text)
    if strict_text:
        if RECT_SIZE_RE.search(txt):
            return None
        if classify_size_text(txt) != "duct":
            return None
        norm = mep_tools_core.strip_vi_accents(txt)
        tokens = set(t for t in re.split(r"[^a-z0-9]+", norm) if t)
        for kw in _NON_PIPE_TEXT_WORDS:
            if (len(kw) <= 3 and kw in tokens) or (len(kw) > 3 and kw in norm):
                return None
    m = ROUND_SIZE_RE.search(txt)
    if m:
        val = float(m.group(1))
        if 15.0 <= val <= 2000.0:
            if strict_text:
                prefix = txt[m.start():m.start(1)].strip().upper()
                if prefix.startswith("D") and not prefix.startswith("DN"):
                    if int(round(val)) not in KNOWN_PIPE_SIZES_MM:
                        return None
            return val
    return None


def normalize_pipe_diameter_mm(dia_mm, nominal_sizes=None, map_steel_od=False, outer_map=None):
    """Snap/map a parsed pipe diameter (mm) via PipeType outer_map, steel OD table, or nominal sizes."""
    val = float(dia_mm)
    key = int(round(val))

    def _match_outer_map():
        if not outer_map:
            return None
        tol = max(1.5, 0.04 * val)
        best = None
        for nom, od in outer_map.items():
            if not od or od <= 0.0:
                continue
            d = abs(float(od) - val)
            if d <= tol and (best is None or d < best[0]):
                best = (d, float(nom))
        return best[1] if best else None

    if not nominal_sizes:
        od_hit = _match_outer_map()
        if od_hit is not None:
            return od_hit
        if map_steel_od and key in STEEL_OD_TO_DN_MM:
            return STEEL_OD_TO_DN_MM[key]
        return val
    sizes = sorted(float(s) for s in nominal_sizes if s and s > 0.0)
    if not sizes:
        return val
    nearest = min(sizes, key=lambda s: abs(s - val))
    if abs(nearest - val) <= 0.5:
        return nearest
    od_hit = _match_outer_map()
    if od_hit is not None:
        m_near = min(sizes, key=lambda s: abs(s - od_hit))
        if abs(m_near - od_hit) <= 0.5:
            return m_near
        return od_hit
    if map_steel_od and key in STEEL_OD_TO_DN_MM:
        mapped = STEEL_OD_TO_DN_MM[key]
        m_near = min(sizes, key=lambda s: abs(s - mapped))
        if abs(m_near - mapped) <= 0.5:
            return m_near
    if abs(nearest - val) <= max(3.0, 0.08 * val):
        return nearest
    return val


# ---------------------------------------------------------------------------
# Duct size labels: what a label names, where it sits, what its leader points at
# ---------------------------------------------------------------------------

# Codes ending in D name a duct (SED = smoke exhaust duct); G names a grille (SEG). Dampers are
# checked first because their codes end in D too (MFD, PRD).
DAMPER_TEXT_CODES = ("MFD", "FD", "FSD", "SD", "MD", "MVD", "VCD", "OBD", "PRD", "NRD", "BDD", "DAMPER", "VAN")
TERMINAL_TEXT_CODES = ("SAG", "RAG", "EAG", "FAG", "OAG", "SEG", "PAG", "KEG", "TEG", "SAL", "FAL", "EAL",
                       "GRILLE", "GRILL", "DIFFUSER", "LOUVER", "LOUVRE", "REGISTER", "NOS", "LXW")
TERMINAL_TEXT_PHRASES = ("mieng gio", "cua gio", "cua lay gio", "cua lay bu gio", "louver")


_MTEXT_CODE_RE = re.compile(r"\\[AaCcFfHhQqTtWwp][^;\\]*;")


def clean_cad_text(raw_text):
    """Plain text of a DWG TEXT/MTEXT value: formatting codes removed, \\P as a new line,
    %%c as Ø (round duct labels are often typed "%%c250")."""
    s = raw_text or u""
    s = s.replace("\\P", "\n").replace("\\~", " ")
    s = _MTEXT_CODE_RE.sub("", s)
    s = re.sub(r"\\[LlOoKk]", "", s).replace("{", "").replace("}", "")
    for code, ch in (("%%c", u"Ø"), ("%%C", u"Ø"), ("%%d", u"°"), ("%%D", u"°"),
                     ("%%p", u"±"), ("%%P", u"±")):
        s = s.replace(code, ch)
    return s


RISER_TEXT_RE = re.compile(r"(?<![a-z])t\s*/\s*a(?![a-z])")


def classify_size_text(raw_text):
    """'riser', 'damper', 'terminal' (grille, diffuser, louver) or 'duct' for a CAD label.

    "-T/A" marks a riser through the floor (Khang 2026-11-26); risers are recognised and skipped
    for now. A label without a known code ("1500x400, EI30") counts as a duct label.
    """
    norm = mep_tools_core.strip_vi_accents(raw_text or "")
    if RISER_TEXT_RE.search(norm):
        return "riser"
    if any(p in norm for p in TERMINAL_TEXT_PHRASES):
        return "terminal"
    tokens = set()
    for tok in re.split(r"[^a-z0-9]+", norm):
        tok = re.sub(r"^\d+x(?=[a-z])", "", tok)  # "3xMFD" -> "mfd"
        if tok:
            tokens.add(tok.upper())
    if tokens & set(DAMPER_TEXT_CODES):
        return "damper"
    if tokens & set(TERMINAL_TEXT_CODES):
        return "terminal"
    return "duct"


_H_OFFSET = {"Left": 0.5, "Center": 0.0, "Middle": 0.0, "Right": -0.5}


def text_label_frame(info):
    """Centre, reading direction and half length of a CAD text, in its own drawing coordinates.

    `info`: 'kind' ('TEXT' or 'MTEXT'), 'text', 'insert' (x, y), 'height', 'rotation' (rad).
    TEXT adds 'align' (x, y), 'halign', 'valign'; MTEXT adds 'dir' (x-axis vector, may be zero),
    'attach' (e.g. 'TopLeft') and 'width' (box width, 0 if unknown). The insertion point of a
    long label can sit a metre from its middle, so labels are matched by this centre instead.
    Returns ((cx, cy), (ux, uy), half_len).
    """
    h = float(info.get("height") or 0.0)
    rot = float(info.get("rotation") or 0.0)
    ux, uy = math.cos(rot), math.sin(rot)
    d = info.get("dir")
    if d and math.hypot(d[0], d[1]) > 1e-9:
        n = math.hypot(d[0], d[1])
        ux, uy = d[0] / n, d[1] / n
    lines = [ln for ln in re.split(r"[\r\n]+", info.get("text") or "") if ln.strip()] or [""]
    width = 0.75 * h * max(len(ln.strip()) for ln in lines)  # typical CAD font width
    ax, ay = info["insert"][0], info["insert"][1]

    if info.get("kind") == "MTEXT":
        box_w = float(info.get("width") or 0.0)
        if box_w > 0.0:
            width = min(width, box_w)
        total_h = h * (1.0 + 1.67 * (len(lines) - 1))
        attach = info.get("attach") or "TopLeft"
        ox = width * next((v for k, v in _H_OFFSET.items() if attach.endswith(k)), 0.5)
        oy = total_h * (-0.5 if attach.startswith("Top") else (0.5 if attach.startswith("Bottom") else 0.0))
    else:
        halign = info.get("halign") or "Left"
        valign = info.get("valign") or "Baseline"
        al = info.get("align") or info["insert"]
        if halign in ("Aligned", "Fit"):
            bx, by = al[0] - ax, al[1] - ay
            n = math.hypot(bx, by)
            if n > 1e-9:
                ux, uy, width = bx / n, by / n, n
            ox, oy = 0.5 * width, 0.5 * h
        else:
            if not (halign == "Left" and valign == "Baseline"):
                ax, ay = al[0], al[1]
            ox = width * _H_OFFSET.get(halign, 0.5)
            if halign == "Middle" or valign == "Middle":
                oy = 0.0
            elif valign == "Top":
                oy = -0.5 * h
            else:
                oy = 0.5 * h
    vx, vy = -uy, ux
    return (ax + ux * ox + vx * oy, ay + uy * ox + vy * oy), (ux, uy), 0.5 * width


def attach_leaders_to_texts(texts, leaders, tol_mm=600.0):
    """Set t['leader_pt'] on each text a leader starts from: the leader's arrow (first vertex).

    A leader names its text by handle ('assoc') when the drawing kept the link; otherwise the
    leader's last vertex must reach the text within `tol_mm` plus half the text length.
    `texts` carry 'pt' (centre), optional 'handle' and 'half_len' (ft). Returns the count attached.
    """
    tol = mm_to_feet(tol_mm)
    by_handle = {}
    for t in texts or ():
        if t.get("handle") is not None:
            by_handle.setdefault(t["handle"], []).append(t)
    count = 0
    for ld in leaders or ():
        pts = ld.get("pts") or ()
        if len(pts) < 2:
            continue
        tail = pts[-1]
        linked = by_handle.get(ld.get("assoc")) if ld.get("assoc") is not None else None
        best, best_d = None, None
        for t in linked or texts or ():
            d = dist_2d(tail, t["pt"])
            if not linked and d > tol + (t.get("half_len") or 0.0):
                continue
            if best_d is None or d < best_d:
                best, best_d = t, d
        if best is not None:
            best["leader_pt"] = (pts[0][0], pts[0][1], 0.0)
            count += 1
    return count


def dist_2d(p1, p2):
    dx = p1[0] - p2[0]
    dy = p1[1] - p2[1]
    return math.sqrt(dx * dx + dy * dy)


def dist_point_to_seg_2d(pt, a, b):
    """Return 2D distance from pt to bounded segment a-b."""
    vx = b[0] - a[0]
    vy = b[1] - a[1]
    l2 = vx * vx + vy * vy
    if l2 < 1e-12:
        return dist_2d(pt, a)
    t = ((pt[0] - a[0]) * vx + (pt[1] - a[1]) * vy) / l2
    if t < 0.0:
        t = 0.0
    elif t > 1.0:
        t = 1.0
    proj = (a[0] + t * vx, a[1] + t * vy)
    return dist_2d(pt, proj)


def segment_in_crop_2d(a, b, crop_box):
    """Return True if segment a-b touches crop_box (min_x, min_y, max_x, max_y) in plan.

    A segment crossing the box with both ends outside counts too (Liang-Barsky clip test).
    """
    if not crop_box:
        return True
    min_x, min_y, max_x, max_y = crop_box
    dx = b[0] - a[0]
    dy = b[1] - a[1]
    t0, t1 = 0.0, 1.0
    for p, q in ((-dx, a[0] - min_x), (dx, max_x - a[0]), (-dy, a[1] - min_y), (dy, max_y - a[1])):
        if abs(p) < 1e-12:
            if q < 0.0:
                return False
            continue
        t = q / p
        if p < 0.0:
            if t > t1:
                return False
            t0 = max(t0, t)
        else:
            if t < t0:
                return False
            t1 = min(t1, t)
    return t0 <= t1


def polyline_in_crop_2d(pts, crop_box):
    """True if any edge of the polyline `pts` touches crop_box (see segment_in_crop_2d)."""
    if not crop_box:
        return True
    pts = list(pts or ())
    if len(pts) == 1:
        return segment_in_crop_2d(pts[0], pts[0], crop_box)
    return any(segment_in_crop_2d(pts[k], pts[k + 1], crop_box) for k in range(len(pts) - 1))


def crop_scan(scan, crop_box):
    """The part of a whole-drawing scan inside crop_box, same as scanning with that crop_box.

    Lets the dialog scan the CAD once and cut any picked area out of it. `scan` is not changed.
    """
    if not crop_box:
        return scan
    segments = [s for s in scan["segments"] if segment_in_crop_2d(s["a"], s["b"], crop_box)]
    min_x, min_y, max_x, max_y = crop_box
    texts = [t for t in scan["texts"]
             if any(min_x <= p[0] <= max_x and min_y <= p[1] <= max_y
                    for p in (t["pt"], t.get("leader_pt") or t["pt"]))]
    return {
        "segments": segments,
        "polylines": [p for p in scan["polylines"] if polyline_in_crop_2d(p["points"], crop_box)],
        "texts": texts,
        "by_layer": summarize_segments_by_layer(segments),
    }


def summarize_segments_by_layer(segments):
    """Group CAD segments by layer and compute count and total length in mm.

    Each item in `segments` is dict: {'layer': str, 'a': (x, y, z), 'b': (x, y, z)} (coordinates in feet).
    Returns list of dicts sorted by total_mm descending:
      [{'layer': str, 'count': int, 'total_mm': float}, ...]
    """
    by_layer = {}
    for seg in segments or ():
        layer = seg.get("layer") or "0"
        length_mm = feet_to_mm(dist_2d(seg["a"], seg["b"]))
        if length_mm < 1.0:
            continue
        info = by_layer.get(layer)
        if info is None:
            info = {"layer": layer, "count": 0, "total_mm": 0.0}
            by_layer[layer] = info
        info["count"] += 1
        info["total_mm"] += length_mm

    res = list(by_layer.values())
    res.sort(key=lambda item: (-item["total_mm"], item["layer"]))
    return res


def simplify_chain_2d(pts, tol_ft):
    """Remove intermediate collinear vertices whose perpendicular deviation is <= tol_ft."""
    if not pts or len(pts) <= 2:
        return list(pts or ())
    out = [pts[0]]
    i = 0
    n = len(pts)
    while i < n - 1:
        end_idx = i + 1
        for j in range(i + 2, n):
            a = pts[i]
            b = pts[j]
            ab_len = dist_2d(a, b)
            if ab_len < 1e-6:
                continue
            ux = (b[0] - a[0]) / ab_len
            uy = (b[1] - a[1]) / ab_len
            collinear = True
            for k in range(i + 1, j):
                pk = pts[k]
                wx = pk[0] - a[0]
                wy = pk[1] - a[1]
                proj = wx * ux + wy * uy
                if proj < -tol_ft or proj > ab_len + tol_ft:
                    collinear = False
                    break
                perp = abs(wx * uy - wy * ux)
                if perp > tol_ft:
                    collinear = False
                    break
            if collinear:
                end_idx = j
            else:
                break
        out.append(pts[end_idx])
        i = end_idx
    return out


def split_segments_at_t_junctions(segments, tol_ft):
    """Split each segment where another segment's endpoint in the same system touches its interior (within tol_ft).

    A branch drawn onto the middle of a continuous main line then shares a node with it,
    so the chain walk sees a degree-3 junction (Tee) instead of two unrelated lines.
    Pure crossings (no endpoint on the other line) and different systems are left untouched.
    """
    segs = list(segments or ())
    cell = max(tol_ft * 4.0, 2.0)
    grid = {}
    for seg in segs:
        sys_id = seg.get("sys_id")
        for p in (seg["a"], seg["b"]):
            key = (sys_id, int(math.floor(p[0] / cell)), int(math.floor(p[1] / cell)))
            grid.setdefault(key, []).append(p)

    out = []
    for seg in segs:
        sys_id = seg.get("sys_id")
        a, b = seg["a"], seg["b"]
        vx = b[0] - a[0]
        vy = b[1] - a[1]
        seg_len = math.sqrt(vx * vx + vy * vy)
        if seg_len <= 2.0 * tol_ft:
            out.append(seg)
            continue
        ux, uy = vx / seg_len, vy / seg_len
        gx0 = int(math.floor((min(a[0], b[0]) - tol_ft) / cell))
        gx1 = int(math.floor((max(a[0], b[0]) + tol_ft) / cell))
        gy0 = int(math.floor((min(a[1], b[1]) - tol_ft) / cell))
        gy1 = int(math.floor((max(a[1], b[1]) + tol_ft) / cell))
        stations = []
        for gx in range(gx0, gx1 + 1):
            for gy in range(gy0, gy1 + 1):
                for p in grid.get((sys_id, gx, gy), ()):
                    wx = p[0] - a[0]
                    wy = p[1] - a[1]
                    s = wx * ux + wy * uy
                    if s <= tol_ft or s >= seg_len - tol_ft:
                        continue
                    if abs(wx * uy - wy * ux) <= tol_ft:
                        stations.append(s)
        if not stations:
            out.append(seg)
            continue
        stations.sort()
        cuts = [0.0]
        for s in stations:
            if s - cuts[-1] > tol_ft:
                cuts.append(s)
        cuts.append(seg_len)
        z0 = a[2] if len(a) > 2 else 0.0
        z1 = b[2] if len(b) > 2 else 0.0
        pts = [
            (a[0] + ux * s, a[1] + uy * s, z0 + (z1 - z0) * (s / seg_len))
            for s in cuts
        ]
        pts[0] = a
        pts[-1] = b
        for k in range(len(pts) - 1):
            piece = dict(seg)
            piece["a"] = pts[k]
            piece["b"] = pts[k + 1]
            out.append(piece)
    return out


def build_chains(segments, knit_mm=5.0, min_run_mm=50.0, split_t_junctions=False):
    """Weld segment endpoints within knit_mm and walk continuous chains per layer.

    `segments`: list of {'layer': str, 'a': (x,y,z), 'b': (x,y,z)} in feet.
    `split_t_junctions`: first split lines where another line ends on their interior.
    Returns list of {'layer': str, 'points': [(x,y,z), ...], 'length_mm': float}.
    """
    tol_ft = max(mm_to_feet(knit_mm), mm_to_feet(0.5))
    min_run_ft = mm_to_feet(max(min_run_mm, 1.0))
    if split_t_junctions:
        segments = split_segments_at_t_junctions(segments, tol_ft)

    nodes = []
    grid = {}

    def _node_of(pt, sys_id):
        gx = int(math.floor(pt[0] / tol_ft))
        gy = int(math.floor(pt[1] / tol_ft))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                cell = grid.get((sys_id, gx + dx, gy + dy))
                if not cell:
                    continue
                for idx in cell:
                    if dist_2d(nodes[idx], pt) <= tol_ft:
                        return idx
        new_idx = len(nodes)
        nodes.append(pt)
        grid.setdefault((sys_id, gx, gy), []).append(new_idx)
        return new_idx

    edges = []
    touch = {}
    seen_edges = set()
    for seg in segments or ():
        layer = seg.get("layer") or "0"
        sys_id = seg.get("sys_id")
        n1 = _node_of(seg["a"], sys_id)
        n2 = _node_of(seg["b"], sys_id)
        if n1 == n2:
            continue
        ekey = (sys_id, min(n1, n2), max(n1, n2))
        if ekey in seen_edges:
            continue
        seen_edges.add(ekey)
        eid = len(edges)
        edges.append({"u": n1, "v": n2, "layer": layer, "sys_id": sys_id})
        touch.setdefault(n1, []).append(eid)
        touch.setdefault(n2, []).append(eid)

    used = [False] * len(edges)
    chains = []

    def _walk(start_node, first_eid):
        used[first_eid] = True
        e0 = edges[first_eid]
        layer = e0["layer"]
        sys_id = e0["sys_id"]
        nxt = e0["v"] if e0["u"] == start_node else e0["u"]
        pts = [nodes[start_node], nodes[nxt]]
        cur = nxt
        while True:
            adj = touch.get(cur, ())
            if len(adj) != 2:
                break
            cand = -1
            for eid in adj:
                if not used[eid] and edges[eid]["layer"] == layer and edges[eid]["sys_id"] == sys_id:
                    cand = eid
                    break
            if cand < 0:
                break
            used[cand] = True
            ec = edges[cand]
            cur = ec["v"] if ec["u"] == cur else ec["u"]
            pts.append(nodes[cur])
        return layer, sys_id, pts

    # Pass 1: start from endpoints or junctions (degree != 2)
    for nid, adj in sorted(touch.items()):
        if len(adj) == 2:
            continue
        for eid in adj:
            if used[eid]:
                continue
            layer, sys_id, pts = _walk(nid, eid)
            simp = simplify_chain_2d(pts, tol_ft)
            total_ft = sum(dist_2d(simp[k], simp[k + 1]) for k in range(len(simp) - 1))
            if total_ft >= min_run_ft:
                chains.append({
                    "layer": layer,
                    "sys_id": sys_id,
                    "points": simp,
                    "length_mm": feet_to_mm(total_ft),
                })

    # Pass 2: remaining closed loops (degree == 2)
    for eid in range(len(edges)):
        if used[eid]:
            continue
        layer, sys_id, pts = _walk(edges[eid]["u"], eid)
        simp = simplify_chain_2d(pts, tol_ft)
        total_ft = sum(dist_2d(simp[k], simp[k + 1]) for k in range(len(simp) - 1))
        if total_ft >= min_run_ft:
            chains.append({
                "layer": layer,
                "sys_id": sys_id,
                "points": simp,
                "length_mm": feet_to_mm(total_ft),
            })

    return chains


def cluster_pipe_knots(endpoints, knit_mm=5.0):
    """Cluster pipe segment endpoints within knit_mm into knots (isolated per group_key/sys_id).

    `endpoints`: list of dicts {'pipe_idx': int, 'pt': (x,y,z), 'out_dir': (dx,dy,dz)}
      where `out_dir` points from the opposite end of the pipe toward `pt`.
    Returns list of knot clusters (each a list of endpoint dicts with len >= 2).
    """
    tol_ft = max(mm_to_feet(knit_mm), mm_to_feet(1.0)) * 1.5

    def _group_key(ep):
        if "group_key" in ep:
            return ep["group_key"]
        return ep.get("sys_id")

    used = [False] * len(endpoints)
    knots = []
    for i, ep in enumerate(endpoints):
        if used[i]:
            continue
        used[i] = True
        gkey = _group_key(ep)
        group = [ep]
        group_pipes = set([ep["pipe_idx"]])
        # Closest first; a member must lie within tol of EVERY member already in the knot, so
        # A-B-C chains (A far from C) no longer merge two nearby joints into one bogus tee.
        cands = []
        for j in range(len(endpoints)):
            if used[j]:
                continue
            ej = endpoints[j]
            if _group_key(ej) != gkey:
                continue
            d = mep_tools_core.vec_dist(ep["pt"], ej["pt"])
            if d <= tol_ft:
                cands.append((d, j))
        for _, j in sorted(cands):
            ej = endpoints[j]
            if ej["pipe_idx"] in group_pipes:
                continue
            if all(mep_tools_core.vec_dist(g["pt"], ej["pt"]) <= tol_ft for g in group):
                used[j] = True
                group_pipes.add(ej["pipe_idx"])
                group.append(ej)
        if len(group) >= 2:
            knots.append(group)
    return knots


def classify_pipe_knot(group):
    """Classify a knot of 2, 3, or 4 pipe endpoints into fitting type and ordered pair/triplet.

    Returns:
      - ('union', (ep0, ep1)) if 2 collinear endpoints (|180 - angle| <= 2 deg)
      - ('elbow', (ep0, ep1)) if 2 non-collinear endpoints (angle > 5 deg)
      - ('tee', (main1, main2, branch)) if 3 endpoints (main1 & main2 are opposite >= 170 deg)
      - ('cross', (main1, main2, branch1, branch2)) if 4 endpoints; both pairs opposite >= 170 deg,
        larger-diameter pair ordered first as main
      - (None, ()) otherwise
    """
    count = len(group)

    def _ang(i, j):
        dot = max(-1.0, min(1.0, mep_tools_core.vec_dot(group[i]["out_dir"], group[j]["out_dir"])))
        return math.acos(dot)

    def _dia_pair(i, j):
        di = float(group[i].get("dia_mm") or 0.0)
        dj = float(group[j].get("dia_mm") or 0.0)
        return (max(di, dj), min(di, dj))

    if count == 2:
        d0 = group[0]["out_dir"]
        d1 = group[1]["out_dir"]
        dot = max(-1.0, min(1.0, mep_tools_core.vec_dot(d0, d1)))
        ang_deg = math.degrees(math.acos(dot))
        if ang_deg <= 5.0:
            return None, ()
        # Both out_dirs point into the knot: opposite pipes have out_dirs pointing against each other (ang ~ 180)
        if abs(180.0 - ang_deg) <= 2.0:
            return "union", (group[0], group[1])
        return "elbow", (group[0], group[1])
    if count == 3:
        best_pair = (0, 1)
        best_ang = -1.0
        for a in range(3):
            for b in range(a + 1, 3):
                ang = _ang(a, b)
                if ang > best_ang:
                    best_ang = ang
                    best_pair = (a, b)
        if best_ang < math.radians(170.0):
            return None, ()
        c = 3 - best_pair[0] - best_pair[1]
        return "tee", (group[best_pair[0]], group[best_pair[1]], group[c])
    if count == 4:
        # Three ways to split 4 ports into 2 pairs; keep the split whose pairs are most opposite.
        best = None
        best_score = -1.0
        for (a, b), (c, d) in (((0, 1), (2, 3)), ((0, 2), (1, 3)), ((0, 3), (1, 2))):
            ang_ab = _ang(a, b)
            ang_cd = _ang(c, d)
            if min(ang_ab, ang_cd) < math.radians(170.0):
                continue
            score = ang_ab + ang_cd
            if score > best_score:
                best_score = score
                dab = _dia_pair(a, b)
                dcd = _dia_pair(c, d)
                if abs(dab[0] - dcd[0]) > 0.5:
                    ab_is_main = dab[0] > dcd[0]
                elif abs(dab[1] - dcd[1]) > 0.5:
                    ab_is_main = dab[1] > dcd[1]
                else:
                    ab_is_main = ang_ab >= ang_cd
                best = ((a, b), (c, d)) if ab_is_main else ((c, d), (a, b))
        if best is None:
            return None, ()
        (m1, m2), (b1, b2) = best
        return "cross", (group[m1], group[m2], group[b1], group[b2])
    return None, ()


def preview_pipe_network(chains, knit_mm=5.0, layer_overrides=None, default_elev_mm=0.0, default_dia_mm=0.0):
    """Compute dry-run preview statistics for pipe chains without creating Revit elements."""
    route_count = 0
    pipe_count = 0
    total_mm = 0.0
    endpoints = []
    overrides = layer_overrides or {}

    for ch in chains or ():
        pts = ch.get("points") or ()
        if len(pts) < 2:
            continue
        layer = ch.get("layer") or "0"
        ov = overrides.get(layer) or {}
        dia_mm = float(ch.get("text_dia_mm") or ov.get("dia_mm") or default_dia_mm or 0.0)
        elev_mm = ov.get("elev_mm") if ov.get("elev_mm") is not None else default_elev_mm
        z_ft = mm_to_feet(float(elev_mm or 0.0))
        route_count += 1
        for i in range(len(pts) - 1):
            a = pts[i]
            b = pts[i + 1]
            seg_ft = dist_2d(a, b)
            seg_mm = feet_to_mm(seg_ft)
            if seg_mm < 5.0:
                continue
            p_idx = pipe_count
            pipe_count += 1
            total_mm += seg_mm
            dx = (b[0] - a[0]) / seg_ft
            dy = (b[1] - a[1]) / seg_ft
            endpoints.append({
                "pipe_idx": p_idx, "layer": layer, "sys_id": ch.get("sys_id"), "dia_mm": dia_mm,
                "pt": (a[0], a[1], z_ft), "out_dir": (-dx, -dy, 0.0),
            })
            endpoints.append({
                "pipe_idx": p_idx, "layer": layer, "sys_id": ch.get("sys_id"), "dia_mm": dia_mm,
                "pt": (b[0], b[1], z_ft), "out_dir": (dx, dy, 0.0),
            })

    elbows = 0
    tees = 0
    crosses = 0
    reducers = 0
    joins = 0
    unsupported = 0
    for knot in cluster_pipe_knots(endpoints, knit_mm=knit_mm):
        kind, ordered = classify_pipe_knot(knot)
        if kind == "union":
            if abs(ordered[0]["dia_mm"] - ordered[1]["dia_mm"]) > 0.5:
                reducers += 1
            else:
                joins += 1
        elif kind == "elbow":
            elbows += 1
        elif kind == "tee":
            tees += 1
        elif kind == "cross":
            crosses += 1
        elif kind is None:
            unsupported += 1

    return {
        "unsupported": unsupported,
        "routes": route_count,
        "pipes": pipe_count,
        "total_m": total_mm / 1000.0,
        "elbows": elbows,
        "tees": tees,
        "crosses": crosses,
        "reducers": reducers,
        "joins": joins,
    }


def polyline_loops(poly, tol_mm=1.0):
    """Closed outlines of one CAD polyline, each a list of corners (first not repeated).

    Revit reads some DWG polylines on 2F-AC-202 as several outlines in one point list: the same
    rectangle twice, a rectangle then the same one backwards, or a duct rectangle and its
    transition trapezoid joined at a corner. A walk cuts out a loop each time it returns to a
    corner it passed; identical loops count once. A polyline closed only by its flag (or by
    end points within 15 mm) is one loop.
    """
    tol = mm_to_feet(tol_mm)
    pts = []
    for p in poly.get("points") or ():
        if not pts or dist_2d(pts[-1], p) > tol:
            pts.append(p)
    loops, path = [], []
    for p in pts:
        hit = None
        for i, q in enumerate(path):
            if dist_2d(q, p) <= tol:
                hit = i
                break
        if hit is not None and len(path) - hit >= 3:
            loops.append(path[hit:])
            path = path[:hit + 1]
        else:
            path.append(p)
    if len(path) >= 3:
        if dist_2d(path[0], path[-1]) <= mm_to_feet(15.0):
            path = path[:-1]
            if len(path) >= 3:
                loops.append(path)
        elif poly.get("closed", False):
            loops.append(path)
    out, seen = [], set()
    for lp in loops:
        key = tuple(sorted((int(round(feet_to_mm(q[0]))), int(round(feet_to_mm(q[1])))) for q in lp))
        if key not in seen:
            seen.add(key)
            out.append(lp)
    return out


def transition_edges(polylines):
    """Edges of closed trapezoids (transitions drawn as one outline): [(p, q)].

    Exactly one pair of opposite sides is parallel; parallelograms (offsets) are left out."""
    edges = []
    for pts in (lp for poly in polylines or () for lp in polyline_loops(poly)):
        if len(pts) != 4:
            continue
        quad = [(pts[k], pts[(k + 1) % 4]) for k in range(4)]
        dirs = []
        for p, q in quad:
            length = dist_2d(p, q)
            if length < 1e-9:
                break
            dirs.append(((q[0] - p[0]) / length, (q[1] - p[1]) / length))
        if len(dirs) != 4:
            continue
        parallel = [abs(dirs[k][0] * dirs[k + 2][0] + dirs[k][1] * dirs[k + 2][1]) > 0.996 for k in (0, 1)]
        if parallel[0] != parallel[1]:
            edges += quad
    return edges


def outline_edges(runs):
    """Edges of the drawn outlines of `runs` (rectangles read as ducts or symbol boxes): [(p, q)]."""
    edges = []
    for r in runs or ():
        c = run_outline(r)
        edges += [(c[k], c[(k + 1) % 4]) for k in range(4)]
    return edges


_EDGE_CELL_FT = 6.0


def _edge_grid(edges):
    """Bucket edges by the grid cells their bounding box covers (cells of _EDGE_CELL_FT)."""
    grid = {}
    for e in edges or ():
        (x0, x1), (y0, y1) = sorted((e[0][0], e[1][0])), sorted((e[0][1], e[1][1]))
        x0, y0, x1, y1 = x0 - 0.05, y0 - 0.05, x1 + 0.05, y1 + 0.05  # a point just off a cell edge
        for i in range(int(math.floor(x0 / _EDGE_CELL_FT)), int(math.floor(x1 / _EDGE_CELL_FT)) + 1):
            for j in range(int(math.floor(y0 / _EDGE_CELL_FT)), int(math.floor(y1 / _EDGE_CELL_FT)) + 1):
                grid.setdefault((i, j), []).append(e)
    return grid


def _on_edge(seg, edges, tol):
    """True when the whole segment lies on one of `edges` (within `tol`).

    `edges` is a list of (p, q) or an `_edge_grid` dict."""
    if isinstance(edges, dict):
        a = seg["a"]
        edges = edges.get((int(math.floor(a[0] / _EDGE_CELL_FT)), int(math.floor(a[1] / _EDGE_CELL_FT))), ())
    for p, q in edges:
        length = dist_2d(p, q)
        if length < 1e-9:
            continue
        ux, uy = (q[0] - p[0]) / length, (q[1] - p[1]) / length
        ok = True
        for s in (seg["a"], seg["b"]):
            vx, vy = s[0] - p[0], s[1] - p[1]
            t = vx * ux + vy * uy
            if abs(vx * -uy + vy * ux) > tol or t < -tol or t > length + tol:
                ok = False
                break
        if ok:
            return True
    return False


def extract_rect_runs_from_polylines(polylines, min_w_mm=80.0, max_w_mm=2500.0, min_len_mm=300.0):
    """Detect closed rectangular 4-corner polylines representing duct segments.

    `polylines`: list of {'layer': str, 'points': [(x,y,z), ...], 'closed': bool} in feet.
    Returns list of duct run dicts:
      {'layer': str, 'a': (x,y,0), 'b': (x,y,0), 'w_mm': float, 'h_mm': 0.0, 'd_mm': 0.0, 'source': 'rect'}
    """
    runs = []
    for poly, pts in ((poly, lp) for poly in polylines or () for lp in polyline_loops(poly)):
        if len(pts) != 4:
            continue

        v01 = (pts[1][0] - pts[0][0], pts[1][1] - pts[0][1])
        v12 = (pts[2][0] - pts[1][0], pts[2][1] - pts[1][1])
        v23 = (pts[3][0] - pts[2][0], pts[3][1] - pts[2][1])
        v30 = (pts[0][0] - pts[3][0], pts[0][1] - pts[3][1])

        l01 = math.hypot(*v01)
        l12 = math.hypot(*v12)
        l23 = math.hypot(*v23)
        l30 = math.hypot(*v30)
        if min(l01, l12, l23, l30) < mm_to_feet(50.0):
            continue

        u01 = (v01[0] / l01, v01[1] / l01)
        u12 = (v12[0] / l12, v12[1] / l12)
        u23 = (v23[0] / l23, v23[1] / l23)
        if abs(u01[0] * u12[0] + u01[1] * u12[1]) > 0.15:
            continue
        if abs(u01[0] * u23[0] + u01[1] * u23[1]) < 0.95:
            continue

        avg_01 = 0.5 * (l01 + l23)
        avg_12 = 0.5 * (l12 + l30)
        if avg_01 >= avg_12:
            len_mm = feet_to_mm(avg_01)
            w_mm = feet_to_mm(avg_12)
            a = (0.5 * (pts[0][0] + pts[3][0]), 0.5 * (pts[0][1] + pts[3][1]), 0.0)
            b = (0.5 * (pts[1][0] + pts[2][0]), 0.5 * (pts[1][1] + pts[2][1]), 0.0)
        else:
            len_mm = feet_to_mm(avg_12)
            w_mm = feet_to_mm(avg_01)
            a = (0.5 * (pts[0][0] + pts[1][0]), 0.5 * (pts[0][1] + pts[1][1]), 0.0)
            b = (0.5 * (pts[2][0] + pts[3][0]), 0.5 * (pts[2][1] + pts[3][1]), 0.0)

        if w_mm < min_w_mm or w_mm > max_w_mm or len_mm < max(min_len_mm, w_mm * 1.15):
            continue
        runs.append({
            "layer": poly.get("layer") or "0",
            "a": a,
            "b": b,
            "w_mm": round(w_mm / 5.0) * 5.0,
            "h_mm": 0.0,
            "d_mm": 0.0,
            "source": "rect",
        })
    return runs


def merge_collinear_segments(segments, gap_mm=20.0, lat_mm=5.0, ang_tol=0.003):
    """Join straight lines of one layer that lie on one line and touch or overlap.

    CAD duct sides are often drawn in pieces (polyline edges, a side redrawn over another); paired
    piece by piece they give short ducts whose ends never meet. Lines further apart than `gap_mm`
    stay apart (measured on 2F-AC-202: bridging larger gaps joins unrelated ducts). Arc chords are
    returned unchanged. Returns a new segment list.
    """
    out = [s for s in segments or () if s.get("arc")]
    groups = {}
    for s in segments or ():
        if s.get("arc"):
            continue
        a, b = s["a"], s["b"]
        if dist_2d(a, b) < 1e-9:
            continue
        ang = math.atan2(b[1] - a[1], b[0] - a[0]) % math.pi
        if ang > math.pi - ang_tol:
            ang -= math.pi
        groups.setdefault(s.get("layer") or "0", []).append((ang, s))
    gap = mm_to_feet(gap_mm)
    lat = mm_to_feet(lat_mm)
    for layer, items in groups.items():
        items.sort(key=lambda it: it[0])
        done = [False] * len(items)
        for i in range(len(items)):
            if done[i]:
                continue
            ang, s = items[i]
            ux, uy = math.cos(ang), math.sin(ang)
            off = -s["a"][0] * uy + s["a"][1] * ux
            members = [s]
            done[i] = True
            for j in range(i + 1, len(items)):
                if items[j][0] - ang > ang_tol:
                    break
                t = items[j][1]
                if not done[j] and abs(-t["a"][0] * uy + t["a"][1] * ux - off) <= lat:
                    members.append(t)
                    done[j] = True
            spans = sorted((min(p[0] * ux + p[1] * uy for p in (m["a"], m["b"])),
                            max(p[0] * ux + p[1] * uy for p in (m["a"], m["b"]))) for m in members)
            cur = list(spans[0])
            for lo, hi in spans[1:] + [(float("inf"), float("inf"))]:
                if lo <= cur[1] + gap:
                    cur[1] = max(cur[1], hi)
                    continue
                out.append({"layer": layer,
                            "a": (cur[0] * ux - off * uy, cur[0] * uy + off * ux, 0.0),
                            "b": (cur[1] * ux - off * uy, cur[1] * uy + off * ux, 0.0)})
                cur = [lo, hi]
    return out


def _run_grid(runs):
    """Bucket `runs` by the grid cells (of _EDGE_CELL_FT) their outline covers."""
    grid = {}
    for r in runs or ():
        c = run_outline(r)
        xs, ys = [p[0] for p in c], [p[1] for p in c]
        for i in range(int(math.floor(min(xs) / _EDGE_CELL_FT)), int(math.floor(max(xs) / _EDGE_CELL_FT)) + 1):
            for j in range(int(math.floor(min(ys) / _EDGE_CELL_FT)), int(math.floor(max(ys) / _EDGE_CELL_FT)) + 1):
                grid.setdefault((i, j), []).append(r)
    return grid


def _inside_run(pt, grid, inset):
    """True when `pt` lies inside the outline of a run in `grid` (`_run_grid`), `inset` from its sides."""
    for r in grid.get((int(math.floor(pt[0] / _EDGE_CELL_FT)), int(math.floor(pt[1] / _EDGE_CELL_FT))), ()):
        a, b = r["a"], r["b"]
        length = dist_2d(a, b)
        if length < 1e-9:
            continue
        ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
        vx, vy = pt[0] - a[0], pt[1] - a[1]
        t = vx * ux + vy * uy
        if inset < t < length - inset and abs(vx * -uy + vy * ux) < mm_to_feet(r.get("w_mm") or 0.0) / 2.0 - inset:
            return True
    return False


def pair_parallel_duct_runs(segments, existing_runs=None,
                            min_w_mm=80.0, max_w_mm=2500.0, min_len_mm=250.0, taken_edges=None):
    """Pair parallel 2D CAD lines on the same layer into duct centerline runs with width w_mm.

    `segments`: list of {'layer': str, 'a': (x,y,z), 'b': (x,y,z)} in feet. Arc chords
    ({'arc': True}) are skipped: the chords of an elbow's two arcs are parallel and would pair into a
    diagonal duct that does not exist.
    `taken_edges`: [(p, q)] edges of rectangles already read (`outline_edges`). A line lying on one
    is explained (a duct end, a grille box side) and pairs with nothing: the two duct ends around a
    transition would make a duct across it, a grille box side and the duct wall a strip along it.
    A line whose middle lies inside an `existing_runs` outline (a grille's diagonal drawn in the
    duct) is not a duct wall either.
    Returns list of duct run dicts:
      {'layer': str, 'a': (x,y,0), 'b': (x,y,0), 'w_mm': float, 'h_mm': 0.0, 'd_mm': 0.0, 'source': 'pair'}
    """
    existing = list(existing_runs or ())
    edge_tol = mm_to_feet(5.0)
    taken_edges = _edge_grid(taken_edges) if taken_edges else None
    inside = _run_grid(existing)
    inside_tol = mm_to_feet(20.0)
    cand = []
    for seg in segments or ():
        if seg.get("arc"):
            continue
        if taken_edges and _on_edge(seg, taken_edges, edge_tol):
            continue
        mid = ((seg["a"][0] + seg["b"][0]) / 2.0, (seg["a"][1] + seg["b"][1]) / 2.0)
        if inside and _inside_run(mid, inside, inside_tol):
            continue
        a = seg["a"]
        b = seg["b"]
        l_ft = dist_2d(a, b)
        l_mm = feet_to_mm(l_ft)
        if l_mm < min_len_mm:
            continue
        cand.append({
            "layer": seg.get("layer") or "0",
            "a": (a[0], a[1], 0.0),
            "b": (b[0], b[1], 0.0),
            "dir": ((b[0] - a[0]) / l_ft, (b[1] - a[1]) / l_ft),
            "len_mm": l_mm,
        })

    same_layer = {}
    for k, lk in enumerate(cand):
        same_layer.setdefault(lk["layer"].lower(), []).append(k)

    used = [False] * len(cand)
    runs = []
    margin = mm_to_feet(40.0)

    for i in range(len(cand)):
        if used[i]:
            continue
        li = cand[i]
        best_j = -1
        best_score = float("inf")
        best_run = None
        ux, uy = li["dir"]
        len_i = dist_2d(li["a"], li["b"])

        # Parallel lines of this layer within duct width of li: (index, signed offset, span along li).
        near = []
        for k in same_layer[li["layer"].lower()]:
            lk = cand[k]
            if k == i:
                continue
            if abs(li["dir"][0] * lk["dir"][0] + li["dir"][1] * lk["dir"][1]) < 0.996:
                continue
            vx = lk["a"][0] - li["a"][0]
            vy = lk["a"][1] - li["a"][1]
            off = vx * (-uy) + vy * ux
            if feet_to_mm(abs(off)) > max_w_mm:
                continue
            t1 = vx * ux + vy * uy
            t2 = (lk["b"][0] - li["a"][0]) * ux + (lk["b"][1] - li["a"][1]) * uy
            near.append((k, off, min(t1, t2), max(t1, t2)))

        for j, signed_perp, t_lo, t_hi in near:
            if j < i or used[j]:
                continue
            lj = cand[j]
            perp_ft = abs(signed_perp)
            w_mm = feet_to_mm(perp_ft)
            if w_mm < min_w_mm:
                continue

            lo = max(0.0, t_lo)
            hi = min(len_i, t_hi)
            ov_ft = hi - lo
            ov_mm = feet_to_mm(ov_ft)
            min_l = min(li["len_mm"], lj["len_mm"])
            if ov_mm < max(min_len_mm, min_l * 0.55):
                continue

            score = w_mm + abs(li["len_mm"] - lj["len_mm"]) * 0.25
            if score >= best_score:
                continue

            # Two sides of one duct have no other side between them along most of their overlap
            # (a symbol drawn inside a duct is shorter and does not count).
            blocked = False
            for k, off, k_lo, k_hi in near:
                if k == j or off * signed_perp <= 0.0 or not (margin < abs(off) < perp_ft - margin):
                    continue
                if min(hi, k_hi) - max(lo, k_lo) > 0.5 * ov_ft:
                    blocked = True
                    break
            if blocked:
                continue

            # Compute centerline between the overlapping projections
            p_lo_i = (li["a"][0] + ux * lo, li["a"][1] + uy * lo)
            p_hi_i = (li["a"][0] + ux * hi, li["a"][1] + uy * hi)
            # Signed normal from li to lj
            nx, ny = -uy, ux
            half_nx = nx * (0.5 * signed_perp)
            half_ny = ny * (0.5 * signed_perp)
            ca = (p_lo_i[0] + half_nx, p_lo_i[1] + half_ny, 0.0)
            cb = (p_hi_i[0] + half_nx, p_hi_i[1] + half_ny, 0.0)

            best_score = score
            best_j = j
            best_run = {
                "layer": li["layer"],
                "a": ca,
                "b": cb,
                "w_mm": round(w_mm / 5.0) * 5.0,
                "h_mm": 0.0,
                "d_mm": 0.0,
                "source": "pair",
            }

        if best_j >= 0 and best_run is not None:
            mid = (
                0.5 * (best_run["a"][0] + best_run["b"][0]),
                0.5 * (best_run["a"][1] + best_run["b"][1]),
            )
            duplicate = False
            for ex in existing + runs:
                if feet_to_mm(dist_point_to_seg_2d(mid, ex["a"], ex["b"])) < 80.0:
                    duplicate = True
                    break
            used[i] = True
            used[best_j] = True
            if not duplicate:
                runs.append(best_run)

    return runs


def assign_duct_size_texts(runs, text_notes, max_dist_mm=1500.0, leader_tol_mm=400.0, stats=None):
    """Give each duct size label to the run it names, the way a reader would.

    `runs`: duct run dicts (modified in place and returned).
    `text_notes`: {'text', 'pt' (label centre, ft), optional 'dir' (reading direction) and
    'leader_pt' (leader arrow)}.
    - Grille, louver, damper and riser labels (SEG 1300x600, PRD-1200x550, SED 1900x1550-T/A) size
      no horizontal duct and are skipped.
    - A label with a leader sizes the run under its arrow (within `leader_tol_mm` of the outline).
    - Otherwise the nearest run outline within `max_dist_mm` wins, but a run whose drawn width
      matches none of the label's sizes, or that runs across the label, loses to one that does.
    - When a chosen run's drawn width contradicts the label (outside max(50 mm, 10%)), the label
      moves to the nearest unlabelled run within `max_dist_mm` whose drawn width matches it.
    - A run keeps its best label instead of the last one read.
    `stats` (optional dict) receives counts: assigned, terminal, damper, riser, too_far, contested,
    moved_to_drawn_width.
    """
    stats = {} if stats is None else stats
    for key in ("assigned", "terminal", "damper", "riser", "too_far", "contested", "moved_to_drawn_width"):
        stats.setdefault(key, 0)
    chosen = {}
    anchors = {}  # run index -> the text's own insertion point (a leader may point elsewhere)
    for note in text_notes or ():
        parsed = parse_duct_size_text(note.get("text"))
        if not parsed:
            continue
        kind = classify_size_text(note.get("text"))
        if kind != "duct":
            stats[kind] += 1
            continue
        leader = note.get("leader_pt")
        target = leader or note["pt"]
        limit_mm = leader_tol_mm if leader else max_dist_mm
        u = None if leader else note.get("dir")
        sizes = (parsed["d_mm"],) if parsed["shape"] == "round" else (parsed["w_mm"], parsed["h_mm"])
        best = None
        for idx, r in enumerate(runs):
            drawn = r.get("w_mm") or 0.0
            gap = max(0.0, feet_to_mm(dist_point_to_seg_2d(target, r["a"], r["b"])) - 0.5 * drawn)
            if gap > limit_mm:
                continue
            score = gap
            if drawn > 0.0 and min(abs(drawn - s) for s in sizes) > max(60.0, 0.15 * drawn):
                score += 1000.0  # sized for a duct of another width
            if u is not None:
                length = dist_2d(r["a"], r["b"])
                if length > 1e-9:
                    along = abs(u[0] * (r["b"][0] - r["a"][0]) + u[1] * (r["b"][1] - r["a"][1])) / length
                    if along < 0.9:
                        score += 300.0  # labels are written along their duct
            if best is None or score < best[0]:
                best = (score, idx)
        if best is None:
            stats["too_far"] += 1
            continue
        prev = chosen.get(best[1])
        if prev is not None:
            stats["contested"] += 1
            if prev[0] <= best[0]:
                continue
        chosen[best[1]] = (best[0], parsed, note.get("text"), target)
        anchors[best[1]] = note["pt"]

    def _matches_drawn(drawn_w, sizes):
        if drawn_w <= 0.0:
            return False
        for s in sizes:
            if abs(drawn_w - s) <= max(50.0, 0.1 * drawn_w):
                return True
        return False

    for idx in sorted(chosen.keys()):
        score, parsed, text, target = chosen[idx]
        sizes = (parsed["d_mm"],) if parsed["shape"] == "round" else (parsed["w_mm"], parsed["h_mm"])
        drawn = runs[idx].get("drawn_w_mm") or runs[idx].get("w_mm") or 0.0
        if drawn <= 0.0 or _matches_drawn(drawn, sizes):
            continue
        alt = None
        for j, other in enumerate(runs):
            if j in chosen:
                continue
            other_drawn = other.get("drawn_w_mm") or other.get("w_mm") or 0.0
            if not _matches_drawn(other_drawn, sizes):
                continue
            # Measured from the arrow or from the text itself: a wrong leader still leaves the text
            # beside its own duct (SED 800x300 on 2F-AC-202).
            gap = min(feet_to_mm(dist_point_to_seg_2d(p, other["a"], other["b"]))
                      for p in (target, anchors.get(idx, target)))
            gap = max(0.0, gap - 0.5 * other_drawn)
            if gap <= max_dist_mm and (alt is None or gap < alt[0]):
                alt = (gap, j)
        if alt is not None:
            del chosen[idx]
            chosen[alt[1]] = (alt[0], parsed, text, target)
            anchors[alt[1]] = anchors.pop(idx, target)
            stats["moved_to_drawn_width"] += 1

    stats["assigned"] = len(chosen)
    for idx in chosen:
        best_run = runs[idx]
        parsed = chosen[idx][1]
        best_run["size_src"] = "text"
        best_run["size_label"] = chosen[idx][2]
        best_run["size_label_pt"] = chosen[idx][3]
        if parsed["shape"] == "round":
            best_run["d_mm"] = parsed["d_mm"]
            best_run["w_mm"] = parsed["d_mm"]
            best_run["h_mm"] = parsed["d_mm"]
        else:
            a, b = parsed["w_mm"], parsed["h_mm"]
            w_cur = best_run.get("w_mm") or 0.0
            if w_cur > 0.0:
                if abs(w_cur - a) <= abs(w_cur - b):
                    best_run["w_mm"] = a
                    best_run["h_mm"] = b
                else:
                    best_run["w_mm"] = b
                    best_run["h_mm"] = a
            else:
                best_run["w_mm"] = a
                best_run["h_mm"] = b
    return runs


def infer_missing_duct_sizes(runs, default_w_mm=400.0, default_h_mm=250.0, touch_tol_mm=300.0):
    """Propagate missing duct heights/widths across touching runs on the same layer, then apply defaults."""
    tol_ft = mm_to_feet(touch_tol_mm)
    for _ in range(4):
        changed = False
        for r in runs:
            if r.get("d_mm", 0.0) > 0.0 or r.get("h_mm", 0.0) > 0.0:
                continue
            near_h = 0.0
            near_d = float("inf")
            for other in runs:
                if other is r or other.get("layer", "").lower() != r.get("layer", "").lower():
                    continue
                if other.get("h_mm", 0.0) <= 0.0:
                    continue
                d = min(
                    dist_2d(r["a"], other["a"]),
                    dist_2d(r["a"], other["b"]),
                    dist_2d(r["b"], other["a"]),
                    dist_2d(r["b"], other["b"]),
                )
                if d < tol_ft and d < near_d:
                    near_d = d
                    near_h = other["h_mm"]
            if near_h > 0.0:
                r["h_mm"] = near_h
                r["size_src"] = "neighbor"
                changed = True
        if not changed:
            break

    for r in runs:
        if r.get("d_mm", 0.0) > 0.0:
            continue
        if r.get("w_mm", 0.0) <= 0.0:
            r["w_mm"] = float(default_w_mm)
        if r.get("h_mm", 0.0) <= 0.0:
            r["h_mm"] = float(default_h_mm)
            r["size_src"] = "default"
    return runs


def run_outline(run):
    """The four corners of a run's drawn outline (feet): a-left, b-left, b-right, a-right."""
    a, b = run["a"], run["b"]
    length = dist_2d(a, b)
    if length < 1e-9:
        return [a[:2]] * 4
    ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    h = mm_to_feet(0.5 * (run.get("w_mm") or 0.0))
    nx, ny = -uy * h, ux * h
    return [(a[0] + nx, a[1] + ny), (b[0] + nx, b[1] + ny), (b[0] - nx, b[1] - ny), (a[0] - nx, a[1] - ny)]


_END_CELL_FT = 1.0


def _end_grid(segments):
    """Bucket each segment under both its ends: {cell: [(this end, other end)]}."""
    grid = {}
    for s in segments or ():
        for p, q in ((s["a"], s["b"]), (s["b"], s["a"])):
            cell = (int(math.floor(p[0] / _END_CELL_FT)), int(math.floor(p[1] / _END_CELL_FT)))
            grid.setdefault(cell, []).append((p, q))
    return grid


def _has_corner_diagonal(corners, ends, tol_ft):
    """True when a line runs corner to corner across the outline (the X of a riser or damper).

    `ends` is an `_end_grid` dict; `tol_ft` must stay below its cell size."""
    for ci, cj in ((corners[0], corners[2]), (corners[1], corners[3])):
        cx, cy = int(math.floor(ci[0] / _END_CELL_FT)), int(math.floor(ci[1] / _END_CELL_FT))
        for x in (cx - 1, cx, cx + 1):
            for y in (cy - 1, cy, cy + 1):
                for p, q in ends.get((x, y), ()):
                    if dist_2d(p, ci) <= tol_ft and dist_2d(q, cj) <= tol_ft:
                        return True
    return False


def drop_symbol_runs(runs, segments, texts, tol_mm=50.0, reach_mm=3000.0, stats=None):
    """Drop runs that are drawn symbols, not horizontal ducts, the way a reader would.

    - An outline crossed corner to corner (an X or a single diagonal) is a riser, damper or
      equipment symbol.
    - An outline sized like a grille, louver, damper or riser label (W x L either way, within
      60 mm) with that label within `reach_mm` (its leader arrow when it has one) is that symbol.
    - An outline under the leader arrow (or around the centre) of a riser label ("-T/A") is the riser.
    Returns the kept runs. `stats` (optional dict) receives counts symbol_cross, symbol_sized,
    symbol_riser, and 'dropped': [(run, reason)].
    """
    stats = {} if stats is None else stats
    for key in ("symbol_cross", "symbol_sized", "symbol_riser"):
        stats.setdefault(key, 0)
    dropped = stats.setdefault("dropped", [])
    tol = mm_to_feet(tol_mm)
    reach = mm_to_feet(reach_mm)

    labels = []
    for t in texts or ():
        kind = classify_size_text(t.get("text"))
        if kind == "duct":
            continue
        parsed = parse_duct_size_text(t.get("text"))
        size = (tuple(sorted((parsed["w_mm"], parsed["h_mm"])))
                if parsed and parsed["shape"] == "rect" else None)
        labels.append((kind, size, t.get("leader_pt") or t["pt"]))

    seg_ends = _end_grid(segments)
    kept = []
    for r in runs:
        corners = run_outline(r)
        length_mm = feet_to_mm(dist_2d(r["a"], r["b"]))
        own = tuple(sorted((r.get("w_mm") or 0.0, length_mm)))
        reason = None
        if _has_corner_diagonal(corners, seg_ends, tol):
            reason = "symbol_cross"
        else:
            for kind, size, pt in labels:
                gap = dist_point_to_seg_2d(pt, r["a"], r["b"]) - mm_to_feet(0.5 * (r.get("w_mm") or 0.0))
                if kind == "riser" and gap <= tol:
                    reason = "symbol_riser"
                    break
                if (size is not None and gap <= reach
                        and abs(own[0] - size[0]) <= 60.0 and abs(own[1] - size[1]) <= 60.0):
                    reason = "symbol_riser" if kind == "riser" else "symbol_sized"
                    break
        if reason:
            stats[reason] += 1
            dropped.append((r, reason))
        else:
            kept.append(r)
    return kept


def _point_in_outline(pt, r, margin_mm=50.0):
    """True when the plan point `pt` lies inside the outline of run `r` (plus `margin_mm`)."""
    ax, ay = r["a"][0], r["a"][1]
    dx, dy = r["b"][0] - ax, r["b"][1] - ay
    length = math.hypot(dx, dy)
    if length <= 0.0:
        return False
    ux, uy = dx / length, dy / length
    px, py = pt[0] - ax, pt[1] - ay
    along = px * ux + py * uy
    side = abs(-px * uy + py * ux)
    m = mm_to_feet(margin_mm)
    return -m <= along <= length + m and side <= mm_to_feet((r.get("w_mm") or 0.0) / 2.0) + m


def drop_runs_inside_equipment(runs, stats=None, margin_mm=50.0):
    """Drop duct outlines lying wholly inside an equipment frame (Khang 2026-12-05, 'Cách A').

    Equipment frames are closed rectangles on a ticked layer with no size label (0, PTBS-MVAC-EQUIP...).
    A duct-layer outline fully inside one is a flange / outlet strip of that equipment, not a duct: on
    2F-AC-202 a 135 mm M-SED strip inside a 2100 mm box was built as a duct and broke an elbow.
    Labelled runs are kept. Without equipment layers ticked nothing changes. Returns the kept runs.
    """
    stats = {} if stats is None else stats
    stats.setdefault("in_equipment", 0)
    dropped = stats.setdefault("dropped", [])
    duct_layers = set(r.get("layer") for r in runs if r.get("size_src") == "text")
    boxes = [r for r in runs if r.get("source") == "rect" and r.get("layer") not in duct_layers]
    if not boxes:
        return runs

    def _corners(r):
        a, b = r["a"], r["b"]
        length = dist_2d(a, b)
        if length <= 0.0:
            return [a]
        nx, ny = -(b[1] - a[1]) / length, (b[0] - a[0]) / length
        h = mm_to_feet((r.get("drawn_w_mm") or r.get("w_mm") or 0.0) / 2.0)
        return [(p[0] + s * nx * h, p[1] + s * ny * h) for p in (a, b) for s in (-1.0, 1.0)]

    def _is_frame_of(box, r):
        # Another layer, clearly wider than the strip: a duct crossing a same-size outline is not inside it.
        inner_w = r.get("drawn_w_mm") or r.get("w_mm") or 0.0
        return (box is not r and box.get("layer") != r.get("layer")
                and (box.get("drawn_w_mm") or box.get("w_mm") or 0.0) >= inner_w + 300.0)

    kept = []
    for r in runs:
        if r.get("layer") in duct_layers and r.get("size_src") != "text":
            corners = _corners(r)
            if any(_is_frame_of(box, r) and all(_point_in_outline(c, box, margin_mm) for c in corners)
                   for box in boxes):
                stats["in_equipment"] += 1
                dropped.append((r, "in_equipment"))
                continue
        kept.append(r)
    return kept


def drop_grille_necks(runs, dropped, max_len_mm=1500.0, stats=None):
    """Drop short unlabelled outlines that hold a crossed grille symbol (Khang 2026-12-04).

    On 2F-AC-202 a wall grille is drawn as a 580x1000 frame with an X box inside and an arrow
    out of the wall; Khang does not want these built. `dropped` = [(run, reason)] from
    `drop_symbol_runs`. Run after `assign_duct_size_texts`: a run with its own size label stays.
    Closed rectangles only: a line-pair duct with a damper X inside (PAD 1000, SED 1600) is a duct.
    """
    marks = []
    for d, reason in dropped or ():
        if reason == "symbol_cross" and "a" in d and "b" in d:
            marks.append(((d["a"][0] + d["b"][0]) / 2.0, (d["a"][1] + d["b"][1]) / 2.0))
    kept, necks = [], 0
    for r in runs:
        short = feet_to_mm(dist_2d(r["a"], r["b"])) <= max_len_mm
        if (short and r.get("source") == "rect" and r.get("size_src") != "text"
                and any(_point_in_outline(m, r) for m in marks)):
            necks += 1
            if stats is not None:
                stats.setdefault("dropped", []).append((r, "grille_neck"))
            continue
        kept.append(r)
    if stats is not None:
        stats["grille_necks"] = necks
    return kept


def reorient_cross_collars(runs, max_len_mm=2000.0, max_gap_mm=4000.0, stats=None):
    """Reorient short default rectangles drawn across a duct's axis (e.g. a fan outlet collar).

    When a collar is shorter along the duct than the duct is wide (e.g. 550 mm long x 1500 mm
    wide), `extract_rect_runs_from_polylines` reads its axis across the duct. If it sits on a
    labelled rectangular duct's axis beyond one end (within `max_gap_mm`) and its length matches
    that duct's width, flip its axis to match and inherit the duct's size ('route').
    Returns the number of collars reoriented; records `stats['collars_reoriented']` when given.
    """
    max_gap_ft = mm_to_feet(max_gap_mm)
    count = 0
    for r in runs or ():
        if (r.get("source") != "rect"
                or r.get("size_src") not in (None, "default")
                or r.get("fan_pts")
                or r.get("d_mm", 0.0) > 0.0):
            continue
        ra, rb = r["a"], r["b"]
        r_len_ft = dist_2d(ra, rb)
        if r_len_ft < 1e-9:
            continue
        L = feet_to_mm(r_len_ft)
        if L > max_len_mm:
            continue
        r_drawn_w = r.get("drawn_w_mm") or r.get("w_mm") or 0.0
        if r_drawn_w <= 0.0:
            continue
        rux, ruy = (rb[0] - ra[0]) / r_len_ft, (rb[1] - ra[1]) / r_len_ft
        rcx, rcy = 0.5 * (ra[0] + rb[0]), 0.5 * (ra[1] + rb[1])
        w_tol = max(50.0, 0.1 * L)

        best = None
        for n in runs:
            if (n is r
                    or n.get("size_src") not in ("text", "route")
                    or n.get("layer") != r.get("layer")
                    or n.get("d_mm", 0.0) > 0.0):
                continue
            nw = n.get("w_mm") or 0.0
            if nw <= 0.0 or abs(nw - L) > w_tol:
                continue
            na, nb = n["a"], n["b"]
            n_len_ft = dist_2d(na, nb)
            if n_len_ft < 1e-9:
                continue
            nux, nuy = (nb[0] - na[0]) / n_len_ft, (nb[1] - na[1]) / n_len_ft
            if abs(rux * nux + ruy * nuy) >= 0.1:
                continue
            vx, vy = rcx - na[0], rcy - na[1]
            lat_ft = abs(vx * -nuy + vy * nux)
            if lat_ft > mm_to_feet(max(50.0, 0.1 * nw)):
                continue
            t = vx * nux + vy * nuy
            if 0.0 <= t <= n_len_ft:
                continue
            end_pt = na if t < 0.0 else nb
            end_dist = dist_2d(end_pt, (rcx, rcy))
            if end_dist <= max_gap_ft and (best is None or end_dist < best[0]):
                best = (end_dist, n, nux, nuy)

        if best is None:
            continue
        _, best_n, nux, nuy = best
        half_ft = mm_to_feet(0.5 * r_drawn_w)
        za = ra[2] if len(ra) > 2 else 0.0
        zb = rb[2] if len(rb) > 2 else 0.0
        r["a"] = (rcx - nux * half_ft, rcy - nuy * half_ft, za)
        r["b"] = (rcx + nux * half_ft, rcy + nuy * half_ft, zb)
        r["w_mm"] = float(best_n["w_mm"])
        r["h_mm"] = float(best_n.get("h_mm") or 0.0)
        r["size_src"] = "route"
        r["drawn_w_mm"] = L
        r["reoriented"] = True
        count += 1

    if stats is not None:
        stats["collars_reoriented"] = count
    return count


def _side_neighbours(r, runs, tol_ft, min_overlap=0.5):
    """Signs (+1/-1) of the sides where another parallel run shares an edge line with `r`."""
    a, b = r["a"], r["b"]
    length = dist_2d(a, b)
    if length < 1e-9:
        return set()
    ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    sides = set()
    for o in runs:
        if o is r or o.get("layer") != r.get("layer"):
            continue
        ol = dist_2d(o["a"], o["b"])
        if ol < 1e-9:
            continue
        if abs((o["b"][0] - o["a"][0]) * ux + (o["b"][1] - o["a"][1]) * uy) / ol < 0.996:
            continue
        off = (o["a"][0] - a[0]) * -uy + (o["a"][1] - a[1]) * ux
        touch = mm_to_feet(0.5 * ((r.get("w_mm") or 0.0) + (o.get("w_mm") or 0.0)))
        if abs(abs(off) - touch) > tol_ft:
            continue
        t1 = (o["a"][0] - a[0]) * ux + (o["a"][1] - a[1]) * uy
        t2 = (o["b"][0] - a[0]) * ux + (o["b"][1] - a[1]) * uy
        if min(length, max(t1, t2)) - max(0.0, min(t1, t2)) >= min_overlap * length:
            sides.add(1 if off > 0 else -1)
    return sides


def drop_gap_strips(runs, tol_mm=30.0, stats=None):
    """Drop the strip between two side-by-side ducts that was paired as a duct of its own.

    Its two edge lines are the facing sides of the ducts on either side, so a run with a duct
    sharing an edge on both sides is the gap, not a duct. Returns the kept runs.
    """
    stats = {} if stats is None else stats
    stats.setdefault("gap_strip", 0)
    dropped = stats.setdefault("dropped", [])
    tol = mm_to_feet(tol_mm)
    strips = [r for r in runs if r.get("source") == "pair" and len(_side_neighbours(r, runs, tol)) == 2]
    for r in strips:
        stats["gap_strip"] += 1
        dropped.append((r, "gap_strip"))
    return [r for r in runs if not any(r is s for s in strips)]


def run_end_links(runs, elbow_hints=None):
    """Open ends of the runs and the joints a reader would draw between them (`plan_duct_end_links`).

    Returns (ends, links); each end carries 'run' (index into `runs`).
    """
    ends = []
    for i, r in enumerate(runs):
        a, b = r["a"], r["b"]
        length = dist_2d(a, b)
        if length < 1e-9:
            continue
        u = ((b[0] - a[0]) / length, (b[1] - a[1]) / length)
        w = r.get("w_mm") or 0.0
        ends.append({"run": i, "pt": a[:2], "out": (-u[0], -u[1]), "w_mm": w, "layer": r.get("layer")})
        ends.append({"run": i, "pt": b[:2], "out": u, "w_mm": w, "layer": r.get("layer")})
    return ends, plan_duct_end_links(ends, elbow_hints=elbow_hints)


def propagate_sizes_along_route(runs, ends, links):
    """Carry label sizes along the duct route, the way a reader follows a run of duct.

    Only joints on the main line pass a size on: straight joints, elbows and the two main ends
    of a tee or cross (a branch has its own size). Equal drawn widths pass the whole size; a
    width change (transition) passes the height only. Runs sized by a label keep it; the nearest
    labelled run (fewest joints) wins. Marks runs it sizes with size_src 'route'. Returns the count.
    """
    nbrs = {}
    for ln in links:
        if ln.get("kind") == "bullhead":
            continue
        main = ln["ends"][:2]
        i, j = ends[main[0]]["run"], ends[main[1]]["run"]
        if i != j:
            nbrs.setdefault(i, []).append(j)
            nbrs.setdefault(j, []).append(i)
    frontier = [i for i, r in enumerate(runs) if r.get("size_src") == "text" and r.get("d_mm", 0.0) <= 0.0]
    seen = set(frontier)
    count = 0
    while frontier:
        nxt = []
        for i in frontier:
            src = runs[i]
            for j in nbrs.get(i, ()):
                if j in seen:
                    continue
                seen.add(j)
                r = runs[j]
                if r.get("size_src") == "text" or r.get("d_mm", 0.0) > 0.0 or not src.get("h_mm"):
                    continue
                r["h_mm"] = src["h_mm"]
                if abs((r.get("drawn_w_mm") or r.get("w_mm") or 0.0) - (src.get("drawn_w_mm") or 0.0)) <= 10.0:
                    r["w_mm"] = src["w_mm"]
                r["size_src"] = "route"
                count += 1
                nxt.append(j)
        frontier = nxt
    return count


def score_runs(runs, ends, links, max_cluster_len_mm=1500.0):
    """Confidence of each run ('high', 'medium', 'low') with the reasons that lowered it.

    Reasons: size not from a label ('route' or 'neighbor' -0.15, 'default' -0.4), both ends
    open (-0.3) or one end open (-0.1). Sets r['confidence'], r['doubts'], r['joined_ends'],
    and r['cluster_unsure'] (True for every run in a connected component of default-sized
    rect/pair outlines with no fan_pts that is either at most 3 runs each no longer than
    `max_cluster_len_mm`, or contains a cycle of run-to-run links).
    """
    joined = {}
    adj = {}
    for ln in links:
        lruns = [ends[k]["run"] for k in ln["ends"]]
        for r_idx in lruns:
            joined[r_idx] = joined.get(r_idx, 0) + 1
        if len(lruns) > 1:
            r0 = lruns[0]
            for rk in lruns[1:]:
                if rk != r0:
                    adj.setdefault(r0, []).append(rk)
                    adj.setdefault(rk, []).append(r0)
    for i, r in enumerate(runs):
        score, doubts = 1.0, []
        src = r.get("size_src")
        if src in ("route", "neighbor"):
            score -= 0.15
            doubts.append(u"cỡ suy từ ống liền kề")
        elif src == "default":
            score -= 0.4
            doubts.append(u"cỡ mặc định")
        n = joined.get(i, 0)
        if n == 0:
            score -= 0.3
            doubts.append(u"không nối với ống nào")
        elif n == 1:
            score -= 0.1
            doubts.append(u"một đầu hở")
        r["confidence"] = "high" if score >= 0.75 else ("medium" if score >= 0.45 else "low")
        r["doubts"] = doubts
        r["joined_ends"] = n
        r["cluster_unsure"] = False

    visited = set()
    for start in range(len(runs)):
        if start in visited:
            continue
        stack = [start]
        comp = []
        visited.add(start)
        while stack:
            cur = stack.pop()
            comp.append(cur)
            for nb in adj.get(cur, ()):
                if nb not in visited:
                    visited.add(nb)
                    stack.append(nb)
        all_default = all(
            runs[idx].get("size_src") == "default"
            and runs[idx].get("source") in ("rect", "pair")
            and not runs[idx].get("fan_pts")
            for idx in comp
        )
        if all_default:
            edges = set()
            for idx in comp:
                for nb in adj.get(idx, ()):
                    edges.add((idx, nb) if idx < nb else (nb, idx))
            has_cycle = len(edges) >= len(comp)
            # Short pieces only (grille necks ~0.7-1 m), or a closed ring (enclosure outline).
            small_cluster = (len(comp) <= 3 and all(
                feet_to_mm(dist_2d(runs[idx]["a"], runs[idx]["b"])) <= max_cluster_len_mm
                for idx in comp
            ))
            if has_cycle or small_cluster:
                for idx in comp:
                    runs[idx]["cluster_unsure"] = True
    return runs


def split_unsure_runs(runs):
    """Split off the double-line runs a reader would not build: (kept, unsure).

    Unsure = drawn as an outline or line pair, no size label on it or its route (default size),
    and either joined to no other duct, part of an unlabelled cluster (`cluster_unsure`), or on
    a layer where no run has a 'text' or 'route' size (equipment/frame layers such as 0 or
    PTBS-MVAC-EQUIP). On 2F-AC-202 these are fan-box, flange, grille-neck and symbol frames.
    A joined run through a fan box is kept; `fan_pts` does not rescue a lone default run.
    """
    runs = list(runs or ())
    labelled_layers = set(
        r.get("layer") for r in runs
        if r.get("layer") is not None and r.get("size_src") in ("text", "route")
    )
    kept, unsure = [], []
    for r in runs:
        layer = r.get("layer")
        unlabelled_layer = (layer is not None and layer not in labelled_layers)
        if (r.get("source") in ("rect", "pair") and r.get("size_src") == "default"
                and (r.get("joined_ends", 1) == 0
                     or (not r.get("fan_pts")
                         and (r.get("cluster_unsure") or unlabelled_layer)))):
            unsure.append(r)
        else:
            kept.append(r)
    return kept, unsure


FAN_LABEL_RE = re.compile(u"QU[AẠ]T|\\b(?:FAN|SEF|SAF|EAF|PAF|KEF)\\b", re.UNICODE)


def _has_fan_equip_in_gap(equip_segs, a, ux, uy, gap_t0, gap_t1, half_w):
    """Return True if >= 2 non-duct segments have both endpoints inside the gap rectangle."""
    if len(equip_segs) < 2 or half_w <= 0.0:
        return False
    eps = 1e-6
    hits = 0
    for s in equip_segs:
        sa, sb = s["a"], s["b"]
        vxa, vya = sa[0] - a[0], sa[1] - a[1]
        ta = vxa * ux + vya * uy
        if not (gap_t0 - eps <= ta <= gap_t1 + eps) or abs(vxa * -uy + vya * ux) > half_w + eps:
            continue
        vxb, vyb = sb[0] - a[0], sb[1] - a[1]
        tb = vxb * ux + vyb * uy
        if not (gap_t0 - eps <= tb <= gap_t1 + eps) or abs(vxb * -uy + vyb * ux) > half_w + eps:
            continue
        hits += 1
        if hits >= 2:
            return True
    return False


def _run_in_gap(runs, skip, layer, a, ux, uy, lat, gap_t0, gap_t1):
    """True if a run of `layer` other than `skip` has an end on the axis inside (gap_t0, gap_t1)."""
    eps = mm_to_feet(1.0)
    for k, r in enumerate(runs):
        if k in skip or r.get("layer") != layer:
            continue
        for p in (r["a"], r["b"]):
            vx, vy = p[0] - a[0], p[1] - a[1]
            t = vx * ux + vy * uy
            if abs(vx * -uy + vy * ux) <= lat and gap_t0 + eps < t < gap_t1 - eps:
                return True
    return False


def fan_retry_shifts_mm(near_mm, far_mm, step_mm=200.0, max_shift_mm=1200.0):
    """Shifts (mm, towards the far duct end) to try when placing a fan at a drawn fan box.

    0 first (the drawn spot); then step_mm more each try, up to max_shift_mm, never past the duct middle.
    Revit needs room for a rect->round transition on each side, so a fan drawn ~1 m from a duct end can
    only be placed a little further in (measured on 2F-AC-202: 1500x600 needs ~1.6 m, drawn at 0.97 m).
    """
    limit = min(max_shift_mm, (far_mm - near_mm) / 2.0)  # the duct middle at most
    shifts = [0.0]
    shift = step_mm
    while shift < limit - 1e-6:
        shifts.append(shift)
        shift += step_mm
    if limit > 1e-6:
        shifts.append(limit)
    return shifts


def merge_runs_through_fan_boxes(runs, texts, max_gap_mm=4000.0, min_gap_mm=300.0, label_mm=5000.0,
                                 lat_mm=30.0, min_resize_gap_mm=1200.0, transition_mm=300.0,
                                 segs=None, duct_layers=None):
    """Join or extend collinear runs that stop on either side of a fan box.

    A fan box (HỘP QUẠT) breaks the duct lines on the drawing; the duct runs straight through it
    (Khang, 2026-11-27). The pair must be on one layer and one axis (within `lat_mm`), neither
    default-sized, with fan evidence: a fan label (FAN_LABEL_RE) within `label_mm` of the gap
    middle, or at least 2 non-duct segments (`segs` whose layer is not in `duct_layers`) with
    both endpoints inside the gap box.
    - Equal W x H (`min_gap_mm`..`max_gap_mm`): merged into one straight run with 'fan_pts' at
      the gap middle.
    - Different W x H (`min_resize_gap_mm`..`max_gap_mm`): not merged; one side (preferring
      size_src == 'text', then larger w_mm * h_mm, tie -> first run) is extended across the gap
      to stop `transition_mm` short of the other run's near end, and gets 'fan_pts' at the gap
      middle.
    Returns the number of fan boxes joined or extended.
    """
    fans = [t["pt"] for t in texts or () if FAN_LABEL_RE.search((t.get("text") or u"").upper())]
    duct_layer_set = set(duct_layers or ())
    equip_segs = [s for s in segs if s.get("layer") not in duct_layer_set] if segs else []
    if not fans and len(equip_segs) < 2:
        return 0
    lat, label = mm_to_feet(lat_mm), mm_to_feet(label_mm)
    gap_lo, gap_hi = mm_to_feet(min_gap_mm), mm_to_feet(max_gap_mm)
    resize_gap_lo, trans_ft = mm_to_feet(min_resize_gap_mm), mm_to_feet(transition_mm)
    joined = 0
    done_pairs = set()
    i = 0
    while i < len(runs):
        r1 = runs[i]
        a, b = r1["a"], r1["b"]
        length = dist_2d(a, b)
        if length < 1e-9 or r1.get("d_mm", 0.0) > 0.0 or r1.get("size_src") == "default":
            i += 1
            continue
        ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
        hit = None
        for j, r2 in enumerate(runs):
            if (j == i or r2.get("d_mm", 0.0) > 0.0 or r2.get("layer") != r1.get("layer")
                    or r2.get("size_src") == "default"):
                continue
            if (id(r1), id(r2)) in done_pairs:
                continue
            same_size = (abs((r2.get("w_mm") or 0) - (r1.get("w_mm") or 0)) <= 1.0
                         and abs((r2.get("h_mm") or 0) - (r1.get("h_mm") or 0)) <= 1.0)
            ts = []
            for p in (r2["a"], r2["b"]):
                vx, vy = p[0] - a[0], p[1] - a[1]
                if abs(vx * -uy + vy * ux) > lat:
                    break
                ts.append(vx * ux + vy * uy)
            if len(ts) < 2:
                continue
            if min(ts) > length:
                gap_t0, gap_t1 = length, min(ts)
            elif max(ts) < 0.0:
                gap_t0, gap_t1 = max(ts), 0.0
            else:
                continue
            gap = gap_t1 - gap_t0
            min_lo = gap_lo if same_size else resize_gap_lo
            if not (min_lo <= gap <= gap_hi):
                continue
            if _run_in_gap(runs, (i, j), r1.get("layer"), a, ux, uy, lat, gap_t0, gap_t1):
                continue  # another duct sits between them: not the two sides of one fan box
            mid_t = (gap_t0 + gap_t1) / 2.0
            mid = (a[0] + ux * mid_t, a[1] + uy * mid_t)
            half_w = mm_to_feet(max(r1.get("w_mm") or 0.0, r2.get("w_mm") or 0.0)) / 2.0
            has_fan = (any(dist_2d(mid, f) <= label for f in fans)
                       or _has_fan_equip_in_gap(equip_segs, a, ux, uy, gap_t0, gap_t1, half_w))
            if has_fan:
                hit = (j, same_size, ts, gap_t0, gap_t1, gap, mid)
                break
        if hit is None:
            i += 1
            continue
        j, same_size, ts, gap_t0, gap_t1, gap, mid = hit
        r2 = runs[j]
        if same_size:
            t0, t1 = min(0.0, min(ts)), max(length, max(ts))
            base = r1 if r1.get("size_src") == "text" or r2.get("size_src") != "text" else r2
            merged = dict(base)
            merged["a"] = (a[0] + ux * t0, a[1] + uy * t0, a[2] if len(a) > 2 else 0.0)
            merged["b"] = (a[0] + ux * t1, a[1] + uy * t1, a[2] if len(a) > 2 else 0.0)
            merged["fan_pts"] = list(r1.get("fan_pts") or ()) + list(r2.get("fan_pts") or ()) + [mid]
            runs[i] = merged
            del runs[j]
            joined += 1
            if j < i:
                i -= 1
        else:
            r1_text = r1.get("size_src") == "text"
            r2_text = r2.get("size_src") == "text"
            if r1_text != r2_text:
                extend_r1 = r1_text
            else:
                area1 = (r1.get("w_mm") or 0.0) * (r1.get("h_mm") or 0.0)
                area2 = (r2.get("w_mm") or 0.0) * (r2.get("h_mm") or 0.0)
                extend_r1 = area1 >= area2
            ahead = min(ts) > length
            if extend_r1:
                if ahead:
                    new_t = gap_t1 - trans_ft
                    z = b[2] if len(b) > 2 else 0.0
                    r1["b"] = (a[0] + ux * new_t, a[1] + uy * new_t, z)
                else:
                    new_t = gap_t0 + trans_ft
                    z = a[2] if len(a) > 2 else 0.0
                    r1["a"] = (a[0] + ux * new_t, a[1] + uy * new_t, z)
                r1["fan_pts"] = list(r1.get("fan_pts") or ()) + [mid]
            else:
                step = gap - trans_ft
                if ahead:
                    end_key = "a" if ts[0] <= ts[1] else "b"
                    pt = r2[end_key]
                    z = pt[2] if len(pt) > 2 else 0.0
                    r2[end_key] = (pt[0] - ux * step, pt[1] - uy * step, z)
                else:
                    end_key = "a" if ts[0] >= ts[1] else "b"
                    pt = r2[end_key]
                    z = pt[2] if len(pt) > 2 else 0.0
                    r2[end_key] = (pt[0] + ux * step, pt[1] + uy * step, z)
                r2["fan_pts"] = list(r2.get("fan_pts") or ()) + [mid]
            done_pairs.add((id(r1), id(r2)))
            done_pairs.add((id(r2), id(r1)))
            joined += 1
    return joined


def extract_duct_runs(scan_data, selected_layers, detect_mode_idx, default_w_mm, default_h_mm, layer_overrides,
                      stats=None):
    """Extract duct centerline runs (with w_mm, h_mm, d_mm, elev_mm, size_src) from scan_data.

    Reads like a person: drops symbols, duplicates and gap strips, sizes runs from labels, then
    along the route (`propagate_sizes_along_route`), then from touching runs, then defaults, and
    rates each run (`score_runs`). `stats` (optional dict) receives the counts of each step and
    'dropped': [(run, reason)].
    """
    if not scan_data or not selected_layers:
        return []

    all_segs = scan_data.get("segments") or ()
    segs = [s for s in all_segs if s.get("layer") in selected_layers]
    polys = [p for p in (scan_data.get("polylines") or ()) if p.get("layer") in selected_layers]
    texts = scan_data.get("texts") or ()

    runs = []
    if detect_mode_idx in (0, 2):
        rect_runs = extract_rect_runs_from_polylines(polys)
        pair_runs = pair_parallel_duct_runs(merge_collinear_segments(segs), existing_runs=rect_runs,
                                            taken_edges=outline_edges(rect_runs) + transition_edges(polys))
        runs.extend(rect_runs)
        runs.extend(pair_runs)

    if detect_mode_idx == 1 or (detect_mode_idx == 2 and not runs):
        chains = build_chains(segs, knit_mm=10.0, min_run_mm=200.0)
        for ch in chains:
            pts = ch.get("points") or ()
            layer = ch.get("layer") or "0"
            for i in range(len(pts) - 1):
                a, b = pts[i], pts[i + 1]
                if feet_to_mm(dist_2d(a, b)) < 150.0:
                    continue
                runs.append({
                    "layer": layer,
                    "a": (a[0], a[1], 0.0),
                    "b": (b[0], b[1], 0.0),
                    "w_mm": float(default_w_mm),
                    "h_mm": 0.0,
                    "d_mm": 0.0,
                    "source": "single",
                })

    if not runs:
        return []

    stats = {} if stats is None else stats
    runs = drop_symbol_runs(runs, segs, texts, stats=stats)
    runs, stats["contained"] = drop_contained_duct_runs(runs)
    runs = drop_gap_strips(runs, stats=stats)
    for r in runs:
        r["drawn_w_mm"] = r.get("w_mm") or 0.0
    assign_duct_size_texts(runs, texts, max_dist_mm=1500.0, stats=stats)
    runs = drop_grille_necks(runs, stats.get("dropped"), stats=stats)
    runs = drop_runs_inside_equipment(runs, stats=stats)
    reorient_cross_collars(runs, stats=stats)
    ends, links = run_end_links(runs, elbow_hints=arc_elbow_hints(segs))
    stats["route"] = propagate_sizes_along_route(runs, ends, links)
    infer_missing_duct_sizes(runs, default_w_mm=default_w_mm, default_h_mm=default_h_mm)
    score_runs(runs, ends, links)
    stats["fan_boxes"] = merge_runs_through_fan_boxes(
        runs, texts, segs=all_segs,
        # Ticked equipment/frame layers carry no size label: their lines still count as a fan.
        duct_layers=set(r.get("layer") for r in runs if r.get("size_src") in ("text", "route")))

    for r in runs:
        ov = (layer_overrides or {}).get(r.get("layer") or "0") or {}
        if ov.get("h_mm") and r.get("d_mm", 0.0) <= 0.0:
            r["h_mm"] = float(ov["h_mm"])
        r["elev_mm"] = ov.get("elev_mm")

    return runs


# ---------------------------------------------------------------------------
# Phase 1 automation helpers (pipe sizes from text, wye mains, slope, duplicates)
# ---------------------------------------------------------------------------

def _chain_dist_2d(pt, pts):
    best = float("inf")
    for i in range(len(pts) - 1):
        best = min(best, dist_point_to_seg_2d(pt, pts[i], pts[i + 1]))
    return best


def assign_pipe_size_texts(chains, text_notes, max_dist_mm=800.0, leader_tol_mm=400.0,
                           nominal_sizes=None, map_steel_od=False, outer_map=None):
    """Set chain['text_dia_mm'] from the nearest DN/Ø note (or leader arrow); duct labels are skipped.

    Chains run between junctions, so one label sizes the whole chain. Labels with a leader arrow
    pointing at a pipe win over floating texts. Returns the number of sized chains.
    """
    max_dist_ft = mm_to_feet(max_dist_mm)
    leader_tol_ft = mm_to_feet(leader_tol_mm)
    best = {}
    for note in text_notes or ():
        nlayer = note.get("layer") or ""
        if nlayer and match_layer_keywords(nlayer, _NON_PIPE_NOTE_LAYERS):
            continue
        raw = note.get("text") or ""
        dia = parse_pipe_size_text(raw, strict_text=True)
        if not dia:
            continue
        leader = note.get("leader_pt")
        target = leader or note["pt"]
        limit_ft = leader_tol_ft if leader else max_dist_ft
        prio = 0 if leader else 1
        hit, hit_d = None, limit_ft
        for idx, ch in enumerate(chains or ()):
            d = _chain_dist_2d(target, ch.get("points") or ())
            if d < hit_d:
                hit, hit_d = idx, d
        score = (prio, hit_d)
        if hit is not None and (hit not in best or score < best[hit][0]):
            norm_dia = normalize_pipe_diameter_mm(
                dia, nominal_sizes=nominal_sizes, map_steel_od=map_steel_od, outer_map=outer_map
            )
            best[hit] = (score, norm_dia, raw.strip())
    for idx, (_, dia, raw_txt) in best.items():
        chains[idx]["text_dia_mm"] = dia
        chains[idx]["text_dia_src"] = "text"
        chains[idx]["text_dia_raw"] = raw_txt
    return len(best)


def propagate_pipe_sizes_along_mains(chains, knit_mm=5.0, max_dev_deg=5.0):
    """Propagate text-assigned pipe sizes along straight-through mains (not into perpendicular branches)."""
    if not chains:
        return 0
    cos_lim = -math.cos(math.radians(max_dev_deg))

    ends = []
    for ci, ch in enumerate(chains):
        pts = ch.get("points") or ()
        if len(pts) < 2:
            continue
        sys_id = ch.get("sys_id")
        d0 = dist_2d(pts[0], pts[1])
        d1 = dist_2d(pts[-1], pts[-2])
        if d0 > 1e-9:
            ends.append({"ci": ci, "sys_id": sys_id, "pt": pts[0],
                         "out": ((pts[0][0] - pts[1][0]) / d0, (pts[0][1] - pts[1][1]) / d0)})
        if d1 > 1e-9:
            ends.append({"ci": ci, "sys_id": sys_id, "pt": pts[-1],
                         "out": ((pts[-1][0] - pts[-2][0]) / d1, (pts[-1][1] - pts[-2][1]) / d1)})

    nbrs = {}
    for knot in cluster_pipe_knots(
        [{"pipe_idx": e["ci"], "sys_id": e["sys_id"], "pt": e["pt"], "out_dir": e["out"]} for e in ends],
        knit_mm=knit_mm,
    ):
        if len(knot) == 2:
            a, b = knot[0]["pipe_idx"], knot[1]["pipe_idx"]
            if a != b:
                nbrs.setdefault(a, set()).add(b)
                nbrs.setdefault(b, set()).add(a)
        elif len(knot) in (3, 4):
            for i in range(len(knot)):
                for j in range(i + 1, len(knot)):
                    da, db = knot[i]["out_dir"], knot[j]["out_dir"]
                    if da[0] * db[0] + da[1] * db[1] <= cos_lim:
                        a, b = knot[i]["pipe_idx"], knot[j]["pipe_idx"]
                        if a != b:
                            nbrs.setdefault(a, set()).add(b)
                            nbrs.setdefault(b, set()).add(a)

    # Multi-source BFS: closest labelled main wins; tie breaks to larger diameter.
    frontier = [i for i, ch in enumerate(chains) if ch.get("text_dia_mm")]
    seen = set(frontier)
    count = 0
    while frontier:
        cand = {}
        for i in frontier:
            dia = chains[i]["text_dia_mm"]
            for j in nbrs.get(i, ()):
                if j in seen or chains[j].get("text_dia_mm"):
                    continue
                if j not in cand or dia > cand[j]:
                    cand[j] = dia
        nxt = []
        for j, dia in cand.items():
            seen.add(j)
            chains[j]["text_dia_mm"] = dia
            chains[j]["text_dia_src"] = "route"
            count += 1
            nxt.append(j)
        frontier = nxt
    return count


def clean_pipe_segments(segments, polylines=None, min_symbol_mm=350.0, max_bend_radius_mm=600.0, stats=None):
    """Remove small closed symbol outlines/circles and convert arc elbows to clean straight corners."""
    stats = {} if stats is None else stats
    for k in ("dropped_symbol_segs", "dropped_circle_arcs", "converted_bend_arcs"):
        stats.setdefault(k, 0)
    symbol_pts = stats.setdefault("symbol_pts", [])

    min_sym_ft = mm_to_feet(min_symbol_mm)
    small_edges_by_layer = {}
    for poly in polylines or ():
        layer = poly.get("layer") or "0"
        for lp in polyline_loops(poly):
            xs = [p[0] for p in lp]
            ys = [p[1] for p in lp]
            if max(max(xs) - min(xs), max(ys) - min(ys)) <= min_sym_ft:
                edges = small_edges_by_layer.setdefault(layer, [])
                edges.extend((lp[k], lp[(k + 1) % len(lp)]) for k in range(len(lp)))
                symbol_pts.append((sum(xs) / len(xs), sum(ys) / len(ys)))
    edge_grids = dict((ly, _edge_grid(eds)) for ly, eds in small_edges_by_layer.items())

    edge_tol = mm_to_feet(5.0)
    lines = []
    arcs = []
    for seg in segments or ():
        layer = seg.get("layer") or "0"
        eg = edge_grids.get(layer)
        if eg and _on_edge(seg, eg, edge_tol):
            stats["dropped_symbol_segs"] += 1
            continue
        if seg.get("arc"):
            arcs.append(dict(seg))
        else:
            lines.append(dict(seg))

    # Drop 180-deg semi-circles and paired half-circles (sprinklers / risers).
    ctr_tol = mm_to_feet(5.0)
    small_r_ft = mm_to_feet(300.0)
    circle_idx = set()
    for i, a1 in enumerate(arcs):
        r1 = a1.get("radius") or 0.0
        if r1 <= small_r_ft and dist_2d(a1["a"], a1["b"]) >= 1.95 * r1:
            circle_idx.add(i)
            continue
        c1 = a1.get("center")
        if c1 is None:
            continue
        for j in range(i + 1, len(arcs)):
            a2 = arcs[j]
            if (a2.get("layer") or "0") != (a1.get("layer") or "0"):
                continue
            c2 = a2.get("center")
            r2 = a2.get("radius") or 0.0
            if c2 is None or abs(r1 - r2) > ctr_tol or dist_2d(c1, c2) > ctr_tol:
                continue
            same_ends = (
                (dist_2d(a1["a"], a2["a"]) <= ctr_tol and dist_2d(a1["b"], a2["b"]) <= ctr_tol)
                or (dist_2d(a1["a"], a2["b"]) <= ctr_tol and dist_2d(a1["b"], a2["a"]) <= ctr_tol)
            )
            if same_ends:
                circle_idx.add(i)
                circle_idx.add(j)

    for i in circle_idx:
        c = arcs[i].get("center")
        if c is not None:
            symbol_pts.append((c[0], c[1]))
    stats["dropped_circle_arcs"] += len(circle_idx)

    # Convert bend arcs into clean straight corners where two adjacent lines meet.
    max_bend_ft = mm_to_feet(max_bend_radius_mm)
    orphan_drop_ft = mm_to_feet(250.0)
    snap_ft = mm_to_feet(15.0)
    kept_arcs = []

    def _find_touching_line(layer, pt, skip_idx=None, sys_id=None):
        best = None
        for idx, ln in enumerate(lines):
            if idx == skip_idx:
                continue
            if sys_id is not None:
                if ln.get("sys_id") != sys_id:
                    continue
            elif (ln.get("layer") or "0") != layer:
                continue
            for end_key, other_key in (("a", "b"), ("b", "a")):
                d = dist_2d(ln[end_key], pt)
                if d <= snap_ft and (best is None or d < best[0]):
                    best = (d, idx, end_key, other_key)
        return best

    for i, arc in enumerate(arcs):
        if i in circle_idx:
            continue
        r = arc.get("radius") or 0.0
        layer = arc.get("layer") or "0"
        sys_id = arc.get("sys_id")
        converted = False
        if 1e-6 < r <= max_bend_ft:
            ha = _find_touching_line(layer, arc["a"], sys_id=sys_id)
            hb = _find_touching_line(layer, arc["b"], skip_idx=ha[1] if ha else None, sys_id=sys_id)
            if ha and hb:
                la, lb = lines[ha[1]], lines[hb[1]]
                pa, fa = la[ha[2]], la[ha[3]]
                pb, fb = lb[hb[2]], lb[hb[3]]
                da, db = dist_2d(fa, pa), dist_2d(fb, pb)
                if da > 1e-6 and db > 1e-6:
                    ua = ((pa[0] - fa[0]) / da, (pa[1] - fa[1]) / da)
                    ub = ((pb[0] - fb[0]) / db, (pb[1] - fb[1]) / db)
                    meet = _ray_meet(pa, ua, pb, ub)
                    if meet and 0.0 <= meet[0] <= 2.5 * r and 0.0 <= meet[1] <= 2.5 * r:
                        cx = pa[0] + ua[0] * meet[0]
                        cy = pa[1] + ua[1] * meet[0]
                        z_val = pa[2] if len(pa) > 2 else 0.0
                        corner = (cx, cy, z_val)
                        la[ha[2]] = corner
                        lb[hb[2]] = corner
                        stats["converted_bend_arcs"] += 1
                        converted = True
        if not converted:
            if r <= orphan_drop_ft:
                stats["dropped_symbol_segs"] += 1
                symbol_pts.append(((arc["a"][0] + arc["b"][0]) * 0.5, (arc["a"][1] + arc["b"][1]) * 0.5))
            else:
                kept_arcs.append(arc)

    return lines + kept_arcs


def bridge_collinear_pipe_gaps(segments, knit_mm=5.0, min_gap_mm=10.0, max_gap_mm=800.0,
                               lat_mm=15.0, max_dev_deg=3.0, min_seg_mm=150.0, valve_pts=None):
    """Bridge straight-line gaps between open ends in the same system when a valve symbol sits in the gap."""
    segs = [dict(s) for s in (segments or ())]
    if not valve_pts:
        return segs, 0

    tol_ft = max(mm_to_feet(knit_mm), mm_to_feet(0.5))
    min_seg_ft = mm_to_feet(min_seg_mm)
    min_gap_ft = mm_to_feet(min_gap_mm)
    max_gap_ft = mm_to_feet(max_gap_mm)
    lat_ft = mm_to_feet(lat_mm)
    valve_lat_ft = max(lat_ft, mm_to_feet(250.0))
    cos_lim = -math.cos(math.radians(max_dev_deg))

    cell_deg = max(tol_ft, 1e-4)
    cell_gap = max(max_gap_ft, mm_to_feet(100.0))

    valve_grid = {}
    for vp in valve_pts:
        gx = int(math.floor(vp[0] / cell_gap))
        gy = int(math.floor(vp[1] / cell_gap))
        valve_grid.setdefault((gx, gy), []).append(vp)

    def _has_valve_in_gap(pi, ui, gap):
        gx0 = int(math.floor((pi[0] + ui[0] * gap * 0.5) / cell_gap))
        gy0 = int(math.floor((pi[1] + ui[1] * gap * 0.5) / cell_gap))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for vp in valve_grid.get((gx0 + dx, gy0 + dy), ()):
                    vx, vy = vp[0] - pi[0], vp[1] - pi[1]
                    proj = vx * ui[0] + vy * ui[1]
                    if 0.0 <= proj <= gap and abs(vx * (-ui[1]) + vy * ui[0]) <= valve_lat_ft:
                        return True
        return False

    by_sys = {}
    for idx, s in enumerate(segs):
        if s.get("arc"):
            continue
        by_sys.setdefault(s.get("sys_id"), []).append((idx, s))

    bridged = 0
    for sys_id, items in by_sys.items():
        pt_grid = {}
        for _, s in items:
            for pt in (s["a"], s["b"]):
                gx = int(math.floor(pt[0] / cell_deg))
                gy = int(math.floor(pt[1] / cell_deg))
                pt_grid.setdefault((gx, gy), []).append(pt)

        def _deg(pt):
            gx = int(math.floor(pt[0] / cell_deg))
            gy = int(math.floor(pt[1] / cell_deg))
            cnt = 0
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for q in pt_grid.get((gx + dx, gy + dy), ()):
                        if dist_2d(pt, q) <= tol_ft:
                            cnt += 1
                            if cnt > 1:
                                return cnt
            return cnt

        open_ends = []
        open_grid = {}
        for idx, s in items:
            a, b = s["a"], s["b"]
            length = dist_2d(a, b)
            if length < min_seg_ft:
                continue
            ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
            layer = s.get("layer") or "0"
            for pt, uvec in ((a, (-ux, -uy)), (b, (ux, uy))):
                if _deg(pt) == 1:
                    oi = len(open_ends)
                    open_ends.append((idx, pt, uvec, layer))
                    gx = int(math.floor(pt[0] / cell_gap))
                    gy = int(math.floor(pt[1] / cell_gap))
                    open_grid.setdefault((gx, gy), []).append(oi)

        cands = []
        for i, (si, pi, ui, layer_i) in enumerate(open_ends):
            gx = int(math.floor(pi[0] / cell_gap))
            gy = int(math.floor(pi[1] / cell_gap))
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for j in open_grid.get((gx + dx, gy + dy), ()):
                        if j <= i:
                            continue
                        sj, pj, uj, _ = open_ends[j]
                        if si == sj or ui[0] * uj[0] + ui[1] * uj[1] > cos_lim:
                            continue
                        vx, vy = pj[0] - pi[0], pj[1] - pi[1]
                        gap = vx * ui[0] + vy * ui[1]
                        lat = abs(vx * (-ui[1]) + vy * ui[0])
                        if min_gap_ft <= gap <= max_gap_ft and lat <= lat_ft and _has_valve_in_gap(pi, ui, gap):
                            cands.append((gap + lat, i, j, pi, pj, layer_i))

        cands.sort()
        used = set()
        for _, i, j, pi, pj, layer_i in cands:
            if i in used or j in used:
                continue
            used.add(i)
            used.add(j)
            segs.append({"layer": layer_i, "sys_id": sys_id, "a": pi, "b": pj})
            bridged += 1

    return segs, bridged


def merge_collinear_through_tees(chains, knit_mm=5.0, max_dev_deg=3.0):
    """Join the two straight-through chains at each 3-way node into one chain.

    Used for drainage: the main stays one pipe and the branch end then lies on its
    body, ready for a wye. Only same-layer, same-size chains are joined; 4-way nodes stay.
    """
    tol_ft = max(mm_to_feet(knit_mm), mm_to_feet(0.5))
    cos_lim = -math.cos(math.radians(max_dev_deg))
    chains = [dict(ch, points=list(ch.get("points") or ())) for ch in chains or ()]

    def _ends():
        out = []
        for ci, ch in enumerate(chains):
            pts = ch["points"]
            if len(pts) < 2:
                continue
            out.append((ci, 0, pts[0], pts[1]))
            out.append((ci, 1, pts[-1], pts[-2]))
        return out

    changed = True
    while changed:
        changed = False
        ends = _ends()
        for ci, side, pt, _ in ends:
            group = [e for e in ends if dist_2d(e[2], pt) <= tol_ft]
            if len(group) != 3 or len(set(e[0] for e in group)) != 3:
                continue
            best = None
            for a in range(3):
                for b in range(a + 1, 3):
                    ea, eb = group[a], group[b]
                    cha, chb = chains[ea[0]], chains[eb[0]]
                    sa, sb = cha.get("sys_id"), chb.get("sys_id")
                    same_sys = (sa == sb) if (sa is not None or sb is not None) else (cha.get("layer") == chb.get("layer"))
                    if not same_sys or cha.get("text_dia_mm") != chb.get("text_dia_mm"):
                        continue
                    da = (ea[2][0] - ea[3][0], ea[2][1] - ea[3][1])
                    db = (eb[2][0] - eb[3][0], eb[2][1] - eb[3][1])
                    la = math.hypot(da[0], da[1])
                    lb = math.hypot(db[0], db[1])
                    if la < 1e-9 or lb < 1e-9:
                        continue
                    cos_ab = (da[0] * db[0] + da[1] * db[1]) / (la * lb)
                    if cos_ab <= cos_lim and (best is None or cos_ab < best[0]):
                        best = (cos_ab, ea, eb)
            if best is None:
                continue
            _, ea, eb = best
            pa = chains[ea[0]]["points"]
            pb = chains[eb[0]]["points"]
            pa = pa if ea[1] == 1 else list(reversed(pa))   # pa ends at the node
            pb = pb if eb[1] == 0 else list(reversed(pb))   # pb starts at the node
            merged = dict(chains[ea[0]])
            merged["points"] = simplify_chain_2d(pa + pb[1:], tol_ft)
            merged["length_mm"] = chains[ea[0]].get("length_mm", 0.0) + chains[eb[0]].get("length_mm", 0.0)
            chains = [c for k, c in enumerate(chains) if k not in (ea[0], eb[0])] + [merged]
            changed = True
            break
    return chains


def find_branch_attachments(segments, tol_mm=5.0, end_margin_mm=30.0):
    """Find segment ends that touch another segment's interior (2D).

    `segments`: list of {'a': pt, 'b': pt}. Returns [(branch_idx, end 0/1, main_idx, (x, y))].
    """
    tol_ft = max(mm_to_feet(tol_mm), mm_to_feet(0.5))
    margin_ft = mm_to_feet(end_margin_mm)
    out = []
    for bi, br in enumerate(segments or ()):
        br_sys = br.get("sys_id")
        for end, pt in ((0, br["a"]), (1, br["b"])):
            for mi, mn in enumerate(segments):
                if mi == bi or mn.get("sys_id") != br_sys:
                    continue
                a, b = mn["a"], mn["b"]
                seg_len = dist_2d(a, b)
                if seg_len < 1e-9:
                    continue
                ux, uy = (b[0] - a[0]) / seg_len, (b[1] - a[1]) / seg_len
                t = (pt[0] - a[0]) * ux + (pt[1] - a[1]) * uy
                if t < margin_ft or t > seg_len - margin_ft:
                    continue
                if abs((pt[0] - a[0]) * uy - (pt[1] - a[1]) * ux) <= tol_ft:
                    out.append((bi, end, mi, (a[0] + ux * t, a[1] + uy * t)))
                    break
    return out


def compute_slope_rises(segments, slope, outlet_pt=None, knit_mm=5.0):
    """Rise (feet, above the outlet) of every segment end for gravity piping.

    `segments`: list of {'a': pt, 'b': pt, 'dia_mm': float}; `slope`: e.g. 0.02.
    Each connected network drains to one outlet: the node nearest `outlet_pt` for the
    network that contains it, otherwise the open end of the largest pipe (tie: the
    one farthest from the network centre). Rise = slope x path length to the outlet.
    Returns {'rises': [(rise_a, rise_b)], 'comp': [network idx per segment],
    'outlets': [{'pt', 'node', 'seg'}] per network}.
    """
    tol_ft = max(mm_to_feet(knit_mm), mm_to_feet(0.5))
    segs = list(segments or ())
    nodes = []
    node_sys = []

    def _node(pt, sys_id):
        for k, q in enumerate(nodes):
            if node_sys[k] == sys_id and dist_2d(q, pt) <= tol_ft:
                return k
        nodes.append((pt[0], pt[1]))
        node_sys.append(sys_id)
        return len(nodes) - 1

    ends = [(_node(s["a"], s.get("sys_id")), _node(s["b"], s.get("sys_id"))) for s in segs]
    adj = {}

    def _link(u, v):
        if u == v:
            return
        w = dist_2d(nodes[u], nodes[v])
        adj.setdefault(u, []).append((v, w))
        adj.setdefault(v, []).append((u, w))

    # A branch end on a main's interior splits that main in the graph.
    cuts = {}
    for bi, end, mi, pt in find_branch_attachments(segs, tol_mm=knit_mm):
        cuts.setdefault(mi, []).append(ends[bi][end])
        nodes[ends[bi][end]] = pt
    for si, (u, v) in enumerate(ends):
        chain = [u] + sorted(cuts.get(si, ()), key=lambda k: dist_2d(nodes[u], nodes[k])) + [v]
        for k in range(len(chain) - 1):
            _link(chain[k], chain[k + 1])

    comp_of = {}
    comps = []
    for start in range(len(nodes)):
        if start in comp_of:
            continue
        stack, members = [start], []
        comp_of[start] = len(comps)
        while stack:
            n = stack.pop()
            members.append(n)
            for m, _ in adj.get(n, ()):
                if m not in comp_of:
                    comp_of[m] = len(comps)
                    stack.append(m)
        comps.append(members)

    node_dia = {}
    for si, (u, v) in enumerate(ends):
        for n in (u, v):
            node_dia[n] = max(node_dia.get(n, 0.0), float(segs[si].get("dia_mm") or 0.0))

    picked_comp = picked_node = None
    if outlet_pt is not None and nodes:
        picked_node = min(range(len(nodes)), key=lambda k: dist_2d(nodes[k], outlet_pt))
        picked_comp = comp_of[picked_node]

    dist = {}
    outlets = []
    for ci, members in enumerate(comps):
        if ci == picked_comp:
            root = picked_node
        else:
            leaves = [n for n in members if len(adj.get(n, ())) <= 1] or members
            cx = sum(nodes[n][0] for n in members) / len(members)
            cy = sum(nodes[n][1] for n in members) / len(members)
            root = max(leaves, key=lambda n: (round(node_dia.get(n, 0.0), 1), dist_2d(nodes[n], (cx, cy))))
        outlets.append({"pt": nodes[root], "node": root, "seg": None})
        dist[root] = 0.0
        frontier = [root]
        while frontier:  # Dijkstra; drawings are small enough for a linear scan
            n = min(frontier, key=lambda k: dist[k])
            frontier.remove(n)
            for m, w in adj.get(n, ()):
                nd = dist[n] + w
                if nd < dist.get(m, float("inf")) - 1e-9:
                    dist[m] = nd
                    frontier.append(m)

    for o in outlets:
        o["seg"] = next((si for si, (u, v) in enumerate(ends) if o["node"] in (u, v)), None)
    return {
        "rises": [(slope * dist.get(u, 0.0), slope * dist.get(v, 0.0)) for u, v in ends],
        "comp": [comp_of[u] for u, _ in ends],
        "outlets": outlets,
    }


def _dist_point_to_seg_3d(p, a, b):
    v = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
    l2 = v[0] * v[0] + v[1] * v[1] + v[2] * v[2]
    t = 0.0
    if l2 > 1e-12:
        t = max(0.0, min(1.0, ((p[0] - a[0]) * v[0] + (p[1] - a[1]) * v[1] + (p[2] - a[2]) * v[2]) / l2))
    q = (a[0] + v[0] * t, a[1] + v[1] * t, a[2] + v[2] * t)
    return math.sqrt(sum((p[k] - q[k]) ** 2 for k in range(3)))


def is_duplicate_segment(p1, p2, existing, tol_mm=20.0, boxes=None):
    """True when p1-p2 (3D, feet) already runs inside parallel existing segments.

    Samples at 25/50/75 % of the length; two hits on parallel segments mean a duplicate.
    Sampling (not end points) still catches pipes that fittings trimmed or a tee split.
    `boxes` are existing fitting boxes ((min xyz), (max xyz)); a sample inside one is a hit,
    because elbows swallow short runs whole and leave no segment to compare against.
    """
    tol_ft = mm_to_feet(tol_mm)
    d = [p2[k] - p1[k] for k in range(3)]
    length = math.sqrt(sum(v * v for v in d))
    if length < 1e-9:
        return False
    u = [v / length for v in d]
    near = []
    for a, b in existing or ():
        if any(max(a[k], b[k]) < min(p1[k], p2[k]) - tol_ft or min(a[k], b[k]) > max(p1[k], p2[k]) + tol_ft
               for k in range(3)):
            continue
        e = [b[k] - a[k] for k in range(3)]
        el = math.sqrt(sum(v * v for v in e))
        if el > 1e-9 and abs(sum(u[k] * e[k] for k in range(3))) / el >= 0.995:
            near.append((a, b))
    hits = 0
    for t in (0.25, 0.5, 0.75):
        q = [p1[k] + d[k] * t for k in range(3)]
        if any(_dist_point_to_seg_3d(q, a, b) <= tol_ft for a, b in near):
            hits += 1
        elif any(all(lo[k] - tol_ft <= q[k] <= hi[k] + tol_ft for k in range(3)) for lo, hi in boxes or ()):
            hits += 1
    return hits >= 2


# Layer abbreviations -> words to look for in Revit system type names, most specific first.
SYSTEM_NAME_HINTS = (
    (("sed", "sea", "smoke", "khoi"), ("smoke", "khoi")),
    (("pad", "paf", "pressurization", "pressurisation", "tang ap"), ("pressur", "tang ap")),
    (("fad", "oad", "oa", "fa", "fresh", "outside", "tuoi"), ("outside", "fresh", "tuoi")),
    (("ked", "kea", "kitchen", "bep"), ("kitchen", "bep")),
    (("rad", "ra", "return", "hoi"), ("return", "hoi")),
    (("ead", "ea", "exhaust", "hut", "thai", "toilet"), ("general exhaust", "exhaust", "hut", "thai")),
    (("sad", "sa", "supply", "cap"), ("supply", "cap gio", "cap")),
)


def guess_duct_system_name(layer_name, system_names):
    """Pick the Revit system type name that matches a CAD duct layer, or None.

    Short codes match whole tokens of the layer name (M-SED -> 'sed'); longer words match anywhere.
    """
    s = mep_tools_core.strip_vi_accents(layer_name)
    tokens = set(t for t in re.split(r"[^a-z0-9]+", s) if t)
    names = [(n, mep_tools_core.strip_vi_accents(n)) for n in system_names or ()]
    for layer_keys, name_keys in SYSTEM_NAME_HINTS:
        if not any(k in tokens or (len(k) > 3 and k in s) for k in layer_keys):
            continue
        for nk in name_keys:
            for n, low in names:
                if nk in low:
                    return n
    return None


def center_offset_mm(elev_ref, size_mm):
    """Offset from the entered elevation to the centre: 'bottom' adds half, 'top' subtracts half."""
    half = float(size_mm or 0.0) / 2.0
    if elev_ref == "bottom":
        return half
    if elev_ref == "top":
        return -half
    return 0.0


def _within_seg(p, a, b, lat_ft, margin_ft):
    """True when p projects inside a-b (+/- margin) and lies within lat of its axis."""
    L = dist_2d(a, b)
    if L < 1e-9:
        return False
    u = ((b[0] - a[0]) / L, (b[1] - a[1]) / L)
    v = (p[0] - a[0], p[1] - a[1])
    t = v[0] * u[0] + v[1] * u[1]
    return -margin_ft <= t <= L + margin_ft and abs(v[0] * u[1] - v[1] * u[0]) <= lat_ft


def drop_contained_duct_runs(runs, lat_mm=60.0, margin_mm=50.0):
    """Drop runs lying inside a longer collinear run of the same layer.

    One CAD duct is sometimes found twice (a closed outline and a pair of lines, or a size label
    drawn over it); the shorter copy would be built inside the longer one. Returns (kept, dropped).
    """
    lat = mm_to_feet(lat_mm)
    mg = mm_to_feet(margin_mm)
    order = sorted(range(len(runs)), key=lambda i: -dist_2d(runs[i]["a"], runs[i]["b"]))
    kept = []
    dropped = 0
    for i in order:
        r = runs[i]
        if any(runs[k].get("layer") == r.get("layer")
               and _within_seg(r["a"], runs[k]["a"], runs[k]["b"], lat, mg)
               and _within_seg(r["b"], runs[k]["a"], runs[k]["b"], lat, mg) for k in kept):
            dropped += 1
        else:
            kept.append(i)
    kept.sort()
    return [runs[i] for i in kept], dropped


def _ray_meet(p, u, q, w):
    """Distances (s, t) with p + s*u == q + t*w, or None when the rays are parallel."""
    den = u[0] * (-w[1]) - u[1] * (-w[0])
    if abs(den) < 1e-9:
        return None
    v = (q[0] - p[0], q[1] - p[1])
    s = (v[0] * (-w[1]) - v[1] * (-w[0])) / den
    t = (u[0] * v[1] - u[1] * v[0]) / den
    return s, t


def arc_elbow_hints(segments, min_w_mm=80.0, max_w_mm=2500.0, tol_mm=30.0):
    """Radius elbows drawn as two concentric arcs on one layer.

    `segments`: scan segments; arcs carry 'arc': True, 'center' (x, y, z) and 'radius' (ft).
    Returns [{'layer', 'p1', 'p2' (the elbow's two duct ends on its centreline, ft), 'w_mm'}].
    """
    tol = mm_to_feet(tol_mm)
    arcs = [s for s in segments or () if s.get("arc") and s.get("center") is not None and s.get("radius")]
    hints = []
    used = set()
    for i, inner in enumerate(arcs):
        if i in used:
            continue
        for j in range(len(arcs)):
            outer = arcs[j]
            if j == i or j in used or outer["layer"] != inner["layer"]:
                continue
            if outer["radius"] <= inner["radius"] or dist_2d(inner["center"], outer["center"]) > tol:
                continue
            w_mm = feet_to_mm(outer["radius"] - inner["radius"])
            if not (min_w_mm <= w_mm <= max_w_mm):
                continue
            # Both ends must lie on the same rays from the centre (one elbow, not two nested ones).
            ctr = inner["center"]
            pairs = []
            for p in (inner["a"], inner["b"]):
                ang = math.atan2(p[1] - ctr[1], p[0] - ctr[0])
                for q in (outer["a"], outer["b"]):
                    if abs(math.atan2(math.sin(math.atan2(q[1] - ctr[1], q[0] - ctr[0]) - ang),
                                      math.cos(math.atan2(q[1] - ctr[1], q[0] - ctr[0]) - ang))) < 0.02:
                        pairs.append(((p[0] + q[0]) / 2.0, (p[1] + q[1]) / 2.0))
                        break
            if len(pairs) != 2:
                continue
            used.update((i, j))
            hints.append({"layer": inner["layer"], "p1": pairs[0], "p2": pairs[1], "w_mm": w_mm})
            break
    return hints


def plan_duct_end_links(ends, max_gap_mm=3000.0, overlap_mm=400.0, lat_mm=60.0, max_leg_mm=2000.0,
                        elbow_hints=None):
    """Decide how open duct ends join, without touching Revit.

    `ends`: [{'run': id, 'pt': (x, y) ft, 'out': unit (x, y) pointing away from its duct,
              'w_mm': width, 'layer': str}]. Ends join only within one layer and never on one run.
    - straight: facing ends on one axis, gap up to `max_gap_mm` (damper or transition symbol drawn
      between them) or overlapping up to `overlap_mm`. Lateral tolerance grows with the size
      difference, since a transition is often drawn flush on one side.
    - elbow: the two rays meet within min(`max_leg_mm`, wider duct + 600 mm) of both ends.
    - tee / cross: a straight pair plus one (two) ends whose rays hit the joint.
    - bullhead: a straight pair whose gap fits a wider perpendicular stem; ends [stem, main1, main2].
    Parallel ducts side by side never pair, so a crowded area no longer spoils its neighbours.
    - elbow_hints (`arc_elbow_hints`): two ends sitting on a drawn radius elbow's ends join first,
      whatever the leg length.
    Picks greedily: drawn elbows, crosses, tees/bullheads, then the cheapest pairs; each end is used once.
    Returns [{'kind', 'ends': [i, ...] (main pair first, or wide stem first for bullhead), 'pt': (x, y) joint point}].
    """
    gap_max = mm_to_feet(max_gap_mm)
    ovl = mm_to_feet(overlap_mm)
    leg = mm_to_feet(max_leg_mm)
    back = mm_to_feet(100.0)
    n = len(ends)

    def dot(a, b):
        return a[0] * b[0] + a[1] * b[1]

    def ok_pair(i, j):
        return ends[i]["run"] != ends[j]["run"] and ends[i].get("layer") == ends[j].get("layer")

    straight = []
    cands = []
    for i in range(n):
        ei = ends[i]
        for j in range(i + 1, n):
            ej = ends[j]
            if not ok_pair(i, j):
                continue
            d = dot(ei["out"], ej["out"])
            v = (ej["pt"][0] - ei["pt"][0], ej["pt"][1] - ei["pt"][1])
            if d < -0.96:
                gap = dot(v, ei["out"])
                lat = abs(v[0] * ei["out"][1] - v[1] * ei["out"][0])
                lat_tol = mm_to_feet(lat_mm + 0.5 * abs(ei["w_mm"] - ej["w_mm"]))
                if -ovl <= gap <= gap_max and lat <= lat_tol:
                    pt = ((ei["pt"][0] + ej["pt"][0]) / 2.0, (ei["pt"][1] + ej["pt"][1]) / 2.0)
                    straight.append((i, j, pt, max(gap, 0.0) + lat))
                    cands.append((2, max(gap, 0.0) + lat, "straight", [i, j], pt))
            elif d < 0.3:
                m = _ray_meet(ei["pt"], ei["out"], ej["pt"], ej["out"])
                # A drawn corner stops about half a width short of the bend; longer legs mean two
                # unrelated ducts whose rays merely cross.
                leg_ij = min(leg, mm_to_feet(max(ei["w_mm"], ej["w_mm"]) + 600.0))
                if m and -back <= m[0] <= leg_ij and -back <= m[1] <= leg_ij:
                    pt = (ei["pt"][0] + ei["out"][0] * m[0], ei["pt"][1] + ei["out"][1] * m[0])
                    cands.append((2, max(m[0], 0.0) + max(m[1], 0.0), "elbow", [i, j], pt))

    for i, j, mid, cost in straight:
        ax = ends[i]["out"]
        max_main_w = max(ends[i]["w_mm"], ends[j]["w_mm"])
        gap_ft = dot((ends[j]["pt"][0] - ends[i]["pt"][0], ends[j]["pt"][1] - ends[i]["pt"][1]), ax)
        gap_mm = feet_to_mm(gap_ft)
        half = abs(gap_ft) / 2.0
        hits = []
        for k in range(n):
            if k in (i, j) or not ok_pair(i, k) or not ok_pair(j, k):
                continue
            ek = ends[k]
            wider = ek["w_mm"] > max_main_w + 1.0
            # A branch wider than the main is a mis-read, except a bullhead stem fitting in the gap.
            if wider and ek["w_mm"] > gap_mm + 100.0:
                continue
            if abs(dot(ek["out"], ax)) > 0.3:
                continue
            m = _ray_meet(ek["pt"], ek["out"], mid, ax)
            back_k = mm_to_feet(max_main_w / 2.0 + 100.0) if wider else back
            if not m or not (-back_k <= m[0] <= leg):
                continue
            # The branch must land on the joint: within half the gap plus half its own width.
            if abs(m[1]) <= half + mm_to_feet(ek["w_mm"] / 2.0 + 50.0):
                pt_k = (mid[0] + ax[0] * m[1], mid[1] + ax[1] * m[1])
                if wider:
                    cands.append((1, cost + abs(m[0]), "bullhead", [k, i, j], pt_k))
                else:
                    hits.append((m[0], k, pt_k))
        hits.sort()
        for s, k, pt in hits:
            cands.append((1, cost + s, "tee", [i, j, k], pt))
        for a in range(len(hits)):
            for b in range(a + 1, len(hits)):
                ka, kb = hits[a][1], hits[b][1]
                if dot(ends[ka]["out"], ends[kb]["out"]) < -0.96:
                    cands.append((0, cost + hits[a][0] + hits[b][0], "cross", [i, j, ka, kb], hits[a][2]))

    for hint in elbow_hints or ():
        reach = mm_to_feet(0.5 * hint["w_mm"] + 100.0)
        picked = []
        for p in (hint["p1"], hint["p2"]):
            best = None
            for k in range(n):
                if ends[k].get("layer") != hint["layer"]:
                    continue
                d = dist_2d(ends[k]["pt"], p)
                if d <= reach and (best is None or d < best[0]):
                    best = (d, k)
            picked.append(best)
        if picked[0] is None or picked[1] is None:
            continue
        i, j = picked[0][1], picked[1][1]
        if not ok_pair(i, j):
            continue
        m = _ray_meet(ends[i]["pt"], ends[i]["out"], ends[j]["pt"], ends[j]["out"])
        # The bend sits at the drawn elbow: no further from either end than the elbow is long.
        leg_max = dist_2d(hint["p1"], hint["p2"]) + reach
        if not m or not (-back <= m[0] <= leg_max and -back <= m[1] <= leg_max):
            continue
        pt = (ends[i]["pt"][0] + ends[i]["out"][0] * m[0], ends[i]["pt"][1] + ends[i]["out"][1] * m[0])
        cands.append((-1, picked[0][0] + picked[1][0], "elbow", [i, j], pt))

    cands.sort(key=lambda c: (c[0], c[1]))
    used = set()
    links = []
    for _, _, kind, idx, pt in cands:
        if any(k in used for k in idx):
            continue
        used.update(idx)
        links.append({"kind": kind, "ends": idx, "pt": pt})
    return links


# ---------------------------------------------------------------------------
# Roadmap Packages A-D: size table check, 1-click trace, per-seg elev, 2D preview, existing link
# ---------------------------------------------------------------------------

def resolve_chain_size(ch, layer_overrides=None, default_dia_mm=0.0):
    """Return (dia_mm, source) with priority: override > text/route > layer > default."""
    if ch.get("override_dia_mm") is not None:
        return float(ch["override_dia_mm"]), "override"
    if ch.get("text_dia_mm"):
        return float(ch["text_dia_mm"]), (ch.get("text_dia_src") or "text")
    ov = (layer_overrides or {}).get(ch.get("layer") or "0") or {}
    if ov.get("dia_mm") is not None:
        return float(ov["dia_mm"]), "layer"
    return float(default_dia_mm or 0.0), "default"


def check_pipe_sizes_against_table(chains, nominal_sizes, layer_overrides=None, default_dia_mm=0.0, tol_mm=0.5):
    """Annotate chains with resolved_dia_mm/size_source/size_out_of_table; return sorted bad sizes."""
    sizes = sorted(float(s) for s in (nominal_sizes or ()) if s and s > 0.0)
    bad = set()
    for ch in chains or ():
        dia, src = resolve_chain_size(ch, layer_overrides=layer_overrides, default_dia_mm=default_dia_mm)
        ch["resolved_dia_mm"] = dia
        ch["size_source"] = src
        out = bool(sizes and dia > 0.0 and min(abs(dia - s) for s in sizes) > tol_mm)
        ch["size_out_of_table"] = out
        if out:
            bad.add(round(dia, 1))
    return sorted(bad)


def _segment_grid_cells(ax, ay, bx, by, cell_ft):
    """Exact 2D DDA grid traversal: yield every (gx, gy) cell the segment passes through."""
    gx = int(math.floor(ax / cell_ft))
    gy = int(math.floor(ay / cell_ft))
    gx_end = int(math.floor(bx / cell_ft))
    gy_end = int(math.floor(by / cell_ft))
    cells = [(gx, gy)]
    if gx == gx_end and gy == gy_end:
        return cells
    dx = bx - ax
    dy = by - ay
    step_x = 1 if dx > 0.0 else (-1 if dx < 0.0 else 0)
    step_y = 1 if dy > 0.0 else (-1 if dy < 0.0 else 0)
    if step_x != 0:
        next_x = (gx + (1 if step_x > 0 else 0)) * cell_ft
        t_max_x = (next_x - ax) / dx
        t_delta_x = cell_ft / abs(dx)
    else:
        t_max_x = float("inf")
        t_delta_x = float("inf")
    if step_y != 0:
        next_y = (gy + (1 if step_y > 0 else 0)) * cell_ft
        t_max_y = (next_y - ay) / dy
        t_delta_y = cell_ft / abs(dy)
    else:
        t_max_y = float("inf")
        t_delta_y = float("inf")
    max_steps = abs(gx_end - gx) + abs(gy_end - gy) + 2
    for _ in range(max_steps):
        if gx == gx_end and gy == gy_end:
            break
        if t_max_x <= t_max_y:
            t_max_x += t_delta_x
            gx += step_x
        else:
            t_max_y += t_delta_y
            gy += step_y
        cells.append((gx, gy))
    return cells


def trace_connected_segments(segments, seed_pts, knit_mm=5.0, pick_tol_mm=300.0, allowed_layers=None):
    """Trace segments connected to `seed_pts` within `allowed_layers | seed_layers` via exact DDA grid BFS."""
    segs = list(segments or ())
    if not segs or not seed_pts:
        return [], set()

    pick_ft = mm_to_feet(max(float(pick_tol_mm), 10.0))
    tol_ft = max(mm_to_feet(knit_mm), mm_to_feet(1.0))
    cell_ft = max(tol_ft, mm_to_feet(250.0))
    allowed_set = set(allowed_layers) if allowed_layers is not None else None

    seed_indices = []
    seed_layers = set()
    for pt in seed_pts:
        best_i, best_d = None, pick_ft
        for idx, seg in enumerate(segs):
            if allowed_set and (seg.get("layer") or "0") not in allowed_set:
                continue
            d = dist_point_to_seg_2d(pt, seg["a"], seg["b"])
            if d <= best_d:
                best_d = d
                best_i = idx
        if best_i is not None:
            seed_indices.append(best_i)
            seed_layers.add(segs[best_i].get("layer") or "0")

    if not seed_indices:
        return [], set()

    walk_layers = (allowed_set | seed_layers) if allowed_set is not None else None

    def _group(seg):
        layer = seg.get("layer") or "0"
        if allowed_set is not None and layer not in allowed_set:
            return ("layer", layer)
        sid = seg.get("sys_id")
        return ("sys", sid) if sid is not None else ("layer", layer)

    seg_cells = {}
    grid = {}
    for idx, seg in enumerate(segs):
        layer = seg.get("layer") or "0"
        if walk_layers is not None and layer not in walk_layers:
            continue
        cells = _segment_grid_cells(seg["a"][0], seg["a"][1], seg["b"][0], seg["b"][1], cell_ft)
        seg_cells[idx] = cells
        grp = _group(seg)
        for gx, gy in cells:
            grid.setdefault((grp, gx, gy), []).append(idx)

    def _segs_touch(i, j):
        si, sj = segs[i], segs[j]
        ia, ib = si["a"], si["b"]
        ja, jb = sj["a"], sj["b"]
        if (dist_2d(ia, ja) <= tol_ft or dist_2d(ia, jb) <= tol_ft or
                dist_2d(ib, ja) <= tol_ft or dist_2d(ib, jb) <= tol_ft):
            return True
        if (dist_point_to_seg_2d(ia, ja, jb) <= tol_ft or dist_point_to_seg_2d(ib, ja, jb) <= tol_ft or
                dist_point_to_seg_2d(ja, ia, ib) <= tol_ft or dist_point_to_seg_2d(jb, ia, ib) <= tol_ft):
            return True
        return False

    visited = set(seed_indices)
    queue = list(seed_indices)
    head = 0
    while head < len(queue):
        cur = queue[head]
        head += 1
        sc = segs[cur]
        grp = _group(sc)
        cands = set()
        for gx, gy in seg_cells.get(cur, ()):
            for ox in (-1, 0, 1):
                for oy in (-1, 0, 1):
                    for j in grid.get((grp, gx + ox, gy + oy), ()):
                        if j not in visited:
                            cands.add(j)
        for j in cands:
            if _segs_touch(cur, j):
                visited.add(j)
                queue.append(j)

    traced = [segs[idx] for idx in sorted(visited)]
    return traced, seed_layers


_ELEV_BOTTOM_WORDS = ("BOP", "BOD", "B.O.P", "B.O.D", "BOT", "DAY")
_ELEV_CENTER_WORDS = ("COP", "C.O.P", "CL", "C/L", "CENTER", "TIM", "EL", "ELEV", "CAO DO")
_ELEV_TOP_WORDS = ("TOP", "T.O.P", "DINH")
_ELEV_IGNORE_WORDS = ("FFL", "SSL", "FSL", "SFL", "CEIL", "CLG", "CH", "SLAB", "SAN", "TRAN")

_ELEV_PREFIX_RE = re.compile(
    r"(?:^|[\s,;(/])"
    r"(B\.?O\.?[PD]|BOT|DAY|C\.?O\.?P|C/?L|CENTER|TIM|ELEV|EL|CAO\s*DO|T\.?O\.?P|DINH|FL)"
    r"\s*[:=]?\s*([+-]?\s*\d+(?:[.,]\d+)?)\s*(?:M|MM)?\b"
)
_ELEV_SIGNED_RE = re.compile(r"^\s*([+-])\s*(\d+(?:[.,]\d+)?)\s*(?:M|MM)?\s*$")


def parse_pipe_elev_text(text, allow_bare_signed=False):
    """Parse CAD pipe elevation note -> (elev_mm, ref) where ref is 'bottom'/'center'/'top'/None."""
    raw = str(text or "").strip()
    if not raw or "%" in raw:
        return None
    if parse_pipe_size_text(raw, strict_text=True) or parse_duct_size_text(raw):
        return None

    clean = mep_tools_core.strip_vi_accents(raw).upper()
    m = _ELEV_PREFIX_RE.search(clean)
    ref = None
    val_str = None
    if m:
        pfx = m.group(1).replace(" ", "")
        val_str = m.group(2).replace(" ", "").replace(",", ".")
        if pfx in _ELEV_BOTTOM_WORDS:
            ref = "bottom"
        elif pfx in _ELEV_CENTER_WORDS:
            ref = "center"
        elif pfx in _ELEV_TOP_WORDS:
            ref = "top"
        else:
            ref = None
    else:
        if not allow_bare_signed:
            return None
        tokens = set(re.split(r"[\s:;,+/()=-]+", clean))
        if any(w in tokens for w in _ELEV_IGNORE_WORDS):
            return None
        ms = _ELEV_SIGNED_RE.match(clean)
        if not ms:
            return None
        val_str = ms.group(1) + ms.group(2).replace(",", ".")

    try:
        val = float(val_str)
    except Exception:
        return None
    elev_mm = val * 1000.0 if abs(val) < 100.0 else val
    if elev_mm < -50000.0 or elev_mm > 100000.0:
        return None
    return (round(elev_mm, 1), ref)


def assign_pipe_elev_texts(chains, text_notes, max_dist_mm=1000.0, leader_tol_mm=400.0):
    """Set chain['text_elev_mm'] and chain['text_elev_ref'] from nearest BOP/COP/TOP/FL note."""
    max_dist_ft = mm_to_feet(max_dist_mm)
    leader_tol_ft = mm_to_feet(leader_tol_mm)
    best = {}
    for note in text_notes or ():
        nlayer = note.get("layer") or ""
        if nlayer and match_layer_keywords(nlayer, _NON_PIPE_NOTE_LAYERS):
            continue
        raw = note.get("text") or ""
        leader = note.get("leader_pt")
        parsed = parse_pipe_elev_text(raw, allow_bare_signed=bool(leader))
        if not parsed:
            continue
        target = leader or note["pt"]
        limit_ft = leader_tol_ft if leader else max_dist_ft
        prio = 0 if leader else 1
        hit, hit_d = None, limit_ft
        for idx, ch in enumerate(chains or ()):
            d = _chain_dist_2d(target, ch.get("points") or ())
            if d < hit_d:
                hit, hit_d = idx, d
        score = (prio, hit_d)
        if hit is not None and (hit not in best or score < best[hit][0]):
            best[hit] = (score, parsed[0], parsed[1], raw.strip())
    for idx, (_, elev_mm, elev_ref, raw_txt) in best.items():
        chains[idx]["text_elev_mm"] = elev_mm
        chains[idx]["text_elev_ref"] = elev_ref
        chains[idx]["elev_src"] = "text"
        chains[idx]["text_elev_raw"] = raw_txt
    return len(best)


def _chain_components(chains, knit_mm=5.0):
    """Group chain indices into connected components (same sys_id, touching endpoints)."""
    ends = []
    for ci, ch in enumerate(chains or ()):
        pts = ch.get("points") or ()
        if len(pts) < 2:
            continue
        sys_id = ch.get("sys_id")
        d0 = dist_2d(pts[0], pts[1])
        d1 = dist_2d(pts[-1], pts[-2])
        if d0 > 1e-9:
            ends.append({"ci": ci, "sys_id": sys_id, "pt": pts[0],
                         "out": ((pts[0][0] - pts[1][0]) / d0, (pts[0][1] - pts[1][1]) / d0)})
        if d1 > 1e-9:
            ends.append({"ci": ci, "sys_id": sys_id, "pt": pts[-1],
                         "out": ((pts[-1][0] - pts[-2][0]) / d1, (pts[-1][1] - pts[-2][1]) / d1)})

    nbrs = {}
    for knot in cluster_pipe_knots(
        [{"pipe_idx": e["ci"], "sys_id": e["sys_id"], "pt": e["pt"], "out_dir": e["out"]} for e in ends],
        knit_mm=knit_mm,
    ):
        for i in range(len(knot)):
            for j in range(i + 1, len(knot)):
                a, b = knot[i]["pipe_idx"], knot[j]["pipe_idx"]
                if a != b:
                    nbrs.setdefault(a, set()).add(b)
                    nbrs.setdefault(b, set()).add(a)

    seen = set()
    comps = []
    for ci in range(len(chains or ())):
        if ci in seen:
            continue
        comp = []
        q = [ci]
        seen.add(ci)
        head = 0
        while head < len(q):
            cur = q[head]
            head += 1
            comp.append(cur)
            for nxt in nbrs.get(cur, ()):
                if nxt not in seen:
                    seen.add(nxt)
                    q.append(nxt)
        comps.append(comp)
    return comps


def propagate_pipe_elevs_along_mains(chains, knit_mm=5.0, stats=None):
    """Propagate text elevations per connected same-system network; stop and flag conflicts."""
    if not chains:
        if stats is not None:
            stats["conflicts"] = 0
        return 0
    count = 0
    conflicts = 0
    for comp in _chain_components(chains, knit_mm=knit_mm):
        labeled = [ci for ci in comp if chains[ci].get("text_elev_mm") is not None]
        if not labeled:
            continue
        distinct = set((round(float(chains[ci]["text_elev_mm"]), 1), chains[ci].get("text_elev_ref"))
                       for ci in labeled)
        if len(distinct) > 1:
            conflicts += 1
            for ci in comp:
                chains[ci]["elev_conflict"] = True
            continue
        em = chains[labeled[0]]["text_elev_mm"]
        er = chains[labeled[0]].get("text_elev_ref")
        for ci in comp:
            if chains[ci].get("text_elev_mm") is None:
                chains[ci]["text_elev_mm"] = em
                chains[ci]["text_elev_ref"] = er
                chains[ci]["elev_src"] = "route"
                count += 1
    if stats is not None:
        stats["conflicts"] = conflicts
    return count


def unify_network_ceiling_elevations(chains, knit_mm=5.0):
    """Apply the lowest sampled ceiling elevation across each connected same-system network."""
    if not chains:
        return 0, 0
    found = 0
    missing = 0
    for comp in _chain_components(chains, knit_mm=knit_mm):
        targets = [ci for ci in comp if chains[ci].get("text_elev_mm") is None]
        if not targets:
            continue
        vals = [chains[ci]["ceiling_elev_mm"] for ci in targets if chains[ci].get("ceiling_elev_mm") is not None]
        if vals:
            low = min(vals)
            for ci in targets:
                chains[ci]["ceiling_elev_mm"] = low
                chains[ci]["ceiling_elev_ref"] = "top"
                chains[ci]["elev_src"] = "ceiling"
                chains[ci]["ceiling_missing"] = False
                found += 1
        else:
            for ci in targets:
                chains[ci]["ceiling_missing"] = True
                missing += 1
    return found, missing


def build_pipe_preview_model(chains, cfg, nominal_sizes=None, existing_lines=None,
                             existing_boxes=None, chain_overrides=None):
    """Build a pure 2D preview model (items, knots, bounds, counts) for the interactive canvas."""
    overrides = (cfg or {}).get("layer_overrides") or {}
    default_dia = float((cfg or {}).get("default_dia_mm") or 0.0)
    default_elev = float((cfg or {}).get("default_elev_mm") or 0.0)
    default_ref = (cfg or {}).get("elev_ref") or "center"
    knit_mm = float((cfg or {}).get("knit_mm") or 5.0)
    sizes = sorted(float(s) for s in (nominal_sizes or ()) if s and s > 0.0)
    ch_ovs = chain_overrides or {}
    # Absolute centre Z, as the build uses: level elevation + entered elevation + ref offset.
    base_z_ft = float((cfg or {}).get("base_z_ft") or 0.0)
    outer_map = (cfg or {}).get("outer_map") or {}

    def _centre_z_ft(elev_mm, elev_ref, dia_mm):
        outer = outer_map.get(round(dia_mm, 1)) or dia_mm
        return base_z_ft + mm_to_feet(elev_mm + center_offset_mm(elev_ref, outer))

    items = []
    endpoints = []
    min_x = min_y = float("inf")
    max_x = max_y = float("-inf")
    counts = {"ok": 0, "warn": 0, "edited": 0, "skip": 0, "dup": 0, "unsupported": 0}
    p_idx = 0

    for ci, ch in enumerate(chains or ()):
        pts = list(ch.get("points") or ())
        if len(pts) < 2:
            continue
        for pt in pts:
            min_x = min(min_x, pt[0])
            max_x = max(max_x, pt[0])
            min_y = min(min_y, pt[1])
            max_y = max(max_y, pt[1])

        layer = ch.get("layer") or "0"
        sys_id = ch.get("sys_id")
        ov = overrides.get(layer) or {}
        cov = ch_ovs.get(ci) or {}
        edited = bool(cov.get("dia_mm") is not None or cov.get("elev_mm") is not None or cov.get("skip"))

        if cov.get("dia_mm") is not None:
            dia_mm = float(cov["dia_mm"])
            size_src = "edit"
        else:
            dia_mm, size_src = resolve_chain_size(ch, layer_overrides=overrides, default_dia_mm=default_dia)

        out_of_table = bool(sizes and dia_mm > 0.0 and min(abs(dia_mm - s) for s in sizes) > 0.5)

        if cov.get("elev_mm") is not None:
            elev_mm = float(cov["elev_mm"])
            elev_ref = default_ref
            elev_src = "edit"
        elif ch.get("ceiling_elev_mm") is not None:
            elev_mm = float(ch["ceiling_elev_mm"])
            elev_ref = ch.get("ceiling_elev_ref") or "top"
            elev_src = ch.get("elev_src") or "ceiling"
        elif ch.get("text_elev_mm") is not None:
            elev_mm = float(ch["text_elev_mm"])
            elev_ref = ch.get("text_elev_ref") or default_ref
            elev_src = ch.get("elev_src") or "text"
        elif ov.get("elev_mm") is not None:
            elev_mm = float(ov["elev_mm"])
            elev_ref = default_ref
            elev_src = "layer"
        else:
            elev_mm = default_elev
            elev_ref = default_ref
            elev_src = "default"

        is_dup = False
        if existing_lines:
            z_ft = _centre_z_ft(elev_mm, elev_ref, dia_mm)
            seg_hits = 0
            seg_total = 0
            for k in range(len(pts) - 1):
                if feet_to_mm(dist_2d(pts[k], pts[k + 1])) < 5.0:
                    continue
                seg_total += 1
                if is_duplicate_segment((pts[k][0], pts[k][1], z_ft), (pts[k + 1][0], pts[k + 1][1], z_ft),
                                        existing_lines, boxes=existing_boxes):
                    seg_hits += 1
            is_dup = bool(seg_total and seg_hits == seg_total)

        notes = []
        if out_of_table:
            notes.append(u"Cỡ {:.0f} ngoài bảng PipeType".format(dia_mm))
        if ch.get("ceiling_missing"):
            notes.append(u"Không tìm thấy trần phía trên")
        if ch.get("elev_conflict"):
            notes.append(u"Xung đột cao độ chữ trên mạng")

        if cov.get("skip"):
            status = "skip"
        elif is_dup:
            status = "dup"
            notes.append(u"Trùng ống Revit đã có")
        elif notes:
            status = "warn"
        elif edited:
            status = "edited"
        else:
            status = "ok"

        counts[status] += 1
        items.append({
            "chain_idx": ci,
            "layer": layer,
            "sys_id": sys_id,
            "points": [(p[0], p[1]) for p in pts],
            "length_mm": float(ch.get("length_mm") or 0.0),
            "dia_mm": dia_mm,
            "size_source": size_src,
            "raw_text": ch.get("text_dia_raw") or "",
            "size_out_of_table": out_of_table,
            "elev_mm": elev_mm,
            "elev_ref": elev_ref,
            "elev_src": elev_src,
            "raw_elev": ch.get("text_elev_raw") or "",
            "status": status,
            "note": u"; ".join(notes),
            "skip": bool(cov.get("skip")),
        })

        if status not in ("skip", "dup"):
            # Knots only need a shared Z per elevation; a per-size ref offset would split tees.
            z_ft = base_z_ft + mm_to_feet(elev_mm)
            for k in range(len(pts) - 1):
                a, b = pts[k], pts[k + 1]
                seg_ft = dist_2d(a, b)
                if feet_to_mm(seg_ft) < 5.0:
                    continue
                dx = (b[0] - a[0]) / seg_ft
                dy = (b[1] - a[1]) / seg_ft
                endpoints.append({"pipe_idx": p_idx, "layer": layer, "sys_id": sys_id, "dia_mm": dia_mm,
                                  "pt": (a[0], a[1], z_ft), "out_dir": (-dx, -dy, 0.0)})
                endpoints.append({"pipe_idx": p_idx, "layer": layer, "sys_id": sys_id, "dia_mm": dia_mm,
                                  "pt": (b[0], b[1], z_ft), "out_dir": (dx, dy, 0.0)})
                p_idx += 1

    knots = []
    for knot in cluster_pipe_knots(endpoints, knit_mm=knit_mm):
        kind, _ = classify_pipe_knot(knot)
        k_kind = kind or "unsupported"
        if k_kind == "unsupported":
            counts["unsupported"] += 1
        knots.append({"pt": (knot[0]["pt"][0], knot[0]["pt"][1]), "kind": k_kind})

    bounds = (0.0, 0.0, 1.0, 1.0) if min_x == float("inf") else (min_x, min_y, max_x, max_y)
    return {"items": items, "knots": knots, "bounds": bounds, "counts": counts}


def world_to_canvas_transform(bounds, width, height, pad=20.0, zoom=1.0, pan_x=0.0, pan_y=0.0):
    """Compute (scale, ox, oy) mapping world (x, y) -> canvas (cx, cy) with Y flipped."""
    min_x, min_y, max_x, max_y = bounds
    span_x = max(max_x - min_x, 1e-6)
    span_y = max(max_y - min_y, 1e-6)
    usable_w = max(float(width) - 2.0 * float(pad), 20.0)
    usable_h = max(float(height) - 2.0 * float(pad), 20.0)
    base_scale = min(usable_w / span_x, usable_h / span_y)
    scale = base_scale * max(float(zoom), 0.05)
    cx_w = 0.5 * (min_x + max_x)
    cy_w = 0.5 * (min_y + max_y)
    ox = 0.5 * float(width) - cx_w * scale + float(pan_x)
    oy = 0.5 * float(height) + cy_w * scale + float(pan_y)
    return (scale, ox, oy)


def project_pt_2d(pt, transform):
    """Project world (x, y) to canvas (cx, cy) using transform from `world_to_canvas_transform`."""
    scale, ox, oy = transform
    return (pt[0] * scale + ox, oy - pt[1] * scale)


def plan_existing_pipe_connections(new_open_ends, existing_pipes, tol_mm=50.0, z_tol_mm=30.0, end_margin_mm=30.0):
    """Plan safe connections from new open ends to existing pipes of the EXACT SAME sys_id.

    `new_open_ends`: [{'pipe_idx': int, 'sys_id': int, 'pt': (x,y,z), 'out_dir': (dx,dy,dz), 'dia_mm': float}]
    `existing_pipes`: [{'id': any, 'sys_id': int, 'a': (x,y,z), 'b': (x,y,z), 'dia_mm': float,
                        'open_ends': [(x,y,z), ...]}]
    Returns {'end_to_end': [...], 'body_branches': [...]}.
    """
    tol_ft = mm_to_feet(tol_mm)
    z_tol_ft = mm_to_feet(z_tol_mm)
    margin_ft = mm_to_feet(end_margin_mm)
    min_body_ft = mm_to_feet(100.0)
    quant_ft = mm_to_feet(20.0)

    by_sys = {}
    for ex in existing_pipes or ():
        sid = ex.get("sys_id")
        if sid is not None:
            by_sys.setdefault(sid, []).append(ex)

    end_to_end = []
    used_new = set()
    used_ex_ends = set()

    # 1. End-to-end connections
    for ni, ne in enumerate(new_open_ends or ()):
        sid = ne.get("sys_id")
        if sid is None or sid not in by_sys:
            continue
        np = ne["pt"]
        best = None
        for ex in by_sys[sid]:
            r_tol = max(tol_ft, 0.5 * mm_to_feet(max(ne.get("dia_mm") or 0.0, ex.get("dia_mm") or 0.0)) + tol_ft)
            for ei, ep in enumerate(ex.get("open_ends") or ()):
                ekey = (ex["id"], ei)
                if ekey in used_ex_ends:
                    continue
                d_xy = dist_2d(np, ep)
                if d_xy <= r_tol and abs(np[2] - ep[2]) <= z_tol_ft:
                    if best is None or d_xy < best[0]:
                        best = (d_xy, ex, ei, ep)
        if best is not None:
            _, ex, ei, ep = best
            used_new.add(ni)
            used_ex_ends.add((ex["id"], ei))
            end_to_end.append({
                "new_pipe_idx": ne["pipe_idx"],
                "new_pt": np,
                "existing_id": ex["id"],
                "existing_pt": ep,
                "sys_id": sid,
            })

    # 2. Branch-to-body connections (grouped per existing pipe + 20mm spot -> tee or cross)
    grouped = {}
    for ni, ne in enumerate(new_open_ends or ()):
        if ni in used_new:
            continue
        sid = ne.get("sys_id")
        if sid is None or sid not in by_sys:
            continue
        np = ne["pt"]
        nd = ne["out_dir"]
        nlen = math.hypot(nd[0], nd[1])
        if nlen < 1e-9:
            continue
        ux_n, uy_n = nd[0] / nlen, nd[1] / nlen

        best = None
        for ex in by_sys[sid]:
            ea, eb = ex["a"], ex["b"]
            vx, vy = eb[0] - ea[0], eb[1] - ea[1]
            elen = math.hypot(vx, vy)
            if elen < min_body_ft:
                continue
            ux_e, uy_e = vx / elen, vy / elen
            if abs(ux_n * uy_e - uy_n * ux_e) < 0.5:
                continue
            t = ((np[0] - ea[0]) * ux_e + (np[1] - ea[1]) * uy_e) / elen
            along = t * elen
            if along < margin_ft or along > elen - margin_ft:
                continue
            px, py = ea[0] + vx * t, ea[1] + vy * t
            pz = ea[2] + (eb[2] - ea[2]) * t
            lat = dist_2d(np, (px, py))
            lat_lim = 0.5 * mm_to_feet(ex.get("dia_mm") or 0.0) + tol_ft
            if lat <= lat_lim and abs(np[2] - pz) <= z_tol_ft:
                if best is None or lat < best[0]:
                    best = (lat, ex, (px, py, pz))
        if best is not None:
            _, ex, proj = best
            gkey = (ex["id"], int(round(proj[0] / quant_ft)), int(round(proj[1] / quant_ft)))
            grouped.setdefault(gkey, {"existing_id": ex["id"], "sys_id": sid, "proj": proj, "branches": []})
            grouped[gkey]["branches"].append({
                "new_pipe_idx": ne["pipe_idx"],
                "new_pt": np,
                "out_dir": (ux_n, uy_n),
            })

    body_branches = []
    for g in grouped.values():
        brs = g["branches"]
        if len(brs) == 1:
            g["kind"] = "tee"
            body_branches.append(g)
        elif len(brs) == 2:
            d0, d1 = brs[0]["out_dir"], brs[1]["out_dir"]
            if d0[0] * d1[0] + d0[1] * d1[1] < -0.9:
                g["kind"] = "cross"
                body_branches.append(g)

    return {"end_to_end": end_to_end, "body_branches": body_branches}


def find_pipe_piece_at_2d(pipe_recs, ref_u2d, pt2d, z_ft, tol_mm=30.0, margin_mm=30.0, dz_mm=100.0, sys_id=None):
    """Find the parallel pipe record currently spanning `pt2d` in plan (e.g. after BreakCurve)."""
    tol_ft = mm_to_feet(tol_mm)
    margin_ft = mm_to_feet(margin_mm)
    dz_ft = mm_to_feet(dz_mm)
    rlen = math.hypot(ref_u2d[0], ref_u2d[1])
    if rlen < 1e-9:
        return None, None
    ux, uy = ref_u2d[0] / rlen, ref_u2d[1] / rlen
    best = None
    for rec in pipe_recs or ():
        if sys_id is not None and rec.get("sys_id") != sys_id:
            continue
        a, b = rec["a"], rec["b"]
        vx, vy = b[0] - a[0], b[1] - a[1]
        plen = math.hypot(vx, vy)
        if plen < 1e-6:
            continue
        if abs((vx / plen) * ux + (vy / plen) * uy) < 0.999:
            continue
        t = ((pt2d[0] - a[0]) * vx + (pt2d[1] - a[1]) * vy) / (plen * plen)
        if t * plen < margin_ft or (1.0 - t) * plen < margin_ft:
            continue
        ox = a[0] + vx * t
        oy = a[1] + vy * t
        oz = a[2] + (b[2] - a[2]) * t
        d_xy = dist_2d((ox, oy), pt2d)
        if d_xy <= tol_ft and abs(oz - z_ft) <= dz_ft:
            if best is None or d_xy < best[0]:
                best = (d_xy, rec, (ox, oy, oz))
    return (best[1], best[2]) if best else (None, None)
