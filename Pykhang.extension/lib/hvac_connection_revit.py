# -*- coding: utf-8 -*-
"""
HVAC Connection Revit Helpers
=============================
Shared native Revit API utilities for HVAC Duct/Fitting/Terminal/Equipment
validation, connector re-acquisition, Transaction/Commit/Verify lifecycle,
and post-Commit connectivity verification.
"""

import math
from pyrevit import DB
import conn_utils
from conn_utils import get_all_connectors
import hvac_connection_rules as rules


class ConnectionError(Exception):
    """Domain-specific HVAC/MEP connection error with user-facing message in Vietnamese."""
    pass


# Ensure conn_utils also exposes ConnectionError and get_closest_connector at runtime if needed
if not hasattr(conn_utils, "ConnectionError"):
    conn_utils.ConnectionError = ConnectionError


def get_closest_connector(elem, pt, domain=None, open_only=False):
    """Return physical End connector on elem closest to pt."""
    conns = conn_utils.get_connectors(elem, domain=domain, ends_only=True, open_only=open_only)
    if not conns:
        return None
    return min(conns, key=lambda c: c.Origin.DistanceTo(pt))


if not hasattr(conn_utils, "get_closest_connector"):
    conn_utils.get_closest_connector = get_closest_connector


def is_same_size(conn1, conn2, tol_ft=1e-3):
    """Return True if conn1 and conn2 have identical Shape and dimensions within tol_ft."""
    if conn1 is None or conn2 is None or getattr(conn1, "Shape", None) != getattr(conn2, "Shape", None):
        return False
    try:
        if conn1.Shape == DB.ConnectorProfileType.Round:
            return abs(conn1.Radius - conn2.Radius) <= tol_ft
        elif conn1.Shape in (DB.ConnectorProfileType.Rectangular, DB.ConnectorProfileType.Oval):
            return abs(conn1.Width - conn2.Width) <= tol_ft and abs(conn1.Height - conn2.Height) <= tol_ft
    except Exception:
        pass
    return False


def join_collinear_meps(doc, elem1, elem2):
    """
    Connect two collinear same-size MEP curves WITHOUT deleting or merging either curve.
    Preserves both elem1 and elem2 identities, annotations, insulation/lining, and far-end peers:
      - If the facing open connectors are coincident (`dist < 0.001 ft`), connects them directly via `ConnectTo`.
      - If there is a gap (`dist >= 0.001 ft`), trims/extends the two facing open ends to their midpoint
        (leaving both far ends untouched) and inserts a Union fitting via `doc.Create.NewUnionFitting`.
    Returns dict describing the non-deleting connection (`mode`: 'DIRECT' or 'UNION', `fitting`: fit_or_None).
    """
    if elem1 is None or elem2 is None:
        return False

    c1_crv = elem1.Location.Curve
    c2_crv = elem2.Location.Curve
    p1_0, p1_1 = c1_crv.GetEndPoint(0), c1_crv.GetEndPoint(1)
    p2_0, p2_1 = c2_crv.GetEndPoint(0), c2_crv.GetEndPoint(1)

    # Identify facing endpoints (closest pair between elem1 and elem2)
    pairs = [
        (0, 0, p1_0, p1_1, p2_0, p2_1, p1_0.DistanceTo(p2_0)),
        (0, 1, p1_0, p1_1, p2_1, p2_0, p1_0.DistanceTo(p2_1)),
        (1, 0, p1_1, p1_0, p2_0, p2_1, p1_1.DistanceTo(p2_0)),
        (1, 1, p1_1, p1_0, p2_1, p2_0, p1_1.DistanceTo(p2_1)),
    ]
    pairs.sort(key=lambda x: x[6])
    _, _, p1_near, p1_far, p2_near, p2_far, gap_ft = pairs[0]

    c1_open = get_closest_connector(elem1, p1_near, open_only=True) if hasattr(elem1, "ConnectorManager") else None
    c2_open = get_closest_connector(elem2, p2_near, open_only=True) if hasattr(elem2, "ConnectorManager") else None
    if c1_open is None:
        c1_open = get_closest_connector(elem1, p1_near)
    if c2_open is None:
        c2_open = get_closest_connector(elem2, p2_near)

    if gap_ft < 1e-3 and c1_open is not None and c2_open is not None:
        try:
            c1_open.ConnectTo(c2_open)
            if doc is not None and hasattr(doc, "Regenerate"):
                doc.Regenerate()
            return {"mode": "DIRECT", "fitting": None, "elem1_id": get_id_val(elem1), "elem2_id": get_id_val(elem2)}
        except Exception:
            pass

    # Gap or direct connect fallback: bring facing ends to midpoint without deleting elem2
    mid_pt = (p1_near + p2_near) * 0.5 if hasattr(p1_near, "__add__") else p1_near
    if gap_ft >= 1e-3 and hasattr(DB, "Line") and hasattr(DB.Line, "CreateBound"):
        try:
            elem1.Location.Curve = DB.Line.CreateBound(p1_far, mid_pt)
            elem2.Location.Curve = DB.Line.CreateBound(mid_pt, p2_far)
            if doc is not None and hasattr(doc, "Regenerate"):
                doc.Regenerate()
            c1_open = get_closest_connector(elem1, mid_pt)
            c2_open = get_closest_connector(elem2, mid_pt)
        except Exception:
            pass

    fit = None
    if doc is not None and hasattr(doc, "Create") and hasattr(doc.Create, "NewUnionFitting") and c1_open is not None and c2_open is not None:
        fit = doc.Create.NewUnionFitting(c1_open, c2_open)
        if hasattr(doc, "Regenerate"):
            doc.Regenerate()
    elif c1_open is not None and c2_open is not None and hasattr(c1_open, "ConnectTo"):
        c1_open.ConnectTo(c2_open)
        if doc is not None and hasattr(doc, "Regenerate"):
            doc.Regenerate()

    return {"mode": "UNION" if fit is not None else "DIRECT", "fitting": fit, "elem1_id": get_id_val(elem1), "elem2_id": get_id_val(elem2)}


def get_id_val(elem_or_id):
    """Return integer ElementId value across Revit 2020-2025+."""
    if elem_or_id is None:
        return -1
    eid = elem_or_id.Id if hasattr(elem_or_id, "Id") else elem_or_id
    if hasattr(eid, "Value"):
        return int(eid.Value)
    if hasattr(eid, "IntegerValue"):
        return int(eid.IntegerValue)
    return int(eid)


def is_element_editable(elem):
    """Check that element is not None, not pinned, not in a group, and not from a linked document."""
    if elem is None:
        return False, "Đối tượng rỗng (None)."
    if getattr(elem, "Pinned", False):
        return False, "Đối tượng (ID: {}) đang bị ghim (Pinned). Vui lòng bỏ ghim trước.".format(get_id_val(elem))
    grp_id = getattr(elem, "GroupId", None)
    if grp_id is not None and grp_id != DB.ElementId.InvalidElementId and get_id_val(grp_id) > 0:
        return False, "Đối tượng (ID: {}) đang nằm trong Group. Không tự động sửa đổi Group.".format(get_id_val(elem))
    return True, "OK"


