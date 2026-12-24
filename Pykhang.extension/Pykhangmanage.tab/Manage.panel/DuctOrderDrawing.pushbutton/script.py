# -*- coding: utf-8 -*-
from __future__ import unicode_literals
__title__ = 'Bản vẽ đặt\nhàng ống gió'
__doc__ = 'Tạo view và sheet đặt hàng từ phạm vi đã chọn lại sau Split. Cùng collector và mã nhóm với Xuất đơn ống gió; chặn host Tap chia ảo và đốt hồ sơ không hợp lệ. Một lần Undo hoàn tác toàn bộ.'
__author__ = 'Pykhang'
import os
from pyrevit import revit, DB, forms, script
try:
    from System.Collections.Generic import List
except ImportError:
    List = list
import settings_manager
import duct_order_export as exporter
import duct_order_drawing as drawing
import duct_order_drawing_tx as tx
import duct_order_stt as stt
import duct_split_virtual as virtual
import duct_joint_project as project
import mep_setting_access
import pk_styles
from unit_converter import feet_to_mm, mm_to_feet

TITLE = 'Pykhang — Bản vẽ đặt hàng ống gió'
CLEARANCE_MM = 6.0  # R9: paper-side clearance between model extents and crop boundary
SEQUENCE_TEXT_TYPE_NAME = 'PYKHANG_DUCT_ORDER_SEQUENCE_2MM'
EI_PENDING_LABEL = 'Để chờ bổ sung'
DETAIL_SCALE = 20
ELBOW_DIM_OFFSET_MM = 150.0  # model distance from a fitting edge to its dimension line
# Model-side margin around a fitting in its family detail view: keeps dimension lines and
# their text inside the crop so the viewport title does not overlap them.
DETAIL_CLEARANCE_MM = ELBOW_DIM_OFFSET_MM + 150.0
# Clear gap from the duct face to a detail section line on the plan: the marker bubble
# (~5 mm on paper) must not touch the duct lines at 1:75-1:100.
SECTION_STANDOFF_MM = 600.0
TRANSITION_LABEL_DROP_MM = 7.0  # extra paper gap under a reducer detail before its viewport title
DETAIL_CELL_MM = (100.0, 95.0)  # paper cell per detail viewport; a 800 mm elbow + margins is ~70 mm at 1:20


def virtual_hosts(elements):
    """Read-only: duct hosts that carry a virtual-split record block the whole sheet."""
    return [e.Id.Value for e in elements
            if isinstance(e, DB.Mechanical.Duct) and virtual.read(e) is not None]


def record_problems(elements):
    """R3: check every selected recorded physical duct, not only the ones that survive grouping.

    Uses the same record_status policy as Excel: revision is not compared (matches export),
    but copied host, geometry and section still fail closed.
    """
    problems = []
    for element in elements:
        if not isinstance(element, DB.Mechanical.Duct):
            continue
        if project.read_record(element) is None:
            continue
        status = project.record_status(element, check_revision=False)
        if status != 'Đã kiểm tra mặt–mặt':
            problems.append('{}: {}'.format(element.Id.Value, status))
    return problems


def face_mismatches(doc, groups):
    """Physical records must match measured connector face length; mismatch blocks."""
    problems = []
    for group in groups:
        for member in group.get('ids', []):
            element = doc.GetElement(DB.ElementId(int(member)))
            if not isinstance(element, DB.Mechanical.Duct):
                continue
            record = project.read_record(element)
            if record is None:
                continue
            connectors = exporter.ports(element)
            if len(connectors) != 2:
                problems.append('{}: không đo được hai đầu'.format(member))
                continue
            measured = feet_to_mm(connectors[0].Origin.DistanceTo(connectors[1].Origin))
            message = drawing.face_length_check(record.get('length_mm'), measured)
            if message:
                problems.append('{}: {}'.format(member, message))
    return problems


def source_plans(doc):
    """Real plan views only: no sheets, no templates."""
    return [v for v in DB.FilteredElementCollector(doc).OfClass(DB.View)
            if not v.IsTemplate and not isinstance(v, DB.ViewSheet)
            and v.ViewType in (DB.ViewType.FloorPlan, DB.ViewType.EngineeringPlan, DB.ViewType.CeilingPlan)]


def selection_extent_mm(elements):
    xs, ys = [], []
    for element in elements:
        box = element.get_BoundingBox(None)
        if box is None:
            continue
        xs += [feet_to_mm(box.Min.X), feet_to_mm(box.Max.X)]
        ys += [feet_to_mm(box.Min.Y), feet_to_mm(box.Max.Y)]
    if not xs:
        raise ValueError('Không đo được khung hình học để kiểm tra khổ giấy.')
    return min(xs), min(ys), max(xs), max(ys)


def first_or_none(items):
    for item in items:
        return item
    return None


def create_sheet_viewport(doc, sheet, view, center):
    """Create a sheet viewport and reacquire it if pyRevit returns None from the API call.

    Revit 2025 returns None (no exception) for a drafting view whose new content has not
    been regenerated yet: it still looks empty. Regenerate and retry once.
    """
    viewport = DB.Viewport.Create(doc, sheet.Id, view.Id, center)
    if viewport is None:
        doc.Regenerate()
        viewport = DB.Viewport.Create(doc, sheet.Id, view.Id, center)
    if viewport is None:
        viewport = first_or_none([
            item for item in DB.FilteredElementCollector(doc, sheet.Id).OfClass(DB.Viewport)
            if item.ViewId == view.Id
        ])
    if viewport is None:
        raise ValueError('Revit không tạo được viewport cho view {} trên sheet {}.'.format(
            view.Id.Value, sheet.SheetNumber))
    return viewport


def plan_note_bounds(note, view):
    box = note.get_BoundingBox(view)
    if box is None:
        raise ValueError('Không đo được nhãn {}.'.format(note.Id.Value))
    points = [DB.XYZ(x, y, z) for x in (box.Min.X, box.Max.X)
              for y in (box.Min.Y, box.Max.Y) for z in (box.Min.Z, box.Max.Z)]
    xs = [point.DotProduct(view.RightDirection) for point in points]
    ys = [point.DotProduct(view.UpDirection) for point in points]
    return min(xs), min(ys), max(xs), max(ys)


def separate_plan_notes(doc, view, note_ids):
    """Pack actual Revit note bounds along the view's up direction."""
    doc.Regenerate()
    used = []
    clearance = mm_to_feet(0.5 * view.Scale)
    up = view.UpDirection.Normalize()
    for note_id in note_ids:
        note = doc.GetElement(DB.ElementId(note_id))
        for step in range(16):
            bounds = plan_note_bounds(note, view)
            if not any([drawing.boxes_overlap(bounds, prior) for prior in used]):
                used.append(bounds)
                break
            DB.ElementTransformUtils.MoveElement(doc, note.Id, up.Multiply(bounds[3] - bounds[1] + clearance))
            doc.Regenerate()
        else:
            raise ValueError('Không đủ khoảng trống cho nhãn {} ở tỷ lệ đã chọn.'.format(note_id))


def sequence_text_type(doc):
    """Return a dedicated 2.0 mm TextNoteType without changing project defaults."""
    text_types = list(DB.FilteredElementCollector(doc).OfClass(DB.TextNoteType))
    text_type = first_or_none([item for item in text_types
                               if DB.Element.Name.GetValue(item) == SEQUENCE_TEXT_TYPE_NAME])
    created = False
    if text_type is None:
        default_id = doc.GetDefaultElementTypeId(DB.ElementTypeGroup.TextNoteType)
        base_type = doc.GetElement(default_id)
        if not isinstance(base_type, DB.TextNoteType):
            raise ValueError('Không tìm thấy kiểu TextNote để tạo tag thứ tự.')
        text_type = base_type.Duplicate(SEQUENCE_TEXT_TYPE_NAME)
        created = True
    size = text_type.get_Parameter(DB.BuiltInParameter.TEXT_SIZE)
    if size is None or size.StorageType != DB.StorageType.Double:
        raise ValueError('Không đọc được cỡ chữ của kiểu tag thứ tự.')
    target_ft = mm_to_feet(drawing.SEQUENCE_TAG_TEXT_MM)
    if created:
        if size.IsReadOnly:
            raise ValueError('Kiểu TextNote mới không cho phép đặt cỡ chữ tag.')
        size.Set(target_ft)
    elif abs(size.AsDouble() - target_ft) > mm_to_feet(0.01):
        raise ValueError('Kiểu {} có cỡ chữ khác 2.0 mm; không tự sửa kiểu đang có.'.format(
            SEQUENCE_TEXT_TYPE_NAME))
    if abs(size.AsDouble() - target_ft) > mm_to_feet(0.01):
        raise ValueError('Không đặt được cỡ chữ tag thứ tự 2.0 mm.')
    return text_type


def system_abbreviation(element):
    return (exporter._system_abbr(element.Document, element) or '').strip()


