# -*- coding: utf-8 -*-
"""Gợi ý tuyến: đọc các tuyến đang chọn, chỗ rẽ, dầm và tường của một đoạn hành lang (IronPython 2.7, Revit 2025).

Chỉ đọc, không mở Transaction. Bộ tính nằm ở ``goi_y_tuyen_core``.
"""
import time

from Autodesk.Revit import DB

import goi_y_tuyen_core as core
import soat_lien_core
import soat_lien_revit as engine

BIC = DB.BuiltInCategory
BIP = DB.BuiltInParameter
ScanError = engine.ScanError
LONG = 300.0         # mm: đoạn ngắn hơn coi như một phần của co, tê
JOG = 3000.0         # mm: đoạn chéo ngắn giữa hai nửa của cùng một tuyến
STEPS = 8            # số phụ kiện đi qua khi tìm nhánh rẽ
BIG_DUCT = 200000.0  # mm²: ống gió từ cỡ này mặc định giữ chỗ
SLOPE = 0.005        # dốc từ mức này là ống tự chảy, mặc định giữ chỗ
EDGE_OF_ROOM = 50.0  # mm: trần phòng bên lấn quá mép tường chừng này vẫn không phải trần hành lang
HEAD = 1800.0        # mm: kết cấu bắt đầu thấp hơn mức này là cột, vách


def _text(e, bip):
    param = e.get_Parameter(bip)
    return (param.AsString() or u"") if param is not None else u""


def _ends(e):
    """Hai đầu (mm) của đoạn ống thẳng, None nếu không phải."""
    curve = getattr(e.Location, "Curve", None) if isinstance(e, DB.MEPCurve) else None
    if not isinstance(curve, DB.Line):
        return None
    return engine._mm(curve.GetEndPoint(0)), engine._mm(curve.GetEndPoint(1))


def _flat(seg):
    return core._length(*seg)


def _is_flat(seg):
    return seg is not None and _flat(seg) > max(1.0, abs(seg[0][2] - seg[1][2]))


def _is_long(seg):
    return _is_flat(seg) and _flat(seg) >= LONG


class _Net(object):
    """Đi theo đầu nối từ một đoạn ống tới các đoạn ống dài nối với nó qua co, tê, van, đoạn đứng."""

    def __init__(self, doc, model, chosen):
        self.doc, self.model, self.chosen, self.segs = doc, model, set(chosen), {}

    def seg(self, key):
        if key not in self.segs:
            e = self.doc.GetElement(DB.ElementId(key))
            self.segs[key] = _ends(e) if e is not None else None
        return self.segs[key]

    def reach(self, key):
        found, seen, edge = [], set([key]), [key]
        for _ in range(STEPS):
            after = []
            for k in edge:
                for n in self.model.near(k):
                    if n in seen:
                        continue
                    seen.add(n)
                    if n in self.chosen or _is_long(self.seg(n)):
                        found.append(n)
                        continue
                    e = self.doc.GetElement(DB.ElementId(n))
                    if e is not None and e.Category is not None and \
                            e.Category.Id.Value != int(BIC.OST_MechanicalEquipment):
                        after.append(n)
            edge = after
        return found


def _angle_cos(a, b):
    ua, ub = [(s[1][0] - s[0][0], s[1][1] - s[0][1]) for s in (a, b)]
    return abs(ua[0] * ub[0] + ua[1] * ub[1]) / (_flat(a) * _flat(b))


def _follows(a, b):
    """b nối tiếp a chứ không chạy song song cạnh a."""
    size = _flat(a)
    ux, uy = (a[1][0] - a[0][0]) / size, (a[1][1] - a[0][1]) / size
    t = [(p[0] - a[0][0]) * ux + (p[1] - a[0][1]) * uy for p in b]
    return _shared((0.0, size), (min(t), max(t))) < 0.2 * min(size, _flat(b))


