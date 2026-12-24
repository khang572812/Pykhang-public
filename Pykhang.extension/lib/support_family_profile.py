# -*- coding: utf-8 -*-
"""How a hanger Family is built, found by measuring it instead of knowing its name.

measure() places one instance, changes every writable size by STEP_MM, reads what moved and rolls
everything back. analyse() turns that into candidates: the bar and what stretches it, each rod and
what raises it, the ring and what sizes it. profile() picks one of each, using the user's choice
where he made one, or says what is missing. All pure values are mm, relative to the Family origin.

The user's choices are stored per project in fabrication_rules[PROJECT_KEY]:
{family name: {"roles": [...], "seat": "", "span": "", "rods": {side: param}, "size": "", "ring": ""}};
an empty value means "take what was measured".
"""
from __future__ import unicode_literals

import math

PROJECT_KEY = "support_families"
STEP_MM = 10.0
TOL = 0.2
RISER = 0.7071  # |direction.Z| above this: a riser, it has no underside

ROLES = (("pipe", "Ống nước"), ("duct", "Ống gió chữ nhật"), ("round_duct", "Ống gió tròn"), ("tray", "Máng cáp"))
SEATS = (("ring", "Vòng ôm đồng tâm với ống"), ("bar", "Mặt trên thanh đỡ chạm đáy ống"),
         ("under", "Gốc Family nằm tại đáy ống"), ("axis", "Gốc Family nằm tại tâm ống"))
# Preferred when several parameters do the same thing.
KNOWN = {"span": ("Length", "Lenght U"), "rod": ("H1", "H2", "H(ty)"), "size": ("M(ty)",), "ring": ("DN",)}
THIN = 3.0  # a rod is at least this many times taller than wide
SIDE_LABELS = {"left": "Ty trái", "right": "Ty phải", "center": "Ty giữa"}


def side_label(side):
    """'left' -> 'Ty trái'; 'left2' -> 'Ty trái 2'."""
    name = side.rstrip("0123456789")
    number = side[len(name):]
    return SIDE_LABELS.get(name, name) + (" " + number if number else "")


# ------------------------------------------------------------------ analysis (pure)
# shape = [solid], solid = {"lo": (x, y, z), "hi": (x, y, z), "cyl": [(axis "x"|"y"|"z"|"", radius, centre z)]}

def _near(a, b, tol=TOL):
    return abs(a - b) <= tol


def _size(solid, k):
    return solid["hi"][k] - solid["lo"][k]


def _mid(solid, k):
    return (solid["hi"][k] + solid["lo"][k]) / 2.0


def analyse(base, effects):
    """Candidates of every part. ``effects`` = {param: {"value": mm, "shape": shape after +STEP_MM or None}}."""
    spans, rods, rings, sizes = [], {}, [], []
    for name in sorted(effects):
        after = effects[name]["shape"]
        if not after or len(after) != len(base):
            continue
        pairs = list(zip(base, after))
        bar = None
        for index, (old, new) in enumerate(pairs):
            for k in (0, 1):
                if (_near(_size(new, k) - _size(old, k), STEP_MM) and _near(_mid(new, k), _mid(old, k))
                        and _size(old, k) > _size(old, 1 - k) and _near(_size(new, 1 - k), _size(old, 1 - k))
                        and _near(new["lo"][2], old["lo"][2]) and _near(new["hi"][2], old["hi"][2])
                        and (bar is None or _size(old, k) > _size(base[bar[0]], bar[1]))):
                    bar = (index, k)
        if bar:
            spans.append({"param": name, "value": effects[name]["value"], "solid": bar[0], "axis": "xy"[bar[1]],
                          "shape": after})
            continue
        ring = None
        for index, (old, new) in enumerate(pairs):
            for a, b in zip(old["cyl"], new["cyl"]):
                if (a[0] in ("x", "y") and b[0] == a[0] and _near(b[1] - a[1], STEP_MM / 2.0)
                        and (ring is None or a[1] > ring[1][1])):
                    ring = (index, a, b)
        if ring:
            slope = (ring[2][2] - ring[1][2]) / STEP_MM
            rings.append({"param": name, "solid": ring[0], "axis": ring[1][0], "slope": slope,
                          "zero": ring[1][2] - slope * effects[name]["value"], "radius": ring[1][1]})
            continue
        raised = False
        for index, (old, new) in enumerate(pairs):
            if (_near(new["hi"][2] - old["hi"][2], STEP_MM) and _near(new["lo"][2], old["lo"][2])
                    and _size(old, 2) > 1.5 * max(_size(old, 0), _size(old, 1))):
                rods.setdefault(index, []).append({"param": name, "offset": old["hi"][2] - effects[name]["value"]})
                raised = True
        if raised:
            continue
        if any(a[0] == "z" and b[0] == "z" and _near(b[1] - a[1], STEP_MM / 2.0)
               and _size(old, 2) > 1.5 * max(_size(old, 0), _size(old, 1))
               for old, new in pairs for a, b in zip(old["cyl"], new["cyl"])):
            sizes.append(name)
    bars = [row["solid"] for row in spans]  # a rounded edge of the steel itself is not a clamp
    return {"base": base, "span": spans, "rods": rods, "size": sizes,
            "ring": [row for row in rings if row["solid"] not in bars]}


