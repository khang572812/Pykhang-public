# -*- coding: utf-8 -*-
"""Runner for Co + Chếch 45° (1 Elbow 90° + 1 Elbow 45° + optional Reducer).

Compatible with IronPython 2.7 inside pyRevit.
Reuses branch_runner, rolling_offset_runner, and mep_tools_core helpers.
"""
from pyrevit import revit, DB, UI, forms
from Autodesk.Revit.Exceptions import OperationCanceledException

import branch_runner
import elbow_probe
import conn_utils
import mep_tools_core
import rolling_offset_runner
from pick_loop import run_until_cancel
from unit_converter import mm_to_feet


def _xyz_to_tuple(pt):
    return (float(pt.X), float(pt.Y), float(pt.Z))


def _tuple_to_xyz(t):
    return DB.XYZ(float(t[0]), float(t[1]), float(t[2]))


def _is_end_free(pipe, pt_xyz):
    c = conn_utils.find_nearest_connector(pipe, pt_xyz, open_only=False)
    return bool(c is not None and not c.IsConnected)


def connect_pipes_elbow45(doc, pipe1, pipe2):
    """Connect pipe1 (Co 90°) and pipe2 (Chếch 45°) inside an active caller or self Transaction.

    Returns dict with created ids on success, or raises Exception with Vietnamese message.
    """
    if conn_utils.get_id_val(pipe1.Id) == conn_utils.get_id_val(pipe2.Id):
        raise ValueError(u"Phải chọn 2 đoạn ống khác nhau.")

    line1 = branch_runner.get_pipe_line(pipe1)
    line2 = branch_runner.get_pipe_line(pipe2)
    p1_0, p1_1 = line1.GetEndPoint(0), line1.GetEndPoint(1)
    p2_0, p2_1 = line2.GetEndPoint(0), line2.GetEndPoint(1)

    sys1, type1, lvl1, d1 = rolling_offset_runner._get_pipe_specs(pipe1)
    _, _, _, d2 = rolling_offset_runner._get_pipe_specs(pipe2)

    plan, err = mep_tools_core.solve_pipe_elbow45(
        _xyz_to_tuple(p1_0),
        _xyz_to_tuple(p1_1),
        _is_end_free(pipe1, p1_0),
        _is_end_free(pipe1, p1_1),
        _xyz_to_tuple(p2_0),
        _xyz_to_tuple(p2_1),
        _is_end_free(pipe2, p2_0),
        _is_end_free(pipe2, p2_1),
        float(d1),
        float(d2),
    )
    if err:
        raise ValueError(err)

    near1 = _tuple_to_xyz(plan["near1"])
    near2 = _tuple_to_xyz(plan["near2"])
    p1_target = _tuple_to_xyz(plan["pipe1_target"])
    p2_target = _tuple_to_xyz(plan["pipe2_target"])
    elbow90_pt = _tuple_to_xyz(plan["elbow90_pt"])
    elbow45_pt = _tuple_to_xyz(plan["elbow45_pt"])
    move_tol = mm_to_feet(1.0)
    short = elbow_probe.segment_problem(
        elbow90_pt.DistanceTo(elbow45_pt),
        elbow_probe.takeoff(doc, pipe1, 90.0), elbow_probe.takeoff(doc, pipe1, 45.0), u"cút")
    if short:
        raise ValueError(short)

    if near1.DistanceTo(p1_target) > move_tol:
        branch_runner.trim_branch_pipe(pipe1, near1, p1_target)
    if near2.DistanceTo(p2_target) > move_tol:
        branch_runner.trim_branch_pipe(pipe2, near2, p2_target)

    mid_pipe = DB.Plumbing.Pipe.Create(doc, sys1, type1, lvl1, elbow90_pt, elbow45_pt)
    rolling_offset_runner._set_pipe_diameter(mid_pipe, d1)

    created_ids = [mid_pipe.Id]
    stub_pipe = None
    stub_end = None
    if plan["has_reducer"]:
        stub_end = _tuple_to_xyz(plan["reducer_stub_end"])
        stub_pipe = DB.Plumbing.Pipe.Create(doc, sys1, type1, lvl1, elbow45_pt, stub_end)
        rolling_offset_runner._set_pipe_diameter(stub_pipe, d1)
        created_ids.append(stub_pipe.Id)

    doc.Regenerate()

    c1 = branch_runner.get_open_c_nearest(pipe1, elbow90_pt)
    cm1 = branch_runner.get_open_c_nearest(mid_pipe, elbow90_pt)
    if not (c1 and cm1):
        raise ValueError(u"Không tìm thấy connector để lắp Co 90°.")
    elb90 = doc.Create.NewElbowFitting(c1, cm1)
    created_ids.append(elb90.Id)

    cm2 = branch_runner.get_open_c_nearest(mid_pipe, elbow45_pt)
    if plan["has_reducer"]:
        cs1 = branch_runner.get_open_c_nearest(stub_pipe, elbow45_pt)
        cs2 = branch_runner.get_open_c_nearest(stub_pipe, stub_end)
        c2 = branch_runner.get_open_c_nearest(pipe2, p2_target)
        if not (cm2 and cs1 and cs2 and c2):
            raise ValueError(u"Không tìm thấy connector để lắp Chếch 45° / Côn thu.")
        elb45 = doc.Create.NewElbowFitting(cm2, cs1)
        red = doc.Create.NewTransitionFitting(cs2, c2)
        created_ids.extend([elb45.Id, red.Id])
    else:
        c2 = branch_runner.get_open_c_nearest(pipe2, elbow45_pt)
        if not (cm2 and c2):
            raise ValueError(u"Không tìm thấy connector để lắp Chếch 45°.")
        elb45 = doc.Create.NewElbowFitting(cm2, c2)
        created_ids.append(elb45.Id)

    doc.Regenerate()
    return {"created_ids": created_ids, "elbow90_id": elb90.Id, "elbow45_id": elb45.Id}


