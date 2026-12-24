# -*- coding: utf-8 -*-
"""
Helper dùng chung cho thao tác Connector và hình học MEP trong pyRevit.
Tương thích cả CPython 3 và IronPython (Revit 2020 - 2025+).
"""

import itertools
import math
from pyrevit import revit, DB
from Autodesk.Revit import UI
from Autodesk.Revit.Exceptions import OperationCanceledException
import failure_log


class MepSelectionFilter(UI.Selection.ISelectionFilter):
    """Bộ lọc cho phép chọn MEPCurve hoặc FamilyInstance có MEPModel."""
    def AllowElement(self, elem):
        if isinstance(elem, DB.MEPCurve):
            return True
        if isinstance(elem, DB.FamilyInstance) and elem.MEPModel is not None:
            return True
        return False

    def AllowReference(self, reference, position):
        return True


def get_manager(elem):
    """Lấy ConnectorManager từ MEPCurve hoặc FamilyInstance."""
    if elem is None:
        return None
    if isinstance(elem, DB.MEPCurve):
        return elem.ConnectorManager
    if isinstance(elem, DB.FamilyInstance) and elem.MEPModel is not None:
        return elem.MEPModel.ConnectorManager
    return None


def get_connectors(elem, domain=None, ends_only=True, open_only=False):
    """
    Lấy danh sách Connector theo điều kiện.
    Sử dụng phép toán bitwise AND vì ConnectorType trong .NET là kiểu enum cờ [Flags].
    """
    res = []
    cm = get_manager(elem)
    if cm is None:
        return res

    end_mask = int(DB.ConnectorType.End) | int(DB.ConnectorType.Physical)

    for c in cm.Connectors:
        if domain is not None and c.Domain != domain:
            continue
        # Kiểm tra bitwise AND để không bỏ sót connector có cờ kết hợp
        if ends_only and not (int(c.ConnectorType) & end_mask):
            continue
        if open_only and c.IsConnected:
            continue
        res.append(c)
    return res


def get_all_connectors(elem, ends_only=True, open_only=False):
    """Lấy tất cả Connector (mọi hệ: Piping / HVAC / Electrical)."""
    return get_connectors(elem, domain=None, ends_only=ends_only, open_only=open_only)


def find_nearest_connector(elem, pt, open_only=True):
    """
    Tìm Connector của phần tử gần điểm pt nhất.
    Trả về None nếu phần tử không có connector hoặc tất cả đều đã kết nối (khi open_only=True).
    Caller cần kiểm tra kết quả trả về trước khi sử dụng.
    """
    connectors = get_all_connectors(elem, ends_only=True, open_only=open_only)
    if not connectors:
        return None
    return min(connectors, key=lambda c: c.Origin.DistanceTo(pt))


# Bí danh tương thích
find_nearest = find_nearest_connector


def pick_connector(uidoc, prompt="Click vào Connector:", open_only=True):
    """
    Cho người dùng click chọn trên phần tử MEP và lấy Connector gần nhất.
    Esc truyền OperationCanceledException cho caller để kết thúc lệnh.
    None chỉ biểu thị không tìm thấy Connector phù hợp sau khi chọn.
    """
    doc = uidoc.Document
    try:
        ref = uidoc.Selection.PickObject(
            UI.Selection.ObjectType.PointOnElement,
            MepSelectionFilter(),
            prompt
        )
    except OperationCanceledException:
        raise

    if ref is None:
        return None
    elem = doc.GetElement(ref.ElementId)
    return find_nearest_connector(elem, ref.GlobalPoint, open_only=open_only)


def get_connector_diameter(c):
    """
    Lấy đường kính Connector ống tròn.
    Ném lỗi ValueError rõ ràng nếu connector là ống chữ nhật/oval hoặc không có bán kính,
    tránh nuốt lỗi trả về 0 gây lỗi chia cho 0 ở caller.
    """
    if c is None:
        raise ValueError("Connector không được là None.")

    if hasattr(c, "Shape"):
        if c.Shape == DB.ConnectorProfileType.Round:
            return c.Radius * 2.0
        elif c.Shape in (DB.ConnectorProfileType.Rectangular, DB.ConnectorProfileType.Oval):
            # Với ống chữ nhật / oval, tính đường kính thủy lực tương đương: De = 2*W*H / (W+H)
            w, h = c.Width, c.Height
            if (w + h) > 1e-6:
                return (2.0 * w * h) / (w + h)
            return max(w, h)
    try:
        return c.Radius * 2.0
    except Exception as e:
        raise ValueError("Không thể xác định đường kính Connector (Shape: {}): {}".format(
            getattr(c, 'Shape', 'Unknown'), e))