def place_plan_run_notes(doc, view, values, groups, straight_by_id, source, options, placed_boxes):
    """Plan TextNotes: system/size/BOD once per straight run, L=... beside each duct piece."""
    level = source.GenLevel
    if level is None:
        raise ValueError('Mặt bằng nguồn không gắn Level; không tính được FFL cho BOD.')
    ffl_mm = feet_to_mm(level.ProjectElevation) + float(values.get('ffl_offset_mm') or 0.0)
    scale = values['scale']
    group_by_member = {}
    for group in groups:
        for member in group.get('ids', []):
            group_by_member[str(member)] = group
    members = []
    for member_id in sorted(straight_by_id, key=lambda key: (
            group_by_member.get(key, {}).get('number') or 0, key)):
        info = straight_by_id[member_id]
        group = group_by_member.get(member_id, {})
        members.append(dict(id=member_id, p0=info['p0'], p1=info['p1'], size=group.get('size', ''),
                            length=group.get('length', ''), system=info['system'],
                            bottom0=info['bottom0'], bottom1=info['bottom1']))
    notes = drawing.plan_run_notes(members, ffl_mm)
    clear_mm = drawing.SEQUENCE_TAG_TEXT_MM * 1.5 * scale
    step_mm = max(120.0, drawing.SEQUENCE_TAG_TEXT_MM * 2.0 * scale)
    placements = []
    for piece in notes['pieces']:
        info = straight_by_id[piece['id']]
        side = info['width_mm'] * 0.5 + clear_mm
        mid = ((info['p0'][0] + info['p1'][0]) * 0.5, (info['p0'][1] + info['p1'][1]) * 0.5)
        normal = info['normal']
        placements.append(((mid[0] + normal[0] * side, mid[1] + normal[1] * side), normal, piece['text']))
    for run in notes['runs']:
        info = straight_by_id[run['ids'][0]]
        side = info['width_mm'] * 0.5 + clear_mm
        mid = ((run['p0'][0] + run['p1'][0]) * 0.5, (run['p0'][1] + run['p1'][1]) * 0.5)
        normal = info['normal']
        placements.append(((mid[0] - normal[0] * side, mid[1] - normal[1] * side), normal, run['text']))
    note_ids, note_texts = [], {}
    for point, normal, text in placements:
        chosen, box = drawing.stagger_label_position(
            point, normal, text, placed_boxes, scale, step_mm=step_mm,
            text_height_mm=drawing.SEQUENCE_TAG_TEXT_MM)
        placed_boxes.append(box)
        xyz = DB.XYZ(mm_to_feet(chosen[0]), mm_to_feet(chosen[1]), view.Origin.Z)
        note = DB.TextNote.Create(doc, view.Id, xyz, text, options)
        note_ids.append(note.Id.Value)
        note_texts[str(note.Id.Value)] = text
    return note_ids, note_texts


def current_stt(doc, labels):
    """Member id -> current 10_STT. Plain loop: IronPython fails to compile the
    equivalent multi-line generator inside build() ("Sequence contains no elements")."""
    existing = {}
    for label in labels:
        existing[label['id']] = stt.read(doc.GetElement(DB.ElementId(int(label['id']))))
    return existing


def route_context(pending_elements):
    """Selected model elements without an order row (Union, deferred fittings, fan, flex)."""
    return [e for e in pending_elements
            if e is not None and e.Category is not None
            and e.Category.CategoryType == DB.CategoryType.Model
            and not isinstance(e, (DB.ElementType, DB.View))]


def isolate_elements(doc, view, keep_ids):
    """Hide every hideable model element in view except keep_ids (ElementId values)."""
    others = [e.Id for e in DB.FilteredElementCollector(doc, view.Id).WhereElementIsNotElementType()
              if e.Id.Value not in keep_ids and e.Category is not None and e.CanBeHidden(view)]
    if others:
        view.HideElements(List[DB.ElementId](others))


def view_frame_extent(view, elements):
    """(min_x, min_y, max_x, max_y) in feet of elements in the view's crop frame, no margin."""
    inv = view.CropBox.Transform.Inverse
    pts_local = []
    for element in elements:
        w_box = element.get_BoundingBox(None)
        if w_box is not None:
            for x in (w_box.Min.X, w_box.Max.X):
                for y in (w_box.Min.Y, w_box.Max.Y):
                    for z in (w_box.Min.Z, w_box.Max.Z):
                        p_local = inv.OfPoint(DB.XYZ(x, y, z))
                        pts_local.append((p_local.X, p_local.Y))
        for p in exporter.ports(element):
            p_local = inv.OfPoint(p.Origin)
            pts_local.append((p_local.X, p_local.Y))
        loc = getattr(element, 'Location', None)
        if isinstance(loc, DB.LocationCurve) and loc.Curve is not None:
            for param in (0.0, 0.5, 1.0):
                p_local = inv.OfPoint(loc.Curve.Evaluate(param, True))
                pts_local.append((p_local.X, p_local.Y))
    if not pts_local:
        raise ValueError('Không đo được khung hình học trong hệ toạ độ view để crop.')
    return drawing.crop_box_in_view_frame(pts_local, 0.0)


def crop_to_elements(doc, view, elements, clearance_ft, extent=None):
    """Crop view to elements in its own frame (8 bbox corners, ports, curve points)."""
    min_x, min_y, max_x, max_y = extent or view_frame_extent(view, elements)
    min_x, min_y, max_x, max_y = min_x - clearance_ft, min_y - clearance_ft, max_x + clearance_ft, max_y + clearance_ft
    view.CropBoxActive = True
    doc.Regenerate()
    box = view.CropBox
    box.Min = DB.XYZ(min_x, min_y, box.Min.Z)
    box.Max = DB.XYZ(max_x, max_y, box.Max.Z)
    view.CropBox = box
    view.CropBoxVisible = False
    doc.Regenerate()
    return min_x, min_y, max_x, max_y


def fitting_model_detail(doc, plan_view, cand, tag_type):
    """Detail of a fitting without a verified 2D diagram: the real family seen in the
    order plan, cropped around one member at 1:20, with its STT tag."""
    member = doc.GetElement(DB.ElementId(int(cand['ids'][0])))
    if member is None:
        raise ValueError('Không tìm thấy phụ kiện STT {}.'.format(cand['number']))
    frame = elbow_frame(member)
    if frame is not None and not frame['plan']:
        # Rise/drop elbow: the plan only shows a rectangle, so cut through its bend plane.
        detail, plane_origin = elbow_section(doc, member, frame, cand['number'])
    else:
        detail = doc.GetElement(plan_view.Duplicate(DB.ViewDuplicateOption.Duplicate))
        plane_origin = None
    detail.Name = 'PK CHI TIẾT - {} - {}'.format(cand['number'], plan_view.Name)[:120]
    detail.Scale = DETAIL_SCALE
    title = detail.get_Parameter(DB.BuiltInParameter.VIEW_DESCRIPTION)  # Title on Sheet, copied from plan
    if title is not None and not title.IsReadOnly:
        title.Set('CHI TIẾT {} - {} {}'.format(cand['number'], cand.get('code', ''), cand.get('size', ''))[:120])
    isolate_elements(doc, detail, set([member.Id.Value]))
    crop_to_elements(doc, detail, [member], mm_to_feet(DETAIL_CLEARANCE_MM))
    annotation_crop = detail.get_Parameter(DB.BuiltInParameter.VIEWER_ANNOTATION_CROP_ACTIVE)
    if annotation_crop is not None and not annotation_crop.IsReadOnly:
        annotation_crop.Set(0)  # dimensions sit outside the model crop
    box = member.get_BoundingBox(None)
    center = (box.Min + box.Max) * 0.5
    if frame is None or frame['plan']:
        center = DB.XYZ(center.X, center.Y, detail.Origin.Z)
    else:
        center = plane_origin
    tag = stt.create_tag(doc, tag_type, detail, member, center)
    return detail, tag, member.Id.Value, elbow_dimensions(doc, detail, member, frame, plane_origin)


def elbow_frame(member):
    """Drawing frame of a 2-port rectangular elbow: dict(origin, x, y, normal, plan).

    normal is the bend plane normal (dA x dB). A horizontal bend is drawn on the plan
    (plan=True, frame = world XY); a rise/drop elbow needs a section in its bend plane.
    Returns None for non-rectangular ends or a straight piece.
    """
    ports = exporter.ports(member)
    if len(ports) != 2 or any(p.Shape != DB.ConnectorProfileType.Rectangular for p in ports):
        return None
    d_a, d_b = ports[0].CoordinateSystem.BasisZ, ports[1].CoordinateSystem.BasisZ
    normal = d_a.CrossProduct(d_b)
    if normal.GetLength() < 1e-6:
        return None
    normal = normal.Normalize()
    if abs(normal.Z) > 0.99:
        return dict(origin=DB.XYZ(0, 0, ports[0].Origin.Z), x=DB.XYZ.BasisX, y=DB.XYZ.BasisY,
                    normal=DB.XYZ.BasisZ, plan=True, ports=ports)
    x = DB.XYZ(-normal.Y, normal.X, 0).Normalize()
    y = normal.CrossProduct(x)
    if y.Z < 0:  # keep "up" up on the section
        normal = normal.Negate()
        x = DB.XYZ(-normal.Y, normal.X, 0).Normalize()
        y = normal.CrossProduct(x)
    origin = (ports[0].Origin + ports[1].Origin) * 0.5
    return dict(origin=origin, x=x, y=y, normal=normal, plan=False, ports=ports)


def _end_in_frame(conn, frame):
    """(origin_2d_mm, outward_dir_2d, width_in_bend_plane_mm) of one elbow end in frame."""
    cs = conn.CoordinateSystem
    rel = conn.Origin - frame['origin']
    across = frame['normal'].CrossProduct(cs.BasisZ).Normalize()  # in-plane, perpendicular to the end axis
    width = abs(cs.BasisX.DotProduct(across)) * conn.Width + abs(cs.BasisY.DotProduct(across)) * conn.Height
    return ((feet_to_mm(rel.DotProduct(frame['x'])), feet_to_mm(rel.DotProduct(frame['y']))),
            (cs.BasisZ.DotProduct(frame['x']), cs.BasisZ.DotProduct(frame['y'])), feet_to_mm(width))


def elbow_section(doc, member, frame, number, half=None):
    """Elevation-style section of a rise/drop elbow, looking along its bend-plane normal.

    The section plane stands SECTION_STANDOFF_MM clear of the duct face (not through its
    centre) so the marker on the order plan does not sit on the duct lines; the far clip
    reaches past the duct. Returns (section, plane_origin): annotations are laid in the
    section plane, i.e. at plane_origin, with the same 2D coordinates as frame.
    """
    section_type = first_or_none([t for t in DB.FilteredElementCollector(doc).OfClass(DB.ViewFamilyType)
                                  if t.ViewFamily == DB.ViewFamily.Section])
    if section_type is None:
        raise ValueError('Không có ViewFamilyType Section để vẽ chi tiết co đứng STT {}.'.format(number))
    ports = frame['ports']
    if half is None:
        half = max(ports[0].Origin.DistanceTo(ports[1].Origin), ports[0].Width, ports[0].Height) + 1.0
    depth = max(ports[0].Width, ports[0].Height) / 2.0 + 0.2
    standoff = depth + mm_to_feet(SECTION_STANDOFF_MM)
    # Revit puts the section line at the box's Min.Z and looks towards +Z (probe 2026-11-22),
    # so the cut plane sits standoff before the duct and the box runs through it.
    plane_origin = frame['origin'] - frame['normal'].Multiply(standoff)
    transform = DB.Transform.Identity
    transform.Origin = plane_origin
    transform.BasisX = frame['x']
    transform.BasisY = frame['y']
    transform.BasisZ = frame['normal']
    box = DB.BoundingBoxXYZ()
    box.Transform = transform
    box.Min = DB.XYZ(-half, -half, 0.0)
    box.Max = DB.XYZ(half, half, standoff + depth)
    section = DB.ViewSection.CreateSection(doc, section_type.Id, box)
    section.ViewTemplateId = DB.ElementId.InvalidElementId  # default section template locks style/detail
    section.DetailLevel = DB.ViewDetailLevel.Fine  # Coarse draws ducts as single lines
    section.DisplayStyle = DB.DisplayStyle.HLR
    return section, plane_origin


