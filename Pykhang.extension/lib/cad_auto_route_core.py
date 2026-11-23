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
    r"(?:[\u00d8\u00f8\u03a6\u03c6]|\b(?:DN|PHI|D))\s*[-:=]?\s*(\d{2,4})(?!\d)",
    re.IGNORECASE,
)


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


def parse_pipe_size_text(raw_text):
    """Parse nominal pipe diameter in mm from text or layer name (e.g. 'DN50', 'Ø32', 'D110')."""
    if not raw_text:
        return None
    try:
        txt = unicode(raw_text)
    except NameError:
        txt = str(raw_text)
    m = ROUND_SIZE_RE.search(txt)
    if m:
        val = float(m.group(1))
        if 10.0 <= val <= 2000.0:
            return val
    return None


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
    """Return True if at least one endpoint of segment a-b lies inside crop_box (min_x, min_y, max_x, max_y)."""
    if not crop_box:
        return True
    min_x, min_y, max_x, max_y = crop_box
    in_a = (min_x <= a[0] <= max_x) and (min_y <= a[1] <= max_y)
    in_b = (min_x <= b[0] <= max_x) and (min_y <= b[1] <= max_y)
    return in_a or in_b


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


def build_chains(segments, knit_mm=5.0, min_run_mm=50.0):
    """Weld segment endpoints within knit_mm and walk continuous chains per layer.

    `segments`: list of {'layer': str, 'a': (x,y,z), 'b': (x,y,z)} in feet.
    Returns list of {'layer': str, 'points': [(x,y,z), ...], 'length_mm': float}.
    """
    tol_ft = max(mm_to_feet(knit_mm), mm_to_feet(0.5))
    min_run_ft = mm_to_feet(max(min_run_mm, 1.0))

    nodes = []
    grid = {}

    def _node_of(pt):
        gx = int(math.floor(pt[0] / tol_ft))
        gy = int(math.floor(pt[1] / tol_ft))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                cell = grid.get((gx + dx, gy + dy))
                if not cell:
                    continue
                for idx in cell:
                    if dist_2d(nodes[idx], pt) <= tol_ft:
                        return idx
        new_idx = len(nodes)
        nodes.append(pt)
        grid.setdefault((gx, gy), []).append(new_idx)
        return new_idx

    edges = []
    touch = {}
    for seg in segments or ():
        n1 = _node_of(seg["a"])
        n2 = _node_of(seg["b"])
        if n1 == n2:
            continue
        eid = len(edges)
        edges.append({"u": n1, "v": n2, "layer": seg.get("layer") or "0"})
        touch.setdefault(n1, []).append(eid)
        touch.setdefault(n2, []).append(eid)

    used = [False] * len(edges)
    chains = []

    def _walk(start_node, first_eid):
        used[first_eid] = True
        layer = edges[first_eid]["layer"]
        e0 = edges[first_eid]
        nxt = e0["v"] if e0["u"] == start_node else e0["u"]
        pts = [nodes[start_node], nodes[nxt]]
        cur = nxt
        while True:
            adj = touch.get(cur, ())
            if len(adj) != 2:
                break
            cand = -1
            for eid in adj:
                if not used[eid] and edges[eid]["layer"] == layer:
                    cand = eid
                    break
            if cand < 0:
                break
            used[cand] = True
            ec = edges[cand]
            cur = ec["v"] if ec["u"] == cur else ec["u"]
            pts.append(nodes[cur])
        return layer, pts

    # Pass 1: start from endpoints or junctions (degree != 2)
    for nid, adj in sorted(touch.items()):
        if len(adj) == 2:
            continue
        for eid in adj:
            if used[eid]:
                continue
            layer, pts = _walk(nid, eid)
            simp = simplify_chain_2d(pts, tol_ft)
            total_ft = sum(dist_2d(simp[k], simp[k + 1]) for k in range(len(simp) - 1))
            if total_ft >= min_run_ft:
                chains.append({
                    "layer": layer,
                    "points": simp,
                    "length_mm": feet_to_mm(total_ft),
                })

    # Pass 2: remaining closed loops (degree == 2)
    for eid in range(len(edges)):
        if used[eid]:
            continue
        layer, pts = _walk(edges[eid]["u"], eid)
        simp = simplify_chain_2d(pts, tol_ft)
        total_ft = sum(dist_2d(simp[k], simp[k + 1]) for k in range(len(simp) - 1))
        if total_ft >= min_run_ft:
            chains.append({
                "layer": layer,
                "points": simp,
                "length_mm": feet_to_mm(total_ft),
            })

    return chains