def dist_to_segment(a, b, p):
    """
    Khoảng cách từ điểm p tới ĐOẠN THẲNG có giới hạn nối 2 điểm a và b (Clamped segment).
    Hình chiếu điểm p được giới hạn nằm trong khoảng [0, chiều dài đoạn ab].
    """
    ab = b - a
    length = ab.GetLength()
    if length < 1e-9:
        return a.DistanceTo(p)

    direction = ab.Normalize()
    t = (p - a).DotProduct(direction)
    if t < 0.0:
        t = 0.0
    elif t > length:
        t = length
    return p.DistanceTo(a + direction.Multiply(t))


def project_on_line(line, p):
    """
    Chiếu điểm p vuông góc lên ĐƯỜNG THẲNG VÔ HẠN (Unbounded Line) đi qua trục line.
    LƯU Ý: Hàm này KHÔNG giới hạn điểm chiếu nằm trong 2 đầu mút của line.
    """
    a = line.GetEndPoint(0)
    b = line.GetEndPoint(1)
    direction = (b - a).Normalize()
    t = (p - a).DotProduct(direction)
    return a + direction.Multiply(t)


def line_intersect_plane(line_or_pipe, plane):
    """
    Giao điểm giữa ĐƯỜNG THẲNG VÔ HẠN (Unbounded Line) của ống/line với mặt phẳng 3D (Plane).
    (Thuật toán chuẩn KeyMEP: MEP_Library.lineIntersectPlan).
    Đảm bảo không bao giờ bị clamp vào đầu mút của đoạn ống hữu hạn và tôn trọng 100% độ dốc ống.
    Trả về DB.XYZ hoặc None nếu đường thẳng song song với mặt phẳng.
    """
    if hasattr(line_or_pipe, "Location"):
        line = line_or_pipe.Location.Curve
    else:
        line = line_or_pipe
    p0 = line.GetEndPoint(0)
    p1 = line.GetEndPoint(1)
    v = (p1 - p0).Normalize()
    n = plane.Normal
    denom = n.DotProduct(v)
    if abs(denom) < 1e-9:
        return None
    t = n.DotProduct(plane.Origin - p0) / denom
    return p0 + v.Multiply(t)


def line_intersect_line(line_or_pipe1, line_or_pipe2):
    """
    Tìm giao điểm 3D (hoặc điểm gần nhau nhất trên đường thẳng thứ nhất) giữa 2 đường thẳng vô hạn của 2 ống
    (Chuẩn KeyMEP: MEP_Library.lineIntersectLine).
    """
    l1 = line_or_pipe1.Location.Curve if hasattr(line_or_pipe1, "Location") else line_or_pipe1
    l2 = line_or_pipe2.Location.Curve if hasattr(line_or_pipe2, "Location") else line_or_pipe2
    p1 = l1.GetEndPoint(0)
    u = (l1.GetEndPoint(1) - p1).Normalize()
    p2 = l2.GetEndPoint(0)
    v = (l2.GetEndPoint(1) - p2).Normalize()

    w0 = p1 - p2
    b = u.DotProduct(v)
    denom = 1.0 - b * b
    if abs(denom) < 1e-7:
        return None
    d = u.DotProduct(w0)
    e = v.DotProduct(w0)
    t1 = (b * e - d) / denom
    return p1 + u.Multiply(t1)


def extend_pipe(pipe, target_pt):
    """
    Kéo dài hoặc thu ngắn (Extend / Trim) ống về đúng điểm target_pt (Chuẩn KeyMEP: MEP_Library.extendPipe):
    - Luôn di chuyển đầu GẦN target_pt hơn về target_pt, và GIỮ NGUYÊN đầu XA target_pt.
    - Bảo toàn 100% hướng vector ban đầu p0 -> p1 của ống, không bao giờ đảo chiều 180° và không bao giờ cắt nhầm phần thân ống chính.
    """
    curve = pipe.Location.Curve
    p0 = curve.GetEndPoint(0)
    p1 = curve.GetEndPoint(1)
    if p0.DistanceTo(target_pt) < 1e-4 or p1.DistanceTo(target_pt) < 1e-4:
        return False
    if p0.DistanceTo(target_pt) < p1.DistanceTo(target_pt):
        new_curve = DB.Line.CreateBound(target_pt, p1)
    else:
        new_curve = DB.Line.CreateBound(p0, target_pt)
    if new_curve.Length < 1e-3:
        return False
    pipe.Location.Curve = new_curve
    pipe.Document.Regenerate()
    return True


