# -*- coding: utf-8 -*-
"""
Module Động cơ Kết nối Thiết bị Vệ sinh (Plumbing Fixture Runner) cho Pykhang.extension:
- Connect WC (Bồn cầu)
- Connect Lavabo (Chậu rửa)
- Connect Urinal (Tiểu nam)
Sử dụng giải thuật mặt phẳng cắt 3D (Plane.CreateByNormalAndOrigin + line_intersect_plane) chuẩn KeyMEP.
"""

import itertools
from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.DB.Plumbing import Pipe, PlumbingUtils
import conn_utils
from unit_converter import mm_to_feet

logger = script.get_logger()


class FixtureSelectionFilter(UI.Selection.ISelectionFilter):
    def AllowElement(self, elem):
        if not elem.Category:
            return False
        return conn_utils.get_id_val(elem.Category.Id) == int(DB.BuiltInCategory.OST_PlumbingFixtures)

    def AllowReference(self, ref, pos):
        return True


class PipeSelectionFilter(UI.Selection.ISelectionFilter):
    def AllowElement(self, elem):
        return isinstance(elem, Pipe)

    def AllowReference(self, ref, pos):
        return True


class WarningSwallower(DB.IFailuresPreprocessor):
    def PreprocessFailures(self, failuresAccessor):
        failuresAccessor.DeleteAllWarnings()
        return DB.FailureProcessingResult.Continue


def find_sanitary_connector(elem):
    """Tìm cổng thoát nước (Sanitary) của thiết bị vệ sinh."""
    cm = conn_utils.get_manager(elem)
    if not cm:
        return None
    for c in cm.Connectors:
        if c.Domain == DB.Domain.DomainPiping:
            # Ưu tiên cổng Sanitary hoặc cổng thoát (Direction Out)
            if c.PipeSystemType in [DB.PipeSystemType.Sanitary, DB.PipeSystemType.OtherPipingSystem]:
                return c
            if c.Direction == DB.FlowDirectionType.Out:
                return c
    # Nếu không thấy thì lấy connector piping hở đầu tiên
    for c in cm.Connectors:
        if c.Domain == DB.Domain.DomainPiping and not c.IsConnected:
            return c
    return None


def make_tee_safe(doc, p1, p2, p_branch, pt):
    c1 = conn_utils.find_nearest_connector(p1, pt, open_only=True)
    c2 = conn_utils.find_nearest_connector(p2, pt, open_only=True)
    c3 = conn_utils.find_nearest_connector(p_branch, pt, open_only=True)
    if not (c1 and c2 and c3):
        raise Exception("Không tìm đủ 3 cổng hở để tạo Tê trên ống thoát.")
    for perm in itertools.permutations([c1, c2, c3]):
        st = DB.SubTransaction(doc)
        st.Start()
        try:
            tee = doc.Create.NewTeeFitting(perm[0], perm[1], perm[2])
            if tee:
                st.Commit()
                doc.Regenerate()
                return tee
            st.RollBack()
        except Exception:
            st.RollBack()
    return doc.Create.NewTeeFitting(c1, c2, c3)