class _Sets(object):
    def __init__(self, keys):
        self.up = dict((k, k) for k in keys)

    def find(self, k):
        while self.up[k] != k:
            k = self.up[k]
        return k

    def join(self, a, b):
        self.up[self.find(a)] = self.find(b)

    def groups(self):
        result = {}
        for k in self.up:
            result.setdefault(self.find(k), []).append(k)
        return list(result.values())


def _span(path, segs):
    along = [path.locate(p)[0] for s in segs for p in s]
    return min(along), max(along)


def _shared(a, b):
    return min(a[1], b[1]) - max(a[0], b[0])


def _find_runs(net, keys, right, up):
    """(đường dọc hành lang, [các đoạn của từng tuyến], các ID không chạy dọc, các đoạn chéo nối hai nửa tuyến)."""
    sets = _Sets(keys)
    links = dict((k, net.reach(k)) for k in keys)
    for k in keys:
        for n in links[k]:
            if n in links and _angle_cos(net.seg(k), net.seg(n)) > 0.866 and _follows(net.seg(k), net.seg(n)):
                sets.join(k, n)
    chains = sets.groups()
    main = max(chains, key=lambda c: sum(_flat(net.seg(k)) for k in c))
    path = core.make_path([net.seg(k) for k in main], right, up)

    def along(key):
        (s0, y0), (s1, y1) = [path.locate(p) for p in net.seg(key)]
        return abs(y1 - y0) < 0.5 * abs(s1 - s0)
    runs = [c for c in chains if sum(_flat(net.seg(k)) * (1 if along(k) else -1) for k in c) > 0]
    skipped = [k for c in chains if c not in runs for k in c]
    # Tuyến bẻ chéo né vật cản rồi chạy tiếp: hai nửa vẫn là một tuyến.
    i, jogs = 0, set()
    while i < len(runs):
        half = _other_half(net, path, runs, i)
        if half is None:
            i += 1
        else:
            jogs.add(half[1])
            runs[i] = runs[i] + half[0]
            runs.remove(half[0])
    return path, runs, skipped, jogs


def _other_half(net, path, runs, i):
    here = _span(path, [net.seg(x) for x in runs[i]])
    for k in runs[i]:
        for d in net.reach(k):
            if d in runs[i] or _flat(net.seg(d)) > JOG:
                continue
            beyond = set(net.reach(d))
            for other in runs[i + 1:]:
                there = _span(path, [net.seg(x) for x in other])
                if beyond & set(other) and _shared(here, there) < 0.2 * min(here[1] - here[0], there[1] - there[0]):
                    return other, d
    return None


def _turns(net, path, keys, jogs, s0, s1, width_of):
    """Chỗ rẽ và hai đầu chạy tiếp của một tuyến: (turns, through, s0, s1)."""
    turns, through, done = [], [False, False], set(keys) | jogs
    for k in keys:
        lane = sum(path.locate(p)[1] for p in net.seg(k)) / 2.0
        for n in net.reach(k):
            if n in done:
                continue
            done.add(n)
            # a là đầu gần tuyến, b là đầu xa.
            a, b = sorted([path.locate(p) for p in net.seg(n)],
                          key=lambda p: abs(p[1] - lane) + max(0.0, s0 - p[0], p[0] - s1))
            ds, dy = b[0] - a[0], b[1] - a[1]
            if abs(dy) > abs(ds):
                turns.append((a[0], 1 if dy > 0 else -1, width_of(n)))
            elif abs(a[1] - lane) < JOG:
                if max(a[0], b[0]) > s1 + LONG:
                    through[1] = True
                elif min(a[0], b[0]) < s0 - LONG:
                    through[0] = True
    for s, _side, _w in turns:
        if s1 < s < s1 + JOG and not through[1]:
            s1 = s
        if s0 - JOG < s < s0 and not through[0]:
            s0 = s
    return sorted(turns), tuple(through), s0, s1