def ensure_point_on_pipe_for_break(pipe, split_pt, margin_ft=0.1):
    """
    Đảm bảo điểm split_pt nằm bên trong đoạn ống trước khi gọi PlumbingUtils.BreakCurve.
    Nếu split_pt nằm ngoài đầu mút hoặc quá sát đầu mút, tự động kéo dài đầu gần nhất vượt qua split_pt một đoạn margin_ft.
    """
    curve = pipe.Location.Curve
    p0 = curve.GetEndPoint(0)
    p1 = curve.GetEndPoint(1)
    u = (p1 - p0).Normalize()
    length = curve.Length
    t = (split_pt - p0).DotProduct(u)
    if t < margin_ft:
        new_p0 = split_pt - u.Multiply(margin_ft)
        pipe.Location.Curve = DB.Line.CreateBound(new_p0, p1)
        pipe.Document.Regenerate()
    elif t > (length - margin_ft):
        new_p1 = split_pt + u.Multiply(margin_ft)
        pipe.Location.Curve = DB.Line.CreateBound(p0, new_p1)
        pipe.Document.Regenerate()


def get_id_val(eid):
    """Lấy giá trị số nguyên của ElementId an toàn cho cả Revit <= 2023 và Revit 2024 - 2026+."""
    if eid is None:
        return -1
    if hasattr(eid, "Value"):
        return eid.Value
    return eid.IntegerValue


def perp_component(v, d):
    """Thành phần của vector v vuông góc với vector d."""
    return v - d.Multiply(v.DotProduct(d))


def any_perpendicular(d):
    """
    Tìm một vector trực giao bất kỳ với vector d.
    Đã bổ sung kiểm tra vector zero để tránh lỗi khi Normalize().
    """
    if d is None or d.GetLength() < 1e-9:
        raise ValueError("Vector d không được là vector zero.")
    d_norm = d.Normalize()
    r = d_norm.CrossProduct(DB.XYZ.BasisZ)
    if r.GetLength() < 1e-6:
        r = d_norm.CrossProduct(DB.XYZ.BasisX)
    return r.Normalize()


def set_diameter(pipe, dia_feet):
    """Gán đường kính cho Pipe."""
    if pipe is None or dia_feet <= 0:
        return
    param = pipe.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM)
    if param is not None and not param.IsReadOnly:
        param.Set(dia_feet)


def get_diameter(pipe):
    """Lấy đường kính của Pipe."""
    if pipe is None:
        return 0.0
    param = pipe.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM)
    return param.AsDouble() if param is not None else 0.0


def get_system_type_id_strict(element_or_conn):
    """
    Lấy SystemTypeId trực tiếp từ Pipe/Duct hoặc Connector.
    KHÔNG đoán mò hoặc fallback lấy hệ thống đầu tiên trong tài liệu để tránh
    gán sai hệ thống âm thầm (silent failure).
    Trả về DB.ElementId.InvalidElementId nếu không xác định được.
    """
    if element_or_conn is None:
        return DB.ElementId.InvalidElementId

    # 1. Nếu là MEPCurve (Pipe, Duct)
    if isinstance(element_or_conn, DB.MEPCurve):
        param_piping = element_or_conn.get_Parameter(DB.BuiltInParameter.RBS_PIPING_SYSTEM_TYPE_PARAM)
        if param_piping:
            sys_id = param_piping.AsElementId()
            if sys_id and sys_id != DB.ElementId.InvalidElementId:
                return sys_id
        param_duct = element_or_conn.get_Parameter(DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM)
        if param_duct:
            sys_id = param_duct.AsElementId()
            if sys_id and sys_id != DB.ElementId.InvalidElementId:
                return sys_id
        if element_or_conn.MEPSystem:
            return element_or_conn.MEPSystem.GetTypeId()

    # 2. Nếu là Connector
    if hasattr(element_or_conn, "MEPSystem") and element_or_conn.MEPSystem:
        return element_or_conn.MEPSystem.GetTypeId()

    # 3. Nếu Connector thuộc Owner là MEPCurve
    owner = getattr(element_or_conn, "Owner", None)
    if owner and isinstance(owner, DB.MEPCurve):
        return get_system_type_id_strict(owner)

    return DB.ElementId.InvalidElementId


# Bí danh tương thích
get_system_type_id = get_system_type_id_strict


def get_nearest_level_id(doc, z_or_pt):
    """Tìm LevelId gần cao độ Z hoặc điểm XYZ nhất."""
    if hasattr(z_or_pt, "Z"):
        z = z_or_pt.Z
    else:
        z = float(z_or_pt)

    levels = list(DB.FilteredElementCollector(doc).OfClass(DB.Level))
    if not levels:
        return DB.ElementId.InvalidElementId

    best_level = min(levels, key=lambda lv: abs(lv.Elevation - z))
    return best_level.Id


def get_level_id(doc, conn):
    """Lấy LevelId từ Owner của Connector hoặc tính theo cao độ Z."""
    if conn and conn.Owner:
        level_id = conn.Owner.LevelId
        if level_id and level_id != DB.ElementId.InvalidElementId:
            return level_id
    origin = conn.Origin if conn else DB.XYZ.Zero
    return get_nearest_level_id(doc, origin.Z)


