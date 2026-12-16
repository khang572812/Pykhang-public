# -*- coding: utf-8 -*-
"""Khối 3D (ống, co, Tê/Y có đầu nong) cho hình minh họa kiểu nối. Module thuần."""
import math

import pipe_connect_scenes as scenes

SEGMENTS = 20
ARC_STEPS = 8
FLOOR_GAP = 1.2
_RING = [(math.cos(2.0 * math.pi * j / SEGMENTS), math.sin(2.0 * math.pi * j / SEGMENTS))
         for j in range(SEGMENTS)]


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _mul(a, s):
    return (a[0] * s, a[1] * s, a[2] * s)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _unit(a):
    n = math.sqrt(_dot(a, a))
    return (a[0] / n, a[1] / n, a[2] / n)


def _pt(p):
    return (float(p[0]), float(p[1]), float(p[2]))


def _close(a, b):
    return _dot(_sub(a, b), _sub(a, b)) < 1e-9


def _on_segment(p, a, b):
    ab, ap = _sub(b, a), _sub(p, a)
    t = _dot(ap, ab) / _dot(ab, ab)
    if not 0.01 < t < 0.99:
        return False
    off = _sub(ap, _mul(ab, t))
    return _dot(off, off) < 1e-9


def _perp(t):
    ref = (0.0, 0.0, 1.0) if abs(t[2]) < 0.9 else (1.0, 0.0, 0.0)
    return _unit(_cross(ref, t))


def _tube(role, centers, tangents, radius, cap_start=True, cap_end=True):
    pos, nor, tri = [], [], []
    u = _perp(tangents[0])
    prev = tangents[0]
    for c, t in zip(centers, tangents):
        axis = _cross(prev, t)
        s = math.sqrt(_dot(axis, axis))
        if s > 1e-9:
            k = _mul(axis, 1.0 / s)
            ang = math.atan2(s, _dot(prev, t))
            cs, sn = math.cos(ang), math.sin(ang)
            u = _add(_add(_mul(u, cs), _mul(_cross(k, u), sn)), _mul(k, _dot(k, u) * (1.0 - cs)))
        u = _unit(_sub(u, _mul(t, _dot(u, t))))
        prev = t
        w = _cross(t, u)
        for cs, sn in _RING:
            n = (u[0] * cs + w[0] * sn, u[1] * cs + w[1] * sn, u[2] * cs + w[2] * sn)
            pos.append((c[0] + n[0] * radius, c[1] + n[1] * radius, c[2] + n[2] * radius))
            nor.append(n)
    for i in range(len(centers) - 1):
        base = i * SEGMENTS
        for j in range(SEGMENTS):
            a = base + j
            b = base + (j + 1) % SEGMENTS
            tri += [a, b, a + SEGMENTS, b, b + SEGMENTS, a + SEGMENTS]
    caps = []
    if cap_start:
        caps.append((0, _mul(tangents[0], -1.0), False))
    if cap_end:
        caps.append((len(centers) - 1, tangents[-1], True))
    for ring, normal, is_end in caps:
        center = len(pos)
        pos.append(centers[ring])
        nor.append(normal)
        first = len(pos)
        pos.extend(pos[ring * SEGMENTS:(ring + 1) * SEGMENTS])
        nor.extend([normal] * SEGMENTS)
        for j in range(SEGMENTS):
            a, b = first + j, first + (j + 1) % SEGMENTS
            tri += [center, a, b] if is_end else [center, b, a]
    return {"role": role, "positions": pos, "normals": nor, "triangles": tri}


def _straight(role, a, b, radius, cap_start=True, cap_end=True):
    t = _unit(_sub(b, a))
    return _tube(role, [a, b], [t, t], radius, cap_start, cap_end)


def _fillet(prev_pt, corner, next_pt, bend_radius):
    d_in = _unit(_sub(corner, prev_pt))
    d_out = _unit(_sub(next_pt, corner))
    theta = math.acos(max(-1.0, min(1.0, _dot(d_in, d_out))))
    if theta < math.radians(1.0):
        return None
    trim = bend_radius * math.tan(theta / 2.0)
    a = _sub(corner, _mul(d_in, trim))
    n = _unit(_sub(d_out, _mul(d_in, _dot(d_out, d_in))))
    center = _add(a, _mul(n, bend_radius))
    centers, tangents = [], []
    for s in range(ARC_STEPS + 1):
        phi = theta * s / ARC_STEPS
        centers.append(_add(center, _add(_mul(n, -bend_radius * math.cos(phi)),
                                         _mul(d_in, bend_radius * math.sin(phi)))))
        tangents.append(_unit(_add(_mul(n, math.sin(phi)), _mul(d_in, math.cos(phi)))))
    return centers, tangents, a, _add(corner, _mul(d_out, trim)), d_in, d_out