def _part_type(element):
    try:
        return str(element.MEPModel.PartType)
    except Exception:
        return ''


def _peer_through_unions(conn, owner_id, max_hops=3):
    """Element physically connected at conn, walking through Union fittings.
    Returns (peer or None, [union elements passed])."""
    unions = []
    for _hop in range(max_hops):
        peer = None
        for ref in conn.AllRefs:
            if ref.ConnectorType != DB.ConnectorType.Logical and ref.Owner.Id.Value != owner_id:
                peer = ref
                break
        if peer is None:
            return None, unions
        element = peer.Owner
        if _part_type(element) != 'Union':
            return element, unions
        unions.append(element)
        others = [c for c in exporter.ports(element) if not c.Origin.IsAlmostEqualTo(peer.Origin)]
        if len(others) != 1:
            return None, unions
        conn, owner_id = others[0], element.Id.Value
    return None, unions


def vertical_offsets(approved_elements):
    """Rise/drop offsets: elbow - straight duct - elbow, both elbows bending in the same
    vertical plane (Unions in between allowed). Returns dicts(elbows, duct, unions)."""
    approved_ids = set(e.Id.Value for e in approved_elements)
    found = []
    for duct in approved_elements:
        if not isinstance(duct, DB.Mechanical.Duct):
            continue
        ports = exporter.ports(duct)
        if len(ports) != 2:
            continue
        elbows, unions = [], []
        for port in ports:
            peer, passed = _peer_through_unions(port, duct.Id.Value)
            unions += passed
            elbows.append(peer)
        if any(e is None or e.Id.Value not in approved_ids for e in elbows) or elbows[0].Id == elbows[1].Id:
            continue
        frames = [elbow_frame(e) for e in elbows]
        if any(f is None or f['plan'] for f in frames):
            continue
        n_a, n_b = frames[0]['normal'], frames[1]['normal']
        if abs(n_a.DotProduct(n_b)) < 0.99 or abs((frames[1]['origin'] - frames[0]['origin']).DotProduct(n_a)) > 0.05:
            continue
        found.append(dict(elbows=elbows, duct=duct, unions=unions, frame=frames[0], frame_b=frames[1]))
    return found


def offset_detail(doc, offset, index, numbers_by_id, tag_type, plan_view):
    """Section through a rise/drop offset with every member's STT tag and the duct length."""
    elbow_a, elbow_b, duct = offset['elbows'][0], offset['elbows'][1], offset['duct']
    frame = dict(offset['frame'])
    frame['origin'] = (offset['frame']['origin'] + offset['frame_b']['origin']) * 0.5
    members = [elbow_a, duct, elbow_b]
    span = offset['frame']['origin'].DistanceTo(offset['frame_b']['origin'])
    ports = frame['ports']
    detail, plane_origin = elbow_section(doc, elbow_a, frame, index,
                                         half=span / 2.0 + max(ports[0].Width, ports[0].Height) + 1.0)
    numbers = [numbers_by_id[m.Id.Value] for m in members]
    # The order plan's name carries the unique order code, so reruns never clash.
    detail.Name = 'PK CHI TIẾT LƯỢN - {} - {}'.format(index, plan_view.Name)[:120]
    detail.Scale = DETAIL_SCALE
    title = detail.get_Parameter(DB.BuiltInParameter.VIEW_DESCRIPTION)
    if title is not None and not title.IsReadOnly:
        title.Set(drawing.offset_detail_title(index, numbers)[:120])
    shown = members + list(offset['unions'])
    isolate_elements(doc, detail, set(e.Id.Value for e in shown))
    crop_to_elements(doc, detail, shown, mm_to_feet(DETAIL_CLEARANCE_MM))
    annotation_crop = detail.get_Parameter(DB.BuiltInParameter.VIEWER_ANNOTATION_CROP_ACTIVE)
    if annotation_crop is not None and not annotation_crop.IsReadOnly:
        annotation_crop.Set(0)
    tags = {}
    for member, number in zip(members, numbers):
        box = member.get_BoundingBox(None)
        center = (box.Min + box.Max) * 0.5
        center = center - frame['normal'].Multiply((center - plane_origin).DotProduct(frame['normal']))
        tag = stt.create_tag(doc, tag_type, detail, member, center)
        tags[str(tag.Id.Value)] = (member.Id.Value, str(number))
    ends = [_end_in_frame(conn, frame) for conn in exporter.ports(duct)]
    dims = draw_dimensions(doc, detail, frame, plane_origin,
                           drawing.straight_edge_dimension(ends[0], ends[1], offset_mm=ELBOW_DIM_OFFSET_MM),
                           duct.Id.Value)
    # The elbows of an offset get no separate detail (one section per offset), so one of
    # them - both share an STT row - carries the elbow fabrication dimensions here.
    frame_a = offset['frame']
    elbow_plane = frame_a['origin'] + frame_a['normal'].Multiply(
        (plane_origin - frame_a['origin']).DotProduct(frame_a['normal']))
    duct_box = duct.get_BoundingBox(None)
    dims += elbow_dimensions(doc, detail, elbow_a, frame_a, elbow_plane,
                             skip_end_toward=(duct_box.Min + duct_box.Max) * 0.5)
    return detail, tags, dims


def _invisible_line_style(doc):
    for style in DB.FilteredElementCollector(doc).OfClass(DB.GraphicsStyle):
        category = style.GraphicsStyleCategory
        if category is not None and category.Id.Value == int(DB.BuiltInCategory.OST_InvisibleLines):
            return style
    return None


def elbow_dimensions(doc, detail_view, member, frame, plane_origin=None, skip_end_toward=None):
    """Dimension end widths and side edges of an elbow in its bend plane; returns [(dim_id, length_mm)].

    References are invisible detail lines laid on the family edges computed from the
    two connectors, so the measured value is the fabrication length, not a family face.
    """
    if frame is None:
        return []
    ends = [_end_in_frame(conn, frame) for conn in frame['ports']]
    origin = plane_origin or frame['origin']
    if frame['plan']:
        origin = DB.XYZ(0, 0, detail_view.Origin.Z)
    dims = drawing.elbow_plan_dimensions(ends[0], ends[1], offset_mm=ELBOW_DIM_OFFSET_MM)
    if skip_end_toward is not None:
        # In an offset detail the end facing the straight duct equals the duct width and its
        # dimension would cross the duct and its STT tag, so leave it out.
        rel = skip_end_toward - frame['origin']
        target = (feet_to_mm(rel.DotProduct(frame['x'])), feet_to_mm(rel.DotProduct(frame['y'])))
        kept = []
        for dim in dims:
            mid = ((dim['p0'][0] + dim['p1'][0]) / 2.0, (dim['p0'][1] + dim['p1'][1]) / 2.0)
            facing = dim['normal'][0] * (target[0] - mid[0]) + dim['normal'][1] * (target[1] - mid[1])
            if not (dim['kind'] == 'end' and facing > 0):
                kept.append(dim)
        dims = kept
    return draw_dimensions(doc, detail_view, frame, origin, dims, member.Id.Value)


def draw_dimensions(doc, detail_view, frame, origin, dims, owner_id):
    """Lay invisible reference lines for 2D dims (frame coords, mm) and dimension them."""
    style = _invisible_line_style(doc)

    def to_model(pt):
        return origin + frame['x'].Multiply(mm_to_feet(pt[0])) + frame['y'].Multiply(mm_to_feet(pt[1]))

    created = []
    for dim in dims:
        p0, p1 = to_model(dim['p0']), to_model(dim['p1'])
        line_el = doc.Create.NewDetailCurve(detail_view, DB.Line.CreateBound(p0, p1))
        if style is not None:
            line_el.LineStyle = style
        refs = DB.ReferenceArray()
        refs.Append(line_el.GeometryCurve.GetEndPointReference(0))
        refs.Append(line_el.GeometryCurve.GetEndPointReference(1))
        off = (frame['x'].Multiply(dim['normal'][0]) + frame['y'].Multiply(dim['normal'][1])).Multiply(
            mm_to_feet(dim['offset_mm']))
        dimension = doc.Create.NewDimension(detail_view, DB.Line.CreateBound(p0 + off, p1 + off), refs)
        if dimension is None:
            raise ValueError('Không tạo được kích thước {} cho cấu kiện {}.'.format(dim['kind'], owner_id))
        created.append((dimension.Id.Value, dim['length_mm']))
    return created


def detail_title_offset_mm(view_id, transition_view_ids):
    """Viewport title distance below the drawn content: the title text stands above its
    line, so the two-projection reducer details (lines down to the bottom edge) get more."""
    return 2.0 + (TRANSITION_LABEL_DROP_MM if view_id in transition_view_ids else 0.0)