def is_collinear_connectors(c1, c2, tolerance=1e-3):
    """
    Kiểm tra 2 Connector có thẳng hàng (đồng trục) và đối đầu nhau không.
    (Thuật toán tối ưu trích xuất từ OpenMEP.Connector.IsCollinear)
    - Hai vector pháp tuyến BasisZ phải ngược chiều nhau (DotProduct xấp xỉ -1).
    - Khoảng cách giữa 2 tâm phải đủ lớn (> 1e-5 ft) và cùng phương với trục nối.
    """
    if c1 is None or c2 is None:
        return False
    p1 = c1.Origin
    p2 = c2.Origin
    v1 = c1.CoordinateSystem.BasisZ
    v2 = c2.CoordinateSystem.BasisZ

    # 1. Hai vector pháp tuyến phải ngược chiều nhau
    if abs(v1.DotProduct(v2) + 1.0) > tolerance:
        return False

    # 2. Hai connector không được trùng khít vị trí (phải có khoảng cách)
    dist = p1.DistanceTo(p2)
    if dist < 1e-5:
        return False

    # 3. Vector nối giữa 2 tâm phải cùng phương với trục ống
    conn_line = (p2 - p1).Normalize()
    if abs(abs(v1.DotProduct(conn_line)) - 1.0) > tolerance:
        return False

    return True


# ==============================================================================
# 8. BẢNG TRA CATALOGUE PHỤ KIỆN uPVC TIỀN PHONG (CHUẨN KEYMEP FindUPVCCatalogue_cmd)
# ==============================================================================
UPVC_ELBOW_CATALOGUE = {
    21: (23.4, 21.0, 20.0, 6.0),
    27: (29.6, 27.0, 25.0, 7.0),
    34: (37.4, 34.0, 23.0, 9.0),
    42: (46.0, 42.0, 27.0, 10.0),
    48: (52.6, 48.0, 30.0, 12.0),
    60: (65.8, 60.0, 36.0, 15.0),
    75: (82.2, 75.0, 43.5, 18.0),
    90: (98.6, 90.0, 51.0, 21.0),
    110: (120.6, 110.0, 61.0, 25.0),
    125: (137.0, 125.0, 68.5, 29.0),
    140: (153.4, 140.0, 76.0, 32.0),
    160: (175.4, 160.0, 86.0, 36.0),
    180: (197.2, 180.0, 96.0, 40.0),
    200: (219.2, 200.0, 106.0, 45.0),
    225: (246.6, 225.0, 118.5, 49.0),
    250: (273.8, 250.0, 131.0, 55.0),
    280: (306.8, 280.0, 146.0, 61.0),
    315: (345.0, 315.0, 163.5, 68.0),
}

UPVC_Y_CATALOGUE = {
    (27, 27): (29.6, 27.0, 25.0, 36.0),
    (34, 34): (37.4, 34.0, 23.0, 48.0),
    (42, 42): (46.0, 42.0, 27.0, 52.0),
    (60, 60): (65.8, 60.0, 36.0, 78.0),
    (60, 42): (46.0, 42.0, 27.0, 62.5),
    (60, 48): (52.6, 48.0, 30.0, 60.0),
    (75, 75): (82.2, 75.0, 43.5, 102.5),
    (75, 60): (65.8, 60.0, 36.0, 87.0),
    (90, 90): (98.6, 90.0, 51.0, 114.0),
    (90, 42): (46.0, 42.0, 27.0, 79.0),
    (90, 48): (52.6, 48.0, 30.0, 83.0),
    (90, 60): (65.8, 60.0, 36.0, 98.0),
    (90, 75): (82.2, 75.0, 43.5, 105.5),
    (110, 110): (120.6, 110.0, 61.0, 139.0),
    (110, 42): (46.0, 42.0, 27.0, 90.0),
    (110, 48): (52.6, 48.0, 30.0, 94.0),
    (110, 60): (65.8, 60.0, 36.0, 102.0),
    (110, 75): (82.2, 75.0, 43.5, 120.0),
    (110, 90): (98.6, 90.0, 51.0, 128.0),
    (125, 125): (137.0, 125.0, 68.5, 160.5),
    (125, 75): (82.2, 75.0, 43.5, 131.0),
    (125, 90): (98.6, 90.0, 51.0, 139.0),
    (125, 110): (120.6, 110.0, 61.0, 148.0),
    (140, 140): (153.4, 140.0, 76.0, 180.0),
    (140, 60): (65.8, 60.0, 36.0, 136.0),
    (140, 75): (82.2, 75.0, 43.5, 186.0),
    (140, 90): (98.6, 90.0, 51.0, 150.0),
    (140, 110): (120.6, 110.0, 61.0, 160.0),
    (160, 160): (175.4, 160.0, 86.0, 204.0),
    (160, 90): (98.6, 90.0, 51.0, 164.0),
    (160, 110): (120.6, 110.0, 61.0, 175.0),
    (180, 180): (197.2, 180.0, 96.0, 226.0),
    (180, 110): (120.6, 110.0, 61.0, 180.0),
    (200, 200): (219.2, 200.0, 106.0, 254.0),
    (200, 125): (137.0, 125.0, 68.5, 212.0),
    (200, 140): (153.4, 140.0, 76.0, 220.0),
    (200, 160): (175.4, 160.0, 86.0, 232.0),
    (225, 160): (175.4, 160.0, 86.0, 250.0),
    (250, 250): (273.8, 250.0, 131.0, 453.0),
    (250, 125): (137.0, 125.0, 68.5, 251.5),
    (250, 160): (175.4, 160.0, 86.0, 264.0),
    (250, 200): (219.2, 200.0, 106.0, 284.0),
    (280, 280): (306.8, 280.0, 146.0, 359.0),
    (280, 160): (175.4, 160.0, 86.0, 309.0),
    (280, 200): (219.2, 200.0, 106.0, 289.0),
    (315, 315): (345.0, 315.0, 163.5, 569.5),
    (315, 160): (175.4, 160.0, 86.0, 310.0),
    (315, 200): (219.2, 200.0, 106.0, 336.0),
    (315, 225): (246.6, 225.0, 118.5, 346.5),
    (315, 250): (273.8, 250.0, 131.0, 359.0),
}