def _pick(names, wanted, known):
    """(name or None, ambiguous). The user's choice wins, then a known name, then the only one."""
    if wanted:
        return (wanted if wanted in names else None), False
    for name in known:
        if name in names:
            return name, False
    return (names[0], False) if len(names) == 1 else (None, len(names) > 1)


def rod_groups(found, axis):
    """[(side, solid index)] one per rod position; the tallest solid stands for its rod.

    A thin upright solid no parameter stretches is a rod too: it is there, but it will not reach anything.
    """
    base = found["base"]
    k = 0 if axis == "x" else 1
    top = max(solid["hi"][2] for solid in base)
    loose = [index for index, solid in enumerate(base) if index not in found["rods"]
             and _size(solid, 2) > THIN * max(_size(solid, 0), _size(solid, 1)) and solid["hi"][2] > top / 2.0]
    places = {}
    for index in sorted(found["rods"]) + loose:
        solid = base[index]
        key = (int(round(_mid(solid, k))), int(round(_mid(solid, 1 - k))))
        if key not in places or (index in found["rods"] and solid["hi"][2] > base[places[key]]["hi"][2]):
            places[key] = index
    result, count = [], {}
    for key in sorted(places):
        side = "center" if abs(key[0]) <= 1 else ("left" if key[0] < 0 else "right")
        count[side] = count.get(side, 0) + 1
        result.append((side if count[side] == 1 else "{}{}".format(side, count[side]), places[key]))
    return result


def options_of(found, axis):
    """What the user may choose from: {"span": [...], "ring": [...], "size": [...], "rods": {side: [...]}}."""
    return {"span": [row["param"] for row in found["span"]], "ring": [row["param"] for row in found["ring"]],
            "size": list(found["size"]),
            "rods": dict((side, [row["param"] for row in found["rods"].get(index, [])])
                         for side, index in rod_groups(found, axis))}


def span_axis(base, span, ring):
    """Local axis across the run: along the bar, else across the ring, else the wider side."""
    if span:
        return span["axis"]
    if ring:
        return "y" if ring["axis"] == "x" else "x"
    wide = [max(s["hi"][k] for s in base) - min(s["lo"][k] for s in base) for k in (0, 1)]
    return "x" if wide[0] >= wide[1] else "y"