def draw_line_dimensions(doc, view, curves, dims, number):
    """Dimension drawn detail lines directly: refs = (line index, end 0/1) or (line index, None)
    for the whole line (two parallel faces). Returns [(dim_id, length_mm)]."""
    created = []
    for dim in dims:
        refs = DB.ReferenceArray()
        for index, end in dim['refs']:
            curve = curves[index] if index < len(curves) else None
            if curve is None:
                raise ValueError('Chi tiết STT {} thiếu nét để ghi kích thước {}.'.format(number, dim['kind']))
            geometry = curve.GeometryCurve
            refs.Append(geometry.Reference if end is None else geometry.GetEndPointReference(end))
        nx, ny = dim['normal']
        shift = DB.XYZ(nx, ny, 0).Multiply(mm_to_feet(dim['offset_mm']))
        p0 = DB.XYZ(mm_to_feet(dim['p0'][0]), mm_to_feet(dim['p0'][1]), 0) + shift
        p1 = DB.XYZ(mm_to_feet(dim['p1'][0]), mm_to_feet(dim['p1'][1]), 0) + shift
        dimension = doc.Create.NewDimension(view, DB.Line.CreateBound(p0, p1), refs)
        if dimension is None:
            raise ValueError('Không tạo được kích thước {} cho chi tiết STT {}.'.format(dim['kind'], number))
        created.append((dimension.Id.Value, dim['length_mm']))
    return created