def validate_editable_elements(*elements):
    """Raise ConnectionError if any provided element is not editable."""
    for el in elements:
        ok, msg = is_element_editable(el)
        if not ok:
            raise ConnectionError(msg)


def _is_committed_status(status):
    """Return True if a Revit TransactionStatus represents Committed."""
    if status is None:
        return False
    committed_enum = getattr(getattr(DB, "TransactionStatus", None), "Committed", None)
    if committed_enum is not None and status == committed_enum:
        return True
    s = str(status)
    return s == "Committed" or s.endswith(".Committed")


_IFailureBase = getattr(DB, "IFailuresPreprocessor", getattr(DB, "IFailurePreprocessor", object))


class RecordingFailurePreprocessor(_IFailureBase):
    """
    IFailurePreprocessor that records warnings and errors without blindly deleting all warnings.
    Allows post-Commit and failure diagnostics to inspect what Revit reported.
    """
    def __init__(self):
        self.recorded_warnings = []
        self.recorded_errors = []

    def PreprocessFailures(self, failuresAccessor):
        has_error = False
        try:
            for f in failuresAccessor.GetFailureMessages():
                sev = f.GetSeverity()
                desc = ""
                try:
                    desc = f.GetDescriptionText()
                except Exception:
                    desc = str(sev)
                if sev == DB.FailureSeverity.Warning:
                    self.recorded_warnings.append(desc)
                else:
                    self.recorded_errors.append(desc)
                    has_error = True
            if has_error:
                try:
                    ropts = failuresAccessor.GetFailureHandlingOptions()
                    ropts.SetClearAfterRollback(True)
                    failuresAccessor.SetFailureHandlingOptions(ropts)
                except Exception:
                    pass
                return DB.FailureProcessingResult.ProceedWithRollBack
        except Exception:
            pass
        return DB.FailureProcessingResult.Continue


def safe_rollback_tx(tx):
    """Safely roll back an open Transaction if it has started and not ended."""
    if tx is None:
        return
    try:
        if hasattr(tx, "HasStarted") and hasattr(tx, "HasEnded"):
            if tx.HasStarted() and not tx.HasEnded():
                tx.RollBack()
        elif hasattr(tx, "GetStatus"):
            if str(tx.GetStatus()) == "Started":
                tx.RollBack()
        else:
            tx.RollBack()
    except Exception:
        pass


def safe_rollback_tg(tg):
    """Safely roll back an open TransactionGroup if it has started and not ended."""
    if tg is None:
        return
    try:
        if hasattr(tg, "HasStarted") and hasattr(tg, "HasEnded"):
            if tg.HasStarted() and not tg.HasEnded():
                tg.RollBack()
        elif hasattr(tg, "GetStatus"):
            if str(tg.GetStatus()) == "Started":
                tg.RollBack()
        else:
            tg.RollBack()
    except Exception:
        pass


def safe_dispose(obj):
    """Safely dispose a Revit API disposable object."""
    if obj is None:
        return
    try:
        if hasattr(obj, "Dispose"):
            obj.Dispose()
    except Exception:
        pass


def run_verified_transaction_group(doc, group_name, tx_name, build_fn, verify_fn=None):
    """
    Execute build_fn() inside a native DB.Transaction, require tx.Commit() == Committed,
    run verify_fn(res) AFTER Commit while DB.TransactionGroup is still open and rollback-capable,
    and only then call tg.Assimilate() == Committed.
    On any exception, non-Committed status, or failed post-Commit verification, rolls back
    both Transaction and TransactionGroup cleanly and raises ConnectionError.
    """
    tg = DB.TransactionGroup(doc, group_name)
    tx = None
    failure_recorder = RecordingFailurePreprocessor()
    try:
        tg_start = tg.Start()
        if hasattr(DB, "TransactionStatus") and hasattr(DB.TransactionStatus, "Started"):
            if tg_start != DB.TransactionStatus.Started and str(tg_start) not in ("Started", "TransactionStatus.Started"):
                raise ConnectionError("Không thể khởi tạo TransactionGroup '{}'.".format(group_name))

        tx = DB.Transaction(doc, tx_name)
        tx_start = tx.Start()
        if hasattr(DB, "TransactionStatus") and hasattr(DB.TransactionStatus, "Started"):
            if tx_start != DB.TransactionStatus.Started and str(tx_start) not in ("Started", "TransactionStatus.Started"):
                raise ConnectionError("Không thể khởi tạo Transaction '{}'.".format(tx_name))

        try:
            fail_opt = tx.GetFailureHandlingOptions()
            if fail_opt is not None:
                fail_opt.SetFailuresPreprocessor(failure_recorder)
                tx.SetFailureHandlingOptions(fail_opt)
        except Exception:
            pass

        res = build_fn()

        commit_status = tx.Commit()
        if not _is_committed_status(commit_status):
            safe_rollback_tx(tx)
            safe_rollback_tg(tg)
            err_detail = "; ".join(failure_recorder.recorded_errors) if failure_recorder.recorded_errors else str(commit_status)
            raise ConnectionError("Transaction '{}' không thể Commit (trạng thái: {}).".format(tx_name, err_detail))

        if verify_fn is not None:
            verify_fn(res)

        assim_status = tg.Assimilate()
        if not _is_committed_status(assim_status):
            safe_rollback_tg(tg)
            raise ConnectionError("TransactionGroup '{}' không thể Assimilate (trạng thái: {}).".format(group_name, assim_status))

        if isinstance(res, dict):
            res["recorded_warnings"] = list(failure_recorder.recorded_warnings)
            res["commit_status"] = "Committed"
            res["assimilate_status"] = "Committed"
        return res
    except ConnectionError:
        safe_rollback_tx(tx)
        safe_rollback_tg(tg)
        raise
    except Exception as ex:
        safe_rollback_tx(tx)
        safe_rollback_tg(tg)
        raise ConnectionError(str(ex))
    finally:
        safe_dispose(tx)
        safe_dispose(tg)


def get_physical_connectors(elem, domain=None):
    """
    Return physical End connectors on elem, optionally filtered by DB.Domain
    (e.g., DB.Domain.DomainHvac or DB.Domain.DomainPiping).
    """
    conns = get_all_connectors(elem)
    result = []
    for c in conns:
        if domain is not None and c.Domain != domain:
            continue
        result.append(c)
    return result


def get_open_connectors(elem, domain=None):
    """Return unconnected physical connectors on elem."""
    return [c for c in get_physical_connectors(elem, domain=domain) if not c.IsConnected]