def cluster_pipe_knots(endpoints, knit_mm=5.0):
    """Cluster pipe segment endpoints within knit_mm into knots.

    `endpoints`: list of dicts {'pipe_idx': int, 'pt': (x,y,z), 'out_dir': (dx,dy,dz)}
      where `out_dir` points from the opposite end of the pipe toward `pt`.
    Returns list of knot clusters (each a list of endpoint dicts with len >= 2).
    """
    tol_ft = max(mm_to_feet(knit_mm), mm_to_feet(1.0)) * 1.5
    used = [False] * len(endpoints)
    knots = []
    for i, ep in enumerate(endpoints):
        if used[i]:
            continue
        used[i] = True
        group = [ep]
        for j in range(i + 1, len(endpoints)):
            if used[j]:
                continue
            if endpoints[j]["pipe_idx"] == ep["pipe_idx"]:
                continue
            if mep_tools_core.vec_dist(ep["pt"], endpoints[j]["pt"]) <= tol_ft:
                used[j] = True
                group.append(endpoints[j])
        if len(group) >= 2:
            knots.append(group)
    return knots


def classify_pipe_knot(group):
    """Classify a knot of 2, 3, or 4 pipe endpoints into fitting type and ordered pair/triplet.

    Returns:
      - ('union', (ep0, ep1)) if 2 collinear endpoints (|180 - angle| <= 2 deg)
      - ('elbow', (ep0, ep1)) if 2 non-collinear endpoints
      - ('tee', (main1, main2, branch)) if 3 endpoints (main1 & main2 are the most opposite pair)
      - ('cross', (ep0, ep1, ep2, ep3)) if 4 endpoints
      - (None, ()) otherwise
    """
    count = len(group)
    if count == 2:
        d0 = group[0]["out_dir"]
        d1 = group[1]["out_dir"]
        dot = max(-1.0, min(1.0, mep_tools_core.vec_dot(d0, d1)))
        ang_deg = math.degrees(math.acos(dot))
        # Both out_dirs point into the knot: opposite pipes have out_dirs pointing against each other (ang ~ 180)
        if abs(180.0 - ang_deg) <= 2.0:
            return "union", (group[0], group[1])
        return "elbow", (group[0], group[1])
    if count == 3:
        best_pair = (0, 1)
        best_ang = -1.0
        for a in range(3):
            for b in range(a + 1, 3):
                dot = max(-1.0, min(1.0, mep_tools_core.vec_dot(group[a]["out_dir"], group[b]["out_dir"])))
                ang = math.acos(dot)
                if ang > best_ang:
                    best_ang = ang
                    best_pair = (a, b)
        c = 3 - best_pair[0] - best_pair[1]
        return "tee", (group[best_pair[0]], group[best_pair[1]], group[c])
    if count == 4:
        return "cross", (group[0], group[1], group[2], group[3])
    return None, ()


def preview_pipe_network(chains, knit_mm=5.0):
    """Compute dry-run preview statistics for pipe chains without creating Revit elements."""
    route_count = 0
    pipe_count = 0
    total_mm = 0.0
    endpoints = []

    for ch in chains or ():
        pts = ch.get("points") or ()
        if len(pts) < 2:
            continue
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
            endpoints.append({"pipe_idx": p_idx, "pt": (a[0], a[1], 0.0), "out_dir": (-dx, -dy, 0.0)})
            endpoints.append({"pipe_idx": p_idx, "pt": (b[0], b[1], 0.0), "out_dir": (dx, dy, 0.0)})

    elbows = 0
    tees = 0
    crosses = 0
    for knot in cluster_pipe_knots(endpoints, knit_mm=knit_mm):
        kind, _ = classify_pipe_knot(knot)
        if kind == "elbow":
            elbows += 1
        elif kind == "tee":
            tees += 1
        elif kind == "cross":
            crosses += 1

    return {
        "routes": route_count,
        "pipes": pipe_count,
        "total_m": total_mm / 1000.0,
        "elbows": elbows,
        "tees": tees,
        "crosses": crosses,
    }


