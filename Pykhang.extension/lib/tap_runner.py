# -*- coding: utf-8 -*-
"""
Runner cho lệnh Tap Connect (Nối ống nhánh vào ống chính dạng Tap / Takeoff).

Tính năng:
- Chọn 1 tuyến ống CHÍNH một lần, sau đó click liên tục các ống NHÁNH để nối.
- Ống nhánh CÙNG CAO ĐỘ  -> tạo Tap thẳng (NewTakeoffFitting).
- Ống nhánh LỆCH CAO ĐỘ  -> tạo Co 90° và đoạn đứng theo chênh cao thực tế.
- Pipe: chênh cao tối thiểu 100 mm. Duct: thử theo fitting/routing thực tế,
  không áp ngưỡng 100 mm hoặc ước lượng clearance 1.07 lần tiết diện.
- Nhấn ESC để kết thúc lệnh.

Hỗ trợ cả Pipe và Duct. Tuân thủ Transaction 3 cấp của Pykhang.
"""

from pyrevit import revit, DB, UI, forms, script

import math

from Autodesk.Revit.DB.Plumbing import Pipe
from Autodesk.Revit.DB.Mechanical import Duct
from Autodesk.Revit.Exceptions import OperationCanceledException

import conn_utils
import failure_log
import branch_runner
import tap_families
from unit_converter import mm_to_feet, feet_to_mm

logger = script.get_logger()


# ==============================================================================
# THAM SỐ CẤU HÌNH
# ==============================================================================
TOL_SAME_Z_MM = 10.0      # Dung sai coi là cùng cao độ (mm)
MIN_PIPE_OFFSET_MM = 100.0  # Chỉ áp dụng cho Pipe; Duct theo fitting thực tế
TOL_PERPENDICULAR = 0.05  # Dung sai kiểm tra ống nhánh vuông góc với ống chính


# ==============================================================================
# 1. TIỆN ÍCH CHUNG
# ==============================================================================
# Shared recorder: deletes warnings, keeps error text + ids, rolls back on errors.
WarningSwallower = failure_log.FailureRecorder


def is_supported_curve(elem):
    """Chỉ nhận Pipe hoặc Duct (các đối tượng hỗ trợ Takeoff)."""
    return isinstance(elem, (Pipe, Duct))


class MEPCurveOnlyFilter(UI.Selection.ISelectionFilter):
    """Bộ lọc cho phép chọn Pipe / Duct trên màn hình."""

    def AllowElement(self, elem):
        return is_supported_curve(elem)

    def AllowReference(self, reference, position):
        return True


def get_mep_curve_half_size(curve, tap_dir):
    """
    Lấy nửa kích thước vỏ ngoài của ống chính theo hướng Tap.
    - Ống tròn: trả về bán kính.
    - Ống chữ nhật: chiếu hướng Tap lên hệ tọa độ local (BasisX=Width, BasisY=Height).
    """
    dia_param = (curve.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM) or
                 curve.get_Parameter(DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM))
    if dia_param and dia_param.HasValue:
        return dia_param.AsDouble() / 2.0

    width_param = curve.get_Parameter(DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM)
    height_param = curve.get_Parameter(DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM)

    if width_param and height_param and width_param.HasValue and height_param.HasValue:
        half_w = width_param.AsDouble() / 2.0
        half_h = height_param.AsDouble() / 2.0
        conns = conn_utils.get_all_connectors(curve, ends_only=True)
        if conns:
            cs = conns[0].CoordinateSystem
            dx = abs(tap_dir.DotProduct(cs.BasisX))
            dy = abs(tap_dir.DotProduct(cs.BasisY))
            spans = []
            if dx > 1e-6:
                spans.append(half_w / dx)
            if dy > 1e-6:
                spans.append(half_h / dy)
            if spans:
                return min(spans)
        return half_h if abs(tap_dir.Z) > 0.5 else half_w

    return 0.0


def find_open_connector(elem, target_pt):
    """Tìm Connector đang hở gần target_pt nhất."""
    return conn_utils.find_nearest_connector(elem, target_pt, open_only=True)


def get_owner_level_id(doc, elem, fallback_pt):
    """Lấy LevelId của phần tử, nếu không có thì lấy Level gần cao độ nhất."""
    level_id = elem.LevelId
    if level_id and level_id != DB.ElementId.InvalidElementId:
        return level_id
    return conn_utils.get_nearest_level_id(doc, fallback_pt.Z)