def find_connected_peer_connector(conn):
    """Return the opposing physical connector connected to conn, or None."""
    if conn is None or not getattr(conn, "IsConnected", False):
        return None
    owner_id = get_id_val(conn.Owner)
    for ref in conn.AllRefs:
        try:
            if ref.ConnectorType not in (DB.ConnectorType.End, DB.ConnectorType.Curve, DB.ConnectorType.Physical):
                continue
        except Exception:
            pass
        if get_id_val(ref.Owner) != owner_id:
            return ref
    return None


def snapshot_connector_states(elem, domain=None):
    """
    Snapshot all physical connectors on elem: id, domain, origin, basis_z, basis_y, basis_x,
    is_connected, peer_owner_ids, and peer_refs ((owner_id, peer_conn_id)).
    Used to verify that unrelated connectors (both HVAC and Piping) remain intact after an operation.
    """
    snap = {}
    for idx, c in enumerate(get_physical_connectors(elem, domain=domain)):
        cid = getattr(c, "Id", idx)
        dom = getattr(c, "Domain", None)
        key = (str(dom), cid) if domain is None and dom is not None else cid
        peer_ids = []
        peer_refs = []
        if getattr(c, "IsConnected", False):
            owner_id = get_id_val(c.Owner)
            for ref in c.AllRefs:
                try:
                    if ref.ConnectorType not in (DB.ConnectorType.End, DB.ConnectorType.Curve, DB.ConnectorType.Physical):
                        continue
                except Exception:
                    pass
                rid = get_id_val(ref.Owner)
                if rid != owner_id:
                    peer_ids.append(rid)
                    peer_refs.append((rid, getattr(ref, "Id", None)))
        cs = getattr(c, "CoordinateSystem", None)
        info = {
            "id": cid,
            "domain": str(dom) if dom is not None else None,
            "origin": (float(c.Origin.X), float(c.Origin.Y), float(c.Origin.Z)),
            "basis_z": (float(cs.BasisZ.X), float(cs.BasisZ.Y), float(cs.BasisZ.Z)) if cs is not None else None,
            "basis_y": (float(cs.BasisY.X), float(cs.BasisY.Y), float(cs.BasisY.Z)) if cs is not None else None,
            "basis_x": (float(cs.BasisX.X), float(cs.BasisX.Y), float(cs.BasisX.Z)) if cs is not None and hasattr(cs, "BasisX") else None,
            "is_connected": bool(c.IsConnected),
            "peer_owner_ids": sorted(peer_ids),
            "peer_refs": sorted(peer_refs),
        }
        snap[cid] = info
        if key != cid:
            snap[key] = info
    return snap


def verify_unrelated_connectors_unchanged(elem, pre_snapshot, excluded_conn_ids=(), domain=None, tol_ft=1e-3):
    """
    Verify after Commit that all connectors on elem NOT in excluded_conn_ids have
    identical IsConnected state, identical connected peer Owner IDs and peer Connector IDs,
    unchanged Origin, and unchanged CoordinateSystem frame (BasisZ, BasisY, BasisX).
    """
    if elem is None:
        raise ConnectionError("Đối tượng kiểm tra hậu kỳ không tồn tại.")
    excluded = set(excluded_conn_ids or ())
    post_snap = snapshot_connector_states(elem, domain=domain)
    for cid, pre_info in (pre_snapshot or {}).items():
        if isinstance(cid, tuple):
            # Also checked via integer id or tuple key if not excluded
            if cid[1] in excluded or cid in excluded:
                continue
        elif cid in excluded:
            continue
        if cid not in post_snap:
            raise ConnectionError("Port không liên quan (Id={}) bị mất sau khi thực thi.".format(cid))
        post_info = post_snap[cid]
        if post_info.get("is_connected") != pre_info.get("is_connected"):
            raise ConnectionError(
                "Trạng thái kết nối của port không liên quan (Id={}) đã bị thay đổi ({} -> {}).".format(
                    cid, pre_info.get("is_connected"), post_info.get("is_connected")
                )
            )
        if post_info.get("peer_owner_ids") != pre_info.get("peer_owner_ids"):
            raise ConnectionError(
                "Đối tượng kết nối của port không liên quan (Id={}) đã bị thay đổi ({} -> {}).".format(
                    cid, pre_info.get("peer_owner_ids"), post_info.get("peer_owner_ids")
                )
            )
        if "peer_refs" in pre_info and "peer_refs" in post_info:
            if post_info["peer_refs"] != pre_info["peer_refs"]:
                raise ConnectionError(
                    "Cổng kết nối đối diện (peer connector) của port không liên quan (Id={}) đã bị thay đổi ({} -> {}).".format(
                        cid, pre_info["peer_refs"], post_info["peer_refs"]
                    )
                )
        dx = post_info["origin"][0] - pre_info["origin"][0]
        dy = post_info["origin"][1] - pre_info["origin"][1]
        dz = post_info["origin"][2] - pre_info["origin"][2]
        if math.sqrt(dx * dx + dy * dy + dz * dz) > tol_ft:
            raise ConnectionError("Vị trí của port không liên quan (Id={}) đã bị dịch chuyển.".format(cid))

        for axis_key in ("basis_z", "basis_y", "basis_x"):
            v_pre = pre_info.get(axis_key)
            v_post = post_info.get(axis_key)
            if v_pre is not None and v_post is not None:
                dot = v_pre[0] * v_post[0] + v_pre[1] * v_post[1] + v_pre[2] * v_post[2]
                if dot < 0.999:
                    raise ConnectionError(
                        "Hệ trục tọa độ ({}) của port không liên quan (Id={}) đã bị xoay hoặc đảo chiều (dot={:.4f}).".format(
                            axis_key, cid, dot
                        )
                    )
    return True


def verify_elements_connected(elem_a, elem_b):
    """
    Return True if elem_a and elem_b share at least one physical connector connection,
    verified via both AllRefs Owner identity and IsConnectedTo.
    """
    if elem_a is None or elem_b is None:
        return False
    id_b = get_id_val(elem_b)
    for ca in get_all_connectors(elem_a):
        if not getattr(ca, "IsConnected", False):
            continue
        for ref in ca.AllRefs:
            try:
                if ref.ConnectorType not in (DB.ConnectorType.End, DB.ConnectorType.Curve, DB.ConnectorType.Physical):
                    continue
            except Exception:
                pass
            if get_id_val(ref.Owner) == id_b:
                try:
                    if hasattr(ca, "IsConnectedTo") and not ca.IsConnectedTo(ref):
                        continue
                except Exception:
                    pass
                return True
    return False


