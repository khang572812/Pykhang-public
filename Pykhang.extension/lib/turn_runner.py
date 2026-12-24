# -*- coding: utf-8 -*-
"""
Runner dùng chung cho 6 lệnh tạo cút rẽ góc: 90 Up / Down / Left / Right, 45 Up / Down.
Hỗ trợ Pipe, Duct, CableTray, Conduit và kế thừa thông số từ phần tử gốc.
"""

import math
from pyrevit import revit, DB, UI, forms
from Autodesk.Revit.DB.Plumbing import Pipe
from Autodesk.Revit.DB.Mechanical import Duct
from Autodesk.Revit.DB.Electrical import CableTray, Conduit
from Autodesk.Revit.Exceptions import OperationCanceledException

import conn_utils
from unit_converter import mm_to_feet

MIN_STRAIGHT_MM = 50.0  # đoạn thẳng tối thiểu còn lại sau co


def get_connector_size_ft(conn):
    """Lấy kích thước lớn nhất của Connector (feet) để tính đoạn ống mồi."""
    if conn is None:
        return 0.1
    try:
        if conn.Shape == DB.ConnectorProfileType.Round:
            return conn.Radius * 2.0
        if conn.Shape in (DB.ConnectorProfileType.Rectangular, DB.ConnectorProfileType.Oval):
            return max(conn.Width, conn.Height)
    except Exception:
        pass
    return 0.1


def get_min_stub_length_ft(conn):
    """Chiều dài đoạn mồi tối thiểu theo tiết diện (tối thiểu 300 mm, chuẩn MLabs)."""
    return max(mm_to_feet(300.0), get_connector_size_ft(conn) * 1.5 + 0.2)


def next_stub_length_ft(current_ft):
    """Tăng chiều dài đoạn mồi khi thử lại SubTransaction."""
    return max(current_ft + 0.2, current_ft * 1.25)


def calc_roll_angle(axis, curr_x, target_x):
    """Góc xoay quanh axis (vector đơn vị) để cạnh rộng curr_x song song target_x, trong (-90°, 90°].

    Tiết diện chữ nhật đối xứng nên lệch 180° coi như đã khớp.
    """
    sin_a = axis.DotProduct(curr_x.CrossProduct(target_x))
    cos_a = curr_x.DotProduct(target_x)
    if abs(sin_a) < 1e-9 and abs(cos_a) < 1e-9:
        return 0.0
    angle = math.atan2(sin_a, cos_a)
    if angle > math.pi / 2.0:
        angle -= math.pi
    elif angle <= -math.pi / 2.0:
        angle += math.pi
    return angle


def bend_vector(vec, direction, up_vector, rad):
    """Xoay vec theo cú rẽ của co: direction quay về phía up_vector (vuông góc nhau) một góc rad."""
    along, rise = vec.DotProduct(direction), vec.DotProduct(up_vector)
    side = vec - direction.Multiply(along) - up_vector.Multiply(rise)
    return (side
            + direction.Multiply(along * math.cos(rad) - rise * math.sin(rad))
            + up_vector.Multiply(along * math.sin(rad) + rise * math.cos(rad)))


def match_duct_dimensions(duct, template_conn):
    """Gán kích thước cho ống gió mới tạo theo Connector mẫu."""
    if template_conn.Shape == DB.ConnectorProfileType.Round:
        param = duct.get_Parameter(DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM)
        if param and not param.IsReadOnly:
            param.Set(template_conn.Radius * 2.0)
    elif template_conn.Shape in (DB.ConnectorProfileType.Rectangular, DB.ConnectorProfileType.Oval):
        param_w = duct.get_Parameter(DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM)
        if param_w and not param_w.IsReadOnly:
            param_w.Set(template_conn.Width)
        param_h = duct.get_Parameter(DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM)
        if param_h and not param_h.IsReadOnly:
            param_h.Set(template_conn.Height)


def _find_nearest_stub_connector(stub_elem, origin):
    cm = getattr(stub_elem, "ConnectorManager", None)
    if cm is None:
        raise Exception("Không lấy được ConnectorManager của đoạn ống mới.")
    connectors = [c for c in cm.Connectors]
    if not connectors:
        raise Exception("Đoạn ống mới không có connector nào.")
    return min(connectors, key=lambda c: c.Origin.DistanceTo(origin))