def create_curve_between(doc, template, p1, p2):
    """
    Tạo đoạn ống mới (Pipe hoặc Duct) cùng loại với template, nối từ p1 tới p2.
    Kế thừa đường kính / kích thước và hệ thống từ template.
    """
    type_id = template.GetTypeId()
    sys_id = conn_utils.get_system_type_id_strict(template)
    level_id = get_owner_level_id(doc, template, p1)

    if isinstance(template, Pipe):
        new_elem = Pipe.Create(doc, sys_id, type_id, level_id, p1, p2)
        src_dia = conn_utils.get_diameter(template)
        if src_dia > 0:
            conn_utils.set_diameter(new_elem, src_dia)
        return new_elem

    if isinstance(template, Duct):
        new_elem = Duct.Create(doc, sys_id, type_id, level_id, p1, p2)
        # Kế thừa kích thước tiết diện từ ống mẫu
        for bip in (DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM,
                    DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM,
                    DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM):
            src_p = template.get_Parameter(bip)
            dst_p = new_elem.get_Parameter(bip)
            if src_p and dst_p and src_p.HasValue and not dst_p.IsReadOnly:
                dst_p.Set(src_p.AsDouble())
        return new_elem

    raise Exception("Chỉ hỗ trợ Pipe và Duct.")


# ==============================================================================
# 2. HÌNH HỌC: KHOẢNG CÁCH NGẮN NHẤT GIỮA 2 ĐƯỜNG THẲNG 3D
# ==============================================================================
def calc_shortest_line(main_curve, branch_curve):
    """
    Tính cặp điểm gần nhau nhất giữa trục ống chính và trục ống nhánh.
    Trả về (p_c, q_c, offset_dist):
      - q_c: điểm giao ảo trên trục ỐNG CHÍNH
      - p_c: điểm giao ảo trên trục ỐNG NHÁNH
      - offset_dist: khoảng cách lệch tâm giữa 2 trục
    Trả về (None, None, None) nếu 2 ống song song.
    """
    m_dir = main_curve.Direction
    b_dir = branch_curve.Direction
    m_origin = main_curve.GetEndPoint(0)
    b_origin = branch_curve.GetEndPoint(0)

    w0 = b_origin - m_origin
    a = 1.0
    b = b_dir.DotProduct(m_dir)
    c = 1.0
    d = b_dir.DotProduct(w0)
    e = m_dir.DotProduct(w0)

    denom = a * c - b * b
    if abs(denom) < 1e-9:
        return None, None, None

    t_param = (b * e - c * d) / denom
    s_param = (a * e - b * d) / denom

    p_c = b_origin + b_dir.Multiply(t_param)
    q_c = m_origin + m_dir.Multiply(s_param)
    return p_c, q_c, p_c.DistanceTo(q_c)


def is_perpendicular(branch_dir, main_dir):
    """Ống nhánh phải vuông góc với ống chính mới tạo được Tap / Co 90 độ."""
    return abs(branch_dir.DotProduct(main_dir)) < TOL_PERPENDICULAR


def lateral_offset_of(offset_3d, dz):
    """
    Tách thành phần lệch NGANG ra khỏi khoảng cách 3D giữa 2 trục ống.

    `calc_shortest_line()` trả về khoảng cách 3D giữa 2 trục, trong đó bao gồm
    cả chênh cao độ. Nhưng ống nhánh LỆCH CAO ĐỘ là trường hợp hợp lệ (lệnh sẽ
    tự tạo Co 90 + đoạn đứng), nên không được coi chênh cao là "lệch ra ngoài
    vỏ ống chính".

    Công thức: lateral = sqrt(offset_3d^2 - dz^2)
      - offset_3d = khoảng cách 3D ngắn nhất giữa 2 trục
      - dz        = |cao độ điểm gần nhất trên 2 trục|
    Trả về 0.0 khi trục ống nhánh cắt đúng trục ống chính (mọi chênh lệch đều
    là cao độ). Trả về 0.0 nếu dữ liệu không hợp lệ để tránh chặn nhầm.
    """
    if offset_3d <= 0.0:
        return 0.0
    if dz >= offset_3d:
        return 0.0
    return math.sqrt(max(0.0, offset_3d * offset_3d - dz * dz))