def capture_duct_insulation_and_lining(doc, duct_elem):
    """
    Capture insulation (type_id, thickness_ft) and lining (type_id, thickness_ft)
    from an existing duct or pipe using native GetInsulationIds / GetLiningIds.
    """
    info = {
        "insulation_type_id": None,
        "insulation_thickness_ft": 0.0,
        "lining_type_id": None,
        "lining_thickness_ft": 0.0,
    }
    if doc is None or duct_elem is None:
        return info

    # Duct or Pipe Insulation
    try:
        ins_ids = None
        if isinstance(duct_elem, DB.Mechanical.Duct):
            ins_ids = DB.Mechanical.DuctInsulation.GetInsulationIds(doc, duct_elem.Id)
        elif isinstance(duct_elem, DB.Plumbing.Pipe):
            ins_ids = DB.Plumbing.PipeInsulation.GetInsulationIds(doc, duct_elem.Id)
        if ins_ids:
            for iid in ins_ids:
                ins_el = doc.GetElement(iid)
                if ins_el is not None:
                    info["insulation_type_id"] = ins_el.GetTypeId()
                    info["insulation_thickness_ft"] = float(ins_el.Thickness)
                    break
    except Exception:
        pass

    # Duct Lining
    try:
        if isinstance(duct_elem, DB.Mechanical.Duct):
            lin_ids = DB.Mechanical.DuctLining.GetLiningIds(doc, duct_elem.Id)
            if lin_ids:
                for lid in lin_ids:
                    lin_el = doc.GetElement(lid)
                    if lin_el is not None:
                        info["lining_type_id"] = lin_el.GetTypeId()
                        info["lining_thickness_ft"] = float(lin_el.Thickness)
                        break
    except Exception:
        pass
    return info


def apply_duct_insulation_and_lining(doc, target_elem, ins_lining_info):
    """
    Ensure target_elem has the exact insulation and lining captured in ins_lining_info.
    Works when BreakCurve or Duct.Create drops insulation or lining on new segments.
    """
    if doc is None or target_elem is None or not ins_lining_info:
        return

    ins_type_id = ins_lining_info.get("insulation_type_id")
    ins_thick = ins_lining_info.get("insulation_thickness_ft", 0.0)
    if ins_type_id is not None and ins_type_id != DB.ElementId.InvalidElementId and ins_thick > 1e-6:
        try:
            if isinstance(target_elem, DB.Mechanical.Duct):
                existing = DB.Mechanical.DuctInsulation.GetInsulationIds(doc, target_elem.Id)
                if not existing or len(existing) == 0:
                    DB.Mechanical.DuctInsulation.Create(doc, target_elem.Id, ins_type_id, ins_thick)
            elif isinstance(target_elem, DB.Plumbing.Pipe):
                existing = DB.Plumbing.PipeInsulation.GetInsulationIds(doc, target_elem.Id)
                if not existing or len(existing) == 0:
                    DB.Plumbing.PipeInsulation.Create(doc, target_elem.Id, ins_type_id, ins_thick)
        except Exception:
            pass

    lin_type_id = ins_lining_info.get("lining_type_id")
    lin_thick = ins_lining_info.get("lining_thickness_ft", 0.0)
    if lin_type_id is not None and lin_type_id != DB.ElementId.InvalidElementId and lin_thick > 1e-6:
        try:
            if isinstance(target_elem, DB.Mechanical.Duct):
                existing_lin = DB.Mechanical.DuctLining.GetLiningIds(doc, target_elem.Id)
                if not existing_lin or len(existing_lin) == 0:
                    DB.Mechanical.DuctLining.Create(doc, target_elem.Id, lin_type_id, lin_thick)
        except Exception:
            pass


def verify_duct_insulation_and_lining(doc, target_elem, expected_info, tol_ft=1e-4):
    """Verify post-Commit that target_elem has the expected insulation and lining TypeId and Thickness."""
    if not expected_info:
        return True
    actual = capture_duct_insulation_and_lining(doc, target_elem)
    exp_ins_type = expected_info.get("insulation_type_id")
    if exp_ins_type is not None and exp_ins_type != DB.ElementId.InvalidElementId:
        if get_id_val(actual.get("insulation_type_id")) != get_id_val(exp_ins_type):
            raise ConnectionError("Ống (ID: {}) bị mất hoặc sai kiểu bọc cách nhiệt (Insulation Type).".format(get_id_val(target_elem)))
        if abs(actual.get("insulation_thickness_ft", 0.0) - expected_info.get("insulation_thickness_ft", 0.0)) > tol_ft:
            raise ConnectionError("Ống (ID: {}) sai chiều dày bọc cách nhiệt (Insulation Thickness).".format(get_id_val(target_elem)))

    exp_lin_type = expected_info.get("lining_type_id")
    if exp_lin_type is not None and exp_lin_type != DB.ElementId.InvalidElementId:
        if get_id_val(actual.get("lining_type_id")) != get_id_val(exp_lin_type):
            raise ConnectionError("Ống gió (ID: {}) bị mất hoặc sai kiểu tiêu âm trong (Lining Type).".format(get_id_val(target_elem)))
        if abs(actual.get("lining_thickness_ft", 0.0) - expected_info.get("lining_thickness_ft", 0.0)) > tol_ft:
            raise ConnectionError("Ống gió (ID: {}) sai chiều dày tiêu âm trong (Lining Thickness).".format(get_id_val(target_elem)))
    return True


def copy_duct_dimensions_and_orientation(source_duct, target_duct):
    """Copy cross-section dimensions (Width/Height or Diameter) from source_duct to target_duct."""
    if source_duct is None or target_duct is None:
        return
    for bip in (
        DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM,
        DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM,
        DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM,
        DB.BuiltInParameter.RBS_HYDRAULIC_DIAMETER_PARAM,
    ):
        try:
            p_src = source_duct.get_Parameter(bip)
            p_dst = target_duct.get_Parameter(bip)
            if p_src and p_dst and not p_dst.IsReadOnly and p_src.HasValue:
                val = p_src.AsDouble()
                if val > 0:
                    p_dst.Set(val)
        except Exception:
            pass