def _chain(points, roles, radius, cap_start, cap_end, bend_role="elbow", bend_scale=1.0):
    solids = []
    starts, ends = [points[0]], []
    diameter = 2.0 * radius
    sock_len = 0.35 * diameter
    for i in range(1, len(points) - 1):
        bend = _fillet(points[i - 1], points[i], points[i + 1], diameter * bend_scale)
        if bend is None:
            ends.append(points[i])
            starts.append(points[i])
            continue
        centers, tangents, a, b, d_in, d_out = bend
        solids.append(_tube(bend_role, centers, tangents, radius * 1.12, False, False))
        if bend_role == "elbow":
            solids.append(_straight("elbow", _sub(a, _mul(d_in, sock_len)), a, radius * 1.2))
            solids.append(_straight("elbow", b, _add(b, _mul(d_out, sock_len)), radius * 1.2))
        ends.append(a)
        starts.append(b)
    ends.append(points[-1])
    last = len(roles) - 1
    for k, role in enumerate(roles):
        if _dot(_sub(ends[k], starts[k]), _sub(ends[k], starts[k])) < 1e-8:
            continue
        solids.append(_straight(role, starts[k], ends[k], radius,
                                cap_start=(k == 0 and cap_start), cap_end=(k == last and cap_end)))
    return solids


def _branch_fitting(kind, at, run_a, run_b, toward, r_run, r_out):
    axis = _unit(_sub(run_b, run_a))
    out = _unit(_sub(toward, at))
    cos = _dot(out, axis)
    x = axis if cos >= 0 else _mul(axis, -1.0)
    sin = math.sqrt(max(1e-6, 1.0 - cos * cos))
    d_run = 2.0 * r_run
    lean = abs(cos) > 0.2
    body_a = _sub(at, _mul(x, (1.1 if lean else 1.3) * d_run))
    body_b = _add(at, _mul(x, (1.5 if lean else 1.3) * d_run))
    parts = [
        _straight(kind, body_a, body_b, r_run * 1.12),
        _straight(kind, _sub(body_a, _mul(x, 0.3 * d_run)), body_a, r_run * 1.2),
        _straight(kind, body_b, _add(body_b, _mul(x, 0.3 * d_run)), r_run * 1.2),
    ]
    out_end = _add(at, _mul(out, r_run * 1.12 / sin + 0.5 * d_run))
    parts.append(_straight(kind, at, out_end, r_out * 1.12, cap_start=False))
    parts.append(_straight(kind, out_end, _add(out_end, _mul(out, 0.7 * r_out)), r_out * 1.2))
    return parts, out_end


def _paths(option):
    return dict((role, [_pt(p) for p in pts]) for role, pts in option["paths"])


def _box(role, lo, hi):
    (x0, y0, z0), (x1, y1, z1) = lo, hi
    faces = [
        ((1, 0, 0), [(x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1)]),
        ((-1, 0, 0), [(x0, y0, z0), (x0, y1, z0), (x0, y1, z1), (x0, y0, z1)]),
        ((0, 1, 0), [(x0, y1, z0), (x1, y1, z0), (x1, y1, z1), (x0, y1, z1)]),
        ((0, -1, 0), [(x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1)]),
        ((0, 0, 1), [(x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]),
        ((0, 0, -1), [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0)]),
    ]
    pos, nor, tri = [], [], []
    for n, quad in faces:
        n = _pt(n)
        quad = [_pt(q) for q in quad]
        if _dot(_cross(_sub(quad[1], quad[0]), _sub(quad[2], quad[0])), n) < 0:
            quad.reverse()
        base = len(pos)
        pos.extend(quad)
        nor.extend([n] * 4)
        tri += [base, base + 1, base + 2, base, base + 2, base + 3]
    return {"role": role, "positions": pos, "normals": nor, "triangles": tri}