def get_dn_from_pipe(pipe):
    """Lấy đường kính danh nghĩa DN (mm, số nguyên) của ống."""
    dia_mm = int(round(get_diameter(pipe) * 304.8))
    if dia_mm in UPVC_ELBOW_CATALOGUE:
        return dia_mm
    return min(UPVC_ELBOW_CATALOGUE.keys(), key=lambda k: abs(k - dia_mm))


def get_takeoff_elbow_mm(dn):
    """Tính chiều dài tâm-đến-mặt của 1 Cút 45° (mm) theo chuẩn KeyMEP TakeoffElbowmm."""
    od, id_val, l_val, z_val = UPVC_ELBOW_CATALOGUE.get(dn, (98.6, 90.0, 51.0, 21.0))
    return l_val + z_val - (od - id_val) / 4.0


def get_kc1(pipe):
    """
    Tính khoảng cách lùi KC1 (feet) để ghép cặp 2 Cút 45° sát nhau (Chuẩn KeyMEP: FindUPVCCatalogue_cmd.GetKC1).
    """
    dn = get_dn_from_pipe(pipe)
    if dn in UPVC_ELBOW_CATALOGUE:
        t_mm = get_takeoff_elbow_mm(dn)
        kc1_mm = (2.0 * t_mm + 5.0) / math.sqrt(2.0)
        return kc1_mm / 304.8
    dia_ft = get_diameter(pipe)
    return max(1.5 * dia_ft, 0.0984251968504)


def get_kc2(pipe_main, pipe_branch):
    """
    Tính khoảng cách lùi KC2 (feet) để ghép sát 1 Y 45° + 1 Cút 45° (Chuẩn KeyMEP: FindUPVCCatalogue_cmd.GetKC2).
    """
    dn1 = get_dn_from_pipe(pipe_main)
    dn2 = get_dn_from_pipe(pipe_branch)
    if dn1 < dn2:
        dn1, dn2 = dn2, dn1
    y_info = UPVC_Y_CATALOGUE.get((dn1, dn2)) or UPVC_Y_CATALOGUE.get((dn2, dn2))
    if y_info and dn2 in UPVC_ELBOW_CATALOGUE:
        od_y, id_y, l2, z2 = y_info
        takeoff_y = l2 + z2 - (od_y - id_y) * 0.5
        takeoff_elb = get_takeoff_elbow_mm(dn2)
        kc2_mm = (takeoff_y + takeoff_elb + 5.0) / math.sqrt(2.0)
        return kc2_mm / 304.8
    dia_ft = get_diameter(pipe_branch)
    return max(2.0 * dia_ft, 0.15)


def start_first_point_split(line, distance):
    """Lấy điểm trên line cách đầu p0 một khoảng distance về phía p1 (Chuẩn KeyMEP: StartFirstPointSplit)."""
    p0 = line.GetEndPoint(0)
    p1 = line.GetEndPoint(1)
    v = p1 - p0
    length = v.GetLength()
    if length < 1e-9:
        return p0
    ratio = distance / length
    return DB.XYZ(p0.X + ratio * v.X, p0.Y + ratio * v.Y, p0.Z + ratio * v.Z)