def create_duct_tee_connection(doc, main_duct, branch_duct):
    """
    Split main_duct at the projected intersection of branch_duct, extend/trim
    both main segments and branch_duct to the intersection point, and insert
    a native Tee fitting via doc.Create.NewTeeFitting.
    Preserves connected far ends, insulation, and lining on main_duct and branch_duct.
    """
    validate_editable_elements(main_duct, branch_duct)

    if not isinstance(main_duct, DB.Mechanical.Duct) or not isinstance(branch_duct, DB.Mechanical.Duct):
        raise ConnectionError("Chức năng Nối Tee ống gió chỉ hỗ trợ đối tượng Duct.")
    if get_id_val(main_duct) == get_id_val(branch_duct):
        raise ConnectionError("Ống chính và ống nhánh phải là 2 đối tượng khác nhau.")

    loc_main = getattr(main_duct, "Location", None)
    loc_branch = getattr(branch_duct, "Location", None)
    if not isinstance(loc_main, DB.LocationCurve) or not isinstance(loc_branch, DB.LocationCurve):
        raise ConnectionError("Ống gió không có LocationCurve hợp lệ.")

    crv_main = loc_main.Curve
    crv_branch = loc_branch.Curve
    p_m0, p_m1 = crv_main.GetEndPoint(0), crv_main.GetEndPoint(1)
    p_b0, p_b1 = crv_branch.GetEndPoint(0), crv_branch.GetEndPoint(1)

    dir_main = (p_m1 - p_m0).Normalize()
    dir_branch = (p_b1 - p_b0).Normalize()

    is_valid, dot_val, reason = rules.classify_tee_axes(
        (dir_main.X, dir_main.Y, dir_main.Z),
        (dir_branch.X, dir_branch.Y, dir_branch.Z),
    )
    if not is_valid:
        raise ConnectionError("Góc giao ống gió không hợp lệ để tạo Tee: {}".format(reason))

    # Determine which end of branch_duct points toward main_duct
    proj_b0 = crv_main.Project(p_b0).XYZPoint
    proj_b1 = crv_main.Project(p_b1).XYZPoint
    dist_b0 = p_b0.DistanceTo(proj_b0)
    dist_b1 = p_b1.DistanceTo(proj_b1)

    if dist_b0 <= dist_b1:
        branch_near_idx = 0
        p_branch_near = p_b0
        p_branch_far = p_b1
        p_inter = proj_b0
    else:
        branch_near_idx = 1
        p_branch_near = p_b1
        p_branch_far = p_b0
        p_inter = proj_b1

    # Check vertical offset between branch line and main centerline
    line_main_unbounded = DB.Line.CreateUnbound(p_m0, dir_main)
    line_branch_unbounded = DB.Line.CreateUnbound(p_b0, dir_branch)
    p_inter_on_main = line_main_unbounded.Project(p_branch_near).XYZPoint
    p_inter_on_branch = line_branch_unbounded.Project(p_inter_on_main).XYZPoint
    if p_inter_on_main.DistanceTo(p_inter_on_branch) > (150.0 / 304.8):
        raise ConnectionError(
            "Hai trục ống gió lệch cao độ quá lớn ({:.1f} mm). Không thể tạo Tee đồng phẳng.".format(
                p_inter_on_main.DistanceTo(p_inter_on_branch) * 304.8
            )
        )

    p_inter = p_inter_on_main
    main_len_ft = crv_main.Length
    d_start_ft = p_m0.DistanceTo(p_inter)
    d_end_ft = p_m1.DistanceTo(p_inter)
    min_clear_ft = 100.0 / 304.8
    if d_start_ft < min_clear_ft or d_end_ft < min_clear_ft or (d_start_ft + d_end_ft) > (main_len_ft + 1e-3):
        raise ConnectionError(
            "Điểm giao nhánh phải nằm trong thân ống chính và cách hai đầu ống chính tối thiểu 100 mm."
        )

    # Check that branch near connector is open and record far-end peers before editing
    c_branch_near = get_closest_connector(branch_duct, p_branch_near)
    if c_branch_near is None or c_branch_near.IsConnected:
        raise ConnectionError("Đầu ống nhánh phía giao với ống chính đã được kết nối với đối tượng khác.")

    c_branch_far = get_closest_connector(branch_duct, p_branch_far)
    branch_far_peer = find_connected_peer_connector(c_branch_far)
    branch_far_peer_owner_id = get_id_val(branch_far_peer.Owner) if branch_far_peer is not None else None

    c_m0_pre = get_closest_connector(main_duct, p_m0)
    c_m1_pre = get_closest_connector(main_duct, p_m1)
    m0_peer = find_connected_peer_connector(c_m0_pre)
    m1_peer = find_connected_peer_connector(c_m1_pre)
    m0_peer_owner_id = get_id_val(m0_peer.Owner) if m0_peer is not None else None
    m1_peer_owner_id = get_id_val(m1_peer.Owner) if m1_peer is not None else None

    ins_main = capture_duct_insulation_and_lining(doc, main_duct)
    ins_branch = capture_duct_insulation_and_lining(doc, branch_duct)

    # Trim/extend branch_duct to p_inter while preserving p_branch_far
    if p_branch_far.DistanceTo(p_inter) < min_clear_ft:
        raise ConnectionError("Ống nhánh quá ngắn sau khi giao với ống chính (< 100 mm).")

    if branch_near_idx == 0:
        loc_branch.Curve = DB.Line.CreateBound(p_inter, p_branch_far)
    else:
        loc_branch.Curve = DB.Line.CreateBound(p_branch_far, p_inter)

    # Break main_duct at p_inter
    new_duct_id = DB.Mechanical.MechanicalUtils.BreakCurve(doc, main_duct.Id, p_inter)
    if new_duct_id is None or new_duct_id == DB.ElementId.InvalidElementId:
        raise ConnectionError("BreakCurve không thể chia ống chính tại điểm giao.")

    duct_main_2 = doc.GetElement(new_duct_id)
    if duct_main_2 is None:
        raise ConnectionError("Không tìm thấy phân đoạn ống chính thứ hai sau khi chia.")

    apply_duct_insulation_and_lining(doc, main_duct, ins_main)
    apply_duct_insulation_and_lining(doc, duct_main_2, ins_main)
    apply_duct_insulation_and_lining(doc, branch_duct, ins_branch)
    doc.Regenerate()

    # Reacquire the 3 connectors closest to p_inter
    c_main_1 = get_closest_connector(main_duct, p_inter)
    c_main_2 = get_closest_connector(duct_main_2, p_inter)
    c_branch = get_closest_connector(branch_duct, p_inter)

    if not c_main_1 or not c_main_2 or not c_branch:
        raise ConnectionError("Không tìm thấy đủ 3 Connector tại nút giao Tee.")

    tee_fitting = doc.Create.NewTeeFitting(c_main_1, c_main_2, c_branch)
    if tee_fitting is None:
        raise ConnectionError(
            "Revit không thể tạo phụ kiện Tee (NewTeeFitting trả về None). Kiểm tra Routing Preferences của Duct Type."
        )

    doc.Regenerate()

    # Verify in-transaction connectivity
    if not (
        verify_elements_connected(tee_fitting, main_duct)
        and verify_elements_connected(tee_fitting, duct_main_2)
        and verify_elements_connected(tee_fitting, branch_duct)
    ):
        raise ConnectionError("Phụ kiện Tee được tạo nhưng chưa kết nối vật lý đủ 3 nhánh ống gió.")

    return {
        "tee_fitting": tee_fitting,
        "tee_id": get_id_val(tee_fitting),
        "main_duct_1": main_duct,
        "main_duct_1_id": get_id_val(main_duct),
        "main_duct_2": duct_main_2,
        "main_duct_2_id": get_id_val(duct_main_2),
        "branch_duct": branch_duct,
        "branch_duct_id": get_id_val(branch_duct),
        "intersection": p_inter,
        "m0_point": (float(p_m0.X), float(p_m0.Y), float(p_m0.Z)),
        "m1_point": (float(p_m1.X), float(p_m1.Y), float(p_m1.Z)),
        "branch_far_point": (float(p_branch_far.X), float(p_branch_far.Y), float(p_branch_far.Z)),
        "m0_peer_owner_id": m0_peer_owner_id,
        "m1_peer_owner_id": m1_peer_owner_id,
        "branch_far_peer_owner_id": branch_far_peer_owner_id,
        "ins_main": ins_main,
        "ins_branch": ins_branch,
    }


