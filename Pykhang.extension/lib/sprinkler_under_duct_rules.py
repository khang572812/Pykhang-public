# -*- coding: utf-8 -*-
"""Pure geometry for "sprinkler under duct": copy a sample branch to a clicked duct.

Points are (x, y, z) tuples in feet. A duct frame is taken at one point of the duct:
origin on the duct axis at the duct bottom, u along the duct (horizontal), v across.
Template nodes are stored in that frame so they follow the target duct's bottom,
width and direction: nodes under the duct keep their distance to the axis, nodes
outside it keep their distance to the duct edge.
"""
from __future__ import division, unicode_literals

import math

TOL = 1e-6


def _sub(a, b):
    return tuple(a[i] - b[i] for i in range(3))


def _dot(a, b):
    return sum(a[i] * b[i] for i in range(3))


def frame_at(p0, p1, point, height):
    """Duct frame at the axis point nearest ``point``: (origin, u, v)."""
    axis = _sub(p1, p0)
    flat = math.hypot(axis[0], axis[1])
    if flat < TOL:
        raise ValueError("Ống gió đứng: lệnh chỉ làm với ống gió nằm ngang hoặc dốc.")
    u = (axis[0] / flat, axis[1] / flat, 0.0)
    v = (-u[1], u[0], 0.0)
    span = axis[0] * axis[0] + axis[1] * axis[1]
    t = ((point[0] - p0[0]) * axis[0] + (point[1] - p0[1]) * axis[1]) / span
    t = max(0.0, min(1.0, t))
    origin = (p0[0] + axis[0] * t, p0[1] + axis[1] * t, p0[2] + axis[2] * t - height / 2.0)
    return origin, u, v


def to_local(frame, point):
    origin, u, v = frame
    d = _sub(point, origin)
    return (_dot(d, u), _dot(d, v), d[2])


def to_world(frame, local):
    origin, u, v = frame
    s, t, h = local
    return (origin[0] + u[0] * s + v[0] * t,
            origin[1] + u[1] * s + v[1] * t,
            origin[2] + h)


def learn(frame, half_width, route, level_z):
    """Template from a sample route [sprinkler port, corner..., open end] (world).

    The side holding the farthest node becomes +v; nodes outside the duct are
    stored relative to the edge. Nodes below the duct bottom keep their height
    to the bottom; nodes above it keep their height to the level, so the top of
    the branch stays at the main's elevation whatever the duct height.
    """
    if len(route) < 2:
        raise ValueError("Nhánh mẫu cần ít nhất một đoạn ống.")
    local = [to_local(frame, p) for p in route]
    s0 = local[0][0]
    far = max(local, key=lambda n: abs(n[1]))
    side = 1.0 if far[1] >= 0 else -1.0
    nodes = []
    for (s, t, h), p in zip(local, route):
        t *= side
        above = h > TOL
        height = p[2] - level_z if above else h
        if abs(t) > half_width + TOL:
            nodes.append((s - s0, abs(t) - half_width, height, 1.0 if t > 0 else -1.0, above))
        else:
            nodes.append((s - s0, t, height, 0.0, above))
    return nodes


def apply(frame, half_width, nodes, side, level_z):
    """World route for ``nodes`` on a duct; ``side`` (+1/-1) is the riser side."""
    side = 1.0 if side >= 0 else -1.0
    route = []
    for s, t, h, edge, above in nodes:
        across = (half_width + t) * edge if edge else t
        point = to_world(frame, (s, across * side, h))
        route.append((point[0], point[1], level_z + h) if above else point)
    return route


def click_side(frame, point):
    return 1.0 if to_local(frame, point)[1] >= 0 else -1.0


def rotation_angle(u_from, u_to):
    """Angle (radians) turning plan direction ``u_from`` into ``u_to``."""
    return math.atan2(u_from[0] * u_to[1] - u_from[1] * u_to[0],
                      u_from[0] * u_to[0] + u_from[1] * u_to[1])
