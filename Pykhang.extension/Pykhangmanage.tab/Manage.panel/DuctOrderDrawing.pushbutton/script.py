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
import duct_split_virtual as virtual
import duct_joint_project as project
import pk_styles
from unit_converter import feet_to_mm, mm_to_feet

TITLE = 'Pykhang — Bản vẽ đặt hàng ống gió'
CLEARANCE_MM = 6.0  # R9: paper-side clearance between model extents and crop boundary
SEQUENCE_TEXT_TYPE_NAME = 'PYKHANG_DUCT_ORDER_SEQUENCE_2MM'
EI_PENDING_LABEL = 'Để chờ bổ sung'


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
    """Create a sheet viewport and reacquire it if pyRevit returns None from the API call."""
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


def build(doc, values, groups, elements, source):
    """Create an isolated order sheet with geometry and Excel-STT-only numeric annotations."""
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
    view.Scale = values['scale']
    view.DisplayStyle = DB.DisplayStyle.HLR

    view.ViewTemplateId = DB.ElementId.InvalidElementId
    try:
        view.Discipline = DB.ViewDiscipline.Mechanical
    except Exception:
        pass
    approved_category_ids = set(e.Category.Id.Value for e in elements if e.Category is not None)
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

    # 2. Durable visibility (R2): persistently hide elements not in approved selection
    others = [e.Id for e in DB.FilteredElementCollector(doc, view.Id).WhereElementIsNotElementType()
              if e.Id.Value not in approved_id_set and e.Category is not None and e.CanBeHidden(view)]
    if others:
        view.HideElements(List[DB.ElementId](others))

    # 3. Crop in view's coordinate frame (R6: projects all 8 bounding corners, ports and curves)
    scope = view.get_Parameter(DB.BuiltInParameter.VIEWER_VOLUME_OF_INTEREST_CROP)
    if scope is not None and scope.AsElementId() != DB.ElementId.InvalidElementId:
        if scope.IsReadOnly or not scope.Set(DB.ElementId.InvalidElementId):
            raise ValueError('Mặt bằng nguồn khóa Scope Box; chọn mặt bằng có thể chỉnh crop.')
        doc.Regenerate()
    crop = view.CropBox
    transform = crop.Transform
    inv = transform.Inverse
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

    clearance_ft = mm_to_feet(CLEARANCE_MM * values['scale'])
    min_x, min_y, max_x, max_y = drawing.crop_box_in_view_frame(pts_local, clearance_ft)
    view.CropBoxActive = True
    doc.Regenerate()
    box = view.CropBox
    box.Min = DB.XYZ(min_x, min_y, box.Min.Z)
    box.Max = DB.XYZ(max_x, max_y, box.Max.Z)
    view.CropBox = box
    view.CropBoxVisible = False
    doc.Regenerate()

    plan_extent_w_mm = feet_to_mm(max_x - min_x) / float(values['scale'])
    plan_extent_h_mm = feet_to_mm(max_y - min_y) / float(values['scale'])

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

    candidates = drawing.detail_candidates(groups)
    layout = drawing.calculate_viewport_layout(sheet_w, sheet_h, orig_x, orig_y,
                                              plan_w_mm=plan_extent_w_mm,
                                              plan_h_mm=plan_extent_h_mm,
                                              paper=values['paper'])
    plan_pt = DB.XYZ(mm_to_feet(layout['plan_center'][0]), mm_to_feet(layout['plan_center'][1]), 0)
    plan_vp = create_sheet_viewport(doc, sheet, view, plan_pt)
    plan_vp.LabelOffset = DB.XYZ(0, -mm_to_feet(2.0), 0)
    plan_vp.LabelLineLength = mm_to_feet(100.0)

    detail_pages = drawing.calculate_detail_sheet_pages(
        sheet_w, sheet_h, len(candidates), orig_x, orig_y)
    detail_numbers = drawing.detail_sheet_numbers(number, len(detail_pages))
    used_sheet_numbers = list(numbers) + [number]
    for detail_number in detail_numbers:
        drawing.check_unique_sheet_number(detail_number, used_sheet_numbers)
        used_sheet_numbers.append(detail_number)

    # 5a. Physical seams at duct joints across the joint face (R6: track IDs, no swallowed exceptions)
    created_seam_ids = []
    duct_elements = [e for e in elements if isinstance(e, DB.Mechanical.Duct)]
    for element in duct_elements:
        ports = exporter.ports(element)
        for p in ports:
            origin = p.Origin
            cs = p.CoordinateSystem
            if cs is None:
                continue
            axis = cs.BasisZ
            width_axis = DB.XYZ(-axis.Y, axis.X, 0)
            if width_axis.GetLength() < 1e-6:
                continue
            width_axis = width_axis.Normalize()
            w_ft = p.Width if p.Shape == DB.ConnectorProfileType.Rectangular else p.Radius * 2
            p1 = DB.XYZ(origin.X - width_axis.X * (w_ft / 2.0), origin.Y - width_axis.Y * (w_ft / 2.0), view.Origin.Z)
            p2 = DB.XYZ(origin.X + width_axis.X * (w_ft / 2.0), origin.Y + width_axis.Y * (w_ft / 2.0), view.Origin.Z)
            if p1.DistanceTo(p2) > doc.Application.ShortCurveTolerance:
                try:
                    curve_el = doc.Create.NewDetailCurve(view, DB.Line.CreateBound(p1, p2))
                    created_seam_ids.append(curve_el.Id.Value)
                except Exception as seam_ex:
                    raise ValueError('Không tạo được đường seam tại đầu nối ống {}: {}'.format(
                        element.Id.Value, seam_ex))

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
            width_mm=feet_to_mm(w_ft))

    sequence_type = sequence_text_type(doc) if sequence_labels else None
    sequence_type_id = sequence_type.Id if sequence_type is not None else DB.ElementId.InvalidElementId
    sequence_options = DB.TextNoteOptions(sequence_type_id) if sequence_type is not None else None
    if sequence_options is not None:
        sequence_options.HorizontalAlignment = DB.HorizontalTextAlignment.Center
        sequence_options.VerticalAlignment = DB.VerticalTextAlignment.Middle
    created_label_ids = []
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
        note_el = DB.TextNote.Create(doc, view.Id, final_xyz, label_text, sequence_options)
        created_label_ids.append(note_el.Id.Value)
        sequence_label_texts[str(note_el.Id.Value)] = label_text

    # 7. Preserve fitting geometry; each detail contains only its Excel STT.
    created_detail_vp_ids = []
    created_drafting_view_ids = []
    created_detail_tag_ids = []
    created_detail_sheet_ids = []
    created_detail_vp_sheet_ids = []
    detail_tag_texts = {}
    detail_warnings = []
    drafting_type = first_or_none([t for t in DB.FilteredElementCollector(doc).OfClass(DB.ViewFamilyType)
                          if t.ViewFamily == DB.ViewFamily.Drafting])
    if candidates and drafting_type is None:
        raise ValueError('Không tìm thấy ViewFamilyType dạng Drafting để tạo chi tiết phụ kiện.')
    if candidates:
        for idx, cand in enumerate(candidates):
            ok, reason = drawing.fitting_detail_ok(cand)
            if not ok:
                detail_warnings.append('STT {}: {}'.format(cand['number'], reason))
                drafting = DB.ViewDrafting.Create(doc, drafting_type.Id)
                drafting.Name = 'PK CHI TIẾT - {}'.format(cand['number'])[:120]
                drafting.Scale = 20
                created_drafting_view_ids.append(drafting.Id.Value)
                detail_text = str(cand['number'])
                note = DB.TextNote.Create(doc, drafting.Id, DB.XYZ(0, 0, 0), detail_text, sequence_options)
                created_detail_tag_ids.append(note.Id.Value)
                detail_tag_texts[str(note.Id.Value)] = detail_text
                continue

            detail_geom = drawing.fitting_detail_2d_geometry(cand)
            if not detail_geom:
                raise ValueError('Không tạo được hình học chi tiết phụ kiện STT {}.'.format(cand['number']))

            drafting = DB.ViewDrafting.Create(doc, drafting_type.Id)
            drafting.Name = 'PK CHI TIẾT - {}'.format(cand['number'])[:120]
            drafting.Scale = 20
            created_drafting_view_ids.append(drafting.Id.Value)
            for line_coords in detail_geom.get('lines', []):
                p1 = DB.XYZ(mm_to_feet(line_coords[0]), mm_to_feet(line_coords[1]), 0)
                p2 = DB.XYZ(mm_to_feet(line_coords[2]), mm_to_feet(line_coords[3]), 0)
                if p1.DistanceTo(p2) > doc.Application.ShortCurveTolerance:
                    doc.Create.NewDetailCurve(drafting, DB.Line.CreateBound(p1, p2))
            for arc_info in detail_geom.get('arcs', []):
                cx, cy, r_mm, a_start, a_end = arc_info
                center = DB.XYZ(mm_to_feet(cx), mm_to_feet(cy), 0)
                try:
                    arc = DB.Arc.Create(center, mm_to_feet(r_mm), a_start, a_end, DB.XYZ.BasisX, DB.XYZ.BasisY)
                    doc.Create.NewDetailCurve(drafting, arc)
                except Exception as arc_ex:
                    raise ValueError('Không tạo được cung tròn chi tiết cho {}: {}'.format(
                        drawing.order_code(cand), arc_ex))

            tag_x, tag_y = drawing.detail_geometry_center(detail_geom)
            detail_text = str(cand['number'])
            detail_pt = DB.XYZ(mm_to_feet(tag_x), mm_to_feet(tag_y), 0)
            note = DB.TextNote.Create(doc, drafting.Id, detail_pt, detail_text, sequence_options)
            created_detail_tag_ids.append(note.Id.Value)
            detail_tag_texts[str(note.Id.Value)] = detail_text

        detail_view_cursor = 0
        for page_index, page in enumerate(detail_pages):
            detail_sheet = DB.ViewSheet.Create(doc, titleblock.Id)
            detail_sheet.SheetNumber = detail_numbers[page_index]
            detail_sheet.Name = drawing.sheet_title(
                'Chi tiết {:02d} - {}'.format(page_index + 1, values['route']))
            created_detail_sheet_ids.append(detail_sheet.Id.Value)
            for center in page['centers']:
                drafting_id = created_drafting_view_ids[detail_view_cursor]
                detail_view_cursor += 1
                point = DB.XYZ(mm_to_feet(center[0]), mm_to_feet(center[1]), 0)
                drafting_view = doc.GetElement(DB.ElementId(drafting_id))
                viewport = create_sheet_viewport(doc, detail_sheet, drafting_view, point)
                viewport.LabelOffset = DB.XYZ(0, -mm_to_feet(2.0), 0)
                viewport.LabelLineLength = mm_to_feet(70.0)
                created_detail_vp_ids.append(viewport.Id.Value)
                created_detail_vp_sheet_ids.append(detail_sheet.Id.Value)

    separate_plan_notes(doc, view, created_label_ids)

    return dict(
        view_id=view.Id.Value,
        sheet_id=sheet.Id.Value,
        sheet_number=number,
        plan_vp_id=plan_vp.Id.Value,
        detail_vp_ids=created_detail_vp_ids,
        detail_vp_sheet_ids=created_detail_vp_sheet_ids,
        detail_sheet_ids=created_detail_sheet_ids,
        drafting_view_ids=created_drafting_view_ids,
        label_ids=created_label_ids,
        sequence_text_type_id=sequence_type_id.Value if sequence_type is not None else None,
        sequence_label_texts=sequence_label_texts,
        detail_tag_ids=created_detail_tag_ids,
        detail_tag_texts=detail_tag_texts,
        detail_warnings=detail_warnings,
        seam_ids=created_seam_ids,
        required_label_count=len(required_label_members),
        required_detail_count=len(candidates),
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
    if abs(plan_vp.LabelOffset.Y + mm_to_feet(2.0)) > mm_to_feet(0.1):
        raise ValueError('Tên viewport mặt bằng chưa nằm sát dưới khung nhìn.')
    if abs(plan_vp.LabelLineLength - mm_to_feet(100.0)) > mm_to_feet(0.1):
        raise ValueError('Đường tiêu đề viewport mặt bằng chưa được thu gọn.')

    # 3. Verify all required creation IDs exist and have valid types
    if len(created.get('label_ids', [])) != created.get('required_label_count', 0):
        raise ValueError('Thiếu nhãn ghi chú cho các cấu kiện được duyệt (có {} / cần {}).'.format(
            len(created.get('label_ids', [])), created.get('required_label_count', 0)))
    actual_plan_note_ids = set(note.Id.Value for note in
        DB.FilteredElementCollector(doc, view.Id).OfClass(DB.TextNote))
    if actual_plan_note_ids != set(created.get('label_ids', [])):
        raise ValueError('Mặt bằng có ghi chú TextNote ngoài các tag STT đã tạo.')
    for lid in created.get('label_ids', []):
        el = doc.GetElement(DB.ElementId(lid))
        if not isinstance(el, DB.TextNote) or el.OwnerViewId != view.Id:
            raise ValueError('Nhãn ghi chú ID {} không hợp lệ trong view.'.format(lid))
        expected_text = created.get('sequence_label_texts', {}).get(str(lid))
        actual_text = (el.Text or '').strip()
        if not expected_text or actual_text != expected_text or not expected_text.isdigit():
            raise ValueError('Tag thứ tự ID {} không chỉ chứa số như yêu cầu.'.format(lid))
        if el.GetTypeId().Value != created.get('sequence_text_type_id'):
            raise ValueError('Tag thứ tự ID {} không dùng kiểu chữ 2.0 mm.'.format(lid))
    if created.get('sequence_text_type_id') is not None:
        seq_type = doc.GetElement(DB.ElementId(created['sequence_text_type_id']))
        size = seq_type.get_Parameter(DB.BuiltInParameter.TEXT_SIZE) if seq_type else None
        if size is None or abs(size.AsDouble() - mm_to_feet(drawing.SEQUENCE_TAG_TEXT_MM)) > mm_to_feet(0.01):
            raise ValueError('Kiểu tag thứ tự sau Commit không còn cỡ chữ 2.0 mm.')

    if len(created.get('detail_tag_ids', [])) != created.get('required_detail_count', 0):
        raise ValueError('Thiếu tag STT số cho chi tiết phụ kiện (có {} / cần {}).'.format(
            len(created.get('detail_tag_ids', [])), created.get('required_detail_count', 0)))
    drafting_ids = set(created.get('drafting_view_ids', []))
    expected_detail_note_ids = set(created.get('detail_tag_ids', []))
    actual_detail_note_ids = set(note.Id.Value for view_id in drafting_ids
        for note in DB.FilteredElementCollector(doc, DB.ElementId(view_id)).OfClass(DB.TextNote))
    if actual_detail_note_ids != expected_detail_note_ids:
        raise ValueError('View chi tiết có ghi chú ngoài tag STT đã tạo.')
    for did in created.get('detail_tag_ids', []):
        el = doc.GetElement(DB.ElementId(did))
        expected_text = created.get('detail_tag_texts', {}).get(str(did))
        actual_text = (el.Text or '').strip() if isinstance(el, DB.TextNote) else ''
        if (not isinstance(el, DB.TextNote) or el.OwnerViewId.Value not in drafting_ids
                or not expected_text or actual_text != expected_text or not expected_text.isdigit()):
            raise ValueError('Tag STT chi tiết ID {} không hợp lệ hoặc có nội dung ngoài số.'.format(did))
        if el.GetTypeId().Value != created.get('sequence_text_type_id'):
            raise ValueError('Tag STT chi tiết ID {} không dùng kiểu chữ 2.0 mm.'.format(did))

    # Physical seams: verify curves exist in view
    for sid in created.get('seam_ids', []):
        el = doc.GetElement(DB.ElementId(sid))
        if not isinstance(el, DB.CurveElement) or el.OwnerViewId != view.Id:
            raise ValueError('Đường seam ID {} không hợp lệ trong view.'.format(sid))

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
            if (abs(detail_vp.LabelOffset.Y + mm_to_feet(2.0)) > mm_to_feet(0.1)
                    or abs(detail_vp.LabelLineLength - mm_to_feet(70.0)) > mm_to_feet(0.1)):
                raise ValueError('Tiêu đề viewport chi tiết {} chưa được thu gọn.'.format(viewport_id))
            if not drawing.box_within(detail_box, detail_sheet_box, tol_ft):
                raise ValueError('Viewport chi tiết vượt ra ngoài giới hạn title block/sheet.')
            if any(drawing.boxes_overlap(detail_box, existing) for existing in detail_boxes):
                raise ValueError('Các viewport chi tiết chồng lấn trên cùng sheet.')
            detail_boxes.append(detail_box)

    # 5. Verify that all created plan annotations are numeric and do not overlap.
    note_ids = created['label_ids']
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
        self._fill_combo('cbScale', ['1:{}'.format(value) for value in drawing.SCALES], '1:50')
        self._fill_combo('cbPaper', sorted(drawing.PAPER_MM), 'A3')
        self._fill_combo('cbTitleBlock', [self._titleblock_label(item) for item in self._titleblocks])

        self._ei_controls = self._add_ei_rows(ei_rows, StackPanel, TextBlock, ComboBox, Thickness,
                                              Orientation, TextWrapping, VerticalAlignment)
        self._set_sequence_warnings(sequence_warnings)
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
        extent = selection_extent_mm(approved_elements)
        fit = drawing.fit_message((extent[2] - extent[0], extent[3] - extent[1]),
                                  values['scale'], values['paper'], clearance_mm=CLEARANCE_MM)
        if fit:
            raise ValueError(fit)
    except (ValueError, StopIteration) as ex:
        forms.alert(str(ex), title=TITLE, warn_icon=True)
        return

    group = DB.TransactionGroup(doc, '[PYKHANG] Bản vẽ đặt hàng ống gió')
    transaction = DB.Transaction(doc, '[PYKHANG] Tạo sheet đặt hàng')
    created = tx.run(group, transaction,
                     lambda: build(doc, values, groups, approved_elements, source),
                     lambda res: verify_created(doc, res))
    detail_numbers = [doc.GetElement(DB.ElementId(sheet_id)).SheetNumber
                      for sheet_id in created.get('detail_sheet_ids', [])]
    message = 'Đã tạo sheet `{}` (view {})'.format(created['sheet_number'], created['view_id'])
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