def get_min_bend_clearance(branch):
    """
    Ước lượng khoảng cách tối thiểu cần có để đặt được 1 Co 90 độ.
    Lấy theo đường kính ống nhánh (throat của Co ~ 1.07 x D).
    """
    dia = conn_utils.get_diameter(branch) if isinstance(branch, Pipe) else 0.0
    if dia <= 0:
        # Duct: dùng nửa chiều cao hoặc nửa chiều rộng lớn hơn
        w_p = branch.get_Parameter(DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM)
        h_p = branch.get_Parameter(DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM)
        vals = []
        if w_p and w_p.HasValue:
            vals.append(w_p.AsDouble())
        if h_p and h_p.HasValue:
            vals.append(h_p.AsDouble())
        dia = max(vals) if vals else mm_to_feet(100.0)
    return dia * 1.07


# ==============================================================================
# 3. DỰNG HÌNH HỌC TAP
# ==============================================================================
def do_straight_tap(doc, branch, main_curve, b_conn, connect_point):
    """
    Phương án 1: Ống nhánh cùng cao độ -> Tap thẳng vào ống chính.
    """
    branch_runner.trim_branch_pipe(branch, b_conn.Origin, connect_point)
    doc.Regenerate()

    new_conn = find_open_connector(branch, connect_point)
    if new_conn is None:
        raise Exception("Không tìm thấy Connector hở trên ống nhánh sau khi thu ngắn.")

    fitting = doc.Create.NewTakeoffFitting(new_conn, main_curve)
    return dict(fitting_id=fitting.Id, chain_ids=[branch.Id])


def do_offset_tap(doc, branch, main_curve, b_conn, p_c, q_c, branch_dir, main_radius):
    """
    Phương án 2: Ống nhánh lệch cao độ -> tạo Co 90 độ quay lên/xuống rồi Tap.

    Sơ đồ (trường hợp ống nhánh CAO HƠN ống chính, Co quay XUỐNG):
        far_pt ---------- p_c (thu ngắn ống nhánh tới đây)
                            |
                            |  Co 90 (quay xuống)
                            |
                          q_c ---- Tap vào mép vỏ ống chính
    """
    dz = q_c.Z - p_c.Z
    abs_dz = abs(dz)

    # Pipe retains the user-approved rule. Duct uses the existing geometry
    # builder and the actual Revit fitting trial, without a fixed offset gate.
    if isinstance(branch, Pipe) and abs_dz + 1e-9 < mm_to_feet(MIN_PIPE_OFFSET_MM):
        raise tap_families.GeometryError(
            "Ống nhánh lệch cao độ {:.0f} mm, nhỏ hơn chênh cao tối thiểu {:.0f} mm. "
            "Không đủ chỗ đặt Co 90 độ.".format(feet_to_mm(abs_dz), MIN_PIPE_OFFSET_MM)
        )

    go_down = dz < 0.0  # Ống nhánh cao hơn ống chính -> Co quay xuống
    z_dir = DB.XYZ.BasisZ if not go_down else DB.XYZ.BasisZ.Negate()

    # --- Điểm đặt Co trên trục ống nhánh ---
    p_bend = DB.XYZ(p_c.X, p_c.Y, p_c.Z)

    # Keep the legacy Pipe estimate only. A Duct endpoint may be extended to
    # the bend; its current endpoint gap is not its usable elbow run length.
    if isinstance(branch, Pipe):
        bend_clearance = get_min_bend_clearance(branch)
        if b_conn.Origin.DistanceTo(p_bend) < bend_clearance:
            raise tap_families.GeometryError(
                "Ống nhánh quá ngắn để đặt Co 90 độ (cần tối thiểu {:.0f} mm, hiện có {:.0f} mm).".format(
                    feet_to_mm(bend_clearance), feet_to_mm(b_conn.Origin.DistanceTo(p_bend)))
            )

    # --- Thu ngắn ống nhánh về điểm đặt Co ---
    branch_runner.trim_branch_pipe(branch, b_conn.Origin, p_bend)
    doc.Regenerate()

    # --- Tạo đoạn ống ĐỨNG đi từ Co tới cao độ trục ống chính ---
    # Điểm cuối đoạn đứng: cùng X, Y với p_bend nhưng hạ/nâng về cao độ q_c.Z
    vert_len = abs(q_c.Z - p_bend.Z)
    p_vert_end = p_bend + z_dir.Multiply(vert_len)

    vert_stub = create_curve_between(doc, branch, p_bend, p_vert_end)
    doc.Regenerate()

    # --- Nối Co 90 độ giữa ống nhánh và đoạn đứng ---
    c_branch_open = find_open_connector(branch, p_bend)
    c_vert_top = find_open_connector(vert_stub, p_bend)
    if c_branch_open is None or c_vert_top is None:
        raise Exception("Không tìm thấy Connector hở để tạo Co 90 độ.")

    try:
        elbow = doc.Create.NewElbowFitting(c_branch_open, c_vert_top)
    except Exception as ex:
        raise Exception(
            "Không tạo được Co 90 độ. Hãy kiểm tra Routing Preferences: {}".format(ex)
        )
    doc.Regenerate()

    # --- Tạo đoạn NGANG đệm từ chân đoạn đứng vào mép vỏ ống chính ---
    c_vert_bottom = find_open_connector(vert_stub, p_vert_end)
    if c_vert_bottom is None:
        raise Exception("Không tìm thấy Connector hở ở chân đoạn đứng.")

    # Hướng ngang của ống nhánh (đã vuông góc với ống chính), chiếu xuống mặt phẳng ngang
    horiz_dir = DB.XYZ(branch_dir.X, branch_dir.Y, 0.0)
    if horiz_dir.GetLength() < 1e-9:
        # Ống nhánh thẳng đứng: chân đoạn đứng đã nằm trên trục ống chính -> Tap trực tiếp
        fitting = doc.Create.NewTakeoffFitting(c_vert_bottom, main_curve)
        return dict(fitting_id=fitting.Id, chain_ids=[branch.Id, vert_stub.Id, elbow.Id])
    horiz_dir = horiz_dir.Normalize()

    # Khoảng cách thực từ chân đoạn đứng tới trục ống chính (theo phương ngang)
    dist_to_axis = (q_c - p_vert_end).DotProduct(horiz_dir)

    # Nếu chân đoạn đứng đã nằm trong vỏ ống chính thì Tap luôn, không cần đoạn ngang
    if abs(dist_to_axis) <= main_radius:
        fitting = doc.Create.NewTakeoffFitting(c_vert_bottom, main_curve)
        return dict(fitting_id=fitting.Id, chain_ids=[branch.Id, vert_stub.Id, elbow.Id])

    # Điểm Tap nằm trên mép vỏ ống chính
    tap_point = q_c - horiz_dir.Multiply(main_radius)
    chain_ids = [branch.Id, vert_stub.Id, elbow.Id]
    if p_vert_end.DistanceTo(tap_point) > mm_to_feet(5.0):
        horiz_stub = create_curve_between(doc, branch, p_vert_end, tap_point)
        doc.Regenerate()
        c_horiz_start = find_open_connector(horiz_stub, p_vert_end)
        if c_horiz_start is None:
            raise Exception("Không tìm thấy Connector hở ở đoạn ngang đệm.")

        try:
            elbow2 = doc.Create.NewElbowFitting(c_vert_bottom, c_horiz_start)
            chain_ids.extend([horiz_stub.Id, elbow2.Id])
        except Exception as ex:
            raise Exception(
                "Không tạo được Co 90 độ thứ hai. Hãy kiểm tra Routing Preferences: {}".format(ex)
            )
        doc.Regenerate()
        c_tap = find_open_connector(horiz_stub, tap_point)
    else:
        c_tap = find_open_connector(vert_stub, p_vert_end)

    if c_tap is None:
        raise Exception("Không tìm thấy Connector hở để tạo Tap.")

    fitting = doc.Create.NewTakeoffFitting(c_tap, main_curve)
    return dict(fitting_id=fitting.Id, chain_ids=chain_ids)