def profile(found, choice=None):
    """(profile, errors, warnings). With errors the Family must not be placed."""
    choice = choice if isinstance(choice, dict) else {}
    errors, warnings = [], []

    def one(rows, field, title):
        names = [row["param"] for row in rows]
        wanted = choice.get(field) or ""
        name, ambiguous = _pick(names, wanted, KNOWN[field])
        if wanted and name is None:
            errors.append("{}: tham số '{}' đã chọn không còn tác dụng".format(title, wanted))
        elif ambiguous:
            errors.append("{}: có {} tham số cùng tác dụng ({}), cần chọn một".format(title, len(names), ", ".join(names)))
        return next((row for row in rows if row["param"] == name), None)

    span = one(found["span"], "span", "Chiều dài thanh")
    ring = one(found["ring"], "ring", "Cỡ vòng ôm")
    if ring and span and not choice.get("span") and span["param"] not in KNOWN["span"]:
        span = None  # the width of the clamp's own plate, not a bar under the run
    size, ambiguous = _pick(found["size"], choice.get("size") or "", KNOWN["size"])
    if choice.get("size") and size is None:
        errors.append("Cỡ ty: tham số '{}' đã chọn không còn tác dụng".format(choice["size"]))
    elif ambiguous:
        warnings.append("Cỡ ty: có nhiều tham số ({}), chưa chọn nên giữ cỡ mặc định".format(", ".join(found["size"])))

    base = found["base"]
    axis = span_axis(base, span, ring)
    k = 0 if axis == "x" else 1
    rods, loose = [], []
    chosen = choice.get("rods") if isinstance(choice.get("rods"), dict) else {}
    for side, index in rod_groups(found, axis):
        rows = found["rods"].get(index)
        if not rows:
            loose.append(side)
            warnings.append("{} không có tham số nào kéo dài được: không tự chạm sàn/dầm".format(side_label(side)))
            continue
        name, ambiguous = _pick([row["param"] for row in rows], chosen.get(side) or "", KNOWN["rod"])
        if name is None:
            errors.append("{}: {}".format(side_label(side), (
                "có nhiều tham số cùng tác dụng ({}), cần chọn một".format(", ".join(row["param"] for row in rows))
                if ambiguous else "tham số '{}' đã chọn không còn tác dụng".format(chosen.get(side)))))
            continue
        row = next(row for row in rows if row["param"] == name)
        shift = (_mid(span["shape"][index], k) - _mid(base[index], k)) / STEP_MM if span else 0.0
        rods.append({"side": side, "param": name, "offset": row["offset"], "solid": index,
                     "u": _mid(base[index], k), "v": _mid(base[index], 1 - k), "shift": shift})
    if not rods and not loose and not errors:
        warnings.append("Không có tham số Instance kéo dài ty: giá không tự chạm sàn/dầm")

    seat = choice.get("seat") or ("ring" if ring else "bar" if span else "")
    if not seat and not errors:  # otherwise the choice above settles it
        errors.append("Chưa xác định được mặt tựa: chọn gốc Family nằm tại đáy ống hay tâm ống")
    if seat == "ring" and not ring:
        errors.append("Mặt tựa là vòng ôm nhưng không đo được vòng ôm đổi theo cỡ ống")
    bar = span["solid"] if span else max(range(len(base)), key=lambda i: _size(base[i], 0) * _size(base[i], 1))
    return {
        "axis": axis, "seat": seat, "rods": rods, "loose": loose, "size": size or "",
        "bar": {"solid": bar, "top": base[bar]["hi"][2]},
        "span": {"param": span["param"], "value": span["value"]} if span else None,
        "ring": {"param": ring["param"], "slope": ring["slope"], "zero": ring["zero"],
                 "solid": ring["solid"]} if ring else None,
    }, errors, warnings


def describe(prof):
    """One line per part, as shown to the user."""
    lines = ["Mặt tựa: " + dict(SEATS).get(prof["seat"], "chưa rõ")]
    if prof["span"]:
        lines.append("Chiều dài thanh: " + prof["span"]["param"])
    if prof["ring"]:
        lines.append("Cỡ vòng ôm: " + prof["ring"]["param"])
    lines += ["{}: {}".format(side_label(rod["side"]), rod["param"]) for rod in prof["rods"]]
    lines += ["{}: không kéo được".format(side_label(side)) for side in prof["loose"]]
    lines.append("Cỡ ty: " + (prof["size"] or "không chỉnh được"))
    return lines


# ------------------------------------------------------------------ placement (pure)

def drop(prof, half_mm, ring_mm=0.0, slope_z=0.0):
    """How far below the run's axis the Family origin goes.

    ``half_mm``: from the axis to the outside (with insulation), square to the run. A riser: no drop.
    """
    if abs(slope_z) > RISER:
        return 0.0
    if prof["seat"] == "ring":
        return prof["ring"]["zero"] + prof["ring"]["slope"] * ring_mm
    if prof["seat"] == "axis":
        return 0.0
    under = half_mm / math.sqrt(1.0 - slope_z * slope_z)
    return under + (prof["bar"]["top"] if prof["seat"] == "bar" else 0.0)