def _is_busway(doc, e):
    kind = doc.GetElement(e.GetTypeId())
    names = [_text(e, BIP.RBS_SYSTEM_NAME_PARAM), _text(e, BIP.RBS_DUCT_PIPE_SYSTEM_ABBREVIATION_PARAM)]
    names += [kind.FamilyName, DB.Element.Name.GetValue(kind)] if kind is not None else []
    system = e.get_Parameter(BIP.RBS_DUCT_SYSTEM_TYPE_PARAM)
    names.append(system.AsValueString() if system is not None else None)
    return core.is_busway(names)


def _size(bar):
    """(bề ngang, cao) của một đoạn thẳng kể cả bảo ôn."""
    if bar["r"] is not None:
        return 2.0 * bar["r"], 2.0 * bar["r"]
    if abs(bar["v"][2]) > 0.7:
        return 2.0 * bar["hw"], 2.0 * bar["hv"]
    return 2.0 * bar["hv"], 2.0 * bar["hw"]


def _piece(path, seg, size):
    """Một đoạn ống trên hành lang duỗi thẳng: s, y, cao độ tim hai đầu, bề ngang, cao."""
    (s0, y0), (s1, y1) = [path.locate(p) for p in seg]
    return [s0, y0, seg[0][2], s1, y1, seg[1][2]] + list(size)


def _label(e, kind):
    size = _text(e, BIP.RBS_CALCULATED_SIZE)
    name = _text(e, BIP.RBS_DUCT_PIPE_SYSTEM_ABBREVIATION_PARAM) or (u"Busway" if kind == "busway" else soat_lien_core.KIND_TEXT[kind])
    return u"{} {}".format(name, size).strip()


def _is_gravity(e, seg):
    if u"sanitary" in _text(e, BIP.RBS_SYSTEM_CLASSIFICATION_PARAM).lower():
        return True
    return isinstance(e, DB.Plumbing.Pipe) and abs(seg[0][2] - seg[1][2]) >= SLOPE * _flat(seg)


def _pair_up(runs, flow):
    """Ống cấp và hồi lạnh cùng cỡ, đứng gần nhau nhất thì đi cặp."""
    for r in runs:
        if flow[r["k"]] != "supply" or r["locked"]:
            continue
        mates = [q for q in runs if flow[q["k"]] == "return" and q["mate"] is None and not q["locked"]
                 and abs(q["w"] - r["w"]) < 1.0]
        if mates:
            mate = min(mates, key=lambda q: abs(q["y"] - r["y"]))
            r["mate"], mate["mate"] = mate["k"], r["k"]


def _region(path, reach, base, top):
    pts = [path.point(path.length * i / 50.0, y) for i in range(51) for y in (-reach, reach)]
    low = engine._xyz((min(p[0] for p in pts), min(p[1] for p in pts), base))
    high = engine._xyz((max(p[0] for p in pts), max(p[1] for p in pts), top))
    return engine.Region(low, high, (1.0, 0.0, 0.0), (0.0, 1.0, 0.0), u"")


def _beam_bottom(path, lo, hi, base, top, sources, options):
    """Đáy dầm thấp nhất trên hành lang (mm) hoặc None."""
    region = _region(path, max(abs(lo), abs(hi)), base + HEAD, top)
    best = None
    for item in engine.read_structure(region, sources, options).values():
        low = item["box"][0][2]
        if low < base + HEAD or (best is not None and low >= best):
            continue
        if any(core.over_corridor(path, lo, hi, poly) for poly in item["outline"] if len(poly) > 2):
            best = low
    return best


def _places(doc):
    """Model này và các link đã tải: [(tài liệu, phép dời hoặc None)]."""
    return [(doc, None)] + [(k.GetLinkDocument(), k.GetTotalTransform()) for k in
                            DB.FilteredElementCollector(doc).OfClass(DB.RevitLinkInstance)
                            if k.GetLinkDocument() is not None]