# ==============================================================================
# 4. LUỒNG THỰC THI CHÍNH
# ==============================================================================
def build_direct_tap(doc, main_id, branch_id, pick_pt):
    """Try Revit NewTakeoffFitting directly before any geometry pre-trimming or angle gate."""
    main, branch = doc.GetElement(main_id), doc.GetElement(branch_id)
    if main is None or branch is None:
        raise ValueError("Không tìm thấy ống chính hoặc nhánh.")
    if tap_families.category_for(main) != tap_families.category_for(branch):
        raise ValueError("Ống chính và nhánh phải cùng loại Pipe hoặc Duct.")
    main_line, branch_line = main.Location.Curve, branch.Location.Curve
    if not isinstance(main_line, DB.Line) or not isinstance(branch_line, DB.Line):
        raise ValueError("Chỉ hỗ trợ ống chính và nhánh là đoạn thẳng.")
    pick_pt = pick_pt if pick_pt is not None else branch_line.GetEndPoint(0)
    b_conn = find_open_connector(branch, pick_pt)
    if b_conn is None:
        raise ValueError("Không tìm thấy Connector hở trên ống nhánh.")
    fitting = doc.Create.NewTakeoffFitting(b_conn, main)
    if fitting is None:
        raise ValueError("NewTakeoffFitting không tạo được Tap trực tiếp.")
    return dict(fitting_id=fitting.Id, chain_ids=[branch.Id])