def execute_elbow45_pair(doc, pipe1, pipe2):
    """TransactionGroup + Commit wrapper for connecting two pipes with Co + Chếch 45°."""
    tg = DB.TransactionGroup(doc, "[PL] Co + Chech 45")
    tg.Start()
    t = DB.Transaction(doc, "Co + Chech 45")
    fail_opt = t.GetFailureHandlingOptions()
    fail_opt.SetFailuresPreprocessor(branch_runner.WarningSwallower())
    t.SetFailureHandlingOptions(fail_opt)
    t.Start()
    try:
        res = connect_pipes_elbow45(doc, pipe1, pipe2)
        if t.Commit() != DB.TransactionStatus.Committed:
            raise Exception(u"Revit từ chối tạo cụm Co + Chếch 45° tại Commit.")
        tg.Assimilate()
        return res
    except Exception:
        if t.HasStarted():
            t.RollBack()
        if tg.HasStarted():
            tg.RollBack()
        raise


def run_pipe_elbow45(uidoc):
    """Interactive pick loop: Co 90° trên ống 1 + Chếch 45° trên ống 2 (+ Côn thu nếu khác size)."""
    doc = uidoc.Document
    title = u"Co + Chếch 45"

    def _pick():
        ref1 = uidoc.Selection.PickObject(
            UI.Selection.ObjectType.Element,
            branch_runner.PipeSelectionFilter(),
            u"Co + Chếch 45 · Bước 1: Chọn ỐNG THỨ NHẤT (đầu ra Co 90°) (ESC để thoát):"
        )
        p1 = doc.GetElement(ref1.ElementId)
        ref2 = uidoc.Selection.PickObject(
            UI.Selection.ObjectType.Element,
            branch_runner.PipeSelectionFilter(),
            u"Co + Chếch 45 · Bước 2: Chọn ỐNG THỨ HAI (đầu vào Chếch 45°) (ESC để thoát):"
        )
        p2 = doc.GetElement(ref2.ElementId)
        return p1, p2

    def _handle(pair):
        p1, p2 = pair
        try:
            execute_elbow45_pair(doc, p1, p2)
        except Exception as ex:
            forms.alert(u"{}".format(ex), title=title)

    run_until_cancel(_pick, _handle, OperationCanceledException)