def verify_duct_tee_connection(doc, res):
    """
    Post-Commit verification for Duct Tee: freshly re-fetches tee, main_1, main_2, and branch_duct,
    verifies all 3 Tee connectors via AllRefs and IsConnectedTo, verifies preserved far-end peers,
    and verifies insulation/lining preservation.
    """
    if not isinstance(res, dict):
        raise ConnectionError("Kết quả tạo Tee không hợp lệ để hậu kiểm.")

    tee = doc.GetElement(DB.ElementId(int(res["tee_id"]))) if "tee_id" in res else res.get("tee_fitting")
    m1 = doc.GetElement(DB.ElementId(int(res["main_duct_1_id"]))) if "main_duct_1_id" in res else res.get("main_duct_1")
    m2 = doc.GetElement(DB.ElementId(int(res["main_duct_2_id"]))) if "main_duct_2_id" in res else res.get("main_duct_2")
    br = doc.GetElement(DB.ElementId(int(res["branch_duct_id"]))) if "branch_duct_id" in res else res.get("branch_duct")

    if tee is None or m1 is None or m2 is None or br is None:
        raise ConnectionError("Một hoặc nhiều phần tử Tee / ống gió không tồn tại sau khi Commit.")

    for target_el, label in ((m1, "Main 1"), (m2, "Main 2"), (br, "Branch")):
        if not verify_elements_connected(tee, target_el):
            raise ConnectionError("Hậu kiểm sau Commit thất bại: Tee không kết nối vật lý với {}.".format(label))

    # Verify far-end peers on main_1, main_2, and branch
    if res.get("m0_peer_owner_id") is not None:
        p_m0 = DB.XYZ(*res["m0_point"])
        d1 = get_closest_connector(m1, p_m0).Origin.DistanceTo(p_m0)
        d2 = get_closest_connector(m2, p_m0).Origin.DistanceTo(p_m0)
        host_m0 = m1 if d1 <= d2 else m2
        peer_el = doc.GetElement(DB.ElementId(int(res["m0_peer_owner_id"])))
        if peer_el is not None and not verify_elements_connected(host_m0, peer_el):
            raise ConnectionError("Đầu xa M0 của ống chính bị mất kết nối sau khi tạo Tee.")

    if res.get("m1_peer_owner_id") is not None:
        p_m1 = DB.XYZ(*res["m1_point"])
        d1 = get_closest_connector(m1, p_m1).Origin.DistanceTo(p_m1)
        d2 = get_closest_connector(m2, p_m1).Origin.DistanceTo(p_m1)
        host_m1 = m1 if d1 <= d2 else m2
        peer_el = doc.GetElement(DB.ElementId(int(res["m1_peer_owner_id"])))
        if peer_el is not None and not verify_elements_connected(host_m1, peer_el):
            raise ConnectionError("Đầu xa M1 của ống chính bị mất kết nối sau khi tạo Tee.")

    if res.get("branch_far_peer_owner_id") is not None:
        peer_br = doc.GetElement(DB.ElementId(int(res["branch_far_peer_owner_id"])))
        if peer_br is not None and not verify_elements_connected(br, peer_br):
            raise ConnectionError("Đầu xa của ống nhánh bị mất kết nối sau khi tạo Tee.")

    verify_duct_insulation_and_lining(doc, m1, res.get("ins_main"))
    verify_duct_insulation_and_lining(doc, m2, res.get("ins_main"))
    verify_duct_insulation_and_lining(doc, br, res.get("ins_branch"))
    return True


def _select_box_open_connector(box_inst, reference_pt, chosen_box_conn_id=None):
    """Select an open HVAC connector on box_inst explicitly or closest to reference_pt."""
    open_box_conns = get_open_connectors(box_inst, domain=DB.Domain.DomainHvac)
    if not open_box_conns:
        raise ConnectionError("Hộp gió không còn cổng HVAC (Connector) nào đang mở.")
    if chosen_box_conn_id is not None:
        for c in open_box_conns:
            if getattr(c, "Id", None) == chosen_box_conn_id:
                return c
        raise ConnectionError("Không tìm thấy cổng mở Id={} trên hộp gió.".format(chosen_box_conn_id))
    open_box_conns.sort(key=lambda c: c.Origin.DistanceTo(reference_pt))
    if len(open_box_conns) > 1:
        d0 = open_box_conns[0].Origin.DistanceTo(reference_pt)
        d1 = open_box_conns[1].Origin.DistanceTo(reference_pt)
        if abs(d0 - d1) < 1e-4:
            raise ConnectionError("Hộp gió có nhiều cổng mở cách đều đối tượng đích; không thể chọn mơ hồ.")
    return open_box_conns[0]