def _ceiling(doc, path, lo, hi, base, beam, options):
    """Mặt trần cao nhất trên hành lang (mm) hoặc None. Trần phòng bên cạnh, trần trên đáy dầm không tính."""
    region, best = _region(path, max(abs(lo), abs(hi)), base + HEAD, beam), None
    lo, hi = lo + EDGE_OF_ROOM, hi - EDGE_OF_ROOM
    if hi <= lo:
        return None
    for source, transform in _places(doc):
        for ceiling in (DB.FilteredElementCollector(source).OfClass(DB.Ceiling)
                        .WherePasses(DB.BoundingBoxIntersectsFilter(region.outline(transform)))):
            geometry = ceiling.get_Geometry(options)
            for solid in engine.solids(geometry) if geometry is not None else []:
                if transform is not None:
                    solid = DB.SolidUtils.CreateTransformed(solid, transform)
                for face in solid.Faces:
                    if not isinstance(face, DB.PlanarFace) or face.FaceNormal.Z > -0.99:
                        continue
                    low = engine.feet_to_mm(face.Origin.Z)
                    if low < base + HEAD or low >= beam or (best is not None and low <= best):
                        continue
                    outer = max(face.GetEdgesAsCurveLoops(), key=lambda loop: loop.GetExactLength())
                    if core.over_corridor(path, lo, hi, [engine._mm(p) for c in outer for p in list(c.Tessellate())[:-1]]):
                        best = low
    return best


def _walls(doc, path, runs, base, top):
    """Mặt tường gần nhất hai bên: (lo, hi), bên nào không thấy thì None."""
    low_edge = min(r["y"] - r["w"] / 2.0 for r in runs)
    high_edge = max(r["y"] + r["w"] / 2.0 for r in runs)
    level = min(r["z0"] for r in runs)
    region = _region(path, max(abs(low_edge), abs(high_edge)) + 6000.0, base, top)
    lows, highs = [], []
    for source, transform in _places(doc):
        for wall in (DB.FilteredElementCollector(source).OfClass(DB.Wall)
                     .WherePasses(DB.BoundingBoxIntersectsFilter(region.outline(transform)))):
            curve, box = getattr(wall.Location, "Curve", None), wall.get_BoundingBox(None)
            if curve is None or box is None:
                continue
            shift = engine.feet_to_mm(transform.Origin.Z) if transform is not None else 0.0
            if engine.feet_to_mm(box.Max.Z) + shift < level:
                continue
            spot = core.wall_side(path, [engine._mm(transform.OfPoint(p) if transform is not None else p)
                                         for p in curve.Tessellate()])
            # Tường ngắn (hộp gen, mảng cạnh cửa) không quyết định bề rộng hành lang.
            if spot is None or spot[1] - spot[0] < 0.2 * path.length:
                continue
            half = engine.feet_to_mm(wall.Width) / 2.0
            if spot[2] + half <= low_edge + 1.0:
                lows.append(spot[2] + half)
            elif spot[2] - half >= high_edge - 1.0:
                highs.append(spot[2] - half)
    return max(lows) if lows else None, min(highs) if highs else None