def _build_trap(option):
    r = option["radius"]
    chain = [_pt(p) for p in option["chain"]]
    parts = [_box("unit", (-2.0, -1.1, -0.5), (0.0, 1.1, 1.0))]
    if not option.get("stub"):
        return parts + _chain(chain, ["route"] * (len(chain) - 1), r, False, True)
    p, s = _pt(option["stub"][0]), _pt(option["stub"][1])
    i = next(j for j, q in enumerate(chain) if _close(q, p))
    prev, nxt = chain[i - 1], chain[i + 1]
    d_stub = _unit(_sub(s, p))
    run_n, out_n = (prev, nxt) if _dot(_unit(_sub(prev, p)), d_stub) < -0.99 else (nxt, prev)
    tee, out_end = _branch_fitting("tee", p, s, run_n, out_n, r, r)
    first, second = chain[:i + 1], chain[i:]
    if out_n is prev:
        first[-1] = out_end
    else:
        second[0] = out_end
    parts += tee
    parts += _chain(first, ["route"] * (len(first) - 1), r, False, False)
    parts += _chain(second, ["route"] * (len(second) - 1), r, False, True)
    parts.append(_straight("route", p, s, r, False, False))
    parts.append(_straight("cap", s, _add(s, _mul(d_stub, 0.7 * r)), r * 1.25))
    return parts


def _ptrap_parts(option, r):
    p1, outdir = option["ptrap"]
    pts = [_pt(p) for p in scenes.ptrap_points(p1, outdir)]
    parts = _chain(pts, ["trap"] * (len(pts) - 1), r * 1.12, False, False, bend_role="trap", bend_scale=0.9)
    for end, nxt in ((pts[0], pts[1]), (pts[-1], pts[-2])):
        d = _unit(_sub(end, nxt))
        parts.append(_straight("trap", end, _add(end, _mul(d, 0.25)), r * 1.25))
    return parts, pts


def _smooth(points, bend=1.2):
    """Đường tim ống mềm: các đoạn thẳng nối bằng cung tròn, bán kính cung không vượt nửa đoạn kề."""
    def length(a, b):
        return math.sqrt(_dot(_sub(b, a), _sub(b, a)))

    centers, tangents = [points[0]], [_unit(_sub(points[1], points[0]))]
    for i in range(1, len(points) - 1):
        d_in = _unit(_sub(points[i], points[i - 1]))
        d_out = _unit(_sub(points[i + 1], points[i]))
        theta = math.acos(max(-1.0, min(1.0, _dot(d_in, d_out))))
        if theta < math.radians(1.0):
            continue
        room = 0.5 * min(length(points[i - 1], points[i]), length(points[i], points[i + 1]))
        radius = min(bend, room / math.tan(theta / 2.0))
        arc = _fillet(points[i - 1], points[i], points[i + 1], radius)
        centers += arc[0]
        tangents += arc[1]
    centers.append(points[-1])
    tangents.append(_unit(_sub(points[-1], points[-2])))
    return centers, tangents


def _build_sprinkler(option):
    r = option["radius"]
    main = [_pt(p) for p in option["paths"][0][1]]
    rigid = [_pt(p) for p in option["rigid"]]
    parts = [_straight("main", main[0], main[-1], option["radii"][0])]
    tee, out_end = _branch_fitting("tee", rigid[0], main[0], main[-1], rigid[1], option["radii"][0], r)
    parts += tee
    chain = [out_end] + rigid[1:]
    parts += _chain(chain, ["route"] * (len(chain) - 1), r, False, False)
    n0, n1 = _pt(option["nipple"][0]), _pt(option["nipple"][1])
    d = _unit(_sub(n1, n0))
    parts.append(_straight("nipple", n0, n1, r * 1.15))
    parts.append(_straight("nipple", _add(n0, _mul(d, 0.25)), _sub(n1, _mul(d, 0.25)), r * 1.45))
    centers, tangents = _smooth([_pt(p) for p in option["flex"]])
    parts.append(_tube("flex", centers, tangents, r * 1.05, False, False))
    head = _pt(option["head"])
    parts.append(_straight("head", _add(head, (0, 0, 0.5)), head, 0.2, True, False))
    parts.append(_straight("head", head, _add(head, (0, 0, -0.06)), 0.42))
    return parts