def connect_box_to_duct(doc, box_inst, duct_elem, chosen_box_conn_id=None):
    """
    Native implementation for connecting an Air Box / Plenum (FamilyInstance with open
    HVAC connector) to an existing Duct.
    Supports:
      1. Coaxial / collinear connection to an open Duct end (via NewTransitionFitting / NewUnionFitting / ConnectTo).
      2. Perpendicular branch connection from the box connector to the side of a main Duct (via Duct stub + NewTakeoffFitting or NewElbowFitting).
    Preserves all unrelated ports on box_inst and duct_elem.
    """
    validate_editable_elements(box_inst, duct_elem)
    if not isinstance(duct_elem, DB.Mechanical.Duct):
        raise ConnectionError("Đối tượng đích không phải là ống gió (Duct).")

    loc = getattr(duct_elem, "Location", None)
    if not isinstance(loc, DB.LocationCurve):
        raise ConnectionError("Ống gió không có LocationCurve.")
    crv = loc.Curve

    pre_box_snap = snapshot_connector_states(box_inst, domain=DB.Domain.DomainHvac)
    pre_duct_snap = snapshot_connector_states(duct_elem, domain=DB.Domain.DomainHvac)

    c_box = _select_box_open_connector(box_inst, crv.Evaluate(0.5, True), chosen_box_conn_id=chosen_box_conn_id)
    p_box = c_box.Origin
    z_box = c_box.CoordinateSystem.BasisZ

    # Check if duct has an open end connector aligned with c_box
    open_duct_conns = get_open_connectors(duct_elem, domain=DB.Domain.DomainHvac)
    best_end_conn = None
    for dc in open_duct_conns:
        vec = dc.Origin - p_box
        if vec.GetLength() < 1e-4 or abs(dc.CoordinateSystem.BasisZ.DotProduct(z_box)) > 0.95:
            if best_end_conn is None or dc.Origin.DistanceTo(p_box) < best_end_conn.Origin.DistanceTo(p_box):
                best_end_conn = dc

    if best_end_conn is not None and best_end_conn.Origin.DistanceTo(p_box) < (2500.0 / 304.8):
        # Coaxial / collinear connection: extend duct open end or insert transition/union
        if best_end_conn.Origin.DistanceTo(p_box) < 1e-2:
            c_box.ConnectTo(best_end_conn)
            doc.Regenerate()
            if not verify_elements_connected(box_inst, duct_elem):
                raise ConnectionError("Không thể kết nối trực tiếp cổng hộp gió với đầu ống gió.")
            return {
                "mode": "DIRECT_BOX_DUCT",
                "box_id": get_id_val(box_inst),
                "target_id": get_id_val(duct_elem),
                "box_conn_id": getattr(c_box, "Id", None),
                "target_conn_id": getattr(best_end_conn, "Id", None),
                "pre_box_snap": pre_box_snap,
                "pre_target_snap": pre_duct_snap,
                "chain_ids": [get_id_val(box_inst), get_id_val(duct_elem)],
            }
        try:
            fitting = doc.Create.NewTransitionFitting(c_box, best_end_conn)
            if fitting is not None:
                doc.Regenerate()
                return {
                    "mode": "TRANSITION_BOX_DUCT",
                    "box_id": get_id_val(box_inst),
                    "target_id": get_id_val(duct_elem),
                    "fitting_id": get_id_val(fitting),
                    "box_conn_id": getattr(c_box, "Id", None),
                    "target_conn_id": getattr(best_end_conn, "Id", None),
                    "pre_box_snap": pre_box_snap,
                    "pre_target_snap": pre_duct_snap,
                    "chain_ids": [get_id_val(box_inst), get_id_val(fitting), get_id_val(duct_elem)],
                }
        except Exception:
            pass
        try:
            fitting = doc.Create.NewElbowFitting(c_box, best_end_conn)
            if fitting is not None:
                doc.Regenerate()
                return {
                    "mode": "ELBOW_BOX_DUCT",
                    "box_id": get_id_val(box_inst),
                    "target_id": get_id_val(duct_elem),
                    "fitting_id": get_id_val(fitting),
                    "box_conn_id": getattr(c_box, "Id", None),
                    "target_conn_id": getattr(best_end_conn, "Id", None),
                    "pre_box_snap": pre_box_snap,
                    "pre_target_snap": pre_duct_snap,
                    "chain_ids": [get_id_val(box_inst), get_id_val(fitting), get_id_val(duct_elem)],
                }
        except Exception:
            pass

    # Branch Takeoff connection from c_box to main duct centerline
    p_proj = crv.Project(p_box).XYZPoint
    span_ft = p_box.DistanceTo(p_proj)
    if span_ft < (50.0 / 304.8):
        raise ConnectionError("Khoảng cách từ cổng hộp gió đến trục ống gió quá ngắn (< 50 mm).")

    # Verify outward direction of c_box points generally toward p_proj
    dir_to_duct = (p_proj - p_box).Normalize()
    if z_box.DotProduct(dir_to_duct) < 0.5:
        raise ConnectionError("Cổng hộp gió không hướng về phía ống gió được chọn.")

    sys_type_id = duct_elem.get_Parameter(DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM).AsElementId()
    duct_type_id = duct_elem.GetTypeId()
    level_id = duct_elem.ReferenceLevel.Id

    stub = DB.Mechanical.Duct.Create(doc, sys_type_id, duct_type_id, level_id, p_box, p_proj)
    if stub is None:
        raise ConnectionError("Không thể tạo đoạn ống nhánh nối từ hộp gió đến ống chính.")

    # Match stub dimensions to c_box
    try:
        if c_box.Shape == DB.ConnectorProfileType.Round:
            p_dia = stub.get_Parameter(DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM)
            if p_dia and not p_dia.IsReadOnly:
                p_dia.Set(c_box.Radius * 2.0)
        elif c_box.Shape == DB.ConnectorProfileType.Rectangular:
            p_w = stub.get_Parameter(DB.BuiltInParameter.RBS_CURVE_WIDTH_PARAM)
            p_h = stub.get_Parameter(DB.BuiltInParameter.RBS_CURVE_HEIGHT_PARAM)
            if p_w and not p_w.IsReadOnly:
                p_w.Set(c_box.Width)
            if p_h and not p_h.IsReadOnly:
                p_h.Set(c_box.Height)
    except Exception:
        pass

    doc.Regenerate()
    c_stub_box = get_closest_connector(stub, p_box)
    c_stub_duct = get_closest_connector(stub, p_proj)
    if not c_stub_box or not c_stub_duct:
        raise ConnectionError("Không tìm thấy Connector trên đoạn ống nối hộp gió.")

    c_box.ConnectTo(c_stub_box)
    takeoff = doc.Create.NewTakeoffFitting(c_stub_duct, duct_elem)
    if takeoff is None:
        raise ConnectionError("Không thể tạo phụ kiện Takeoff kết nối hộp gió vào ống chính.")

    doc.Regenerate()
    if not (verify_elements_connected(box_inst, stub) and verify_elements_connected(stub, takeoff) and verify_elements_connected(takeoff, duct_elem)):
        raise ConnectionError("Chuỗi kết nối Hộp gió -> Ống nhánh -> Takeoff -> Ống chính chưa liên kết vật lý đầy đủ.")

    return {
        "mode": "TAKEOFF_BOX_DUCT",
        "box_id": get_id_val(box_inst),
        "target_id": get_id_val(duct_elem),
        "stub_id": get_id_val(stub),
        "fitting_id": get_id_val(takeoff),
        "box_conn_id": getattr(c_box, "Id", None),
        "target_conn_id": None,
        "pre_box_snap": pre_box_snap,
        "pre_target_snap": pre_duct_snap,
        "chain_ids": [get_id_val(box_inst), get_id_val(stub), get_id_val(takeoff), get_id_val(duct_elem)],
    }