def end_first_point_split(line, distance):
    """Lấy điểm trên line cách đầu p1 một khoảng distance về phía p0 (Chuẩn KeyMEP: EndFirstPointSplit)."""
    p0 = line.GetEndPoint(0)
    p1 = line.GetEndPoint(1)
    v = p0 - p1
    length = v.GetLength()
    if length < 1e-9:
        return p1
    ratio = distance / length
    return DB.XYZ(p1.X + ratio * v.X, p1.Y + ratio * v.Y, p1.Z + ratio * v.Z)


def get_pipes_from_elbow(elbow):
    """Lấy danh sách các ống (Pipe) đang kết nối trực tiếp vào phụ kiện Elbow (Chuẩn KeyMEP: GetPipesFromElbow)."""
    pipes = []
    cm = get_manager(elbow)
    if not cm:
        return pipes
    for c in cm.Connectors:
        for ref in c.AllRefs:
            owner = ref.Owner
            if isinstance(owner, DB.Plumbing.Pipe) and all(p.Id != owner.Id for p in pipes):
                pipes.append(owner)
    return pipes


def get_common_pipe_id(pipes1, pipes2):
    """Tìm ElementId của đoạn ống chung nối giữa 2 phụ kiện Elbow (Chuẩn KeyMEP: GetCommonPipeId)."""
    ids1 = set(p.Id.Value for p in pipes1)
    for p in pipes2:
        if p.Id.Value in ids1:
            return p.Id
    return None


def connect_fitting_to_pipe(pipe, fitting):
    """
    Nối Connector của ống với Connector của phụ kiện có tâm trùng khít (Chuẩn KeyMEP: MEP_Library.ConnectFittingToPipe).
    """
    cm_pipe = get_manager(pipe)
    cm_fit = get_manager(fitting)
    if not (cm_pipe and cm_fit):
        return False

    for cp in cm_pipe.Connectors:
        if cp.IsConnected:
            continue
        for cf in cm_fit.Connectors:
            if cf.IsConnected:
                continue
            if round(cp.Origin.DistanceTo(cf.Origin) * 304.8) == 0 or cp.Origin.DistanceTo(cf.Origin) < 0.02:
                cp.ConnectTo(cf)
                return True

    # Fallback: nối cặp connector hở gần nhau nhất
    best_pair = None
    best_dist = 999999.0
    for cp in cm_pipe.Connectors:
        if cp.IsConnected:
            continue
        for cf in cm_fit.Connectors:
            if cf.IsConnected:
                continue
            d = cp.Origin.DistanceTo(cf.Origin)
            if d < best_dist:
                best_dist = d
                best_pair = (cp, cf)
    if best_pair and best_dist < 0.5:
        best_pair[0].ConnectTo(best_pair[1])
        return True
    return False


def is_tx_started(tx, db_mod=None):
    """Kiểm tra an toàn Transaction/TransactionGroup có đang ở trạng thái Started hay không."""
    db_ref = db_mod or DB
    try:
        if hasattr(tx, "GetStatus") and hasattr(db_ref, "TransactionStatus"):
            return tx.GetStatus() == db_ref.TransactionStatus.Started
        if hasattr(tx, "HasStarted"):
            return bool(tx.HasStarted())
    except Exception:
        pass
    return False


def apply_sync_failure_options(tx, warning_preprocessor=None):
    """Bật ClearAfterRollback + ForcedModalHandling sau tx.Start() để tránh Commit trả Pending."""
    if tx is None or not (hasattr(tx, "GetFailureHandlingOptions") and hasattr(tx, "SetFailureHandlingOptions")):
        return
    opts = tx.GetFailureHandlingOptions()
    if opts is None:
        return
    if hasattr(opts, "SetClearAfterRollback"):
        opts.SetClearAfterRollback(True)
    if hasattr(opts, "SetForcedModalHandling"):
        opts.SetForcedModalHandling(True)
    if warning_preprocessor is not None and hasattr(opts, "SetFailuresPreprocessor"):
        opts.SetFailuresPreprocessor(warning_preprocessor)
    tx.SetFailureHandlingOptions(opts)
    got = tx.GetFailureHandlingOptions()
    if got is not None and hasattr(got, "GetClearAfterRollback") and hasattr(got, "GetForcedModalHandling"):
        if not (got.GetClearAfterRollback() and got.GetForcedModalHandling()):
            raise RuntimeError("Không kích hoạt được FailureHandlingOptions đồng bộ sau Start.")


