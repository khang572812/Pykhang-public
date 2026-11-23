# -*- coding: utf-8 -*-
"""
Module Động cơ Kết nối Phễu Thu Sàn (Floor Drain Runner) cho Pykhang.extension:
- Floor Drain Direct (Nối trực tiếp vào ống gom)
- Floor Drain Branch (Nối nhánh vào ống gom)
Sử dụng giải thuật mặt phẳng cắt 3D (Plane.CreateByNormalAndOrigin + line_intersect_plane) chuẩn KeyMEP.
"""

import itertools
from pyrevit import revit, DB, UI, forms, script
from Autodesk.Revit.Exceptions import OperationCanceledException
from Autodesk.Revit.DB.Plumbing import Pipe, PlumbingUtils
import conn_utils
from unit_converter import mm_to_feet

logger = script.get_logger()


class FloorDrainFilter(UI.Selection.ISelectionFilter):
    def AllowElement(self, elem):
        if not elem.Category:
            return False
        return conn_utils.get_id_val(elem.Category.Id) in [
            int(DB.BuiltInCategory.OST_PlumbingFixtures),
            int(DB.BuiltInCategory.OST_PipeAccessory)
        ]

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


def run_connect_fd(uidoc, direct_mode=True):
    """Kết nối phễu thu sàn vào ống thoát gom bằng mặt phẳng cắt 3D vuông góc trục ống (Lặp liên tục đến khi bấm ESC)."""
    doc = uidoc.Document
    while True:
        try:
            ref_fd = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element, FloorDrainFilter(), "Bước 1: Chọn PHỄU THU SÀN (Floor Drain) (Bấm ESC để hoàn tất):")
            ref_pipe = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element, PipeSelectionFilter(), "Bước 2: Chọn ỐNG THOÁT GOM (Bấm ESC để hoàn tất):")
        except OperationCanceledException:
            break

        fd = doc.GetElement(ref_fd)
        pipe = doc.GetElement(ref_pipe)

        # Tìm cổng thoát nước của phễu thu sàn
        cm = conn_utils.get_manager(fd)
        c_fd = None
        if cm:
            for c in cm.Connectors:
                if c.Domain == DB.Domain.DomainPiping and not c.IsConnected:
                    c_fd = c
                    break

        if not c_fd:
            forms.alert("Không tìm thấy cổng hở thoát nước trên phễu thu sàn.", title="Connect Floor Drain")
            continue

        pt_fd = c_fd.Origin
        line_pipe = pipe.Location.Curve
        dir_pipe = (line_pipe.GetEndPoint(1) - line_pipe.GetEndPoint(0)).Normalize()

        # Dựng mặt phẳng cắt vuông góc với ống thoát đi qua pt_fd
        dir_xy = DB.XYZ(dir_pipe.X, dir_pipe.Y, 0.0)
        plane_norm = dir_xy.Normalize() if dir_xy.GetLength() > 1e-6 else dir_pipe
        plane = DB.Plane.CreateByNormalAndOrigin(plane_norm, pt_fd)
        pt_proj = conn_utils.line_intersect_plane(line_pipe, plane)
        if pt_proj is None:
            pt_proj = conn_utils.project_on_line(line_pipe, pt_fd)

        sys_id = conn_utils.get_system_type_id_strict(pipe)
        pipe_type_id = pipe.GetTypeId()
        level_id = pipe.ReferenceLevel.Id if pipe.ReferenceLevel else conn_utils.get_nearest_level_id(doc, pt_fd.Z)
        dia_ft = c_fd.Radius * 2.0 if c_fd.Radius > 0 else conn_utils.get_diameter(pipe)

        with revit.TransactionGroup("[PYKHANG] Connect Floor Drain"):
            t = DB.Transaction(doc, "Connect Floor Drain")
            fail_opts = t.GetFailureHandlingOptions()
            fail_opts.SetFailuresPreprocessor(WarningSwallower())
            t.SetFailureHandlingOptions(fail_opts)
            t.Start()
            try:
                # 1. Ống đứng từ phễu thu sàn xuống cao độ ống thoát tại mặt phẳng cắt
                pt_drop = DB.XYZ(pt_fd.X, pt_fd.Y, pt_proj.Z)
                pipe_drop = Pipe.Create(doc, sys_id, pipe_type_id, level_id, pt_fd, pt_drop)
                conn_utils.set_diameter(pipe_drop, dia_ft)
                doc.Regenerate()

                c_top = conn_utils.find_nearest_connector(pipe_drop, pt_fd, open_only=True)
                if c_top:
                    c_top.ConnectTo(c_fd)

                # 2. Ống ngang nối sang ống chính
                if pt_drop.DistanceTo(pt_proj) > mm_to_feet(15.0):
                    pipe_arm = Pipe.Create(doc, sys_id, pipe_type_id, level_id, pt_drop, pt_proj)
                    conn_utils.set_diameter(pipe_arm, dia_ft)
                    doc.Regenerate()

                    c_bot = conn_utils.find_nearest_connector(pipe_drop, pt_drop, open_only=True)
                    c_a1 = conn_utils.find_nearest_connector(pipe_arm, pt_drop, open_only=True)
                    doc.Create.NewElbowFitting(c_bot, c_a1)
                    doc.Regenerate()

                    conn_utils.ensure_point_on_pipe_for_break(pipe, pt_proj, margin_ft=mm_to_feet(50.0))
                    new_m_id = PlumbingUtils.BreakCurve(doc, pipe.Id, pt_proj)
                    doc.Regenerate()
                    pipe_m2 = doc.GetElement(new_m_id)

                    make_tee_safe(doc, pipe, pipe_m2, pipe_arm, pt_proj)
                else:
                    conn_utils.ensure_point_on_pipe_for_break(pipe, pt_proj, margin_ft=mm_to_feet(50.0))
                    new_m_id = PlumbingUtils.BreakCurve(doc, pipe.Id, pt_proj)
                    doc.Regenerate()
                    pipe_m2 = doc.GetElement(new_m_id)

                    make_tee_safe(doc, pipe, pipe_m2, pipe_drop, pt_proj)

                t.Commit()
                logger.info("Connect Floor Drain thanh cong!")
            except Exception as ex:
                t.RollBack()
                logger.error("Loi Connect Floor Drain: {}".format(ex))
                forms.alert("Lỗi: {}".format(ex), title="Connect Floor Drain")


def run_fd_direct(uidoc):
    run_connect_fd(uidoc, direct_mode=True)


def run_fd_branch(uidoc):
    run_connect_fd(uidoc, direct_mode=False)