def build_tap(doc, main_id, branch_id, pick_pt):
    """Reacquire elements and ports after every rolled-back Family trial."""
    main, branch = doc.GetElement(main_id), doc.GetElement(branch_id)
    if main is None or branch is None:
        raise ValueError("Không tìm thấy ống chính hoặc nhánh.")
    if tap_families.category_for(main) != tap_families.category_for(branch):
        raise tap_families.GeometryError("Ống chính và nhánh phải cùng loại Pipe hoặc Duct.")
    main_line, branch_line = main.Location.Curve, branch.Location.Curve
    if not isinstance(main_line, DB.Line) or not isinstance(branch_line, DB.Line):
        raise tap_families.GeometryError("Chỉ hỗ trợ ống chính và nhánh là đoạn thẳng.")
    pick_pt = pick_pt if pick_pt is not None else branch_line.GetEndPoint(0)
    b_conn = find_open_connector(branch, pick_pt)
    if b_conn is None:
        raise ValueError("Không tìm thấy Connector hở trên ống nhánh.")
    p_c, q_c, offset_dist = calc_shortest_line(main_line, branch_line)
    if p_c is None:
        raise tap_families.GeometryError("Ống nhánh song song với ống chính, không thể tạo Tap.")
    far_conn = max(conn_utils.get_all_connectors(branch, ends_only=True),
                   key=lambda c: c.Origin.DistanceTo(b_conn.Origin))
    direction = p_c - far_conn.Origin
    if direction.GetLength() < 1e-9:
        raise tap_families.GeometryError("Ống nhánh quá ngắn để xác định hướng.")
    direction = direction.Normalize()
    radius = get_mep_curve_half_size(main, direction)
    dz = abs(q_c.Z - p_c.Z)
    lateral = lateral_offset_of(offset_dist, dz)
    if lateral > radius + mm_to_feet(10.0):
        raise tap_families.GeometryError("Ống nhánh nằm lệch hẳn ra ngoài vỏ ống chính ({:.0f} mm).".format(
                         feet_to_mm(lateral - radius)))
    if dz <= mm_to_feet(TOL_SAME_Z_MM):
        return do_straight_tap(doc, branch, main, b_conn, p_c - direction.Multiply(radius))
    both_flat = abs(main_line.Direction.Z) < 0.2 and abs(branch_line.Direction.Z) < 0.2
    if not both_flat and not is_perpendicular(branch_line.Direction, main_line.Direction):
        raise tap_families.GeometryError("Ống nhánh lệch cao độ cần vuông góc (90 độ) với ống chính hoặc nằm ngang để dựng Co.")
    return do_offset_tap(doc, branch, main, b_conn, p_c, q_c, direction, radius)


def run_tap_connect(uidoc):
    """Nối liên tiếp các nhánh; chỉ giữ mối nối đã kiểm tra sau Commit."""
    doc = uidoc.Document
    sel_filter = MEPCurveOnlyFilter()
    try:
        reference = uidoc.Selection.PickObject(UI.Selection.ObjectType.Element,
                     sel_filter, "Bước 1: Click chọn tuyến CHÍNH (Nhấn ESC để hủy)")
    except OperationCanceledException:
        return
    main = doc.GetElement(reference)
    if not is_supported_curve(main) or not isinstance(main.Location.Curve, DB.Line):
        forms.alert("Chỉ hỗ trợ ống chính Pipe hoặc Duct là đoạn thẳng.", title="Tap Connect")
        return
    main_id = main.Id
    with revit.TransactionGroup("[PYKHANG] Tap Connect", doc=doc):
        while True:
            try:
                reference = uidoc.Selection.PickObject(UI.Selection.ObjectType.PointOnElement,
                    sel_filter, "Bước 2: Click vào đầu tuyến NHÁNH (Nhấn ESC để kết thúc lệnh)")
            except OperationCanceledException:
                break
            branch = doc.GetElement(reference)
            if branch is None or branch.Id == main_id:
                continue
            branch_id, pick_pt = branch.Id, reference.GlobalPoint
            try:
                tap_families.connect(doc, main_id, branch_id,
                    lambda: build_tap(doc, main_id, branch_id, pick_pt),
                    direct_build=lambda: build_direct_tap(doc, main_id, branch_id, pick_pt))
            except Exception as ex:
                logger.exception("Tap Connect branch failed")
                forms.alert("Không thể tạo Tap cho ống nhánh này.\nChi tiết: {}".format(ex),
                            title="Tap Connect")