def finish_tx_handles(tx, tg=None, db_mod=None):
    """Đưa Transaction (trước) và TransactionGroup (sau) về trạng thái terminal an toàn."""
    db_ref = db_mod or DB
    ts = getattr(db_ref, "TransactionStatus", None)
    notes = []

    terminal = ()
    started_val = None
    committed_val = None
    if ts is not None:
        terminal = tuple(
            val
            for val in (
                getattr(ts, "RolledBack", None),
                getattr(ts, "Committed", None),
                getattr(ts, "Uninitialized", None),
            )
            if val is not None
        )
        started_val = getattr(ts, "Started", None)
        committed_val = getattr(ts, "Committed", None)

    def _status(handle):
        try:
            if hasattr(handle, "GetStatus"):
                return handle.GetStatus()
        except Exception:
            return None
        return None

    def _finish_one(handle, label):
        if handle is None:
            return True
        if hasattr(handle, "GetStatus") and terminal:
            st = _status(handle)
            if st in terminal:
                return True
            if started_val is not None and st == started_val:
                try:
                    rb_res = handle.RollBack()
                    notes.append("{} RollBack returned {}".format(label, rb_res))
                except Exception as ex:
                    notes.append("{} RollBack raised: {}".format(label, ex))
                    return False
                st = _status(handle)
                if st in terminal:
                    return True
            notes.append("{} unresolved, status {} (no RollBack attempted unless Started)".format(label, st))
            return False

        if hasattr(handle, "HasStarted"):
            try:
                if handle.HasStarted():
                    handle.RollBack()
            except Exception as ex:
                notes.append("{} RollBack raised: {}".format(label, ex))
                return False
        return True

    if not _finish_one(tx, "transaction"):
        return "unresolved", notes
    if tg is not None:
        if hasattr(tg, "GetStatus") and committed_val is not None and _status(tg) == committed_val:
            notes.append("group already committed; model changes persist")
            return "unresolved", notes
        if not _finish_one(tg, "group"):
            return "unresolved", notes

    for label, handle in (("transaction", tx), ("group", tg)):
        if handle is not None and hasattr(handle, "Dispose"):
            try:
                handle.Dispose()
            except Exception as ex:
                notes.append("{} Dispose raised: {}".format(label, ex))
    return "reverted", notes


def verify_fitting_and_connectors(fitting, connectors=(), label="Phụ kiện"):
    """Hậu kiểm fitting hợp lệ và các cổng liên quan đều đã kết nối kín."""
    if fitting is None or not getattr(fitting, "IsValidObject", True):
        raise RuntimeError("{} không được tạo hợp lệ trong mô hình.".format(label))
    req_conns = [c for c in (connectors or ())]
    for idx, conn in enumerate(req_conns):
        if conn is None or not getattr(conn, "IsValidObject", True):
            raise RuntimeError("{} thiếu cổng kết nối hợp lệ (#{}).".format(label, idx + 1))
        if hasattr(conn, "IsConnected") and not conn.IsConnected:
            raise RuntimeError("{} có cổng #{} chưa được kết nối kín.".format(label, idx + 1))
    if req_conns:
        mep_model = getattr(fitting, "MEPModel", None)
        cm = getattr(mep_model, "ConnectorManager", None) if mep_model is not None else None
        if cm is not None and getattr(cm, "Connectors", None) is not None:
            fit_conns = list(cm.Connectors)
            connected_count = len([fc for fc in fit_conns if getattr(fc, "IsConnected", False)])
            if connected_count < len(req_conns):
                raise RuntimeError(
                    "{} mới kết nối {}/{} cổng trên phụ kiện.".format(label, connected_count, len(req_conns))
                )
    return fitting


def verify_elements_connected(elements=(), connectors=(), label="Kết nối MEP"):
    """Hậu kiểm danh sách phần tử và đầu nối đều hợp lệ và đang kết nối kín."""
    for idx, el in enumerate(elements or ()):
        if el is None or not getattr(el, "IsValidObject", True):
            raise RuntimeError("{}: phần tử #{} không hợp lệ.".format(label, idx + 1))
    for idx, conn in enumerate(connectors or ()):
        if conn is None or not getattr(conn, "IsValidObject", True):
            raise RuntimeError("{}: cổng #{} không hợp lệ.".format(label, idx + 1))
        if hasattr(conn, "IsConnected") and not conn.IsConnected:
            raise RuntimeError("{}: cổng #{} chưa kết nối kín.".format(label, idx + 1))
    return True


