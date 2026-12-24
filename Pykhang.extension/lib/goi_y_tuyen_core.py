# -*- coding: utf-8 -*-
"""Gợi ý tuyến: xếp mặt cắt theo mẫu rồi tìm thứ tự ít tréo nhất trên mặt bằng (thuần, mm).

Hành lang được duỗi thẳng: s chạy dọc, y chạy ngang (dương về bên trái khi đi theo chiều s), z là cao độ.
Một tuyến là dict:
    k      khóa            ids    các ID Revit          label  tên hiện ra
    sys    duct|tray|busway|pipe|fire    big  ống gió lớn      w, h   bề ngang, cao kể cả bảo ôn
    y, z0, z1  chỗ đang đứng      s0, s1  hai đầu       locked giữ nguyên chỗ
    turns  [(s, phía +1/-1, bề ngang nhánh)]            mate   khóa tuyến đi cặp (cấp/hồi) hoặc None
    through (đầu s0, đầu s1): còn chạy thẳng ra ngoài đoạn đang xét hay không
"""
from __future__ import division

import re

import mep_rules

MAX_FREE = 10        # số tuyến (cặp tính là một) được xếp lại; quá mức này thì tính quá lâu
CUT = 10000          # một chỗ cắt ống gió lớn nặng hơn mọi chỗ tréo khác cộng lại
WATER = ("pipe", "fire")
ELECTRIC = ("tray", "busway")
BUSWAY = re.compile(u"(?<![a-z])bus[\\s_-]*(way|duct|bar)|(?<![a-z0-9])bw(?![a-z])|thanh dẫn", re.I)


class LayoutError(Exception):
    """Lỗi có câu giải thích cho người dùng."""


def use_rules(rules):
    """Đặt các số của bảng luật chung (``mep_rules.load``) cho những lần tính sau."""
    global EDGE, BEAM, GAP, GAP_TRAY_STACK, FCL, FCL_FIRE, GAPS
    EDGE, BEAM = rules["wall"], rules["beam"]            # cách tường hai bên, cách đáy dầm
    GAP, GAPS = rules["default"], rules["gaps"]
    GAP_TRAY_STACK = rules["tray_stack"]                 # dự án khác thì đặt corridor["tray_gap"]
    FCL, FCL_FIRE = rules["fcl"], rules["fcl_fire"]      # cách mặt trần


use_rules(mep_rules.load()[0])


def is_busway(names):
    """Busway thường vẽ bằng ống gió, chỉ nhận ra qua tên loại hoặc tên hệ."""
    return any(BUSWAY.search(n) for n in names if n)


def gap(a, b):
    """Khe tối thiểu giữa hai tuyến."""
    return GAPS[a["sys"], b["sys"]]


def bottom(run, corridor):
    """Mức thấp nhất đáy tuyến được xuống tới, None nếu không giới hạn."""
    limits = [corridor["floor"]] if corridor["floor"] is not None else []
    if corridor.get("fcl") is not None:
        limits.append(corridor["fcl"] + (FCL_FIRE if run["sys"] == "fire" else FCL))
    return max(limits) if limits else None


def stack_gap(upper, lower, corridor):
    both = upper["sys"] == lower["sys"] == "tray"
    return corridor.get("tray_gap", GAP_TRAY_STACK) if both else gap(upper, lower)


# ---------------------------------------------------------------- đếm chỗ tréo
def _spans(run, s):
    return (run["through"][0] or run["s0"] + 1.0 < s) and (run["through"][1] or s < run["s1"] - 1.0)


def _same_level(za, zb, a, b):
    """za, zb = (z0, z1). Hở đủ một khe theo chiều cao thì đi qua nhau được."""
    return min(za[1], zb[1]) - max(za[0], zb[0]) > 0.5 - gap(a, b)