def build_solids(option):
    if option.get("kind") == "trap":
        return _build_trap(option)
    if option.get("kind") == "sprinkler":
        return _build_sprinkler(option)
    paths = _paths(option)
    r_main, r_branch = option.get("radii", (0.25, 0.25))
    radius = {"main": r_main, "branch": r_branch}
    fittings = [(kind, _pt(p)) for kind, p in option["fittings"]]
    trap_parts, trap_pts = _ptrap_parts(option, r_branch) if option.get("ptrap") else ([], [])
    route = paths.get("route")
    if not route:
        return [_straight(role, paths[role][0], paths[role][-1], radius[role]) for role in ("main", "branch")] \
            + trap_parts
    chain, roles = list(route), ["route"] * (len(route) - 1)
    joined, outlets = set(), []
    for at_start in (True, False):
        p = route[0] if at_start else route[-1]
        for role in ("main", "branch"):
            a, b = paths[role][0], paths[role][-1]
            if _close(a, p) or _close(b, p):
                far = b if _close(a, p) else a
                if at_start:
                    chain.insert(0, far)
                    roles.insert(0, role)
                else:
                    chain.append(far)
                    roles.append(role)
                joined.add(role)
                break
            if _on_segment(p, a, b):
                kind = next((k for k, q in fittings if _close(q, p) and k in ("wye", "tee")), "tee")
                outlets.append((at_start, kind, role, p))
                break

    solids = []
    caps = {True: True, False: True}
    for at_start, kind, role, p in outlets:
        toward = chain[1] if at_start else chain[-2]
        a, b = paths[role][0], paths[role][-1]
        parts, out_end = _branch_fitting(kind, p, a, b, toward, radius[role], r_branch)
        solids += parts
        chain[0 if at_start else -1] = out_end
        caps[at_start] = False
    if trap_pts:
        for at_start in (True, False):
            if _close(chain[0 if at_start else -1], trap_pts[-1]):
                caps[at_start] = False
    for role in ("main", "branch"):
        if role not in joined:
            solids.insert(0, _straight(role, paths[role][0], paths[role][-1], radius[role]))
    return solids + trap_parts + _chain(chain, roles, r_branch, caps[True], caps[False])


def _views(option):
    if option.get("camera"):
        return _unit(option["camera"])
    if option["view"] == "plan":
        return _unit((-0.35, -0.75, 1.5))
    return _unit((-0.9, -1.0, 0.7))


def make_camera(option, solids, width, height, margin=30.0, pad_right=None):
    look = _mul(_views(option), -1.0)
    right = _unit(_cross(look, (0.0, 0.0, 1.0)))
    up = _cross(right, look)
    pts = [p for s in solids for p in s["positions"]]
    dim = option.get("dim")
    if dim:
        pts += [_pt(dim[0]), _pt(dim[1])]
    rs = [_dot(p, right) for p in pts]
    us = [_dot(p, up) for p in pts]
    dim_side = option.get("dim_side") or (
        "left" if dim and _dot(_pt(dim[0]), right) < (max(rs) + min(rs)) / 2.0 else "right")
    if pad_right is None:
        pad_right = 84.0 if dim else 0.0
    span_r, span_u = max(rs) - min(rs), max(us) - min(us)
    scale = min((width - 2 * margin - pad_right) / span_r, (height - 2 * margin) / span_u)
    shift = pad_right / 2.0 / scale
    mid_r = (max(rs) + min(rs)) / 2.0 + (-shift if dim_side == "left" else shift)
    mid_u = (max(us) + min(us)) / 2.0
    center = _add(_mul(right, mid_r), _mul(up, mid_u))
    depth = max(_dot(p, look) for p in pts) - min(_dot(p, look) for p in pts)
    return {"look": look, "up": up, "right": right, "center": center,
            "position": _sub(center, _mul(look, depth + 50.0)),
            "scale": scale, "width": width, "height": height, "view_width": width / scale,
            "mid": (mid_r, mid_u), "dim_side": dim_side}


def to_screen(cam, pt):
    p = _pt(pt)
    x = cam["width"] / 2.0 + (_dot(p, cam["right"]) - cam["mid"][0]) * cam["scale"]
    y = cam["height"] / 2.0 - (_dot(p, cam["up"]) - cam["mid"][1]) * cam["scale"]
    return (round(x, 2), round(y, 2))


def floor_z(option):
    pts = [p for _, path in option["paths"] for p in path]
    return min(float(p[2]) for p in pts) - FLOOR_GAP * 2.0 * option.get("radii", (0.25, 0.25))[0]


def floor_corners(option):
    pts = [p for _, path in option["paths"] for p in path]
    z = floor_z(option)
    x0 = math.floor(min(p[0] for p in pts)) - 0.5
    x1 = math.ceil(max(p[0] for p in pts)) + 0.5
    y0 = math.floor(min(p[1] for p in pts)) - 0.5
    y1 = math.ceil(max(p[1] for p in pts)) + 0.5
    return [(x0, y0, z), (x1, y0, z), (x1, y1, z), (x0, y1, z)]