def build(doc, values, groups, elements, source, context_elements=()):
    """Create an isolated order sheet with geometry and Excel-STT-only numeric annotations.

    elements: members with an order row (get STT tags). context_elements: the rest of the
    user's selection, shown in halftone so the route reads complete.
    """
    titleblock = None
    for symbol in DB.FilteredElementCollector(doc).OfCategory(DB.BuiltInCategory.OST_TitleBlocks).WhereElementIsElementType():
        if '{}: {}'.format(symbol.FamilyName, DB.Element.Name.GetValue(symbol)) == values['titleblock']:
            titleblock = symbol
            break
    if titleblock is None:
        raise ValueError('Không tìm thấy title block {}.'.format(values['titleblock']))
    numbers = [s.SheetNumber for s in DB.FilteredElementCollector(doc).OfClass(DB.ViewSheet)]
    number = drawing.sheet_number(values['order_code'])
    drawing.check_unique_sheet_number(number, numbers)

    approved_id_set = set(e.Id.Value for e in elements)
    sequence_labels = []
    required_label_members = []
    for label in drawing.fabrication_order_labels(groups):
        try:
            member_id = int(label['id'])
        except (ValueError, TypeError):
            raise ValueError('ElementId {} trong nhóm STT {} không hợp lệ.'.format(
                label.get('id'), label.get('number')))
        if member_id in approved_id_set:
            sequence_labels.append(label)
            required_label_members.append(member_id)
    if set(required_label_members) != approved_id_set:
        missing = sorted(approved_id_set - set(required_label_members))
        raise ValueError('Thiếu tag STT cho cấu kiện được duyệt: {}.'.format(
            ', '.join(str(item) for item in missing[:10])))

    # 1. Duplicate view settings only; source annotations do not belong on the order drawing.
    view_id = source.Duplicate(DB.ViewDuplicateOption.Duplicate)
    view = doc.GetElement(view_id)
    view.Name = 'PK ĐẶT HÀNG - {} - {}'.format(values['order_code'], values['route'])[:120]
    values = dict(values)  # auto scale is resolved below from the title block
    view.Scale = values['scale'] or drawing.SCALES[0]
    view.DisplayStyle = DB.DisplayStyle.HLR

    view.ViewTemplateId = DB.ElementId.InvalidElementId
    try:
        view.Discipline = DB.ViewDiscipline.Mechanical
    except Exception:
        pass
    approved_category_ids = set(e.Category.Id.Value for e in list(elements) + list(context_elements)
                                if e.Category is not None)
    for category_id in approved_category_ids:
        try:
            cat_id = DB.ElementId(category_id)
            if view.CanCategoryBeHidden(cat_id):
                view.SetCategoryHidden(cat_id, False)
        except Exception:
            pass
    desc_param = view.get_Parameter(DB.BuiltInParameter.VIEW_DESCRIPTION)
    if desc_param is not None and not desc_param.IsReadOnly:
        desc_param.Set(drawing.sheet_title(values['route']))

    if view.ViewType in (DB.ViewType.FloorPlan, DB.ViewType.EngineeringPlan) and view.GenLevel:
        boxes = [element.get_BoundingBox(None) for element in elements]
        boxes = [box for box in boxes if box is not None]
        if boxes:
            vr = view.GetViewRange()
            base = view.GenLevel.ProjectElevation
            bottom = min(box.Min.Z for box in boxes) - base - 1.0
            top = max(box.Max.Z for box in boxes) - base + 1.0
            for plane, offset in ((DB.PlanViewPlane.TopClipPlane, top),
                                  (DB.PlanViewPlane.CutPlane, top - 0.5),
                                  (DB.PlanViewPlane.BottomClipPlane, bottom),
                                  (DB.PlanViewPlane.ViewDepthPlane, bottom)):
                vr.SetLevelId(plane, view.GenLevel.Id)
                vr.SetOffset(plane, offset)
            view.SetViewRange(vr)
            doc.Regenerate()

    # 2. Durable visibility (R2): show the whole selected route. Members without an order
    # row (Union, deferred transitions, fan, flex) stay visible in halftone for context.
    shown_elements = list(elements) + list(context_elements)
    shown_id_set = approved_id_set | set(e.Id.Value for e in context_elements)
    isolate_elements(doc, view, shown_id_set)
    if context_elements:
        halftone = DB.OverrideGraphicSettings()
        halftone.SetHalftone(True)
        for element in context_elements:
            view.SetElementOverrides(element.Id, halftone)

    # 3. Crop in view's coordinate frame (R6: projects all 8 bounding corners, ports and curves)
    scope = view.get_Parameter(DB.BuiltInParameter.VIEWER_VOLUME_OF_INTEREST_CROP)
    if scope is not None and scope.AsElementId() != DB.ElementId.InvalidElementId:
        if scope.IsReadOnly or not scope.Set(DB.ElementId.InvalidElementId):
            raise ValueError('Mặt bằng nguồn khóa Scope Box; chọn mặt bằng có thể chỉnh crop.')
        doc.Regenerate()
    route_extent = view_frame_extent(view, shown_elements)

    # 4. Sheet and title-block measured layout (R6 & R9: compact sheet name)
    sheet = DB.ViewSheet.Create(doc, titleblock.Id)
    sheet.SheetNumber = number
    sheet.Name = drawing.sheet_title(values['route'])

    tb_inst = first_or_none(DB.FilteredElementCollector(doc, sheet.Id).OfCategory(DB.BuiltInCategory.OST_TitleBlocks))
    tb_box = tb_inst.get_BoundingBox(sheet) if tb_inst is not None else None
    if tb_box is not None:
        sheet_w = feet_to_mm(tb_box.Max.X - tb_box.Min.X)
        sheet_h = feet_to_mm(tb_box.Max.Y - tb_box.Min.Y)
        orig_x = feet_to_mm(tb_box.Min.X)
        orig_y = feet_to_mm(tb_box.Min.Y)
    else:
        paper_w, paper_h = drawing.PAPER_MM[values['paper']]
        sheet_w, sheet_h = paper_w, paper_h
        orig_x, orig_y = 0.0, 0.0

    # 3b. Scale: the user's choice, or the largest drawing whose crop fits this title block.
    if values['scale'] is None:
        values['scale'] = drawing.choose_plan_scale(
            feet_to_mm(route_extent[2] - route_extent[0]), feet_to_mm(route_extent[3] - route_extent[1]),
            drawing.plan_area_mm(sheet_w, sheet_h), CLEARANCE_MM)
    view.Scale = values['scale']
    min_x, min_y, max_x, max_y = crop_to_elements(
        doc, view, shown_elements, mm_to_feet(CLEARANCE_MM * values['scale']), extent=route_extent)
    plan_extent_w_mm = feet_to_mm(max_x - min_x) / float(values['scale'])
    plan_extent_h_mm = feet_to_mm(max_y - min_y) / float(values['scale'])

    candidates = drawing.detail_candidates(groups)
    layout = drawing.calculate_viewport_layout(sheet_w, sheet_h, orig_x, orig_y,
                                              plan_w_mm=plan_extent_w_mm,
                                              plan_h_mm=plan_extent_h_mm,
                                              paper=values['paper'])
    plan_pt = DB.XYZ(mm_to_feet(layout['plan_center'][0]), mm_to_feet(layout['plan_center'][1]), 0)
    plan_vp = create_sheet_viewport(doc, sheet, view, plan_pt)
    plan_vp.LabelOffset = DB.XYZ(0, -mm_to_feet(2.0), 0)
    plan_vp.LabelLineLength = mm_to_feet(100.0)

    # Rise/drop offsets (elbow + duct + elbow) get one extra assembly detail each; the order
    # rows stay as they are (elbows share one STT row, the duct is its own CN row).
    offsets = vertical_offsets(elements)
    offset_elbow_ids = set()
    for offset in offsets:
        for elbow in offset['elbows']:
            offset_elbow_ids.add(str(elbow.Id.Value))
    # One section per offset: elbows whose every member sits in an offset are dimensioned there.
    standalone = []
    for cand in candidates:
        if not (cand.get('ids') and set(str(i) for i in cand['ids']) <= offset_elbow_ids):
            standalone.append(cand)
    candidates = standalone
    detail_pages = drawing.calculate_detail_sheet_pages(
        sheet_w, sheet_h, len(candidates) + len(offsets), orig_x, orig_y, cell_mm=DETAIL_CELL_MM)
    detail_numbers = drawing.detail_sheet_numbers(number, len(detail_pages))
    used_sheet_numbers = list(numbers) + [number]
    for detail_number in detail_numbers:
        drawing.check_unique_sheet_number(detail_number, used_sheet_numbers)
        used_sheet_numbers.append(detail_number)

    # 5. No extra seam lines: Revit already draws each split duct end in Hidden Line.
    duct_elements = [e for e in elements if isinstance(e, DB.Mechanical.Duct)]

    # 6. Every physical member uses the same group STT as the Excel order row.
    straight_by_id = {}
    for element in duct_elements:
        mid_val = str(element.Id.Value)
        ports = exporter.ports(element)
        if len(ports) != 2:
            raise ValueError('Không xác định được hai đầu ống {} để đặt tag STT.'.format(mid_val))
        p0, p1 = ports[0].Origin, ports[1].Origin
        length_ft = p0.DistanceTo(p1)
        if length_ft < doc.Application.ShortCurveTolerance:
            raise ValueError('Ống {} ngắn hơn giới hạn Revit để đặt tag.'.format(mid_val))
        axis = (p1 - p0).Normalize()
        normal = DB.XYZ(-axis.Y, axis.X, 0.0)
        if normal.GetLength() < 1e-6:
            normal = DB.XYZ.BasisY
        else:
            normal = normal.Normalize()
        w_ft = ports[0].Width if ports[0].Shape == DB.ConnectorProfileType.Rectangular else ports[0].Radius * 2
        straight_by_id[mid_val] = dict(
            p0=(feet_to_mm(p0.X), feet_to_mm(p0.Y)),
            p1=(feet_to_mm(p1.X), feet_to_mm(p1.Y)),
            normal=(normal.X, normal.Y),
            width_mm=feet_to_mm(w_ft),
            bottom0=feet_to_mm(p0.Z) - 0.5 * exporter._extent(ports[0], DB.XYZ.BasisZ),
            bottom1=feet_to_mm(p1.Z) - 0.5 * exporter._extent(ports[1], DB.XYZ.BasisZ),
            system=system_abbreviation(element))

    # Plan STT = real Revit tag reading 10_STT; detail drafting views keep 2 mm TextNotes.
    stt.ensure_binding(doc)
    stt_plan = drawing.stt_write_plan(sequence_labels, current_stt(doc, sequence_labels))
    stt.write(doc, stt_plan['writes'])
    tag_type = stt.tag_symbol(doc)
    doc.Regenerate()

    drafting_needed = any([drawing.fitting_detail_ok(cand)[0] for cand in candidates])
    sequence_type = sequence_text_type(doc)  # plan size/BOD/length notes and detail STT
    sequence_type_id = sequence_type.Id if sequence_type is not None else DB.ElementId.InvalidElementId
    sequence_options = DB.TextNoteOptions(sequence_type_id) if sequence_type is not None else None
    if sequence_options is not None:
        sequence_options.HorizontalAlignment = DB.HorizontalTextAlignment.Center
        sequence_options.VerticalAlignment = DB.VerticalTextAlignment.Middle
    created_label_ids = []
    label_member_ids = {}
    sequence_label_texts = {}
    view_placed_boxes = []
    for label in sequence_labels:
        lid_int = int(label['id'])
        element = doc.GetElement(DB.ElementId(lid_int))
        if element is None:
            raise ValueError('Không tìm thấy cấu kiện {} trong nhóm STT {}.'.format(
                label['id'], label['number']))
        info = straight_by_id.get(label['id'])
        if info is not None:
            init_pt = ((info['p0'][0] + info['p1'][0]) * 0.5,
                       (info['p0'][1] + info['p1'][1]) * 0.5)
            normal = info['normal']
            step_mm = max(120.0, info['width_mm'] * 0.4)
        else:
            box = element.get_BoundingBox(view)
            if box is None:
                box = element.get_BoundingBox(None)
            if box is None:
                raise ValueError('Không đo được hình chiếu phụ kiện {} để đặt tag STT.'.format(label['id']))
            init_pt = (feet_to_mm((box.Min.X + box.Max.X) * 0.5),
                       feet_to_mm((box.Min.Y + box.Max.Y) * 0.5))
            normal = (0.0, 1.0)
            step_mm = 120.0
        label_text = label['text']
        chosen_pt, chosen_box = drawing.stagger_label_position(
            init_pt, normal, label_text, view_placed_boxes, values['scale'],
            step_mm=step_mm,
            text_height_mm=drawing.SEQUENCE_TAG_TEXT_MM)
        view_placed_boxes.append(chosen_box)
        final_xyz = DB.XYZ(mm_to_feet(chosen_pt[0]), mm_to_feet(chosen_pt[1]), view.Origin.Z)
        tag_el = stt.create_tag(doc, tag_type, view, element, final_xyz)
        created_label_ids.append(tag_el.Id.Value)
        sequence_label_texts[str(tag_el.Id.Value)] = label_text
        label_member_ids[str(tag_el.Id.Value)] = lid_int

    # 6b. Size/system/BOD per straight run, length per piece (FFL = level + form offset).
    plan_note_ids, plan_note_texts = place_plan_run_notes(
        doc, view, values, groups, straight_by_id, source, sequence_options, view_placed_boxes)

    # 7. Preserve fitting geometry; each detail contains only its Excel STT.
    created_detail_vp_ids = []
    created_drafting_view_ids = []
    created_detail_view_ids = []  # placement order: drafting and family detail views
    created_model_detail_view_ids = []
    created_model_detail_tag_ids = []
    model_detail_members = {}
    model_detail_dims = {}
    created_detail_tag_ids = []
    drafting_dims = {}
    detail_caption_texts = {}
    transition_view_ids = set()
    detail_title_offsets = {}
    created_detail_sheet_ids = []
    created_detail_vp_sheet_ids = []
    detail_tag_texts = {}
    detail_warnings = []
    drafting_type = first_or_none([t for t in DB.FilteredElementCollector(doc).OfClass(DB.ViewFamilyType)
                          if t.ViewFamily == DB.ViewFamily.Drafting])
    if drafting_needed and drafting_type is None:
        raise ValueError('Không tìm thấy ViewFamilyType dạng Drafting để tạo chi tiết phụ kiện.')
    offset_view_ids = []
    offset_tags = {}
    if candidates or offsets:
        for idx, cand in enumerate(candidates):
            ok, reason = drawing.fitting_detail_ok(cand)
            if not ok:
                # No verified 2D diagram (e.g. mitered elbow): show the real family instead.
                detail_warnings.append('STT {}: {} Chi tiết dùng hình family thật, chưa có kích thước.'.format(
                    cand['number'], reason))
                model_view, model_tag, member_id, dims = fitting_model_detail(doc, view, cand, tag_type)
                model_detail_dims[str(model_view.Id.Value)] = dims
                created_model_detail_view_ids.append(model_view.Id.Value)
                created_detail_view_ids.append(model_view.Id.Value)
                created_model_detail_tag_ids.append(model_tag.Id.Value)
                model_detail_members[str(model_tag.Id.Value)] = (member_id, str(cand['number']))
                continue

            detail_geom = drawing.fitting_detail_2d_geometry(cand, DETAIL_CELL_MM)
            if not detail_geom:
                raise ValueError('Không tạo được hình học chi tiết phụ kiện STT {}.'.format(cand['number']))

            drafting = DB.ViewDrafting.Create(doc, drafting_type.Id)
            drafting.Name = 'PK CHI TIẾT - {} - {}'.format(cand['number'], view.Name)[:120]
            # Two-projection reducers can be long: pick the scale that fits the paper cell.
            drafting.Scale = detail_geom.get('scale') or DETAIL_SCALE
            view_title = drafting.get_Parameter(DB.BuiltInParameter.VIEW_DESCRIPTION)
            if view_title is not None and not view_title.IsReadOnly and detail_geom.get('captions'):
                view_title.Set('CHI TIẾT {} - {} {}'.format(cand['number'], cand.get('code', ''), cand.get('size', ''))[:120])
            created_drafting_view_ids.append(drafting.Id.Value)
            created_detail_view_ids.append(drafting.Id.Value)
            detail_lines = []
            for line_coords in detail_geom.get('lines', []):
                p1 = DB.XYZ(mm_to_feet(line_coords[0]), mm_to_feet(line_coords[1]), 0)
                p2 = DB.XYZ(mm_to_feet(line_coords[2]), mm_to_feet(line_coords[3]), 0)
                curve = None
                if p1.DistanceTo(p2) > doc.Application.ShortCurveTolerance:
                    curve = doc.Create.NewDetailCurve(drafting, DB.Line.CreateBound(p1, p2))
                detail_lines.append(curve)
            for arc_info in detail_geom.get('arcs', []):
                cx, cy, r_mm, a_start, a_end = arc_info
                center = DB.XYZ(mm_to_feet(cx), mm_to_feet(cy), 0)
                try:
                    arc = DB.Arc.Create(center, mm_to_feet(r_mm), a_start, a_end, DB.XYZ.BasisX, DB.XYZ.BasisY)
                    doc.Create.NewDetailCurve(drafting, arc)
                except Exception as arc_ex:
                    raise ValueError('Không tạo được cung tròn chi tiết cho {}: {}'.format(
                        drawing.order_code(cand), arc_ex))

            if detail_geom.get('dims'):
                doc.Regenerate()  # detail curve references are valid once regenerated
                drafting_dims[str(drafting.Id.Value)] = draw_line_dimensions(
                    doc, drafting, detail_lines, detail_geom['dims'], cand['number'])
            if detail_geom.get('captions'):
                transition_view_ids.add(drafting.Id.Value)
            for cap_x, cap_y, cap_text in detail_geom.get('captions', []):
                caption = DB.TextNote.Create(doc, drafting.Id, DB.XYZ(mm_to_feet(cap_x), mm_to_feet(cap_y), 0),
                                             cap_text, sequence_options)
                detail_caption_texts[str(caption.Id.Value)] = cap_text

            tag_x, tag_y = drawing.detail_geometry_center(detail_geom)
            detail_text = str(cand['number'])
            detail_pt = DB.XYZ(mm_to_feet(tag_x), mm_to_feet(tag_y), 0)
            note = DB.TextNote.Create(doc, drafting.Id, detail_pt, detail_text, sequence_options)
            created_detail_tag_ids.append(note.Id.Value)
            detail_tag_texts[str(note.Id.Value)] = detail_text

        numbers_by_id = {}
        for label in sequence_labels:
            numbers_by_id[int(label['id'])] = label['number']
        for offset_index, offset in enumerate(offsets):
            offset_view, tags, dims = offset_detail(doc, offset, offset_index + 1, numbers_by_id, tag_type, view)
            offset_view_ids.append(offset_view.Id.Value)
            created_detail_view_ids.append(offset_view.Id.Value)
            offset_tags.update(tags)
            model_detail_dims[str(offset_view.Id.Value)] = dims

        # New drafting content counts as empty for Viewport.Create until regenerated.
        doc.Regenerate()
        detail_view_cursor = 0
        for page_index, page in enumerate(detail_pages):
            detail_sheet = DB.ViewSheet.Create(doc, titleblock.Id)
            detail_sheet.SheetNumber = detail_numbers[page_index]
            detail_sheet.Name = drawing.sheet_title(
                'Chi tiết {:02d} - {}'.format(page_index + 1, values['route']))
            created_detail_sheet_ids.append(detail_sheet.Id.Value)
            for center in page['centers']:
                drafting_id = created_detail_view_ids[detail_view_cursor]
                detail_view_cursor += 1
                point = DB.XYZ(mm_to_feet(center[0]), mm_to_feet(center[1]), 0)
                drafting_view = doc.GetElement(DB.ElementId(drafting_id))
                viewport = create_sheet_viewport(doc, detail_sheet, drafting_view, point)
                label_mm = detail_title_offset_mm(drafting_id, transition_view_ids)
                viewport.LabelOffset = DB.XYZ(0, -mm_to_feet(label_mm), 0)
                viewport.LabelLineLength = mm_to_feet(70.0)
                detail_title_offsets[str(viewport.Id.Value)] = label_mm
                created_detail_vp_ids.append(viewport.Id.Value)
                created_detail_vp_sheet_ids.append(detail_sheet.Id.Value)

    separate_plan_notes(doc, view, created_label_ids + plan_note_ids)

    return dict(
        scale=values['scale'],
        view_id=view.Id.Value,
        sheet_id=sheet.Id.Value,
        sheet_number=number,
        plan_vp_id=plan_vp.Id.Value,
        detail_vp_ids=created_detail_vp_ids,
        detail_vp_sheet_ids=created_detail_vp_sheet_ids,
        detail_sheet_ids=created_detail_sheet_ids,
        drafting_view_ids=created_drafting_view_ids,
        model_detail_view_ids=created_model_detail_view_ids,
        model_detail_tag_ids=created_model_detail_tag_ids,
        model_detail_members=model_detail_members,
        model_detail_dims=model_detail_dims,
        offset_view_ids=offset_view_ids,
        offset_tags=offset_tags,
        label_ids=created_label_ids,
        plan_note_ids=plan_note_ids,
        plan_note_texts=plan_note_texts,
        sequence_text_type_id=sequence_type_id.Value if sequence_type is not None else None,
        sequence_label_texts=sequence_label_texts,
        label_member_ids=label_member_ids,
        stt_tag_type_id=tag_type.Id.Value,
        detail_tag_ids=created_detail_tag_ids,
        detail_tag_texts=detail_tag_texts,
        drafting_dims=drafting_dims,
        detail_caption_texts=detail_caption_texts,
        detail_title_offsets=detail_title_offsets,
        detail_warnings=detail_warnings,
        required_label_count=len(required_label_members),
        required_detail_count=len(candidates),
        required_offset_count=len(offsets),
        approved_element_ids=list(approved_id_set),
        view_placed_boxes=view_placed_boxes
    )