def read(doc, view, ids, sources, clear):
    """Đọc một đoạn hành lang từ các phần tử đang chọn."""
    start = time.time()
    if not engine.is_plan(view):
        raise ScanError(u"Hãy mở một mặt bằng rồi chọn các tuyến chính của một đoạn hành lang.")
    chosen = [e for e in engine.selected_hard(doc, ids) if _is_flat(_ends(e))]
    if len(chosen) < 2:
        raise ScanError(u"Hãy chọn ít nhất 2 tuyến ống, ống gió hoặc máng chạy dọc cùng một đoạn hành lang.")
    model = engine.Model(doc)
    boxes = [e.get_BoundingBox(None) for e in chosen]
    model.read_insulation(engine.subject_region(view, [
        engine._box(engine.corners(b.Min, b.Max, b.Transform)) for b in boxes if b is not None]).outline())
    for e in chosen:
        model.add(e)
    keys = [e.Id.Value for e in chosen if e.Id.Value in model.bars]
    if len(keys) < 2:
        raise ScanError(u"Không đọc được cỡ của các tuyến đang chọn.")
    net = _Net(doc, model, keys)
    path, groups, skipped, jogs = _find_runs(net, keys, engine._vec(view.RightDirection), engine._vec(view.UpDirection))

    def width_of(key):
        bar = model.bars.get(key) or model._bar(doc.GetElement(DB.ElementId(key)))
        return _size(bar)[0] if bar is not None else 100.0

    runs, flow = [], {}
    for group in groups:
        segs = [net.seg(k) for k in group]
        total = sum(_flat(s) for s in segs)
        y = sum(_flat(s) * (path.locate(s[0])[1] + path.locate(s[1])[1]) / 2.0 for s in segs) / total
        longest = max(group, key=lambda k: _flat(net.seg(k)))
        e, kind = model.elements[longest], model.kinds[longest]
        if kind == "duct" and _is_busway(doc, e):
            kind = "busway"
        # Đoạn loe ngắn không quyết định cỡ của cả tuyến.
        sizes = [_size(model.bars[k]) for k in group if k == longest or _flat(net.seg(k)) >= 0.2 * total]
        w, h = max(x[0] for x in sizes), max(x[1] for x in sizes)
        s0, s1 = _span(path, segs)
        turns, through, s0, s1 = _turns(net, path, group, jogs, s0, s1, width_of)
        big = kind == "duct" and w * h >= BIG_DUCT
        gravity = any(_is_gravity(model.elements[k], net.seg(k)) for k in group)
        # Tuyến giữ chỗ chiếm hết khoảng cao từ đoạn thấp nhất tới đoạn cao nhất.
        levels = [p[2] for k in (group if big or gravity else [longest]) for p in net.seg(k)]
        system = _text(e, BIP.RBS_SYSTEM_CLASSIFICATION_PARAM).lower()
        flow[longest] = "supply" if u"hydronic supply" in system else "return" if u"hydronic return" in system else ""
        runs.append(dict(k=longest, ids=sorted(group), sys=kind, label=_label(e, kind), big=big, locked=big or gravity,
                         w=w, h=h, y=y, z0=min(levels) - h / 2.0, z1=max(levels) + h / 2.0, s0=s0, s1=s1, turns=turns,
                         through=through, mate=None, segs=[_piece(path, net.seg(k), _size(model.bars[k])) for k in sorted(group)]))
    if len(runs) < 2:
        raise ScanError(u"Chỉ thấy một tuyến chạy dọc. Hãy chọn thêm các tuyến cùng hành lang.")
    _pair_up(runs, flow)
    runs.sort(key=lambda r: -r["y"])
    for n, r in enumerate(runs):
        r["n"] = n + 1

    level = view.GenLevel
    base = engine.feet_to_mm(level.ProjectElevation)
    top = soat_lien_core.top_level(base, [engine.feet_to_mm(x.ProjectElevation) for x in
                                          DB.FilteredElementCollector(doc).OfClass(DB.Level)])
    notes = []
    lo, hi = _walls(doc, path, runs, base, top)
    if lo is None or hi is None:
        notes.append(u"chưa thấy đủ tường hai bên, bề rộng lấy theo chỗ đang dùng")
    if lo is None:
        lo = min(r["y"] - r["w"] / 2.0 for r in runs) - core.EDGE
    if hi is None:
        hi = max(r["y"] + r["w"] / 2.0 for r in runs) + core.EDGE
    beam = _beam_bottom(path, lo, hi, base, top, sources, model.options)
    if beam is None:
        beam = max(r["z1"] for r in runs) + core.BEAM
        notes.append(u"chưa thấy dầm, đáy dầm lấy theo tuyến cao nhất")
    fcl = _ceiling(doc, path, lo, hi, base, beam, model.options)
    if [s for s in sources if s["on"] and not s["loaded"]]:
        notes.append(u"có link kết cấu chưa tải")
    if skipped:
        notes.append(u"bỏ {} đoạn không chạy dọc".format(len(skipped)))
    return dict(runs=runs, corridor=dict(lo=lo, hi=hi, beam=beam, floor=base + clear, fcl=fcl), base=base, length=path.length,
                level=level.Name, notes=notes, skipped=skipped, path=path, seconds=time.time() - start)