def ring_size(prof, dn_mm, outside_mm):
    """A clamp sized by a nominal diameter takes DN; any other one the real outside, with insulation."""
    name = prof["ring"]["param"].lower()
    return dn_mm if name.startswith("dn") or "nominal" in name else outside_mm


def rotation(prof, angle):
    """Rotation of the instance on a run heading ``angle`` (radians, plan view)."""
    return angle + math.pi / 2.0 if prof["axis"] == "x" else angle


def rod_offset(prof, rod, turned, span_mm=None):
    """(dx, dy) from the origin to a rod, for an instance turned by ``turned`` and stretched to ``span_mm``."""
    u = rod["u"]
    if prof["span"] and span_mm is not None:
        u += rod["shift"] * (span_mm - prof["span"]["value"])
    x, y = (u, rod["v"]) if prof["axis"] == "x" else (rod["v"], u)
    return x * math.cos(turned) - y * math.sin(turned), x * math.sin(turned) + y * math.cos(turned)


def rod_values(prof, heights):
    """({param: value}, all reached) from the height above the origin wanted at each rod (None = nothing above).

    One parameter that raises several rods takes the lowest of them, and is not "reached" when they differ.
    """
    values, reached = {}, bool(prof["rods"]) and not prof["loose"]
    for rod, height in zip(prof["rods"], heights):
        if height is None:
            reached = False
            continue
        value = height - rod["offset"]
        if rod["param"] in values and not _near(values[rod["param"]], value, 1.0):
            reached = False
        values[rod["param"]] = min(value, values.get(rod["param"], value))
    return values, reached


def misplaced(prof, solids, seat_z, tops):
    """What is wrong with a placed hanger, or ''. World Z in mm; ``seat_z`` None = not checked."""
    if seat_z is not None and prof["seat"] == "bar":
        gap = solids[prof["bar"]["solid"]]["hi"][2] - seat_z
        if not _near(gap, 0.0, 1.0):
            return "thanh đỡ lệch đáy ống {:.0f} mm".format(gap)
    if seat_z is not None and prof["seat"] == "ring":
        rings = [cyl for cyl in solids[prof["ring"]["solid"]]["cyl"] if cyl[0] != "z"]
        gap = max(rings, key=lambda cyl: cyl[1])[2] - seat_z if rings else 0.0
        if not _near(gap, 0.0, 1.0):
            return "vòng ôm lệch tâm ống {:.0f} mm".format(gap)
    for rod, top in zip(prof["rods"], tops):
        if top is not None and not _near(solids[rod["solid"]]["hi"][2], top, 1.0):
            return "{} lệch sàn/dầm {:.0f} mm".format(side_label(rod["side"]).lower(),
                                                       solids[rod["solid"]]["hi"][2] - top)
    return ""


def solids_to_check(prof):
    """Indexes of the solids misplaced() looks at."""
    return ([prof["ring"]["solid"] if prof["seat"] == "ring" else prof["bar"]["solid"]]
            + [rod["solid"] for rod in prof["rods"]])


# ------------------------------------------------------------------ Revit side

def get_mm(parameter):
    """Value in mm of a length (or plain Number) parameter; None for any other kind."""
    from pyrevit import DB
    from unit_converter import feet_to_mm
    if parameter is None or parameter.StorageType != DB.StorageType.Double or not parameter.HasValue:
        return None
    spec = parameter.Definition.GetDataType()
    if spec.Equals(DB.SpecTypeId.Number):
        return parameter.AsDouble()
    if any(unit.Equals(DB.UnitTypeId.Millimeters) for unit in DB.UnitUtils.GetValidUnits(spec)):
        return feet_to_mm(parameter.AsDouble())
    return None


def set_mm(parameter, value_mm):
    """Length/DuctSize are stored in feet; only a plain Number parameter takes the mm number itself."""
    from pyrevit import DB
    from unit_converter import mm_to_feet
    if parameter is None or parameter.IsReadOnly or parameter.StorageType != DB.StorageType.Double:
        return False
    spec = parameter.Definition.GetDataType()
    if spec.Equals(DB.SpecTypeId.Number):
        return bool(parameter.Set(float(value_mm)))
    if any(unit.Equals(DB.UnitTypeId.Millimeters) for unit in DB.UnitUtils.GetValidUnits(spec)):
        return bool(parameter.Set(mm_to_feet(value_mm)))
    return False