def _label(text, role, x, y, anchor):
    return {"kind": "text", "x": x, "y": y, "text": text, "anchor": anchor, "role": role,
            "size": 12, "bold": True}


def text_width(text, size=12):
    return 0.62 * size * len(text)


def _label_beyond(text, role, far, near, gap, width):
    dx, dy = far[0] - near[0], far[1] - near[1]
    n = max(math.hypot(dx, dy), 1e-6)
    x, y = far[0] + dx / n * gap, far[1] + dy / n * gap
    if abs(dx) < abs(dy) * 0.6:
        return _label(text, role, x, y, "center")
    w = text_width(text)
    if (dx < 0 and x - w < 4) or (dx >= 0 and x + w > width - 4):
        return _label(text, role, far[0], far[1] - gap - 6, "center")
    return _label(text, role, x, y - gap * 0.6, "right" if dx < 0 else "left")


def build_overlay(option, cam, layer):
    def s(p):
        return to_screen(cam, p)

    prims = []
    if layer == "under":
        (x0, y0, z), (x1, _, _), (_, y1, _), _ = floor_corners(option)
        x = x0
        while x <= x1 + 1e-6:
            prims.append({"kind": "path", "role": "grid", "pts": [s((x, y0, z)), s((x, y1, z))],
                          "width": 1.0, "dash": False})
            x += 1.0
        y = y0
        while y <= y1 + 1e-6:
            prims.append({"kind": "path", "role": "grid", "pts": [s((x0, y, z)), s((x1, y, z))],
                          "width": 1.0, "dash": False})
            y += 1.0
        for role, path in option["paths"]:
            prims.append({"kind": "path", "role": "shadow",
                          "pts": [s((p[0], p[1], z)) for p in path], "width": 4.0, "dash": False})
        for g in option.get("guides") or []:
            prims.append({"kind": "path", "role": "guide", "pts": [s(p) for p in g],
                          "width": scenes.ROLE_WIDTH["guide"], "dash": True})
        return prims

    if option.get("kind") == "trap":
        return _trap_overlay(option, s)
    if option.get("kind") == "sprinkler":
        return _sprinkler_overlay(option, cam, s)

    for g in option.get("ghosts") or []:
        prims.append({"kind": "path", "role": "ghost", "pts": [s(p) for p in g], "width": 2.0, "dash": True})

    dim = option.get("dim")
    if dim:
        lo, hi = s(dim[0]), s(dim[1])
        prims.append({"kind": "path", "role": "dim", "pts": [lo, hi], "width": 1.4, "dash": False})
        for p in (lo, hi):
            prims.append({"kind": "path", "role": "dim", "pts": [(p[0] - 6, p[1]), (p[0] + 6, p[1])],
                          "width": 1.4, "dash": False})
        left = cam.get("dim_side") == "left"
        prims.append({"kind": "text", "x": lo[0] + (-9 if left else 9), "y": (lo[1] + hi[1]) / 2.0,
                      "text": dim[2], "anchor": "right" if left else "left", "role": "dim",
                      "size": 12, "bold": True})

    paths = _paths(option)
    main, br = paths["main"], paths["branch"]
    route = paths.get("route") or ([_pt(scenes.ptrap_points(*option["ptrap"])[0])] if option.get("ptrap")
                                   else [main[0]])
    r_px = option.get("radii", (0.25, 0.25))[0] * cam["scale"]
    m0, m1 = s(main[0]), s(main[-1])
    labels = option["labels"]
    if abs(m1[0] - m0[0]) < abs(m1[1] - m0[1]) * 0.6:
        prims.append(_label_beyond(labels["main"], "main", m0, m1, r_px + 14, cam["width"]))
    else:
        prims.append(_label(labels["main"], "main", m0[0], m0[1] + r_px + 16, "left"))
    if option.get("flow"):
        dx, dy = m1[0] - m0[0], m1[1] - m0[1]
        k = (r_px + 12.0) / max(math.hypot(dx, dy), 1e-6)
        prims.append({"kind": "arrow", "x": m1[0] + dx * k, "y": m1[1] + dy * k, "dx": dx, "dy": dy})

    def gap(p):
        return min(_dot(_sub(p, q), _sub(p, q)) for q in route)

    far, near = (br[0], br[-1]) if gap(br[0]) >= gap(br[-1]) else (br[-1], br[0])
    prims.append(_label_beyond(labels["branch"], "branch", s(far), s(near), r_px + 14, cam["width"]))

    prims += _clicks(option["clicks"], paths, s)
    prims.append({"kind": "text", "x": 8, "y": 6, "text": u"3D", "anchor": "left", "role": "guide",
                  "size": 11, "bold": True})
    return prims