def verify_created(doc, created):
    """Post-Commit: verify sheet, views, viewports, measured bounds, required IDs and visibility (R2, R6, R9)."""
    sheet = doc.GetElement(DB.ElementId(created['sheet_id']))
    view = doc.GetElement(DB.ElementId(created['view_id']))
    if not isinstance(sheet, DB.ViewSheet) or view is None:
        raise ValueError('Sheet hoặc view không còn sau Commit.')
    if not view.CropBoxActive:
        raise ValueError('CropBox của view chưa được kích hoạt.')
    if view.DisplayStyle != DB.DisplayStyle.HLR:
        raise ValueError('Mặt bằng đặt hàng chưa ở chế độ Hidden Line.')

    # 1. Native visible-scope verification (R9): verify approved model elements are visible in view
    visible_ids = set(e.Id.Value for e in DB.FilteredElementCollector(doc, view.Id).WhereElementIsNotElementType())
    for approved_id in created.get('approved_element_ids', []):
        el = doc.GetElement(DB.ElementId(approved_id))
        if el is None:
            raise ValueError('Cấu kiện đã duyệt ID {} không tồn tại sau Commit.'.format(approved_id))
        if el.IsHidden(view) or approved_id not in visible_ids:
            raise ValueError('Cấu kiện đã duyệt ID {} không hiển thị trong view đặt hàng.'.format(approved_id))

    # 2. Verify plan viewport
    plan_vp = doc.GetElement(DB.ElementId(created['plan_vp_id']))
    if not isinstance(plan_vp, DB.Viewport) or plan_vp.SheetId != sheet.Id:
        raise ValueError('Viewport mặt bằng chính không hợp lệ trên sheet.')
    # Revit may nudge the label a few mm on small viewports; only reject a label far from the edge.
    if abs(plan_vp.LabelOffset.Y + mm_to_feet(2.0)) > mm_to_feet(10.0):
        raise ValueError('Tên viewport mặt bằng chưa nằm sát dưới khung nhìn.')
    if abs(plan_vp.LabelLineLength - mm_to_feet(100.0)) > mm_to_feet(0.1):
        raise ValueError('Đường tiêu đề viewport mặt bằng chưa được thu gọn.')

    # 3. Verify all required creation IDs exist and have valid types
    if len(created.get('label_ids', [])) != created.get('required_label_count', 0):
        raise ValueError('Thiếu nhãn ghi chú cho các cấu kiện được duyệt (có {} / cần {}).'.format(
            len(created.get('label_ids', [])), created.get('required_label_count', 0)))
    # Plan TextNotes are only the size/BOD/length notes this run created; STT stays a Tag.
    plan_note_texts = created.get('plan_note_texts', {})
    plan_notes = list(DB.FilteredElementCollector(doc).OfClass(DB.TextNote).OwnedByView(view.Id))
    if set(note.Id.Value for note in plan_notes) != set(created.get('plan_note_ids', [])):
        raise ValueError('Mặt bằng đặt hàng có TextNote lạ; STT phải là Tag Revit.')
    for note in plan_notes:
        if note.Text.strip() != plan_note_texts.get(str(note.Id.Value), '').strip():
            raise ValueError('Ghi chú mặt bằng {} sai nội dung.'.format(note.Id.Value))
    actual_tag_ids = set(tag.Id.Value for tag in
        DB.FilteredElementCollector(doc, view.Id).OfClass(DB.IndependentTag))
    if actual_tag_ids != set(created.get('label_ids', [])):
        raise ValueError('Mặt bằng có tag ngoài các tag STT đã tạo.')
    for lid in created.get('label_ids', []):
        el = doc.GetElement(DB.ElementId(lid))
        if not isinstance(el, DB.IndependentTag) or el.OwnerViewId != view.Id:
            raise ValueError('Tag STT ID {} không hợp lệ trong view.'.format(lid))
        if el.GetTypeId().Value != created.get('stt_tag_type_id'):
            raise ValueError('Tag STT ID {} không dùng family {}.'.format(lid, drawing.STT_TAG_FAMILY))
        member_id = created.get('label_member_ids', {}).get(str(lid))
        if member_id not in stt.tagged_ids(el):
            raise ValueError('Tag STT ID {} không gắn đúng cấu kiện {}.'.format(lid, member_id))
        expected_text = created.get('sequence_label_texts', {}).get(str(lid))
        member_text = stt.read(doc.GetElement(DB.ElementId(member_id)))
        actual_text = (el.TagText or '').strip()
        if (not expected_text or not expected_text.isdigit()
                or member_text != expected_text or actual_text != expected_text):
            raise ValueError('Tag STT ID {} hiện "{}", {} = "{}", cần "{}".'.format(
                lid, actual_text, drawing.STT_PARAM_NAME, member_text, expected_text))
    if created.get('sequence_text_type_id') is not None:
        seq_type = doc.GetElement(DB.ElementId(created['sequence_text_type_id']))
        size = seq_type.get_Parameter(DB.BuiltInParameter.TEXT_SIZE) if seq_type else None
        if size is None or abs(size.AsDouble() - mm_to_feet(drawing.SEQUENCE_TAG_TEXT_MM)) > mm_to_feet(0.01):
            raise ValueError('Kiểu tag thứ tự sau Commit không còn cỡ chữ 2.0 mm.')

    detail_tag_count = len(created.get('detail_tag_ids', [])) + len(created.get('model_detail_tag_ids', []))
    if detail_tag_count != created.get('required_detail_count', 0):
        raise ValueError('Thiếu tag STT số cho chi tiết phụ kiện (có {} / cần {}).'.format(
            detail_tag_count, created.get('required_detail_count', 0)))
    offset_view_ids = set(created.get('offset_view_ids', []))
    if len(offset_view_ids) != created.get('required_offset_count', 0):
        raise ValueError('Thiếu chi tiết cụm lượn (có {} / cần {}).'.format(
            len(offset_view_ids), created.get('required_offset_count', 0)))
    for tid, (member_id, expected_text) in created.get('offset_tags', {}).items():
        tag = doc.GetElement(DB.ElementId(int(tid)))
        if (not isinstance(tag, DB.IndependentTag) or tag.OwnerViewId.Value not in offset_view_ids
                or member_id not in stt.tagged_ids(tag) or (tag.TagText or '').strip() != expected_text):
            raise ValueError('Tag STT cụm lượn ID {} không đúng cấu kiện/số {}.'.format(tid, expected_text))
    model_view_ids = set(created.get('model_detail_view_ids', [])) | offset_view_ids
    for tid in created.get('model_detail_tag_ids', []):
        tag = doc.GetElement(DB.ElementId(tid))
        member_id, expected_text = created['model_detail_members'][str(tid)]
        if (not isinstance(tag, DB.IndependentTag) or tag.OwnerViewId.Value not in model_view_ids
                or member_id not in stt.tagged_ids(tag) or (tag.TagText or '').strip() != expected_text):
            raise ValueError('Tag STT chi tiết family ID {} không đúng cấu kiện/số {}.'.format(tid, expected_text))
        detail_view = doc.GetElement(tag.OwnerViewId)
        if doc.GetElement(DB.ElementId(member_id)).IsHidden(detail_view) or not detail_view.CropBoxActive:
            raise ValueError('View chi tiết STT {} không hiện phụ kiện hoặc chưa crop.'.format(expected_text))
    for view_id in model_view_ids:
        if any(True for _ in DB.FilteredElementCollector(doc, DB.ElementId(view_id)).OfClass(DB.TextNote)):
            raise ValueError('View chi tiết family có ghi chú ngoài tag STT.')
        # Dimensions must measure the fabrication lengths computed from the connectors.
        for dim_id, length_mm in created.get('model_detail_dims', {}).get(str(view_id), []):
            dimension = doc.GetElement(DB.ElementId(dim_id))
            if (not isinstance(dimension, DB.Dimension) or dimension.OwnerViewId.Value != view_id
                    or dimension.Value is None or abs(feet_to_mm(dimension.Value) - length_mm) > 0.5):
                raise ValueError('Kích thước chi tiết ID {} không đúng {} mm.'.format(dim_id, length_mm))
    drafting_ids = set(created.get('drafting_view_ids', []))
    captions = created.get('detail_caption_texts', {})
    expected_detail_note_ids = set(created.get('detail_tag_ids', [])) | set(int(cid) for cid in captions)
    actual_detail_note_ids = set(note.Id.Value for view_id in drafting_ids
        for note in DB.FilteredElementCollector(doc, DB.ElementId(view_id)).OfClass(DB.TextNote))
    if actual_detail_note_ids != expected_detail_note_ids:
        raise ValueError('View chi tiết có ghi chú ngoài tag STT và tên hình chiếu đã tạo.')
    for cid, expected_text in captions.items():
        caption = doc.GetElement(DB.ElementId(int(cid)))
        if (not isinstance(caption, DB.TextNote) or caption.OwnerViewId.Value not in drafting_ids
                or (caption.Text or '').strip() != expected_text or expected_text not in drawing.TRANSITION_CAPTIONS):
            raise ValueError('Tên hình chiếu chi tiết ID {} không đúng.'.format(cid))
    for view_id, dims in created.get('drafting_dims', {}).items():
        for dim_id, length_mm in dims:
            dimension = doc.GetElement(DB.ElementId(dim_id))
            if (not isinstance(dimension, DB.Dimension) or str(dimension.OwnerViewId.Value) != str(view_id)
                    or dimension.Value is None or abs(feet_to_mm(dimension.Value) - length_mm) > 0.5):
                raise ValueError('Kích thước chi tiết côn ID {} không đúng {} mm.'.format(dim_id, length_mm))
    for did in created.get('detail_tag_ids', []):
        el = doc.GetElement(DB.ElementId(did))
        expected_text = created.get('detail_tag_texts', {}).get(str(did))
        actual_text = (el.Text or '').strip() if isinstance(el, DB.TextNote) else ''
        if (not isinstance(el, DB.TextNote) or el.OwnerViewId.Value not in drafting_ids
                or not expected_text or actual_text != expected_text or not expected_text.isdigit()):
            raise ValueError('Tag STT chi tiết ID {} không hợp lệ hoặc có nội dung ngoài số.'.format(did))
        if el.GetTypeId().Value != created.get('sequence_text_type_id'):
            raise ValueError('Tag STT chi tiết ID {} không dùng kiểu chữ 2.0 mm.'.format(did))

    # Detail viewports
    if len(created.get('detail_vp_ids', [])) < created.get('required_detail_count', 0):
        raise ValueError('Thiếu viewport chi tiết (có {} / cần {}).'.format(
            len(created.get('detail_vp_ids', [])), created.get('required_detail_count', 0)))
    if len(created.get('detail_vp_ids', [])) != len(created.get('detail_vp_sheet_ids', [])):
        raise ValueError('Thiếu thông tin sheet chứa viewport chi tiết.')
    detail_sheet_ids = set(created.get('detail_sheet_ids', []))
    if any(sheet_id not in detail_sheet_ids for sheet_id in created.get('detail_vp_sheet_ids', [])):
        raise ValueError('Viewport chi tiết chưa được đặt trên sheet chi tiết đã tạo.')
    for vid in created.get('detail_vp_ids', []):
        el = doc.GetElement(DB.ElementId(vid))
        if not isinstance(el, DB.Viewport) or el.SheetId.Value not in detail_sheet_ids:
            raise ValueError('Viewport chi tiết ID {} không hợp lệ trên sheet chi tiết.'.format(vid))

    # 4. Measured viewport bounds on sheet.
    tb_inst = first_or_none(DB.FilteredElementCollector(doc, sheet.Id).OfCategory(DB.BuiltInCategory.OST_TitleBlocks))
    tb_box = tb_inst.get_BoundingBox(sheet) if tb_inst is not None else None
    if tb_box is not None:
        sheet_box = (tb_box.Min.X, tb_box.Min.Y, tb_box.Max.X, tb_box.Max.Y)
        tol_ft = mm_to_feet(2.0)

        plan_box_el = plan_vp.get_BoundingBox(sheet)
        if plan_box_el is not None:
            p_box = (plan_box_el.Min.X, plan_box_el.Min.Y, plan_box_el.Max.X, plan_box_el.Max.Y)
            if not drawing.box_within(p_box, sheet_box, tol_ft):
                raise ValueError('Viewport mặt bằng chính vượt ra ngoài giới hạn title block/sheet.')

    for detail_sheet_id in created.get('detail_sheet_ids', []):
        detail_sheet = doc.GetElement(DB.ElementId(detail_sheet_id))
        if not isinstance(detail_sheet, DB.ViewSheet):
            raise ValueError('Sheet chi tiết {} không hợp lệ sau Commit.'.format(detail_sheet_id))
        detail_titleblock = first_or_none(DB.FilteredElementCollector(doc, detail_sheet.Id)
                                          .OfCategory(DB.BuiltInCategory.OST_TitleBlocks))
        detail_tb_box = detail_titleblock.get_BoundingBox(detail_sheet) if detail_titleblock else None
        if detail_tb_box is None:
            raise ValueError('Không đo được title block của sheet chi tiết {}.'.format(detail_sheet_id))
        detail_sheet_box = (detail_tb_box.Min.X, detail_tb_box.Min.Y,
                            detail_tb_box.Max.X, detail_tb_box.Max.Y)
        detail_boxes = []
        for index, viewport_id in enumerate(created.get('detail_vp_ids', [])):
            if created['detail_vp_sheet_ids'][index] != detail_sheet_id:
                continue
            detail_vp = doc.GetElement(DB.ElementId(viewport_id))
            detail_box_el = detail_vp.get_BoundingBox(detail_sheet) if detail_vp else None
            if detail_box_el is None:
                raise ValueError('Không đo được viewport chi tiết {}.'.format(viewport_id))
            detail_box = (detail_box_el.Min.X, detail_box_el.Min.Y,
                          detail_box_el.Max.X, detail_box_el.Max.Y)
            label_mm = created.get('detail_title_offsets', {}).get(str(viewport_id), 2.0)
            if (abs(detail_vp.LabelOffset.Y + mm_to_feet(label_mm)) > mm_to_feet(0.1)
                    or abs(detail_vp.LabelLineLength - mm_to_feet(70.0)) > mm_to_feet(0.1)):
                raise ValueError('Tiêu đề viewport chi tiết {} chưa được thu gọn.'.format(viewport_id))
            if not drawing.box_within(detail_box, detail_sheet_box, tol_ft):
                raise ValueError('Viewport chi tiết vượt ra ngoài giới hạn title block/sheet.')
            if any(drawing.boxes_overlap(detail_box, existing) for existing in detail_boxes):
                raise ValueError('Các viewport chi tiết chồng lấn trên cùng sheet.')
            detail_boxes.append(detail_box)

    # 5. Verify that all created plan annotations are numeric and do not overlap.
    note_ids = created['label_ids'] + created.get('plan_note_ids', [])
    boxes = [plan_note_bounds(doc.GetElement(DB.ElementId(note_id)), view) for note_id in note_ids]
    if not drawing.check_view_text_overlaps(boxes, tolerance=mm_to_feet(0.5)):
        raise ValueError('Phát hiện trùng lấn ghi chú trong hệ tọa độ view.')