def pair_hits(low, high):
    """Chỗ vướng khi tuyến low nằm dưới high trên mặt bằng và hai tuyến cùng cao độ."""
    hits = []

    def add(s, a, b, kind):
        hits.append(dict(s=s, a=a["k"], b=b["k"], kind=kind, cut=bool(b["big"] or (kind == "in" and a["big"]))))
    for a, b, side in ((low, high, 1), (high, low, -1)):
        for s, turn, width in a["turns"]:
            if turn != side:
                continue
            if _spans(b, s):
                add(s, a, b, "turn")
            elif any(t == side and abs(q - s) < (width + w) / 2.0 + GAP for q, t, w in b["turns"]):
                add(s, a, b, "same")
    for s, side, width in low["turns"]:  # hai tuyến rẽ vào nhau tại cùng một chỗ
        if side == 1 and not _spans(high, s) and any(
                t == -1 and not _spans(low, q) and abs(q - s) < (width + w) / 2.0 + GAP for q, t, w in high["turns"]):
            add(s, low, high, "same")
    for end in (0, 1):
        if low["through"][end] and high["through"][end]:
            # Ở đầu hành lang hai tuyến đang đứng ngược thứ tự thì phải đổi chỗ cho nhau.
            if low["y"] - high["y"] > 1.0 and _beside(low, high):
                add(max(low["s0"], high["s0"]) if end == 0 else min(low["s1"], high["s1"]), low, high, "in")
    return hits


def _beside(a, b):
    """Đang đứng cạnh nhau trên mặt bằng; chồng lên nhau thì chưa có thứ tự."""
    return abs(a["y"] - b["y"]) >= (a["w"] + b["w"]) / 2.0 - 1.0


def crossings(runs, place):
    """Mọi chỗ tréo của một cách xếp: place = {k: (y, z0, z1)}."""
    result = []
    for i, a in enumerate(runs):
        for b in runs[i + 1:]:
            pa, pb = place[a["k"]], place[b["k"]]
            if not _same_level(pa[1:], pb[1:], a, b):
                continue
            low, high = (a, b) if pa[0] <= pb[0] else (b, a)
            for hit in pair_hits(low, high):
                hit["y"] = (pa if hit["b"] == a["k"] else pb)[0]
                result.append(hit)
    return result


def score(hits):
    return sum(CUT if h["cut"] else 1 for h in hits)


# ---------------------------------------------------------------- hành lang duỗi thẳng
class Path(object):
    """Đường dọc hành lang (gãy khúc khi hành lang cong)."""

    def __init__(self, points):
        self.points, self.at = [points[0][:2]], [0.0]
        for p in points[1:]:
            length = _length(self.points[-1], p)
            if length > 1.0:
                self.points.append(p[:2])
                self.at.append(self.at[-1] + length)
        self.length = self.at[-1]

    def locate(self, p):
        """Điểm trên mặt bằng → (s, y); ngoài hai đầu thì kéo dài đoạn đầu, đoạn cuối."""
        best, last = None, len(self.points) - 2
        for i in range(last + 1):
            a, b = self.points[i], self.points[i + 1]
            size = self.at[i + 1] - self.at[i]
            ux, uy = (b[0] - a[0]) / size, (b[1] - a[1]) / size
            t = (p[0] - a[0]) * ux + (p[1] - a[1]) * uy
            c = max(t, 0.0) if i > 0 else t
            c = min(c, size) if i < last else c
            off = _length((a[0] + ux * c, a[1] + uy * c), p)
            if best is None or off < best[0] - 1e-6:
                best = off, self.at[i] + c, ux * (p[1] - a[1]) - uy * (p[0] - a[0])
        return best[1], best[2]

    def point(self, s, y):
        i = 0
        while i < len(self.points) - 2 and s > self.at[i + 1]:
            i += 1
        a, b = self.points[i], self.points[i + 1]
        size = self.at[i + 1] - self.at[i]
        ux, uy = (b[0] - a[0]) / size, (b[1] - a[1]) / size
        t = s - self.at[i]
        return a[0] + ux * t - uy * y, a[1] + uy * t + ux * y


def _length(a, b):
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5