def read_shape(instance, origin=None, only=None):
    """Solids of an instance in mm (see analyse). ``only``: solid indexes really needed, the rest are None."""
    from pyrevit import DB
    from unit_converter import feet_to_mm
    options = DB.Options()
    options.DetailLevel = DB.ViewDetailLevel.Fine
    solids = []
    shift = (origin.X, origin.Y, origin.Z) if origin is not None else (0.0, 0.0, 0.0)

    def walk(items):
        for item in items:
            if isinstance(item, DB.GeometryInstance):
                walk(item.GetInstanceGeometry())
            elif isinstance(item, DB.Solid) and item.Volume > 1e-9:
                solids.append(item)

    geometry = instance.get_Geometry(options)
    if geometry is not None:
        walk(geometry)
    result = []
    for index, solid in enumerate(solids):
        if only is not None and index not in only:
            result.append(None)
            continue
        points = [p for edge in solid.Edges for p in edge.Tessellate()]
        axes = [[feet_to_mm(value - shift[k]) for value in values] for k, values in
                enumerate(([p.X for p in points], [p.Y for p in points], [p.Z for p in points]))]
        cylinders = []
        for face in solid.Faces:
            if isinstance(face, DB.CylindricalFace):
                way = [abs(face.Axis.X), abs(face.Axis.Y), abs(face.Axis.Z)]
                axis = "xyz"[way.index(max(way))] if max(way) > 0.999 else ""
                cylinders.append((axis, feet_to_mm(face.Radius[0].GetLength()), feet_to_mm(face.Origin.Z - shift[2])))
        result.append({"lo": tuple(min(v) for v in axes), "hi": tuple(max(v) for v in axes), "cyl": cylinders})
    return result


def _measure(doc, symbol):
    from pyrevit import DB
    from unit_converter import feet_to_mm
    origin = DB.XYZ(0, 0, 10)
    if not symbol.IsActive:
        symbol.Activate()
        doc.Regenerate()
    instance = doc.Create.NewFamilyInstance(origin, symbol, DB.Structure.StructuralType.NonStructural)
    doc.Regenerate()
    if feet_to_mm(instance.Location.Point.DistanceTo(origin)) > 1.0:
        raise ValueError("Family không đặt được đúng điểm chỉ định (loại bám mặt hoặc bám Level)")
    base = read_shape(instance, origin)
    if not base:
        raise ValueError("Family không có khối 3D")
    effects = {}
    for parameter in list(instance.Parameters):
        value = get_mm(parameter)
        if parameter.Id.Value < 0 or parameter.IsReadOnly or value is None:
            continue  # built-in parameters (Level, offsets) are not part of the Family
        name = parameter.Definition.Name
        sub = DB.SubTransaction(doc)
        sub.Start()
        try:
            shape = None
            if set_mm(parameter, value + STEP_MM):
                doc.Regenerate()
                shape = read_shape(instance, origin)
        except Exception:
            shape = None  # the Family cannot take this change
        finally:
            sub.RollBack()
        effects[name] = {"value": value, "shape": shape}
    return analyse(base, effects)


def measure(doc, symbol):
    """Candidates of a loaded Family Type. Leaves the model as it was. Raises ValueError when unusable."""
    from pyrevit import DB
    inside = doc.IsModifiable
    if inside:
        doc.Regenerate()  # values just set on other elements are lost by the roll back unless regenerated
    step = DB.SubTransaction(doc) if inside else DB.Transaction(doc, "Đo Family giá đỡ")
    step.Start()
    try:
        return _measure(doc, symbol)
    except ValueError:
        raise
    except Exception as ex:
        raise ValueError("Không đặt thử được Family: {}".format(ex))
    finally:
        step.RollBack()