def extract_rect_runs_from_polylines(polylines, min_w_mm=80.0, max_w_mm=2500.0, min_len_mm=300.0):
    """Detect closed rectangular 4-corner polylines representing duct segments.

    `polylines`: list of {'layer': str, 'points': [(x,y,z), ...], 'closed': bool} in feet.
    Returns list of duct run dicts:
      {'layer': str, 'a': (x,y,0), 'b': (x,y,0), 'w_mm': float, 'h_mm': 0.0, 'd_mm': 0.0, 'source': 'rect'}
    """
    runs = []
    for poly in polylines or ():
        pts = list(poly.get("points") or ())
        if len(pts) == 5 and dist_2d(pts[0], pts[-1]) <= mm_to_feet(15.0):
            pts = pts[:-1]
        elif len(pts) == 4 and not poly.get("closed", False):
            continue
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


def pair_parallel_duct_runs(segments, existing_runs=None,
                            min_w_mm=80.0, max_w_mm=2500.0, min_len_mm=250.0):
    """Pair parallel 2D CAD lines on the same layer into duct centerline runs with width w_mm.

    `segments`: list of {'layer': str, 'a': (x,y,z), 'b': (x,y,z)} in feet.
    Returns list of duct run dicts:
      {'layer': str, 'a': (x,y,0), 'b': (x,y,0), 'w_mm': float, 'h_mm': 0.0, 'd_mm': 0.0, 'source': 'pair'}
    """
    existing = list(existing_runs or ())
    cand = []
    for seg in segments or ():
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

    used = [False] * len(cand)
    runs = []

    for i in range(len(cand)):
        if used[i]:
            continue
        li = cand[i]
        best_j = -1
        best_score = float("inf")
        best_run = None

        for j in range(i + 1, len(cand)):
            if used[j]:
                continue
            lj = cand[j]
            if lj["layer"].lower() != li["layer"].lower():
                continue
            dot = abs(li["dir"][0] * lj["dir"][0] + li["dir"][1] * lj["dir"][1])
            if dot < 0.996:
                continue

            ux, uy = li["dir"]
            vx = lj["a"][0] - li["a"][0]
            vy = lj["a"][1] - li["a"][1]
            # 2D perpendicular distance
            perp_ft = abs(vx * (-uy) + vy * ux)
            w_mm = feet_to_mm(perp_ft)
            if w_mm < min_w_mm or w_mm > max_w_mm:
                continue

            len_i = dist_2d(li["a"], li["b"])
            t1 = (lj["a"][0] - li["a"][0]) * ux + (lj["a"][1] - li["a"][1]) * uy
            t2 = (lj["b"][0] - li["a"][0]) * ux + (lj["b"][1] - li["a"][1]) * uy
            lo = max(0.0, min(t1, t2))
            hi = min(len_i, max(t1, t2))
            ov_ft = hi - lo
            ov_mm = feet_to_mm(ov_ft)
            min_l = min(li["len_mm"], lj["len_mm"])
            if ov_mm < max(min_len_mm, min_l * 0.55):
                continue

            score = w_mm + abs(li["len_mm"] - lj["len_mm"]) * 0.25
            if score >= best_score:
                continue

            # Compute centerline between the overlapping projections
            p_lo_i = (li["a"][0] + ux * lo, li["a"][1] + uy * lo)
            p_hi_i = (li["a"][0] + ux * hi, li["a"][1] + uy * hi)
            # Signed normal from li to lj
            nx, ny = -uy, ux
            signed_perp = vx * nx + vy * ny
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


def assign_duct_size_texts(runs, text_notes, max_dist_mm=1500.0):
    """Match CAD text notes containing duct sizes (WxH or ØD) to nearest duct runs.

    `runs`: list of duct run dicts (modified in place and returned).
    `text_notes`: list of {'text': str, 'pt': (x,y,z)} in feet.
    """
    max_dist_ft = mm_to_feet(max_dist_mm)
    for note in text_notes or ():
        parsed = parse_duct_size_text(note.get("text"))
        if not parsed:
            continue
        pt = note["pt"]
        best_run = None
        best_d = max_dist_ft
        for r in runs:
            d = dist_point_to_seg_2d(pt, r["a"], r["b"])
            if d < best_d:
                best_d = d
                best_run = r
        if best_run is None:
            continue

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
    return runs