def make_path(segments, right, up):
    """Nối các đoạn của tuyến dài nhất thành đường dọc hành lang, chiều s đi từ trái sang phải màn hình."""
    ends = [p[:2] for seg in segments for p in seg]
    a, b = max(((p, q) for p in ends for q in ends), key=lambda pq: _length(*pq))
    dx, dy = b[0] - a[0], b[1] - a[1]
    along = dx * right[0] + dy * right[1]
    if abs(along) <= 0.05 * _length(a, b):  # hành lang đứng trên màn hình: đi từ dưới lên
        along = dx * up[0] + dy * up[1]
    if along < 0:
        dx, dy = -dx, -dy
    key = lambda p: p[0] * dx + p[1] * dy  # noqa: E731
    points = []
    for seg in sorted(segments, key=lambda s: key(s[0]) + key(s[1])):
        points += sorted((p[:2] for p in seg), key=key)
    kept = points[:1]
    for p in points[1:]:
        if key(p) > key(kept[-1]):
            kept.append(p)
    return Path(kept)


def inside(p, polygon):
    hit, j = False, len(polygon) - 1
    for i in range(len(polygon)):
        (xi, yi), (xj, yj) = polygon[i][:2], polygon[j][:2]
        if (yi > p[1]) != (yj > p[1]) and p[0] < (xj - xi) * (p[1] - yi) / (yj - yi) + xi:
            hit = not hit
        j = i
    return hit