class DuctOrderSetupWindow(forms.WPFWindow):
    """One modal form for order setup and any per-fitting EI decisions."""
    def __init__(self, doc, ei_rows, sequence_warnings):
        xaml_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'DuctOrderDrawing.xaml')
        forms.WPFWindow.__init__(self, xaml_path)
        pk_styles.apply(self)
        from System.Windows import Thickness, Visibility
        from System.Windows.Controls import ComboBox, Orientation, StackPanel, TextBlock
        from System.Windows import TextWrapping, VerticalAlignment
        self._doc = doc
        self.values = None
        self.element_ei_overrides = {}
        self._ei_controls = []
        self._visibility = Visibility

        self._plans = sorted(source_plans(doc), key=lambda item: item.Name)
        self._titleblocks = sorted(list(DB.FilteredElementCollector(doc)
                              .OfCategory(DB.BuiltInCategory.OST_TitleBlocks).WhereElementIsElementType()),
                              key=lambda item: '{}: {}'.format(item.FamilyName, DB.Element.Name.GetValue(item)))
        self._fill_combo('cbSourcePlan', [item.Name for item in self._plans])
        self._fill_combo('cbScale', [drawing.AUTO_SCALE_LABEL] + ['1:{}'.format(value) for value in drawing.SCALES],
                         drawing.AUTO_SCALE_LABEL)
        self._fill_combo('cbPaper', sorted(drawing.PAPER_MM), 'A3')
        self._fill_combo('cbTitleBlock', [self._titleblock_label(item) for item in self._titleblocks])

        self._ei_controls = self._add_ei_rows(ei_rows, StackPanel, TextBlock, ComboBox, Thickness,
                                              Orientation, TextWrapping, VerticalAlignment)
        self._set_sequence_warnings(sequence_warnings)
        setup_notes = mep_setting_access.setup_notes(doc, None, ('duct_order',))
        if setup_notes:
            self.txtSetupNote.Text = '\n'.join(setup_notes)
            self.txtSetupNote.Visibility = Visibility.Visible
        self.HeaderBar.MouseLeftButtonDown += self._drag
        self.btnClose.Click += self._cancel
        self.btnCancel.Click += self._cancel
        self.btnAccept.Click += self._accept
        self.KeyDown += self._on_key_down

    @staticmethod
    def _titleblock_label(symbol):
        return '{}: {}'.format(symbol.FamilyName, DB.Element.Name.GetValue(symbol))

    def _fill_combo(self, name, items, selected=None):
        combo = self.FindName(name)
        for item in items:
            combo.Items.Add(item)
        if selected in items:
            combo.SelectedIndex = items.index(selected)
        elif items:
            combo.SelectedIndex = 0

    def _add_ei_rows(self, rows, StackPanel, TextBlock, ComboBox, Thickness,
                     Orientation, TextWrapping, VerticalAlignment):
        panel = self.FindName('eiRowsPanel')
        controls = []
        if not rows:
            self.FindName('eiSection').Visibility = self._visibility.Collapsed
            return controls
        for row in rows:
            uid = row.get('uid')
            choices = list(row.get('ei_choices') or [])
            if not choices:
                continue
            if not uid:
                raise ValueError('Không xác định được UniqueId của phụ kiện cần chọn EI.')
            line = StackPanel()
            line.Orientation = Orientation.Horizontal
            line.Margin = Thickness(0, 3, 0, 3)
            caption = TextBlock()
            caption.Text = 'Phụ kiện {} — {}'.format(row.get('id', ''), row.get('family_type', ''))
            caption.Width = 390
            caption.VerticalAlignment = VerticalAlignment.Center
            caption.TextWrapping = TextWrapping.Wrap
            combo = ComboBox()
            combo.Width = 180
            combo.Margin = Thickness(8, 0, 0, 0)
            for choice in choices + [EI_PENDING_LABEL]:
                combo.Items.Add(choice)
            combo.SelectedIndex = -1
            line.Children.Add(caption)
            line.Children.Add(combo)
            panel.Children.Add(line)
            controls.append((uid, row, combo))
        if not controls:
            self.FindName('eiSection').Visibility = self._visibility.Collapsed
        return controls

    def _set_sequence_warnings(self, warnings):
        panel = self.FindName('sequenceWarningPanel')
        warning_box = self.FindName('sequenceWarning')
        confirm = self.FindName('chkConfirmTentative')
        if warnings:
            panel.Visibility = self._visibility.Visible
            warning_box.Text = '\n'.join(warnings)
            warning_box.Visibility = self._visibility.Visible
            confirm.Visibility = self._visibility.Visible
        else:
            panel.Visibility = self._visibility.Collapsed
            warning_box.Visibility = self._visibility.Collapsed
            confirm.Visibility = self._visibility.Collapsed

    def _drag(self, sender, args):
        self.DragMove()

    def _cancel(self, sender, args):
        self.values = None
        self.Close()

    def _on_key_down(self, sender, args):
        from System.Windows.Input import Key
        if args.Key == Key.Escape:
            self._cancel(sender, args)
            args.Handled = True
        elif args.Key == Key.Enter:
            self._accept(sender, args)
            args.Handled = True

    def _accept(self, sender, args):
        self.txtError.Text = ''
        try:
            raw = {
                'order_code': self.txtOrderCode.Text,
                'route': self.txtRoute.Text,
                'source_plan': self.cbSourcePlan.SelectedItem,
                'scale': str(self.cbScale.SelectedItem).split(':')[-1].strip(),
                'paper': self.cbPaper.SelectedItem,
                'titleblock': self.cbTitleBlock.SelectedItem,
                'ffl_offset_mm': self.txtFflOffset.Text,
            }
            drawing.normalize_inputs(raw)
            if self.cbSourcePlan.SelectedIndex < 0:
                raise ValueError('Chọn mặt bằng nguồn trong dự án.')
            overrides = {}
            for uid, row, combo in self._ei_controls:
                if combo.SelectedIndex < 0:
                    raise ValueError('Chọn EI hoặc "{}" cho phụ kiện {}.'.format(
                        EI_PENDING_LABEL, row.get('id', '')))
                choice = str(combo.SelectedItem)
                if choice != EI_PENDING_LABEL:
                    if choice not in row.get('ei_choices', []):
                        raise ValueError('EI chọn cho phụ kiện {} không còn hợp lệ.'.format(row.get('id', '')))
                    overrides[uid] = choice
            if self.FindName('chkConfirmTentative').Visibility == self._visibility.Visible and not self.chkConfirmTentative.IsChecked:
                raise ValueError('Hãy xác nhận đã xem cảnh báo về thứ tự tuyến tạm hoặc hủy thao tác.')
            self.values = raw
            self.element_ei_overrides = overrides
            self.Close()
        except ValueError as ex:
            self.txtError.Text = str(ex)