def make_tee_at_point(doc, p1, p2, p_branch, pt, label="Tê"):
    """Tạo Tê/Y tại pt từ 3 đoạn ống; chỉ nhận Tê đã nối kín cả 3 cổng.

    Mỗi thứ tự cổng thử trong một SubTransaction, hỏng thì hoàn tác. Không thứ tự nào
    đạt thì raise RuntimeError kèm lỗi cuối cùng.
    """
    conns = [find_nearest_connector(p, pt, open_only=True) for p in (p1, p2, p_branch)]
    if not all(conns):
        raise RuntimeError("{}: không tìm đủ 3 cổng hở.".format(label))
    last_error = ""
    for perm in itertools.permutations(conns):
        st = DB.SubTransaction(doc)
        try:
            st.Start()
            tee = doc.Create.NewTeeFitting(perm[0], perm[1], perm[2])
            doc.Regenerate()
            verify_fitting_and_connectors(tee, conns, label=label)
            if st.Commit() == DB.TransactionStatus.Committed:
                return tee
        except Exception as ex:
            last_error = ex
        if is_tx_started(st):
            st.RollBack()
    raise RuntimeError("{}: không thể tạo và nối kín với 3 cổng hiện tại. {}".format(label, last_error))


class _UnresolvedTxError(RuntimeError):
    """Lỗi nội bộ khi Transaction/TransactionGroup không về trạng thái terminal an toàn."""


def run_guarded_tx(
    doc,
    group_name,
    tx_name,
    action_fn,
    warning_preprocessor=None,
    alert_title=None,
    logger=None,
    revit_mod=None,
    db_mod=None,
    forms_mod=None,
):
    """Chạy thao tác trong TransactionGroup + Transaction an toàn (Start/Commit/RollBack + terminal check)."""
    db_ref = db_mod or DB
    rv_ref = revit_mod or revit

    def _check_status(status, expected_name, err_prefix):
        ts = getattr(db_ref, "TransactionStatus", None)
        expected = getattr(ts, expected_name, None) if ts is not None else None
        if expected is not None and status is not None and status != expected:
            raise RuntimeError("{} ({}).".format(err_prefix, status))

    use_native_tg = hasattr(db_ref, "TransactionGroup")
    t = None
    tg = None
    try:
        if use_native_tg:
            tg = db_ref.TransactionGroup(doc, group_name)
            tg_start = tg.Start()
            _check_status(tg_start, "Started", "Không thể khởi tạo TransactionGroup")
            t = db_ref.Transaction(doc, tx_name)
            start_status = t.Start()
            _check_status(start_status, "Started", "Không thể khởi tạo giao dịch Revit")
            apply_sync_failure_options(t, warning_preprocessor=warning_preprocessor)
            msg = action_fn()
            commit_status = t.Commit()
            _check_status(commit_status, "Committed", "Giao dịch Revit không được xác nhận")
            assim_status = tg.Assimilate()
            _check_status(assim_status, "Committed", "TransactionGroup không thể Assimilate")
            for h in (t, tg):
                if h is not None and hasattr(h, "Dispose"):
                    try:
                        h.Dispose()
                    except Exception:
                        pass
            if msg and logger is not None:
                logger.info(msg)
            return True

        with rv_ref.TransactionGroup(group_name):
            t = db_ref.Transaction(doc, tx_name)
            start_status = t.Start()
            _check_status(start_status, "Started", "Không thể khởi tạo giao dịch Revit")
            apply_sync_failure_options(t, warning_preprocessor=warning_preprocessor)
            try:
                msg = action_fn()
                commit_status = t.Commit()
                _check_status(commit_status, "Committed", "Giao dịch Revit không được xác nhận")
                if msg and logger is not None:
                    logger.info(msg)
                return True
            except Exception as inner_ex:
                outcome, notes = finish_tx_handles(t, db_mod=db_ref)
                if outcome == "unresolved":
                    raise _UnresolvedTxError(
                        "Giao dịch {} không thể hoàn tác an toàn ({}).".format(
                            tx_name, "; ".join(notes) or inner_ex
                        )
                    )
                raise
    except _UnresolvedTxError as uex:
        if logger is not None:
            logger.error("Loi nghiem trong {}: {}".format(tx_name, uex))
        if forms_mod is not None:
            forms_mod.alert("Lỗi nghiêm trọng: {}".format(uex), title=alert_title or tx_name)
        raise RuntimeError(str(uex))
    except Exception as ex:
        revit_says = failure_log.error_suffix(warning_preprocessor)
        if use_native_tg and (t is not None or tg is not None):
            outcome, notes = finish_tx_handles(t, tg=tg, db_mod=db_ref)
            if outcome == "unresolved":
                msg = "Giao dịch {} không thể hoàn tác an toàn ({}).".format(tx_name, "; ".join(notes) or ex)
                if logger is not None:
                    logger.error("Loi nghiem trong {}: {}".format(tx_name, msg))
                if forms_mod is not None:
                    forms_mod.alert("Lỗi nghiêm trọng: {}".format(msg), title=alert_title or tx_name)
                raise RuntimeError(msg)
        if logger is not None:
            logger.error(u"Loi {}: {}{}".format(tx_name, ex, revit_says))
        if forms_mod is not None:
            forms_mod.alert(u"Lỗi: {}{}".format(ex, revit_says), title=alert_title or tx_name)
        return False