def _meet(a, b, c, d):
    """Hai đoạn thẳng ab, cd cắt nhau."""
    def side(p, q, r):
        return (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    return side(a, b, c) * side(a, b, d) < 0 and side(c, d, a) * side(c, d, b) < 0


def over_corridor(path, lo, hi, polygon):
    """Vật có hình chiếu polygon nằm trên hành lang hay không."""
    edges = list(zip(polygon, polygon[1:] + polygon[:1]))
    for s0, s1 in zip(path.at, path.at[1:]):
        s0, s1 = s0 + 1.0, s1 - 1.0
        strip = [path.point(s0, lo), path.point(s1, lo), path.point(s1, hi), path.point(s0, hi)]
        if any(inside(p, polygon) for p in strip) or any(inside(p, strip) for p in polygon):
            return True
        if any(_meet(a, b, c, d) for a, b in zip(strip, strip[1:] + strip[:1]) for c, d in edges):
            return True
    return False


def wall_side(path, points):
    """(s đầu, s cuối, y tim) nếu tường chạy dọc hành lang, không thì None."""
    spots = [path.locate(p) for p in points]
    s0, s1 = min(s for s, _y in spots), max(s for s, _y in spots)
    y0, y1 = min(y for _s, y in spots), max(y for _s, y in spots)
    if y1 - y0 > 0.1 * (s1 - s0) + 1.0:
        return None
    s0, s1 = max(s0, 0.0), min(s1, path.length)
    return (s0, s1, (y0 + y1) / 2.0) if s1 > s0 else None


# ---------------------------------------------------------------- nhóm đi liền
def make_units(runs):
    """Tuyến cấp và hồi đi cặp thành một nhóm, thứ tự trong cặp là thứ tự ít tréo hơn."""
    by_key, seen, units = dict((r["k"], r) for r in runs), set(), []
    for r in runs:
        if r["k"] in seen:
            continue
        mate = by_key.get(r.get("mate"))
        members = [r]
        if mate is not None and mate["k"] not in seen and mate is not r:
            members = min(([r, mate], [mate, r]), key=lambda m: score(pair_hits(m[0], m[1])))
        seen.update(m["k"] for m in members)
        width = sum(m["w"] for m in members) + sum(gap(a, b) for a, b in zip(members, members[1:]))
        units.append(dict(members=members, w=width, own=sum(score(pair_hits(a, b)) for a, b in zip(members, members[1:]))))
    return units


def _between(a, b):
    return sum(score(pair_hits(p, q)) for p in a["members"] for q in b["members"])


def _touch(a, b):
    return gap(a["members"][-1], b["members"][0])


def _keep(front, points, width, order, ends):
    """Chỉ giữ các cách không bị cách khác vừa ít tréo hơn vừa hẹp hơn.

    ends là hệ của tuyến ở hai mép: khe với tường, tuyến giữ chỗ tùy vào đó nên khác mép thì không so với nhau.
    """
    for c, w, _o, e in front:
        if e == ends and c <= points and w <= width + 1e-6:
            return
    front[:] = [f for f in front if f[3] != ends or not (points <= f[0] and width <= f[1] + 1e-6)]
    front.append((points, width, order, ends))


def best_orders(units):
    """Với mọi tập con: các thứ tự (y nhỏ đến lớn) đáng xét [(điểm tréo, bề rộng, thứ tự)], ít tréo nhất đứng đầu.

    Trả (bảng theo bitmask, add) với add[mask][j] là điểm tréo giữa tập mask nằm dưới và nhóm j nằm trên.
    """
    n, size = len(units), 1 << len(units)
    cost = [[_between(a, b) if a is not b else 0 for b in units] for a in units]
    touch = [[_touch(a, b) for b in units] for a in units]
    add = [[0] * n for _ in range(size)]
    for mask in range(1, size):
        i = next(k for k in range(n) if mask >> k & 1)
        add[mask] = [add[mask ^ 1 << i][j] + cost[i][j] for j in range(n)]
    first, last = [u["members"][0]["sys"] for u in units], [u["members"][-1]["sys"] for u in units]
    fronts = [dict() for _ in range(size)]
    for j, u in enumerate(units):
        fronts[1 << j][j] = [(u["own"], u["w"], (j,), (first[j], last[j]))]
    table = [[(0, 0.0, ())]]
    for mask in range(1, size):
        merged = []
        for k, front in sorted(fronts[mask].items()):
            for points, width, order, ends in front:
                _keep(merged, points, width, order, ends)
                for j in range(n):
                    if not mask >> j & 1:
                        _keep(fronts[mask | 1 << j].setdefault(j, []), points + add[mask][j] + units[j]["own"],
                              width + touch[k][j] + units[j]["w"], order + (j,), (ends[0], last[j]))
        fronts[mask] = None
        table.append(sorted(m[:3] for m in merged))
    return table, add


# ---------------------------------------------------------------- khoang trống trên mặt cắt
def bays(corridor, locked, members, z0, z1):
    """Khoảng y đặt được một lớp cao từ z0 tới z1: [(y0, vật bên dưới, y1, vật bên trên)].

    Vật là tuyến giữ chỗ phải chừa khe, u"wall" là tường, None là chỉ cần không trùng hình chiếu.
    """
    blocks = []
    kinds = set(m["sys"] for m in members)
    for r in locked:
        near = min(z1, r["z1"]) - max(z0, r["z0"]) > -max(stack_gap(r, m, corridor) for m in members)
        shadow = (r["sys"] in ELECTRIC and kinds & set(WATER) and z0 >= r["z0"] or    # nước chạy trên máng, busway
                  r["sys"] in WATER and kinds & set(ELECTRIC) and r["z0"] >= z0 or
                  "fire" in kinds and r["z0"] >= z0 or                               # PCCC hết chỗ treo
                  r["sys"] == "fire" and z0 >= r["z0"])
        if near or shadow:
            blocks.append((r["y"] - r["w"] / 2.0, r["y"] + r["w"] / 2.0, r if near else None))
    result, start, beside = [], corridor["lo"], u"wall"
    for a, b, run in sorted(blocks, key=lambda x: x[:2]):
        if a - start > 1.0:
            result.append((start, beside, a, run))
        if b > start:
            start, beside = b, run
    if corridor["hi"] - start > 1.0:
        result.append((start, beside, corridor["hi"], u"wall"))
    return result


def _pad(beside, member):
    return EDGE if beside == u"wall" else 0.0 if beside is None else gap(beside, member)


class _Layer(object):
    """Một lớp cao độ: tìm khoang và thứ tự cho các nhóm trong lớp."""

    def __init__(self, runs, corridor, locked, top):
        self.runs, self.locked = runs, locked
        small = max([r["h"] for r in runs if not r["big"]] or [r["h"] for r in runs])
        bottom = top - small  # cả bó chung một cao độ đáy để dùng chung giá đỡ, riêng ống gió lớn treo sát trên
        self.z = dict((r["k"], (top - r["h"], top) if r["h"] > small else (bottom, bottom + r["h"])) for r in runs)
        self.low, self.top = min(a for a, _b in self.z.values()), top
        self.units = make_units(runs)
        if len(self.units) > MAX_FREE:
            raise LayoutError(u"Đang có {} tuyến cần xếp, tối đa {}. Hãy tick «Giữ chỗ» bớt hoặc chọn ít tuyến hơn."
                              .format(len(self.units), MAX_FREE))
        self.bays = bays(corridor, locked, runs, self.low, self.top)
        self.table, self.add = best_orders(self.units)
        self.against = [self._against(u) for u in self.units]
        self.full = (1 << len(self.units)) - 1

    def _against(self, unit):
        """Điểm tréo với từng tuyến giữ chỗ khi nhóm nằm dưới / nằm trên nó."""
        row = []
        for r in self.locked:
            under = over = 0
            for m in unit["members"]:
                if _same_level(self.z[m["k"]], (r["z0"], r["z1"]), m, r):
                    under += score(pair_hits(m, r))
                    over += score(pair_hits(r, m))
            row.append((under, over))
        return row

    def _need(self, width, order, bay):
        first, last = self.units[order[0]]["members"][0], self.units[order[-1]]["members"][-1]
        return width + _pad(bay[1], first) + _pad(bay[3], last)

    def fit(self, mask, bay):
        """(điểm, bề rộng, thứ tự) ít tréo nhất của tập con còn lọt trong một khoang, None nếu không lọt."""
        for points, width, order in self.table[mask]:
            if self._need(width, order, bay) <= bay[2] - bay[0] + 0.01:
                middle = (bay[0] + bay[2]) / 2.0
                for i in order:
                    for r, (under, over) in zip(self.locked, self.against[i]):
                        points += under if r["y"] > middle else over
                return points, width, order
        return None

    def short(self):
        """Còn thiếu bao nhiêu bề rộng để gom vào một khoang."""
        lacks = [self._need(w, o, b) - (b[2] - b[0]) for b in self.bays for _p, w, o in self.table[self.full]]
        return min(lacks) if lacks else None

    def place(self, got, bay):
        """Xếp sát tường; khoang không giáp tường thì sát vật phía dưới."""
        _points, width, order = got
        members = [m for i in order for m in self.units[i]["members"]]
        y = bay[0] + _pad(bay[1], members[0])
        if bay[3] == u"wall" and bay[1] != u"wall":
            y = bay[2] - EDGE - width
        result, before = {}, None
        for m in members:
            y += gap(before, m) if before is not None else 0.0
            result[m["k"]] = (y + m["w"] / 2.0,) + self.z[m["k"]]
            y += m["w"]
            before = m
        return result

    def one_bay(self):
        """(điểm, bề rộng, chỗ) tốt nhất khi gom cả lớp vào một khoang."""
        found = [(got[0], got[1], n, got) for n, got in enumerate(self.fit(self.full, b) for b in self.bays) if got]
        if not found:
            return None
        points, width, n, got = min(found)
        return points, width, self.place(got, self.bays[n])

    def two_bays(self):
        best = None
        for n, low in enumerate(self.bays):
            for high in self.bays[n + 1:]:
                for mask in range(1, self.full):
                    a, b = self.fit(mask, low), self.fit(self.full ^ mask, high)
                    if a is None or b is None:
                        continue
                    value = a[0] + b[0] + sum(self.add[mask][j] for j in b[2]), a[1] + b[1]
                    if best is None or value < best[0]:
                        best = value, (a, low), (b, high)
        if best is None:
            return None
        place = self.place(*best[1])
        place.update(self.place(*best[2]))
        return best[0] + (place,)

    def best(self):
        found = [f for f in (self.one_bay(), self.two_bays()) if f]
        return min(found, key=lambda f: f[:2]) if found else None


# ---------------------------------------------------------------- các mẫu
def _option(name, note):
    return dict(name=name, note=note, ok=False, reason=u"", place={}, hits=[], cuts=0, count=0, layers=0, width=0.0)


def _rank(option):
    return option["cuts"], option["count"], option["layers"], option["width"]


def _finish(option, runs, place, corridor, layers):
    place = dict(place)
    place.update((r["k"], (r["y"], r["z0"], r["z1"])) for r in runs if r["locked"])
    option.update(place=place, layers=layers, hits=crossings(runs, place))
    option["cuts"], option["count"] = sum(1 for h in option["hits"] if h["cut"]), len(option["hits"])
    free = [r for r in runs if not r["locked"]]
    option["width"] = (max(place[r["k"]][0] + r["w"] / 2.0 for r in free) -
                       min(place[r["k"]][0] - r["w"] / 2.0 for r in free))
    limits = [(bottom(r, corridor), place[r["k"]][1]) for r in free]
    lack = max([limit - z0 for limit, z0 in limits if limit is not None] or [0.0])
    if lack > 0.5:
        option["reason"] = u"thiếu {:.0f} mm chiều cao".format(lack)
    else:
        bad = problems(place, runs, corridor)
        option["ok"], option["reason"] = not bad, bad[0] if bad else u""
    return option


def _too_narrow(option, layer):
    short = layer.short()
    option["reason"] = (u"không còn khoang trống" if short is None else
                        u"thiếu {:.0f} mm bề rộng".format(max(short, 1.0)))
    return option


def _stacks(free):
    """Các cách chia lớp từ trên xuống. PCCC ở lớp trên cùng để còn chỗ treo, ống nước không nằm trên máng."""
    pipes = [r for r in free if r["sys"] == "pipe"]
    tops = [r for r in free if r["sys"] == "fire"]
    loose, result = [r for r in free if r["sys"] not in WATER], []
    for mask in range(1 << len(loose)):
        second = [r for i, r in enumerate(loose) if mask >> i & 1]
        first = tops + [r for i, r in enumerate(loose) if not mask >> i & 1]
        if first and (second or pipes):
            result.append([first, second + pipes])
        if first and second and pipes:
            result.append([first, second, pipes])
    return result


def _stacked(option, runs, free, locked, corridor, count):
    """Cách xếp tốt nhất với đúng số lớp cao độ đã cho."""
    best, lacks, cache = None, None, {}
    for layers in _stacks(free):
        if len(layers) != count:
            continue
        top, place, above = corridor["beam"] - BEAM, {}, None
        for members in layers:
            if above is not None:
                top = above.low - max(stack_gap(u, w, corridor) for u in above.runs for w in members)
            key = top, tuple(m["k"] for m in members)
            if key not in cache:
                layer = _Layer(members, corridor, locked, top)
                cache[key] = layer, layer.best()
            layer, got = cache[key]
            if got is None:
                short = layer.short()
                lacks = short if lacks is None else min(lacks, short) if short is not None else lacks
                break
            place.update(got[2])
            above = layer
        else:
            found = _finish(_option(option["name"], option["note"]), runs, place, corridor, count)
            if best is None or (not found["ok"], _rank(found)) < (not best["ok"], _rank(best)):
                best = found
    if best is None:
        option["reason"] = (u"không còn khoang trống" if lacks is None else
                            u"thiếu {:.0f} mm bề rộng".format(max(lacks, 1.0)))
    return best or option


def suggest(runs, corridor):
    """[«Đang có», mẫu tốt nhất, ...]. corridor = dict(lo, hi, beam, floor hoặc None, fcl là mặt trần nếu có,
    tray_gap nếu khác luật chung)."""
    locked = [r for r in runs if r["locked"]]
    free = [r for r in runs if not r["locked"]]
    now = _option(u"Đang có", u"Cách xếp hiện tại trong model")
    now["place"] = dict((r["k"], (r["y"], r["z0"], r["z1"])) for r in runs)
    now["hits"] = crossings(runs, now["place"])
    now["cuts"], now["count"], now["ok"] = sum(1 for h in now["hits"] if h["cut"]), len(now["hits"]), True
    if len(free) < 2:
        raise LayoutError(u"Cần ít nhất 2 tuyến không giữ chỗ để xếp thứ tự.")
    layer = _Layer(free, corridor, locked, corridor["beam"] - BEAM)

    a = _option(u"Mẫu A: một lớp, gom một bên", u"Cả bó nằm cùng một khoang, cùng cao độ đáy")
    found = layer.one_bay()
    options = [_finish(a, runs, found[2], corridor, 1) if found else _too_narrow(a, layer)]

    if len(layer.bays) > 1:
        b = _option(u"Mẫu B: một lớp, chia hai bên", u"Bó chia hai bên tuyến giữ chỗ, cùng cao độ đáy")
        found = layer.two_bays()
        if found:
            _finish(b, runs, found[2], corridor, 1)
        else:
            b["reason"] = u"chia hai bên vẫn không lọt bề rộng"
        options.append(b)

    counts = set(len(layers) for layers in _stacks(free))
    if 2 in counts:
        c = _option(u"Mẫu C: hai lớp", u"Máng, PCCC lớp trên; ống nước lớp dưới")
        options.append(_stacked(c, runs, free, locked, corridor, 2))
    # Càng ít lớp càng tốt: chỉ đưa ba lớp khi các mẫu trên không lọt hoặc còn tréo nhiều hơn.
    fewest = min([(o["cuts"], o["count"]) for o in options if o["ok"]] or [None], key=lambda v: v or (0, 0))
    if 3 in counts and (fewest is None or fewest > (0, 0)):
        d = _option(u"Mẫu D: ba lớp, hẹp nhất", u"Máng chia hai tầng, ống nước dưới cùng")
        d = _stacked(d, runs, free, locked, corridor, 3)
        if d["ok"] and (fewest is None or (d["cuts"], d["count"]) < fewest) or fewest is None and d["reason"]:
            options.append(d)
    options.sort(key=lambda o: (not o["ok"],) + _rank(o))
    return [now] + options


def pick(options):
    """Cách hiện sẵn: mẫu lọt tốt nhất, trừ khi «Đang có» ít tréo hơn."""
    now, good = options[0], [o for o in options[1:] if o["ok"]]
    if not good or (now["cuts"], now["count"]) < (good[0]["cuts"], good[0]["count"]):
        return now
    return good[0]


def problems(place, runs, corridor):
    """Kiểm lại một cách xếp bằng luật khe hở; bỏ qua lỗi có sẵn giữa các tuyến giữ chỗ."""
    result = []
    for i, a in enumerate(runs):
        ya, a0, a1 = place[a["k"]]
        if not a["locked"]:
            if ya - a["w"] / 2.0 < corridor["lo"] + EDGE - 0.5 or ya + a["w"] / 2.0 > corridor["hi"] - EDGE + 0.5:
                result.append(u"{} quá sát tường".format(a["label"]))
            if a1 > corridor["beam"] - BEAM + 0.5:
                result.append(u"{} quá sát đáy dầm".format(a["label"]))
            if corridor["floor"] is not None and a0 < corridor["floor"] - 0.5:
                result.append(u"{} thấp hơn thông thủy".format(a["label"]))
            elif corridor.get("fcl") is not None and a0 < bottom(a, corridor) - 0.5:
                result.append(u"{} quá sát trần".format(a["label"]))
        for b in runs[i + 1:]:
            if a["locked"] and b["locked"]:
                continue
            yb, b0, b1 = place[b["k"]]
            side = abs(ya - yb) - (a["w"] + b["w"]) / 2.0
            rise = max(a0, b0) - min(a1, b1)
            upper, lower = (a, b) if a0 >= b0 else (b, a)
            if side < gap(a, b) - 0.5 and rise < stack_gap(upper, lower, corridor) - 0.5:
                result.append(u"{} và {} quá sát nhau".format(a["label"], b["label"]))
            elif side < -0.5 and lower["sys"] in ELECTRIC and upper["sys"] in WATER:
                result.append(u"{} chạy trên {}".format(upper["label"], lower["label"]))
            elif side < -0.5 and lower["sys"] == "fire":
                result.append(u"{} bị {} che chỗ treo".format(lower["label"], upper["label"]))
    return result