def connect_fixture_to_pipe(uidoc, fixture_type_name="Fixture"):
    """Thực hiện kết nối tự động giữa thiết bị và ống thoát bằng mặt phẳng cắt 3D (Lặp liên tục đến khi bấm ESC)."""
    doc = uidoc.Document
    while True:
        try:
            ref_fix = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element, FixtureSelectionFilter(),
                "Bước 1: Chọn THIẾT BỊ VỆ SINH ({}) (Bấm ESC để hoàn tất):".format(fixture_type_name))
            ref_pipe = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element, PipeSelectionFilter(),
                "Bước 2: Chọn ỐNG THOÁT NƯỚC CHỜ (Bấm ESC để hoàn tất):")
        except OperationCanceledException:
            break

        fix = doc.GetElement(ref_fix)
        pipe = doc.GetElement(ref_pipe)

        c_fix = find_sanitary_connector(fix)
        if not c_fix:
            forms.alert("Không tìm thấy cổng thoát nước (Sanitary Connector) trên thiết bị.", title="Connect " + fixture_type_name)
            continue

        pt_fix = c_fix.Origin
        line_pipe = pipe.Location.Curve
        dir_pipe = (line_pipe.GetEndPoint(1) - line_pipe.GetEndPoint(0)).Normalize()

        # Dựng mặt phẳng cắt vuông góc theo phương ngang của ống thoát đi qua pt_fix
        dir_xy = DB.XYZ(dir_pipe.X, dir_pipe.Y, 0.0)
        plane_norm = dir_xy.Normalize() if dir_xy.GetLength() > 1e-6 else dir_pipe
        plane = DB.Plane.CreateByNormalAndOrigin(plane_norm, pt_fix)
        pt_proj = conn_utils.line_intersect_plane(line_pipe, plane)
        if pt_proj is None:
            pt_proj = conn_utils.project_on_line(line_pipe, pt_fix)

        sys_id = conn_utils.get_system_type_id_strict(pipe)
        pipe_type_id = pipe.GetTypeId()
        level_id = pipe.ReferenceLevel.Id if pipe.ReferenceLevel else conn_utils.get_nearest_level_id(doc, pt_fix.Z)
        dia_ft = c_fix.Radius * 2.0 if c_fix.Radius > 0 else conn_utils.get_diameter(pipe)

        with revit.TransactionGroup("[PYKHANG] Connect " + fixture_type_name):
            t = DB.Transaction(doc, "Connect " + fixture_type_name)
            fail_opts = t.GetFailureHandlingOptions()
            fail_opts.SetFailuresPreprocessor(WarningSwallower())
            t.SetFailureHandlingOptions(fail_opts)
            t.Start()
            try:
                # Tạo ống đứng từ cổng thiết bị xuống cao độ ống thoát tại mặt phẳng cắt
                pt_drop = DB.XYZ(pt_fix.X, pt_fix.Y, pt_proj.Z)
                pipe_drop = Pipe.Create(doc, sys_id, pipe_type_id, level_id, pt_fix, pt_drop)
                conn_utils.set_diameter(pipe_drop, dia_ft)
                doc.Regenerate()

                # Nối cổng thiết bị vào ống drop
                c_drop_top = conn_utils.find_nearest_connector(pipe_drop, pt_fix, open_only=True)
                if c_drop_top and not c_fix.IsConnected:
                    c_drop_top.ConnectTo(c_fix)

                # Nối đoạn ngang từ pt_drop đến pt_proj
                if pt_drop.DistanceTo(pt_proj) > mm_to_feet(15.0):
                    pipe_arm = Pipe.Create(doc, sys_id, pipe_type_id, level_id, pt_drop, pt_proj)
                    conn_utils.set_diameter(pipe_arm, dia_ft)
                    doc.Regenerate()

                    # Cút 90 ở góc chân drop
                    c_d_bot = conn_utils.find_nearest_connector(pipe_drop, pt_drop, open_only=True)
                    c_arm_1 = conn_utils.find_nearest_connector(pipe_arm, pt_drop, open_only=True)
                    doc.Create.NewElbowFitting(c_d_bot, c_arm_1)
                    doc.Regenerate()

                    # Cắt ống chính và chèn Tê
                    conn_utils.ensure_point_on_pipe_for_break(pipe, pt_proj, margin_ft=mm_to_feet(50.0))
                    new_m_id = PlumbingUtils.BreakCurve(doc, pipe.Id, pt_proj)
                    doc.Regenerate()
                    pipe_m2 = doc.GetElement(new_m_id)

                    make_tee_safe(doc, pipe, pipe_m2, pipe_arm, pt_proj)
                else:
                    # Đâm thẳng trực tiếp
                    conn_utils.ensure_point_on_pipe_for_break(pipe, pt_proj, margin_ft=mm_to_feet(50.0))
                    new_m_id = PlumbingUtils.BreakCurve(doc, pipe.Id, pt_proj)
                    doc.Regenerate()
                    pipe_m2 = doc.GetElement(new_m_id)

                    make_tee_safe(doc, pipe, pipe_m2, pipe_drop, pt_proj)

                t.Commit()
                logger.info("Connect {} thanh cong!".format(fixture_type_name))
            except Exception as ex:
                t.RollBack()
                logger.error("Loi Connect {}: {}".format(fixture_type_name, ex))
                forms.alert("Lỗi: {}".format(ex), title="Connect " + fixture_type_name)


def run_connect_wc(uidoc):
    connect_fixture_to_pipe(uidoc, "Water Closet (Bồn Cầu)")


def run_connect_lavabo(uidoc):
    connect_fixture_to_pipe(uidoc, "Lavabo (Chậu Rửa)")


def run_connect_urinal(uidoc):
    connect_fixture_to_pipe(uidoc, "Urinal (Bồn Tiểu Nam)")