def ask_inputs(doc, ei_rows, sequence_warnings):
    """Returns (raw inputs, EI overrides), or None when the user cancels."""
    window = DuctOrderSetupWindow(doc, ei_rows, sequence_warnings)
    window.ShowDialog()
    if window.values is None:
        return None
    return window.values, window.element_ei_overrides


def main():
    doc = revit.doc
    if doc is None or doc.IsFamilyDocument:
        forms.alert('Hãy mở dự án và chọn các đốt/phụ kiện sau khi chia.', title=TITLE)
        return
    elements = [doc.GetElement(i) for i in revit.uidoc.Selection.GetElementIds()]
    if not elements:
        forms.alert('Chọn lại các đốt và phụ kiện đầu ra sau Split trước khi chạy.', title=TITLE)
        return
    blocked = virtual_hosts(elements)
    if blocked:
        forms.alert(drawing.virtual_block_message(blocked), title=TITLE, warn_icon=True)
        return
    problems = record_problems(elements)
    if problems:
        forms.alert('Không tạo bản vẽ: đốt có hồ sơ không hợp lệ (sao chép hoặc đổi hình học):\n' +
                    '\n'.join(problems[:10]), title=TITLE, warn_icon=True)
        return
    cfg = settings_manager.load_settings('MepConfig', {})
    groups, issues = exporter.collect(doc, elements, cfg)
    ei_rows = [row for row in exporter.pending_rows(issues) if row.get('ei_choices')]
    sequence_warnings = drawing.tentative_sequence_warnings(issues)
    form_result = ask_inputs(doc, ei_rows, sequence_warnings)
    if form_result is None:
        return
    raw, element_ei_overrides = form_result
    if element_ei_overrides:
        groups, issues = exporter.collect(doc, elements, cfg, element_ei_overrides)
    mismatches = face_mismatches(doc, groups)
    blocked, reasons = drawing.scope_gate(groups, issues, mismatches)
    if blocked:
        forms.alert('Không tạo bản vẽ:\n' + '\n'.join(reasons[:10]), title=TITLE, warn_icon=True)
        return
    if reasons:
        choice = forms.CommandSwitchWindow.show(['Tiếp tục chỉ với đối tượng đủ dữ liệu', 'Hủy'],
            message='Phạm vi còn đối tượng chờ bổ sung:\n' + '\n'.join(reasons))
        if choice != 'Tiếp tục chỉ với đối tượng đủ dữ liệu':
            return

    # R3: reconcile approved scope consistently
    approved_elements, pending_elements = drawing.resolve_approved_scope(elements, groups)
    if not approved_elements:
        forms.alert('Không có cấu kiện hợp lệ nào để tạo bản vẽ.', title=TITLE, warn_icon=True)
        return

    try:
        values = drawing.normalize_inputs(raw)
        source = first_or_none([v for v in source_plans(doc) if v.Name == values['source_plan']])
        if source is None:
            raise ValueError('Không tìm thấy mặt bằng nguồn.')
        problem = drawing.source_plan_problem(str(source.ViewType), source.IsTemplate, False)
        if problem:
            raise ValueError(problem)
        context_elements = route_context(pending_elements)
        extent = selection_extent_mm(list(approved_elements) + context_elements)
        fit = None
        if values['scale'] is not None:  # auto scale is checked against the real title block in build
            fit = drawing.fit_message((extent[2] - extent[0], extent[3] - extent[1]),
                                      values['scale'], values['paper'], clearance_mm=CLEARANCE_MM)
        if fit:
            raise ValueError(fit)
        stt.binding_state(doc)
        approved_ids = set(str(e.Id.Value) for e in approved_elements)
        stt_labels = [label for label in drawing.fabrication_order_labels(groups) if label['id'] in approved_ids]
        stt_conflicts = drawing.stt_write_plan(stt_labels, current_stt(doc, stt_labels))['conflicts']
    except (ValueError, StopIteration) as ex:
        forms.alert(str(ex), title=TITLE, warn_icon=True)
        return
    if stt_conflicts:
        choice = forms.CommandSwitchWindow.show(['Ghi đè STT theo đơn này', 'Hủy'],
            message=drawing.stt_conflict_message(stt_conflicts))
        if choice != 'Ghi đè STT theo đơn này':
            return

    group = DB.TransactionGroup(doc, '[PYKHANG] Bản vẽ đặt hàng ống gió')
    transaction = DB.Transaction(doc, '[PYKHANG] Tạo sheet đặt hàng')
    created = tx.run(group, transaction,
                     lambda: build(doc, values, groups, approved_elements, source, context_elements),
                     lambda res: verify_created(doc, res))
    detail_numbers = [doc.GetElement(DB.ElementId(sheet_id)).SheetNumber
                      for sheet_id in created.get('detail_sheet_ids', [])]
    message = 'Đã tạo sheet `{}` (view {}, tỷ lệ 1:{})'.format(
        created['sheet_number'], created['view_id'], created['scale'])
    if detail_numbers:
        message += ' và sheet chi tiết: {}'.format(', '.join('`{}`'.format(n) for n in detail_numbers))
    script.get_output().print_md(message + '. Xuất PDF bằng nút Xuất CAD/PDF.')
    if created.get('detail_warnings'):
        script.get_output().print_md('**Phụ kiện chỉ có tag STT, chưa có hình học chi tiết:**')
        for warning in created['detail_warnings']:
            script.get_output().print_md('- ' + warning)


if __name__ == '__main__':
    try:
        main()
    except tx.TransactionError as ex:
        script.get_logger().exception('Duct order drawing transaction failed')
        forms.alert('{}\n\nTrạng thái: {}'.format(ex, ex.states), title=TITLE, warn_icon=True)
    except Exception as ex:
        script.get_logger().exception('Duct order drawing failed')
        forms.alert('Không tạo được bản vẽ: {}'.format(ex), title=TITLE, warn_icon=True)