def turn_vector(way, direction):
    """Vector đơn vị vuông góc direction, theo hướng rẽ way ("up"/"down"/"left"/"right"). None nếu không có.

    Trái/phải: nhìn từ trên xuống, đi theo chiều ra khỏi đầu hở (cùng quy ước với MEP Left-Right).
    """
    if way in ("up", "down"):
        vec = conn_utils.perp_component(DB.XYZ.BasisZ, direction)
    else:
        vec = DB.XYZ.BasisZ.CrossProduct(direction)
    if vec.GetLength() < 1e-6:
        return None  # đầu hở thẳng đứng: không có lên/xuống hay trái/phải
    return vec.Normalize().Multiply(1.0 if way in ("up", "left") else -1.0)


def run_turn(uidoc, way, angle_deg, title):
    """
    Thực hiện tạo đoạn ống rẽ góc theo hướng way trong vòng lặp liên tục cho đến khi bấm ESC.
    - uidoc: Revit UIDocument
    - way: "up", "down", "left" hoặc "right" (xem turn_vector)
    - angle_deg: Góc uốn (45.0 hoặc 90.0)
    - title: Tiêu đề transaction / thông báo
    """
    doc = uidoc.Document

    while True:
        try:
            # 1. Chọn Connector đang mở
            conn = conn_utils.pick_connector(
                uidoc,
                "Click chọn đầu hở của Ống / Ống gió / Máng cáp để tạo rẽ nhánh ({}) (Bấm ESC để hoàn tất):".format(title),
                open_only=True
            )
        except OperationCanceledException:
            break

        if conn is None:
            forms.alert("Không tìm thấy Connector đang mở tại vị trí đã chọn.", title=title)
            continue

        # Kiểm tra domain hỗ trợ
        valid_domains = (
            DB.Domain.DomainPiping,
            DB.Domain.DomainHvac,
            DB.Domain.DomainCableTrayConduit
        )
        if conn.Domain not in valid_domains and not isinstance(conn.Owner, (CableTray, Conduit)):
            forms.alert("Chỉ hỗ trợ Pipe, Duct, Cable Tray và Conduit.", title=title)
            continue

        # 2. Tính toán vector hướng
        origin = conn.Origin
        direction = conn.CoordinateSystem.BasisZ
        if direction.GetLength() < 1e-9:
            forms.alert("Connector không có vector hướng hợp lệ.", title=title)
            continue
        direction = direction.Normalize()

        up_vector = turn_vector(way, direction)
        if up_vector is None:
            forms.alert(
                "Connector đã theo phương thẳng đứng, không thể tạo rẽ nhánh {}.".format(way.capitalize()),
                title=title
            )
            continue

        rad = math.radians(angle_deg)
        # Vector hướng của đoạn rẽ mới
        branch_dir = direction.Multiply(math.cos(rad)) + up_vector.Multiply(math.sin(rad))

        # Chiều dài đoạn ống mồi tối thiểu theo kích thước tiết diện
        stub_length = get_min_stub_length_ft(conn)

        # 3. Lấy thông số từ đối tượng gốc
        owner = conn.Owner
        owner_id = owner.Id
        type_id = owner.GetTypeId()
        sys_id = conn_utils.get_system_type_id(conn)
        if conn.Domain in (DB.Domain.DomainPiping, DB.Domain.DomainHvac):
            if not sys_id or sys_id == DB.ElementId.InvalidElementId:
                forms.alert("Không xác định được Hệ thống (System Type) của phần tử được chọn.", title=title)
                continue

        level_id = owner.LevelId
        if not level_id or level_id == DB.ElementId.InvalidElementId:
            level_id = conn_utils.get_nearest_level_id(doc, origin.Z)

        try:
            with revit.TransactionGroup("[PYKHANG] {}".format(title)):
                with revit.Transaction(title):
                    first_error = None
                    for attempt in range(5):
                        if attempt:
                            # RollBack làm connector cũ mất hiệu lực, phải lấy lại từ phần tử gốc.
                            owner = doc.GetElement(owner_id)
                            conn = conn_utils.find_nearest_connector(owner, origin, open_only=True)
                        sub = DB.SubTransaction(doc)
                        sub_status = sub.Start()
                        if hasattr(DB, "TransactionStatus") and sub_status is not None and sub_status != DB.TransactionStatus.Started:
                            raise Exception("Không thể khởi tạo SubTransaction ({}).".format(sub_status))
                        try:
                            end_point = origin + branch_dir.Multiply(stub_length)
                            stub_elem = None

                            if conn.Domain == DB.Domain.DomainPiping:
                                pipe = Pipe.Create(doc, sys_id, type_id, level_id, origin, end_point)
                                dia_param = pipe.get_Parameter(DB.BuiltInParameter.RBS_PIPE_DIAMETER_PARAM)
                                if dia_param and not dia_param.IsReadOnly:
                                    dia_param.Set(conn.Radius * 2.0)
                                stub_elem = pipe

                            elif conn.Domain == DB.Domain.DomainHvac:
                                duct = Duct.Create(doc, sys_id, type_id, level_id, origin, end_point)
                                match_duct_dimensions(duct, conn)
                                stub_elem = duct

                            elif isinstance(owner, Conduit):
                                conduit = Conduit.Create(doc, type_id, origin, end_point, level_id)
                                param_r = conduit.get_Parameter(DB.BuiltInParameter.RBS_CONDUIT_DIAMETER_PARAM)
                                if param_r and not param_r.IsReadOnly:
                                    param_r.Set(conn.Radius * 2.0)
                                stub_elem = conduit

                            elif isinstance(owner, CableTray) or conn.Domain == DB.Domain.DomainCableTrayConduit:
                                tray = CableTray.Create(doc, type_id, origin, end_point, level_id)
                                param_w = tray.get_Parameter(DB.BuiltInParameter.RBS_CABLETRAY_WIDTH_PARAM)
                                if param_w and hasattr(conn, "Width"):
                                    param_w.Set(conn.Width)
                                param_h = tray.get_Parameter(DB.BuiltInParameter.RBS_CABLETRAY_HEIGHT_PARAM)
                                if param_h and hasattr(conn, "Height"):
                                    param_h.Set(conn.Height)
                                stub_elem = tray

                            if stub_elem is None:
                                raise Exception("Không tạo được phần tử MEP mới.")

                            doc.Regenerate()
                            cs = _find_nearest_stub_connector(stub_elem, origin)

                            # Khớp tiết diện chữ nhật trước khi tạo Elbow, không xét đoạn mới có thẳng
                            # đứng tuyệt đối hay không: máng/ống gió nghiêng rất nhẹ vẫn bị Revit đặt
                            # cạnh rộng theo trục X của dự án.
                            tray_normal = None
                            if isinstance(stub_elem, CableTray):
                                # Đặt mặt ngửa thay vì xoay, để miệng máng không bị quay ngược.
                                tray_normal = bend_vector(owner.CurveNormal, direction, up_vector, rad)
                                stub_elem.CurveNormal = tray_normal
                                doc.Regenerate()
                                cs = _find_nearest_stub_connector(stub_elem, origin)
                            elif isinstance(stub_elem, Duct) and conn.Shape != DB.ConnectorProfileType.Round:
                                rot_angle = calc_roll_angle(
                                    branch_dir, cs.CoordinateSystem.BasisX,
                                    bend_vector(conn.CoordinateSystem.BasisX, direction, up_vector, rad)
                                )
                                if abs(rot_angle) > 1e-4:
                                    rot_axis = DB.Line.CreateBound(origin, origin + branch_dir)
                                    DB.ElementTransformUtils.RotateElement(doc, stub_elem.Id, rot_axis, rot_angle)
                                    doc.Regenerate()
                                    cs = _find_nearest_stub_connector(stub_elem, origin)

                            elbow = doc.Create.NewElbowFitting(conn, cs)
                            if elbow is None:
                                raise Exception("NewElbowFitting trả về None.")
                            if tray_normal is not None:
                                # NewElbowFitting có thể lật ngược máng gần thẳng đứng, nên đặt lại.
                                doc.Regenerate()
                                stub_elem.CurveNormal = tray_normal
                            doc.Regenerate()
                            # Đoạn mồi ngắn hơn chỗ co chiếm: Revit vẫn tạo co nhưng lật ngược đoạn mồi, không nối.
                            line = stub_elem.Location.Curve
                            run = (line.GetEndPoint(1) - line.GetEndPoint(0)).DotProduct(branch_dir)
                            cs = _find_nearest_stub_connector(stub_elem, origin)
                            if run < mm_to_feet(MIN_STRAIGHT_MM) or not cs.IsConnected:
                                raise Exception("Co không nối được vào đoạn mới (đoạn mồi {:.0f} mm).".format(
                                    stub_length * 304.8))
                            sub_commit = sub.Commit()
                            if hasattr(DB, "TransactionStatus") and sub_commit is not None and sub_commit != DB.TransactionStatus.Committed:
                                raise Exception("SubTransaction không được xác nhận ({}).".format(sub_commit))
                            break
                        except Exception as ex:
                            if sub.GetStatus() == DB.TransactionStatus.Started:
                                sub.RollBack()
                            first_error = first_error or ex
                            if attempt >= 4:
                                raise Exception(
                                    "Không tạo được Co (Elbow). Hãy kiểm tra Routing Preferences: {}".format(first_error)
                                )
                            stub_length = next_stub_length_ft(stub_length)
        except Exception as ex:
            forms.alert("Lỗi: {}".format(ex), title=title)