def lock_loose_rods(doc, symbol, found):
    """Repair a Family whose rod is not locked to the plane its height parameter drives, and load it back.

    The rod's top face is aligned to the horizontal reference plane it already lies on. Raises ValueError when
    the Family is built another way; the project is changed only by a repair that measures right.
    """
    from pyrevit import DB
    from unit_converter import feet_to_mm
    prof = profile(found)[0]
    tops = [found["base"][index] for side, index in rod_groups(found, prof["axis"]) if side in prof["loose"]]
    if not tops:
        raise ValueError("Family không có ty nào bị mất khóa.")

    class Replace(DB.IFamilyLoadOptions):
        def OnFamilyFound(self, familyInUse, overwriteParameterValues):
            overwriteParameterValues.Value = False
            return True

        def OnSharedFamilyFound(self, sharedFamily, familyInUse, source, overwriteParameterValues):
            source.Value = DB.FamilySource.Project
            overwriteParameterValues.Value = False
            return True

    def top_face(extrusion):
        options = DB.Options()
        options.ComputeReferences = True
        faces = [face for solid in extrusion.get_Geometry(options) if isinstance(solid, DB.Solid)
                 for face in solid.Faces if isinstance(face, DB.PlanarFace) and face.FaceNormal.Z > 0.999]
        return max(faces, key=lambda face: face.Origin.Z) if faces else None

    family_doc = doc.EditFamily(symbol.Family)
    group = DB.TransactionGroup(doc, "Khóa lại ty của Family {}".format(symbol.Family.Name))
    try:
        def every(kind):
            return DB.FilteredElementCollector(family_doc).OfClass(kind)

        view = next((v for v in every(DB.View) if not v.IsTemplate and v.ViewType == DB.ViewType.Elevation
                     and abs(v.ViewDirection.Z) < 0.001), None)
        planes = {}
        for dimension in every(DB.Dimension):
            try:
                if dimension.FamilyLabel is None:
                    continue
            except Exception:
                continue  # a dimension kind that cannot carry a label
            for reference in dimension.References:
                plane = family_doc.GetElement(reference.ElementId)
                if isinstance(plane, DB.ReferencePlane) and abs(plane.Normal.Z) > 0.999:
                    planes[plane.Id.Value] = plane
        transaction = DB.Transaction(family_doc, "Khóa đỉnh ty")
        transaction.Start()
        locked = 0
        for extrusion in every(DB.Extrusion):
            face = top_face(extrusion)
            box = extrusion.get_BoundingBox(None)
            if face is None or box is None or view is None:
                continue
            here = [feet_to_mm(v) for v in ((box.Min.X + box.Max.X) / 2.0, (box.Min.Y + box.Max.Y) / 2.0)]
            if not any(_near(_mid(rod, 0), here[0], 1.0) and _near(_mid(rod, 1), here[1], 1.0) for rod in tops):
                continue
            plane = next((p for p in planes.values() if _near(feet_to_mm(p.BubbleEnd.Z - face.Origin.Z), 0.0)), None)
            if plane is not None:
                family_doc.FamilyCreate.NewAlignment(view, plane.GetReference(), face.Reference)
                locked += 1
        if transaction.Commit() != DB.TransactionStatus.Committed or locked != len(tops):
            raise ValueError("Không tìm được mặt phẳng tham chiếu ở đỉnh ty để khóa lại; cần mở Family sửa tay.")
        group.Start()
        family_doc.LoadFamily(doc, Replace())
        if profile(measure(doc, symbol))[0]["loose"]:
            raise ValueError("Đã khóa lại nhưng đo thấy ty vẫn không kéo được; giữ nguyên Family cũ.")
        group.Assimilate()
    finally:
        if group.HasStarted() and not group.HasEnded():
            group.RollBack()
        family_doc.Close(False)


def choices_of(cfg):
    """{family name: the user's choices} of a loaded MEP Setting."""
    try:
        stored = cfg["quantity_setup"]["duct"]["fabrication_rules"].get(PROJECT_KEY)
    except (KeyError, TypeError, AttributeError):
        return {}
    return stored if isinstance(stored, dict) else {}


def resolve(doc, symbol, choices):
    """(profile, errors, warnings) of a Family Type, measured now: an edited Family is never trusted from memory."""
    try:
        found = measure(doc, symbol)
    except ValueError as ex:
        return None, ["{}".format(ex)], []
    return profile(found, (choices or {}).get(symbol.Family.Name))