def connect_box_to_terminal(doc, box_inst, terminal_inst, flex_type_id=None, chosen_box_conn_id=None):
    """
    Connect an open HVAC connector on an Air Box / Plenum to an Air Terminal.
    Uses a straight Duct/FlexDuct or direct connector alignment depending on distance and port shapes.
    Preserves all unrelated ports on box_inst and terminal_inst.
    """
    validate_editable_elements(box_inst, terminal_inst)
    open_term_conns = get_open_connectors(terminal_inst, domain=DB.Domain.DomainHvac)
    if not open_term_conns:
        raise ConnectionError("Miệng gió đã được kết nối hoặc không có cổng HVAC mở.")
    if len(open_term_conns) > 1:
        raise ConnectionError("Miệng gió có nhiều cổng mở; vui lòng kiểm tra lại Family miệng gió.")

    pre_box_snap = snapshot_connector_states(box_inst, domain=DB.Domain.DomainHvac)
    pre_term_snap = snapshot_connector_states(terminal_inst, domain=DB.Domain.DomainHvac)

    c_term = open_term_conns[0]
    p_term = c_term.Origin
    c_box = _select_box_open_connector(box_inst, p_term, chosen_box_conn_id=chosen_box_conn_id)
    p_box = c_box.Origin
    dist_ft = p_box.DistanceTo(p_term)

    if dist_ft < 1e-2:
        if c_box.CoordinateSystem.BasisZ.DotProduct(c_term.CoordinateSystem.BasisZ) > -0.95:
            raise ConnectionError("Hai cổng Hộp gió và Miệng gió trùng vị trí nhưng không ngược hướng đối diện nhau.")
        c_box.ConnectTo(c_term)
        doc.Regenerate()
        if not verify_elements_connected(box_inst, terminal_inst):
            raise ConnectionError("Không thể kết nối trực tiếp Hộp gió với Miệng gió.")
        return {
            "mode": "DIRECT_BOX_TERMINAL",
            "box_id": get_id_val(box_inst),
            "target_id": get_id_val(terminal_inst),
            "box_conn_id": getattr(c_box, "Id", None),
            "target_conn_id": getattr(c_term, "Id", None),
            "pre_box_snap": pre_box_snap,
            "pre_target_snap": pre_term_snap,
            "chain_ids": [get_id_val(box_inst), get_id_val(terminal_inst)],
        }

    if dist_ft < (100.0 / 304.8):
        raise ConnectionError("Khoảng cách giữa hộp gió và miệng gió quá ngắn (< 100 mm) để tạo ống nối.")

    # Use FlexDuct if flex_type_id is provided and ports are Round
    if flex_type_id is not None and c_term.Shape == DB.ConnectorProfileType.Round:
        if c_box.Shape == DB.ConnectorProfileType.Round and abs(c_box.Radius - c_term.Radius) > (2.0 / 304.8):
            raise ConnectionError("Đường kính cổng hộp gió và miệng gió không khớp nhau.")
        sys_types = DB.FilteredElementCollector(doc).OfClass(DB.Mechanical.MechanicalSystemType).ToElements()
        if not sys_types:
            raise ConnectionError("Dự án không có MechanicalSystemType.")
        sys_id = sys_types[0].Id
        levels = DB.FilteredElementCollector(doc).OfClass(DB.Level).ToElements()
        lvl_id = terminal_inst.LevelId if terminal_inst.LevelId != DB.ElementId.InvalidElementId else levels[0].Id

        pts = [p_box, p_term]
        t_start = (p_term - p_box).Normalize()
        t_end = (p_box - p_term).Normalize()
        flex = DB.Mechanical.FlexDuct.Create(doc, sys_id, flex_type_id, lvl_id, t_start, t_end, pts)
        if flex is None:
            raise ConnectionError("Không thể tạo ống mềm nối hộp gió và miệng gió.")
        p_dia = flex.get_Parameter(DB.BuiltInParameter.RBS_CURVE_DIAMETER_PARAM)
        if p_dia and not p_dia.IsReadOnly:
            p_dia.Set(c_term.Radius * 2.0)
        doc.Regenerate()
        c_f0 = get_closest_connector(flex, p_box)
        c_f1 = get_closest_connector(flex, p_term)
        c_box.ConnectTo(c_f0)
        c_term.ConnectTo(c_f1)
        doc.Regenerate()
        if not (verify_elements_connected(box_inst, flex) and verify_elements_connected(flex, terminal_inst)):
            raise ConnectionError("Ống mềm được tạo nhưng chưa kết nối vật lý hoàn chỉnh giữa Hộp gió và Miệng gió.")
        return {
            "mode": "FLEX_BOX_TERMINAL",
            "box_id": get_id_val(box_inst),
            "target_id": get_id_val(terminal_inst),
            "flex_id": get_id_val(flex),
            "box_conn_id": getattr(c_box, "Id", None),
            "target_conn_id": getattr(c_term, "Id", None),
            "pre_box_snap": pre_box_snap,
            "pre_target_snap": pre_term_snap,
            "chain_ids": [get_id_val(box_inst), get_id_val(flex), get_id_val(terminal_inst)],
        }

    raise ConnectionError("Không tìm thấy phương thức nối hợp lệ giữa hộp gió và miệng gió (cần cổng tròn + Flex Duct Type hoặc đồng tâm).")


def verify_box_connection(doc, res):
    """
    Post-Commit verification for ConnectAirBox: freshly re-fetches box, target, and intermediate
    elements after Commit, verifies every consecutive chain link via AllRefs and IsConnectedTo,
    and verifies all unrelated connectors on box and target are unchanged.
    """
    if not isinstance(res, dict):
        raise ConnectionError("Kết quả nối hộp gió không hợp lệ để hậu kiểm.")

    box_el = doc.GetElement(DB.ElementId(int(res["box_id"])))
    target_el = doc.GetElement(DB.ElementId(int(res["target_id"])))
    if box_el is None or target_el is None:
        raise ConnectionError("Hộp gió hoặc đối tượng đích không tồn tại sau khi Commit.")

    chain_ids = res.get("chain_ids") or [res["box_id"], res["target_id"]]
    chain_elems = [doc.GetElement(DB.ElementId(int(eid))) for eid in chain_ids]
    if any(el is None for el in chain_elems):
        raise ConnectionError("Một phần tử trung gian trong chuỗi nối hộp gió bị mất sau khi Commit.")

    for i in range(len(chain_elems) - 1):
        if not verify_elements_connected(chain_elems[i], chain_elems[i + 1]):
            raise ConnectionError(
                "Hậu kiểm sau Commit thất bại: Phần tử ID={} không kết nối vật lý với ID={}.".format(
                    chain_ids[i], chain_ids[i + 1]
                )
            )

    excl_box = [res["box_conn_id"]] if res.get("box_conn_id") is not None else []
    verify_unrelated_connectors_unchanged(box_el, res.get("pre_box_snap"), excluded_conn_ids=excl_box, domain=DB.Domain.DomainHvac)

    if res.get("target_conn_id") is not None:
        verify_unrelated_connectors_unchanged(target_el, res.get("pre_target_snap"), excluded_conn_ids=[res["target_conn_id"]], domain=DB.Domain.DomainHvac)
    elif res.get("mode") == "TAKEOFF_BOX_DUCT":
        verify_unrelated_connectors_unchanged(target_el, res.get("pre_target_snap"), excluded_conn_ids=(), domain=DB.Domain.DomainHvac)
    return True