def _clicks(clicks, paths, s):
    out = []
    for n, (role, t) in enumerate(clicks, 1):
        if role == "pt":
            x, y = s(t)
        else:
            a, b = paths[role][0], paths[role][-1]
            x, y = s(_add(a, _mul(_sub(b, a), t)))
        out.append({"kind": "click", "x": x, "y": y, "n": n})
    return out


def _dim_labels(dims, s, center):
    prims = []
    cx, cy = center
    for name, a, b, mm in dims:
        pa, pb = s(a), s(b)
        mx, my = (pa[0] + pb[0]) / 2.0, (pa[1] + pb[1]) / 2.0
        dx, dy = pb[0] - pa[0], pb[1] - pa[1]
        n = max(math.hypot(dx, dy), 1e-6)
        nx, ny = -dy / n, dx / n
        if nx * (mx - cx) + ny * (my - cy) < 0:
            nx, ny = -nx, -ny
        x, y = mx + nx * 18, my + ny * 18
        anchor = "center" if abs(nx) < 0.5 else ("left" if nx > 0 else "right")
        prims.append(_label(u"%s = %g" % (name, float(mm)), "dim", x, y, anchor))
    return prims


def _sprinkler_overlay(option, cam, s):
    pts = [s(p) for p in option["rigid"] + list(option["flex"])]
    center = (sum(p[0] for p in pts) / len(pts) + 40, sum(p[1] for p in pts) / len(pts))
    prims = _dim_labels(option["dims"], s, center)
    main = option["paths"][0][1]
    m0 = s(main[0])
    prims.append(_label(u"ỐNG CHÍNH", "main", m0[0], m0[1] + 0.25 * cam["scale"] + 16, "left"))
    head = s(option["head"])
    prims.append(_label(u"ĐẦU PHUN", "head", head[0], head[1] + 22, "center"))
    nip = s(option["nipple"][1])
    prims.append(_label(u"KÉP", "nipple", nip[0] + 12, nip[1], "left"))
    crown = s(option["flex"][len(option["flex"]) // 2])
    text = u"ống mềm" if option["mode"] == 3 else u"ống mềm · vồng %g" % float(option["arch"])
    prims.append(_label(text, "flex", crown[0], crown[1] - 16 if crown[1] > 30 else crown[1] + 22, "center"))
    prims += _clicks((("pt", option["head"]), ("pt", option["tee"])), {}, s)
    prims.append({"kind": "text", "x": 8, "y": 6, "text": u"3D", "anchor": "left", "role": "guide",
                  "size": 11, "bold": True})
    return prims


def _trap_overlay(option, s):
    prims = []
    loop = [s(p) for p in option["chain"][1:5]]
    cx = sum(p[0] for p in loop) / 4.0
    cy = sum(p[1] for p in loop) / 4.0
    for name, a, b, mm in option["dims"]:
        pa, pb = s(a), s(b)
        mx, my = (pa[0] + pb[0]) / 2.0, (pa[1] + pb[1]) / 2.0
        dx, dy = pb[0] - pa[0], pb[1] - pa[1]
        n = max(math.hypot(dx, dy), 1e-6)
        nx, ny = -dy / n, dx / n
        if nx * (mx - cx) + ny * (my - cy) < 0:
            nx, ny = -nx, -ny
        if name == "A":
            nx, ny = 0.0, 1.0
        x, y = mx + nx * 18, my + ny * 18
        anchor = "center" if abs(nx) < 0.5 else ("left" if nx > 0 else "right")
        prims.append(_label(u"%s = %g" % (name, float(mm)), "dim", x, y, anchor))
    port = s((-1.0, 0.0, 1.0))
    prims.append(_label(u"FCU / AHU", "text", port[0], port[1] - 14, "center"))
    out = s(option["chain"][-1])
    prims.append(_label(u"dốc %g%%" % float(option["slope"]), "guide", out[0] - 4, out[1] + 16, "right"))
    if option.get("stub"):
        cap = s(option["stub"][1])
        anchor = "right" if cap[0] < cx else "left"
        prims.append(_label(u"Nắp xả cặn", "cap", cap[0] + (-10 if anchor == "right" else 10), cap[1] + 14, anchor))
    prims.append({"kind": "text", "x": 8, "y": 6, "text": u"3D", "anchor": "left", "role": "guide",
                  "size": 11, "bold": True})
    return prims
