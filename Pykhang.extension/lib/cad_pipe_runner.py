# -*- coding: utf-8 -*-
"""Runner & WPF UI for 'Vẽ ống nước từ CAD' (PipeFromCad).

Scans CAD Link/ImportInstance geometry, welds collinear chains per layer,
creates Revit Pipes, and auto-connects Elbows, Tees, Crosses, and Unions.
"""
from __future__ import division

import os

from pyrevit import revit, DB, UI, forms
from Autodesk.Revit.DB.Plumbing import Pipe, PipeType, PipingSystemType, PlumbingUtils
from Autodesk.Revit.Exceptions import OperationCanceledException

import branch_runner
import conn_utils
import mep_setting_access
import mep_tools_core
import pk_styles
import settings_manager
from unit_converter import feet_to_mm, mm_to_feet
import cad_auto_route_core as core
import cad_pipe_preview
import cad_scanner_revit as scanner


SETTINGS_KEY = "pipe_from_cad"
SYS_DEFAULT = u"(Mặc định)"
WYE_MIN_OFFSET_MM = 150.0  # shorter branches get a plain tee
ELEV_REFS = (
    ("center", u"Tâm ống"),
    ("bottom", u"Đáy ống (ống lớn nhất)"),
    ("top", u"Đỉnh ống (ống lớn nhất)"),
)


def check_pipe_type_routing(doc, pipe_type):
    """Return missing RoutingPreference rule group labels for a PipeType."""
    if pipe_type is None:
        return []
    missing = []
    try:
        rpm = pipe_type.RoutingPreferenceManager
        if rpm is None:
            return []
        checks = (
            (DB.RoutingPreferenceRuleGroupType.Elbows, u"Co (Elbow)"),
            (DB.RoutingPreferenceRuleGroupType.Junctions, u"Tê (Tee)"),
            (DB.RoutingPreferenceRuleGroupType.Crosses, u"Chữ thập (Cross)"),
            (DB.RoutingPreferenceRuleGroupType.Transitions, u"Côn thu (Transition)"),
        )
        for grp, label in checks:
            cnt = rpm.GetNumberOfRules(grp)
            has_part = False
            for i in range(cnt):
                rule = rpm.GetRule(grp, i)
                if rule and rule.MEPPartId != DB.ElementId.InvalidElementId and doc.GetElement(rule.MEPPartId) is not None:
                    has_part = True
                    break
            if not has_part:
                missing.append(label)
    except Exception:
        pass
    return missing


class CadLayerRow(object):
    """DataGrid row view-model for a CAD layer in PipeFromCadWindow."""
    def __init__(self, layer_name, count, total_mm, is_selected=False, custom_dia="", custom_elev="",
                 system_name=SYS_DEFAULT, has_saved_dia=False):
        self.IsSelected = bool(is_selected)
        self.LayerName = layer_name
        self.SegmentCount = int(count)
        self.TotalLengthM = "{:.2f}".format(total_mm / 1000.0)
        # Auto-suggest diameter if layer name has DN/Ø (unless the user explicitly saved a blank cell).
        guessed_dia = core.parse_pipe_size_text(layer_name)
        self.CustomDiaMm = str(int(guessed_dia)) if (not has_saved_dia and not custom_dia and guessed_dia) else str(custom_dia or "")
        self.CustomElevMm = str(custom_elev or "")
        self.SystemName = system_name or SYS_DEFAULT


def _elem_name(elem):
    try:
        return DB.Element.Name.__get__(elem)
    except Exception:
        pass
    try:
        p = elem.get_Parameter(DB.BuiltInParameter.ALL_MODEL_TYPE_NAME)
        if p and p.AsString():
            return p.AsString()
    except Exception:
        pass
    return "ID {}".format(conn_utils.get_id_val(elem.Id))


def collect_pipe_types(doc):
    items = [(_elem_name(pt), pt) for pt in DB.FilteredElementCollector(doc).OfClass(PipeType)]
    items.sort(key=lambda pair: mep_tools_core.strip_vi_accents(pair[0]))
    return items


def collect_piping_system_types(doc):
    items = [(_elem_name(st), st) for st in DB.FilteredElementCollector(doc).OfClass(PipingSystemType)]
    items.sort(key=lambda pair: mep_tools_core.strip_vi_accents(pair[0]))
    return items


def collect_levels(doc):
    levels = list(DB.FilteredElementCollector(doc).OfClass(DB.Level))
    levels.sort(key=lambda lv: lv.Elevation)
    return [(_elem_name(lv), lv) for lv in levels]


def get_nominal_sizes_for_pipe_type(doc, pipe_type):
    """Extract nominal pipe diameters (mm) from RoutingPreferenceManager Segments rules, with standard fallback."""
    sizes = set()
    if pipe_type is not None:
        try:
            rpm = pipe_type.RoutingPreferenceManager
            if rpm is not None:
                cnt = rpm.GetNumberOfRules(DB.RoutingPreferenceRuleGroupType.Segments)
                for i in range(cnt):
                    rule = rpm.GetRule(DB.RoutingPreferenceRuleGroupType.Segments, i)
                    seg = doc.GetElement(rule.MEPPartId) if rule else None
                    if isinstance(seg, DB.Segment):
                        for sz in seg.GetSizes():
                            d_mm = round(feet_to_mm(sz.NominalDiameter), 1)
                            if d_mm > 0.0:
                                sizes.add(d_mm)
        except Exception:
            pass
    if not sizes:
        sizes.update(core.DEFAULT_PIPE_SIZES_MM)
    return sorted(sizes)


def _parse_float(raw, fallback):
    try:
        txt = str(raw or "").replace(",", ".").strip()
        if txt:
            return float(txt)
    except Exception:
        pass
    return None if fallback is None else float(fallback)


def get_outer_diameters_for_pipe_type(doc, pipe_type):
    """{nominal_mm: outer_mm} from the pipe type's routing-preference segments."""
    out = {}
    try:
        rpm = pipe_type.RoutingPreferenceManager
        cnt = rpm.GetNumberOfRules(DB.RoutingPreferenceRuleGroupType.Segments)
        for i in range(cnt):
            rule = rpm.GetRule(DB.RoutingPreferenceRuleGroupType.Segments, i)
            seg = doc.GetElement(rule.MEPPartId) if rule else None
            if isinstance(seg, DB.Segment):
                for sz in seg.GetSizes():
                    out.setdefault(round(feet_to_mm(sz.NominalDiameter), 1), feet_to_mm(sz.OuterDiameter))
    except Exception:
        pass
    return out


def _existing_pipe_lines(doc):
    lines = []
    for p in DB.FilteredElementCollector(doc).OfClass(Pipe):
        crv = getattr(p.Location, "Curve", None)
        if crv is not None:
            lines.append((_xyz_tuple(crv.GetEndPoint(0)), _xyz_tuple(crv.GetEndPoint(1))))
    return lines


def _xyz_tuple(p):
    return (float(p.X), float(p.Y), float(p.Z))


def fitting_boxes_of(doc, category):
    """Model bounding boxes of existing fittings, for the duplicate guard."""
    boxes = []
    col = DB.FilteredElementCollector(doc).OfCategory(category).WhereElementIsNotElementType()
    for f in col:
        bb = f.get_BoundingBox(None)
        if bb is not None:
            boxes.append((_xyz_tuple(bb.Min), _xyz_tuple(bb.Max)))
    return boxes


def _flatten_chains(chains, cfg):
    """One dict per straight pipe: 2D ends, diameter, elevation, elev_ref, system, layer."""
    overrides = cfg.get("layer_overrides") or {}
    sys_by_layer = cfg.get("system_by_layer") or {}
    ch_overrides = cfg.get("chain_overrides") or {}
    default_ref = cfg.get("elev_ref") or "center"
    segs = []
    for ci, ch in enumerate(chains or ()):
        cov = ch_overrides.get(ci) or {}
        if cov.get("skip"):
            continue
        pts = ch.get("points") or ()
        layer = ch.get("layer") or "0"
        ov = overrides.get(layer) or {}
        if cov.get("dia_mm") is not None:
            dia_mm = cov["dia_mm"]
        else:
            dia_mm, _ = core.resolve_chain_size(ch, layer_overrides=overrides, default_dia_mm=cfg["default_dia_mm"])
        if cov.get("elev_mm") is not None:
            elev_mm = cov["elev_mm"]
            elev_ref = default_ref
        elif ch.get("ceiling_elev_mm") is not None:
            elev_mm = ch["ceiling_elev_mm"]
            elev_ref = ch.get("ceiling_elev_ref") or "top"
        elif ch.get("text_elev_mm") is not None:
            elev_mm = ch["text_elev_mm"]
            elev_ref = ch.get("text_elev_ref") or default_ref
        elif ov.get("elev_mm") is not None:
            elev_mm = ov["elev_mm"]
            elev_ref = default_ref
        else:
            elev_mm = cfg["default_elev_mm"]
            elev_ref = default_ref
        sys_elem_id = sys_by_layer.get(layer) or cfg["system_type_id"]
        sys_val = conn_utils.get_id_val(sys_elem_id)
        for i in range(len(pts) - 1):
            if feet_to_mm(core.dist_2d(pts[i], pts[i + 1])) < 5.0:
                continue
            segs.append({
                "a": pts[i], "b": pts[i + 1], "layer": layer, "chain": ci, "dia_mm": max(float(dia_mm), 6.0),
                "elev_mm": float(elev_mm), "elev_ref": elev_ref, "sys_elem_id": sys_elem_id, "sys_id": sys_val,
            })
    return segs


def _segment_heights(segs, cfg, base_z_ft, outer_of):
    """Centre z (feet) of both ends of every segment: flat per system/elevation/ref, or sloped."""
    default_ref = cfg.get("elev_ref") or "center"
    slope = float(cfg.get("slope") or 0.0)
    if slope > 0.0:
        res = core.compute_slope_rises(segs, slope, cfg.get("outlet_pt"), knit_mm=cfg["knit_mm"])
        comp_z = []
        for o in res["outlets"]:
            s = segs[o["seg"]]
            ref = s.get("elev_ref") or default_ref
            comp_z.append(base_z_ft + mm_to_feet(s["elev_mm"] + core.center_offset_mm(ref, outer_of(s["dia_mm"]))))
        heights = [(comp_z[c] + ra, comp_z[c] + rb) for c, (ra, rb) in zip(res["comp"], res["rises"])]
        return heights, res["outlets"]
    # Flat: on 'bottom'/'top', the largest pipe of the same system, elevation & ref sets the shared centreline.
    biggest = {}
    for s in segs:
        key = (s["sys_id"], s["elev_mm"], s.get("elev_ref") or default_ref)
        biggest[key] = max(biggest.get(key, 0.0), outer_of(s["dia_mm"]))
    heights = []
    for s in segs:
        ref = s.get("elev_ref") or default_ref
        key = (s["sys_id"], s["elev_mm"], ref)
        z = base_z_ft + mm_to_feet(s["elev_mm"] + core.center_offset_mm(ref, biggest[key]))
        heights.append((z, z))
    return heights, []


def _main_piece_at(doc, main_pipe, pt2d, z_ft, tol_mm=30.0, margin_mm=30.0, dz_mm=100.0, sys_id=None):
    """Main pipe piece that now runs under pt2d (plan view), with the point on its axis."""
    crv = main_pipe.Location.Curve
    d0 = crv.GetEndPoint(1) - crv.GetEndPoint(0)
    recs = []
    for p in DB.FilteredElementCollector(doc).OfClass(Pipe):
        c = getattr(p.Location, "Curve", None)
        if c is None:
            continue
        sid = None
        if sys_id is not None:
            sp = p.get_Parameter(DB.BuiltInParameter.RBS_PIPING_SYSTEM_TYPE_PARAM)
            sid = conn_utils.get_id_val(sp.AsElementId()) if sp else None
        recs.append({
            "pipe": p, "sys_id": sid,
            "a": _xyz_tuple(c.GetEndPoint(0)), "b": _xyz_tuple(c.GetEndPoint(1)),
        })
    rec, on = core.find_pipe_piece_at_2d(
        recs, (d0.X, d0.Y), pt2d, z_ft, tol_mm=tol_mm, margin_mm=margin_mm, dz_mm=dz_mm, sys_id=sys_id
    )
    if rec is not None and on is not None:
        return rec["pipe"], DB.XYZ(*on)
    return main_pipe, None


def _tee_fallback(doc, main_pipe, branch_pipe, pt2d, branch_end_xyz, sys_id=None):
    """Plain tee where a wye did not fit: break the main at the branch and add a tee."""
    piece, proj = _main_piece_at(doc, main_pipe, pt2d, branch_end_xyz.Z, sys_id=sys_id)
    if proj is None:
        raise Exception("main not found under branch")
    new_id = PlumbingUtils.BreakCurve(doc, piece.Id, proj)
    doc.Regenerate()
    other = doc.GetElement(new_id)
    c1 = conn_utils.find_nearest_connector(piece, proj, open_only=True)
    c2 = conn_utils.find_nearest_connector(other, proj, open_only=True)
    cb = conn_utils.find_nearest_connector(branch_pipe, branch_end_xyz, open_only=True)
    if c1 is None or c2 is None or cb is None:
        raise Exception("missing connector")
    if doc.Create.NewTeeFitting(c1, c2, cb) is None:
        raise Exception("tee failed")


class _PipeCadFailures(DB.IFailuresPreprocessor):
    """Delete Revit warnings; resolve errors per element (detach, else delete) instead of losing the run.

    Only an error Revit offers no detach/delete resolution for rolls the whole run back.
    """
    MAX_PASSES = 5

    def __init__(self):
        self.warning_count = 0
        self.resolved_count = 0
        self.errors = []
        self._passes = 0

    def PreprocessFailures(self, accessor):
        has_error = False
        resolved = False
        for failure in accessor.GetFailureMessages():
            if failure.GetSeverity() == DB.FailureSeverity.Warning:
                self.warning_count += 1
                accessor.DeleteWarning(failure)
                continue
            msg = u"{}".format(failure.GetDescriptionText() or "").strip()
            if msg and msg not in self.errors:
                self.errors.append(msg)
            fixed = False
            if self._passes < self.MAX_PASSES:
                for res_type in (DB.FailureResolutionType.DetachElements, DB.FailureResolutionType.DeleteElements):
                    try:
                        if failure.HasResolutionOfType(res_type):
                            failure.SetCurrentResolutionType(res_type)
                            accessor.ResolveFailure(failure)
                            fixed = True
                            break
                    except Exception:
                        pass
            if fixed:
                resolved = True
                self.resolved_count += 1
            else:
                has_error = True
        if has_error:
            return DB.FailureProcessingResult.ProceedWithRollBack
        if resolved:
            self._passes += 1
            return DB.FailureProcessingResult.ProceedWithCommit
        return DB.FailureProcessingResult.Continue


def _add_reason(bucket, text):
    msg = u"{}".format(text or u"lỗi không rõ").strip()
    if len(msg) > 90:
        msg = msg[:87] + u"..."
    bucket[msg] = bucket.get(msg, 0) + 1


def _axis_point_on_pipe(pipe, pt):
    crv = pipe.Location.Curve
    p0 = crv.GetEndPoint(0)
    u = (crv.GetEndPoint(1) - p0).Normalize()
    return p0 + u.Multiply((pt - p0).DotProduct(u))


def _connect_knot(doc, knot, kind, ordered, stats, knot_fail_reasons):
    """Connect one pipe knot inside per-attempt SubTransactions."""
    sys_vals = set(ep.get("sys_id_val") for ep in knot)
    if len(sys_vals) > 1:
        _add_reason(knot_fail_reasons, u"khác hệ thống")
        return False
    if not kind or not ordered:
        _add_reason(knot_fail_reasons, u">4 ống tại 1 nút" if len(knot) > 4 else u"góc ống không hợp lệ")
        return False

    if kind == "union":
        if abs(ordered[0]["dia_mm"] - ordered[1]["dia_mm"]) > 0.5:
            attempts = [(0, 1)]
        else:
            attempts = [(0, 1)]
    elif kind == "elbow":
        attempts = [(0, 1)]
    elif kind == "tee":
        attempts = [(0, 1, 2), (1, 0, 2)]
    elif kind == "cross":
        attempts = [(0, 1, 2, 3), (0, 1, 3, 2)]
    else:
        return False

    last_err = u"không nối được phụ kiện"
    for perm in attempts:
        st = DB.SubTransaction(doc)
        st.Start()
        try:
            eps = [ordered[idx] for idx in perm]
            cs = [conn_utils.find_nearest_connector(ep["pipe"], ep["xyz"], open_only=True) for ep in eps]
            if any(c is None for c in cs):
                raise Exception(u"thiếu cổng hở")
            if kind == "union":
                if abs(eps[0]["dia_mm"] - eps[1]["dia_mm"]) > 0.5:
                    if doc.Create.NewTransitionFitting(cs[0], cs[1]) is None:
                        raise Exception(u"tạo côn thu thất bại")
                    stats["reducers"] += 1
                else:
                    if cs[0].Origin.DistanceTo(cs[1].Origin) > mm_to_feet(0.2):
                        mid = (cs[0].Origin + cs[1].Origin) * 0.5
                        for ep in eps:
                            conn_utils.extend_pipe(ep["pipe"], _axis_point_on_pipe(ep["pipe"], mid))
                        cs = [conn_utils.find_nearest_connector(ep["pipe"], mid, open_only=True) for ep in eps]
                        if any(c is None for c in cs):
                            raise Exception(u"thiếu cổng hở sau kéo")
                    cs[0].ConnectTo(cs[1])
                    if not cs[0].IsConnectedTo(cs[1]):
                        raise Exception(u"nối thẳng thất bại")
                    stats["joins"] += 1
            elif kind == "elbow":
                if doc.Create.NewElbowFitting(cs[0], cs[1]) is None:
                    raise Exception(u"tạo co thất bại")
                stats["elbows"] += 1
            elif kind == "tee":
                if doc.Create.NewTeeFitting(cs[0], cs[1], cs[2]) is None:
                    raise Exception(u"tạo tê thất bại")
                stats["tees"] += 1
            elif kind == "cross":
                if doc.Create.NewCrossFitting(cs[0], cs[1], cs[2], cs[3]) is None:
                    raise Exception(u"tạo chữ thập thất bại")
                stats["crosses"] += 1
            st.Commit()
            return True
        except Exception as ex:
            last_err = u"{}".format(ex)
            if st.HasStarted():
                st.RollBack()
    _add_reason(knot_fail_reasons, last_err)
    return False


def _find_clean_3d_view(doc):
    views = [v for v in DB.FilteredElementCollector(doc).OfClass(DB.View3D) if not v.IsTemplate]
    views.sort(key=lambda v: (0 if _elem_name(v) == "{3D}" else 1, _elem_name(v)))
    return views[0] if views else None


def sample_ceiling_elevations(doc, chains, level, clear_mm=100.0, fallback_ceiling_z_ft=None, knit_mm=5.0):
    """Raycast upward from each chain midpoint to OST_Ceilings (host + links), then unify per network."""
    if level is None or not chains:
        return 0, 0
    base_z = level.Elevation
    start_z = base_z + mm_to_feet(300.0)
    if fallback_ceiling_z_ft is not None:
        start_z = min(start_z, fallback_ceiling_z_ft - mm_to_feet(300.0))
    max_prox = (fallback_ceiling_z_ft + mm_to_feet(1500.0) if fallback_ceiling_z_ft is not None
                else base_z + mm_to_feet(6000.0)) - start_z

    intersector = None
    view3d = _find_clean_3d_view(doc)
    if view3d is not None:
        try:
            intersector = DB.ReferenceIntersector(
                DB.ElementCategoryFilter(DB.BuiltInCategory.OST_Ceilings),
                DB.FindReferenceTarget.Face, view3d
            )
            intersector.FindReferencesInRevitLinks = True
        except Exception:
            intersector = None

    for ch in chains:
        if ch.get("text_elev_mm") is not None:
            continue
        pts = ch.get("points") or ()
        if len(pts) < 2:
            continue
        mid = pts[len(pts) // 2]
        if len(pts) == 2:
            mid = (0.5 * (pts[0][0] + pts[1][0]), 0.5 * (pts[0][1] + pts[1][1]))
        hit_z = None
        if intersector is not None:
            try:
                rwc = intersector.FindNearest(DB.XYZ(mid[0], mid[1], start_z), DB.XYZ.BasisZ)
                if rwc is not None and rwc.Proximity <= max_prox:
                    hit_z = start_z + rwc.Proximity
            except Exception:
                hit_z = None
        if hit_z is None and fallback_ceiling_z_ft is not None:
            hit_z = fallback_ceiling_z_ft
        if hit_z is not None:
            ch["ceiling_elev_mm"] = round(feet_to_mm(hit_z - base_z) - float(clear_mm), 1)
            ch["ceiling_elev_ref"] = "top"
            ch["elev_src"] = "ceiling"
            ch["ceiling_missing"] = False
    return core.unify_network_ceiling_elevations(chains, knit_mm=knit_mm)


class _CeilingSelectionFilter(UI.Selection.ISelectionFilter):
    def __init__(self, doc):
        self.doc = doc

    def AllowElement(self, elem):
        return isinstance(elem, (DB.Ceiling, DB.RevitLinkInstance))

    def AllowReference(self, ref, pt):
        elem = self.doc.GetElement(ref.ElementId)
        if isinstance(elem, DB.Ceiling):
            return True
        if isinstance(elem, DB.RevitLinkInstance) and ref.LinkedElementId != DB.ElementId.InvalidElementId:
            ldoc = elem.GetLinkDocument()
            return bool(ldoc and isinstance(ldoc.GetElement(ref.LinkedElementId), DB.Ceiling))
        return False


def _pick_ceiling(uidoc):
    """Pick a host or linked Ceiling; returns (z_ft, label) or (None, None) on cancel."""
    doc = uidoc.Document
    flt = _CeilingSelectionFilter(doc)
    try:
        ref = uidoc.Selection.PickObject(
            UI.Selection.ObjectType.LinkedElement, flt,
            u"Chọn trần (trong file hiện tại hoặc file Link) để lấy cao độ (ESC để hủy):",
        )
    except OperationCanceledException:
        return None, None
    except Exception:
        try:
            ref = uidoc.Selection.PickObject(
                UI.Selection.ObjectType.Element, flt,
                u"Chọn trần trong mô hình để lấy cao độ (ESC để hủy):",
            )
        except OperationCanceledException:
            return None, None
    elem = doc.GetElement(ref.ElementId)
    ceiling = None
    tf = DB.Transform.Identity
    link_name = ""
    if isinstance(elem, DB.RevitLinkInstance) and ref.LinkedElementId != DB.ElementId.InvalidElementId:
        ldoc = elem.GetLinkDocument()
        ceiling = ldoc.GetElement(ref.LinkedElementId) if ldoc else None
        tf = elem.GetTotalTransform()
        link_name = _elem_name(elem)
    elif isinstance(elem, DB.Ceiling):
        ceiling = elem
    if ceiling is None:
        return None, None
    bb = ceiling.get_BoundingBox(None)
    if bb is None:
        return None, None
    z_ft = tf.OfPoint(bb.Min).Z
    cname = _elem_name(ceiling.Document.GetElement(ceiling.GetTypeId()) or ceiling)
    label = u"{}{}".format(cname, u" (" + link_name + u")" if link_name else u"")
    return z_ft, label


def _collect_existing_pipes_for_systems(doc, allowed_sys_ids, exclude_ids, min_z_ft, max_z_ft):
    """Collect existing Revit Pipes in Z band whose RBS_PIPING_SYSTEM_TYPE_PARAM is in allowed_sys_ids."""
    out = []
    by_id = {}
    for p in DB.FilteredElementCollector(doc).OfClass(Pipe):
        pid = conn_utils.get_id_val(p.Id)
        if pid in exclude_ids:
            continue
        sp = p.get_Parameter(DB.BuiltInParameter.RBS_PIPING_SYSTEM_TYPE_PARAM)
        sid = conn_utils.get_id_val(sp.AsElementId()) if sp else None
        if sid not in allowed_sys_ids:
            continue
        crv = getattr(p.Location, "Curve", None)
        if crv is None:
            continue
        p0, p1 = crv.GetEndPoint(0), crv.GetEndPoint(1)
        mid_z = 0.5 * (p0.Z + p1.Z)
        if mid_z < min_z_ft or mid_z > max_z_ft:
            continue
        open_ends = []
        try:
            for c in p.ConnectorManager.Connectors:
                if c.ConnectorType == DB.ConnectorType.End and not c.IsConnected:
                    open_ends.append(_xyz_tuple(c.Origin))
        except Exception:
            pass
        od_ft = 0.0
        try:
            od_p = p.get_Parameter(DB.BuiltInParameter.RBS_PIPE_OUTER_DIAMETER)
            od_ft = od_p.AsDouble() if od_p else p.Diameter
        except Exception:
            od_ft = getattr(p, "Diameter", 0.0) or 0.0
        rec = {
            "id": pid, "pipe": p, "sys_id": sid,
            "a": _xyz_tuple(p0), "b": _xyz_tuple(p1),
            "dia_mm": feet_to_mm(od_ft), "open_ends": open_ends,
        }
        out.append(rec)
        by_id[pid] = p
    return out, by_id


def _connect_to_existing_pipes(doc, created_pipes, pipe_sys_vals, level_z_ft, cfg, stats):
    """Safely connect open ends of new pipes to existing Revit pipes of the EXACT SAME System Type."""
    if not created_pipes:
        return
    new_open_ends = []
    created_by_idx = {}
    exclude_ids = set()
    min_z = level_z_ft - mm_to_feet(1000.0)
    max_z = level_z_ft + mm_to_feet(10000.0)
    for idx, p in enumerate(created_pipes):
        if not getattr(p, "IsValidObject", True):
            continue
        exclude_ids.add(conn_utils.get_id_val(p.Id))
        created_by_idx[idx] = p
        crv = getattr(p.Location, "Curve", None)
        if crv is None:
            continue
        p0, p1 = crv.GetEndPoint(0), crv.GetEndPoint(1)
        min_z = min(min_z, p0.Z, p1.Z)
        max_z = max(max_z, p0.Z, p1.Z)
        u = (p1 - p0).Normalize()
        dia_mm = feet_to_mm(getattr(p, "Diameter", 0.0) or 0.0)
        try:
            for c in p.ConnectorManager.Connectors:
                if c.ConnectorType == DB.ConnectorType.End and not c.IsConnected:
                    sign = -1.0 if c.Origin.DistanceTo(p0) <= c.Origin.DistanceTo(p1) else 1.0
                    new_open_ends.append({
                        "pipe_idx": idx, "sys_id": pipe_sys_vals[idx],
                        "pt": _xyz_tuple(c.Origin),
                        "out_dir": (sign * u.X, sign * u.Y, sign * u.Z),
                        "dia_mm": dia_mm,
                    })
        except Exception:
            pass
    if not new_open_ends:
        return

    allowed_sys = set(s for s in pipe_sys_vals if s is not None)
    ex_recs, ex_by_id = _collect_existing_pipes_for_systems(
        doc, allowed_sys, exclude_ids, min_z - mm_to_feet(500.0), max_z + mm_to_feet(500.0)
    )
    if not ex_recs:
        return

    plan = core.plan_existing_pipe_connections(new_open_ends, ex_recs)
    ex_connected = 0
    ex_broken = []
    ex_fail = 0
    ex_reasons = {}

    for item in plan["end_to_end"]:
        np = created_by_idx.get(item["new_pipe_idx"])
        ep = ex_by_id.get(item["existing_id"])
        if not (np and ep and np.IsValidObject and ep.IsValidObject):
            continue
        st = DB.SubTransaction(doc)
        st.Start()
        try:
            c1 = conn_utils.find_nearest_connector(np, DB.XYZ(*item["new_pt"]), open_only=True)
            c2 = conn_utils.find_nearest_connector(ep, DB.XYZ(*item["existing_pt"]), open_only=True)
            if c1 is None or c2 is None:
                raise Exception("missing open connector")
            d1 = c1.CoordinateSystem.BasisZ
            d2 = c2.CoordinateSystem.BasisZ
            if abs(d1.CrossProduct(d2).GetLength()) >= 0.05:
                doc.Create.NewElbowFitting(c1, c2)
            elif abs(c1.Radius - c2.Radius) <= mm_to_feet(1.0) and c1.Origin.DistanceTo(c2.Origin) < mm_to_feet(2.0):
                try:
                    doc.Create.NewUnionFitting(c1, c2)
                except Exception:
                    c1.ConnectTo(c2)
            else:
                doc.Create.NewTransitionFitting(c1, c2)
            doc.Regenerate()
            st.Commit()
            ex_connected += 1
        except Exception as ex:
            if st.HasStarted():
                st.RollBack()
            ex_fail += 1
            _add_reason(ex_reasons, ex)

    for grp in plan["body_branches"]:
        ep = ex_by_id.get(grp["existing_id"])
        if not (ep and ep.IsValidObject):
            continue
        proj = DB.XYZ(*grp["proj"])
        st = DB.SubTransaction(doc)
        st.Start()
        try:
            piece, cut_xyz = _main_piece_at(doc, ep, (proj.X, proj.Y), proj.Z, sys_id=grp["sys_id"])
            if cut_xyz is None:
                raise Exception("existing pipe piece not found under branch")
            new_id = PlumbingUtils.BreakCurve(doc, piece.Id, cut_xyz)
            doc.Regenerate()
            ep2 = doc.GetElement(new_id)
            c1 = conn_utils.find_nearest_connector(piece, cut_xyz, open_only=True)
            c2 = conn_utils.find_nearest_connector(ep2, cut_xyz, open_only=True)
            if c1 is None or c2 is None:
                raise Exception("missing broken pipe connector")
            if grp["kind"] == "tee":
                br = created_by_idx.get(grp["branches"][0]["new_pipe_idx"])
                cb = conn_utils.find_nearest_connector(br, DB.XYZ(*grp["branches"][0]["new_pt"]), open_only=True)
                if cb is None:
                    raise Exception("missing branch connector")
                doc.Create.NewTeeFitting(c1, c2, cb)
            else:
                b0 = created_by_idx.get(grp["branches"][0]["new_pipe_idx"])
                b1 = created_by_idx.get(grp["branches"][1]["new_pipe_idx"])
                cb0 = conn_utils.find_nearest_connector(b0, DB.XYZ(*grp["branches"][0]["new_pt"]), open_only=True)
                cb1 = conn_utils.find_nearest_connector(b1, DB.XYZ(*grp["branches"][1]["new_pt"]), open_only=True)
                if cb0 is None or cb1 is None:
                    raise Exception("missing cross branch connector")
                doc.Create.NewCrossFitting(c1, c2, cb0, cb1)
            doc.Regenerate()
            st.Commit()
            ex_connected += len(grp["branches"])
            ex_broken.append(grp["existing_id"])
        except Exception as ex:
            if st.HasStarted():
                st.RollBack()
            ex_fail += len(grp["branches"])
            _add_reason(ex_reasons, ex)

    stats["existing_connected"] = ex_connected
    stats["existing_broken_ids"] = ex_broken
    stats["existing_fail"] = ex_fail
    stats["existing_fail_reasons"] = ex_reasons


def build_pipes_and_fittings(doc, chains, cfg):
    """Create Revit Pipes for `chains` and auto-insert Elbows, Tees, Crosses, reducers, wyes.

    Runs inside caller's TransactionGroup/Transaction.
    `cfg`: {
      'pipe_type_id', 'system_type_id': ElementId, 'level': Level,
      'default_dia_mm', 'default_elev_mm', 'knit_mm': float,
      'layer_overrides': {layer: {'dia_mm': float|None, 'elev_mm': float|None}},
      'system_by_layer': {layer: ElementId}, 'elev_ref': 'center'|'bottom',
      'slope': fraction (0 = flat), 'outlet_pt': (x, y)|None, 'wye': bool,
    }
    Chains may carry 'text_dia_mm' (from DN labels), which wins over the layer size.
    Returns stats dict.
    """
    level = cfg["level"]
    pipe_type_id = cfg["pipe_type_id"]
    knit_mm = cfg["knit_mm"]
    outer_map = get_outer_diameters_for_pipe_type(doc, doc.GetElement(pipe_type_id))

    def outer_of(dia_mm):
        return outer_map.get(round(dia_mm, 1)) or dia_mm

    segs = _flatten_chains(chains, cfg)
    heights, outlets = _segment_heights(segs, cfg, level.Elevation, outer_of)
    existing = _existing_pipe_lines(doc)
    fitting_boxes = fitting_boxes_of(doc, DB.BuiltInCategory.OST_PipeFitting)

    created_pipes = []
    pipe_segs = []
    pipe_sys = []
    endpoints = []
    total_mm = 0.0
    routes = set()
    pipe_fail = 0
    pipe_fail_reasons = {}
    duplicates = 0
    table_sizes = [float(n) for n in (cfg.get("nominal_sizes") or ()) if n]

    for si, s in enumerate(segs):
        za, zb = heights[si]
        p1 = DB.XYZ(s["a"][0], s["a"][1], za)
        p2 = DB.XYZ(s["b"][0], s["b"][1], zb)
        t1, t2 = _xyz_tuple(p1), _xyz_tuple(p2)
        if core.is_duplicate_segment(t1, t2, existing, boxes=fitting_boxes):
            duplicates += 1
            continue
        pipe = None
        try:
            pipe = Pipe.Create(doc, s["sys_elem_id"], pipe_type_id, level.Id, p1, p2)
            conn_utils.set_diameter(pipe, mm_to_feet(s["dia_mm"]))
            got_mm = feet_to_mm(conn_utils.get_diameter(pipe))
            # Sizes outside the PipeType table snap to the nearest size and are already warned
            # about (bad_sizes); a size that is in the table must stick.
            in_table = any(abs(s["dia_mm"] - n) <= 0.5 for n in table_sizes)
            if in_table and abs(got_mm - s["dia_mm"]) > 0.5:
                raise Exception(u"không gán được Ø{:g} (Revit giữ Ø{:g})".format(s["dia_mm"], got_mm))
        except Exception as ex:
            if pipe is not None:
                try:
                    doc.Delete(pipe.Id)
                except Exception:
                    pass
            pipe_fail += 1
            _add_reason(pipe_fail_reasons, ex)
            continue
        existing.append((t1, t2))
        p_idx = len(created_pipes)
        created_pipes.append(pipe)
        pipe_segs.append({"a": s["a"], "b": s["b"], "za": za, "zb": zb, "layer": s["layer"], "sys_id": s["sys_id"]})
        pipe_sys.append(s["sys_elem_id"])
        total_mm += feet_to_mm(p1.DistanceTo(p2))
        routes.add(s["chain"])
        u = (p2 - p1).Normalize()
        sys_val = s["sys_id"]
        for xyz, sign in ((p1, -1.0), (p2, 1.0)):
            endpoints.append({
                "pipe_idx": p_idx, "pipe": pipe, "layer": s["layer"],
                "sys_id": sys_val, "sys_id_val": sys_val, "group_key": sys_val,
                "pt": _xyz_tuple(xyz), "xyz": xyz,
                "out_dir": (sign * u.X, sign * u.Y, sign * u.Z), "dia_mm": s["dia_mm"],
            })

    doc.Regenerate()

    stats = {"elbows": 0, "tees": 0, "crosses": 0, "joins": 0, "reducers": 0, "wyes": 0}
    failed_knots = 0
    failed_pipe_ids = []
    knot_fail_reasons = {}

    def _mark_failed(pipes):
        for p in pipes:
            if p.Id not in failed_pipe_ids:
                failed_pipe_ids.append(p.Id)

    for knot in core.cluster_pipe_knots(endpoints, knit_mm=knit_mm):
        kind, ordered = core.classify_pipe_knot(knot)
        if not _connect_knot(doc, knot, kind, ordered, stats, knot_fail_reasons):
            failed_knots += 1
            _mark_failed([ep["pipe"] for ep in knot])

    # Drainage: a branch ending on a main's body gets a wye 45° (plain tee if it does not fit).
    if cfg.get("wye") and pipe_segs:
        doc.Regenerate()
        attachments = core.find_branch_attachments(pipe_segs, tol_mm=knit_mm)
        wye_sym = branch_runner.get_wye_symbol(doc, created_pipes[attachments[0][2]]) if attachments else None
        for bi, end, mi, pt in attachments:
            br, mn_orig = created_pipes[bi], created_pipes[mi]
            if not (getattr(br, "IsValidObject", True) and getattr(mn_orig, "IsValidObject", True)):
                continue
            end_xyz = DB.XYZ(pt[0], pt[1], pipe_segs[bi]["zb" if end else "za"])
            st = DB.SubTransaction(doc)
            st.Start()
            try:
                if wye_sym is None:
                    raise Exception("no wye family")
                # An earlier wye may have split this main: use the piece under the branch now.
                mn_piece = _main_piece_at(doc, mn_orig, pt, end_xyz.Z, sys_id=pipe_segs[mi]["sys_id"])[0]
                br_len_mm = feet_to_mm(br.Location.Curve.Length)
                branch_runner.connect_1y1e_type2(
                    doc, br, mn_piece, wye_sym, offset_mm=max(WYE_MIN_OFFSET_MM, min(600.0, br_len_mm - 150.0)),
                    sys_type_id=pipe_sys[mi])
                st.Commit()
                stats["wyes"] += 1
                continue
            except Exception:
                if st.HasStarted():
                    st.RollBack()
            st = DB.SubTransaction(doc)
            st.Start()
            try:
                _tee_fallback(doc, mn_orig, br, pt, end_xyz, sys_id=pipe_segs[mi]["sys_id"])
                st.Commit()
                stats["tees"] += 1
            except Exception as ex:
                if st.HasStarted():
                    st.RollBack()
                failed_knots += 1
                _add_reason(knot_fail_reasons, ex)
                _mark_failed([br, mn_orig])

    if cfg.get("connect_existing"):
        _connect_to_existing_pipes(doc, created_pipes, [s["sys_id"] for s in pipe_segs], level.Elevation, cfg, stats)

    stats.update({
        "routes": len(routes),
        "pipes": len(created_pipes),
        "total_m": total_mm / 1000.0,
        "pipe_fail": pipe_fail,
        "pipe_fail_reasons": pipe_fail_reasons,
        "duplicates": duplicates,
        "failed_knots": failed_knots,
        "knot_fail_reasons": knot_fail_reasons,
        "failed_pipe_ids": failed_pipe_ids,
        "outlets": len(outlets),
    })
    return stats


def execute_pipe_from_cad(doc, chains, cfg):
    """TransactionGroup + Transaction wrapper for PipeFromCad."""
    label = cfg.get("discipline_label") or u"PL"
    tg = DB.TransactionGroup(doc, u"[{}] Dung ong tu CAD".format(label))
    tg.Start()
    t = DB.Transaction(doc, u"[{}] Dung ong tu CAD".format(label))
    fp = _PipeCadFailures()
    t.Start()
    try:
        conn_utils.apply_sync_failure_options(t, warning_preprocessor=fp)
        stats = build_pipes_and_fittings(doc, chains, cfg)
        layer_map_save = cfg.get("layer_map_save")
        if layer_map_save:
            stats["layer_map_error"] = mep_setting_access.save_layer_map(doc, layer_map_save[0], layer_map_save[1])
        if t.Commit() != DB.TransactionStatus.Committed:
            detail = u"; ".join(fp.errors[:3])
            raise Exception(u"Revit từ chối tạo tuyến ống tại bước Commit." + (u" ({})".format(detail) if detail else u""))
        tg.Assimilate()
        stats["warnings"] = fp.warning_count
        stats["resolved_errors"] = fp.resolved_count
        stats["resolved_error_msgs"] = list(fp.errors)
        return stats
    except Exception:
        conn_utils.finish_tx_handles(t, tg, db_mod=DB)
        raise


class PipeFromCadWindow(forms.WPFWindow):
    def __init__(self, uidoc, cad_items, pipe_types, sys_types, levels, discipline=None,
                 session_state=None, initial_cad_idx=0, initial_crop_box=None,
                 initial_trace_pts=None, initial_ceiling=None):
        xaml_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "PipeFromCadWindow.xaml")
        forms.WPFWindow.__init__(self, xaml_path)
        pk_styles.apply(self)

        self.preset = core.PIPE_DISCIPLINES.get(discipline) or {}
        self.discipline = discipline
        self.settings_key = SETTINGS_KEY + ("_" + discipline if self.preset else "")
        if self.preset:
            self.Title = u"Pykhang · Dựng ống từ CAD · " + self.preset["label"]
            self.lbl_header.Text = u"PYKHANG · Dựng ống từ CAD · " + self.preset["label"]

        self.uidoc = uidoc
        self.doc = uidoc.Document
        self.cad_items = cad_items
        self.pipe_types = pipe_types
        self.sys_types = sys_types
        self.levels = levels

        self.scan_data = None
        self.layer_rows = []
        self.action = None
        self.crop_box = initial_crop_box
        self.trace_pts = list(initial_trace_pts or ())
        self.ceiling_info = initial_ceiling  # (z_ft, label) or None
        self.chain_overrides = dict((session_state or {}).get("chain_overrides") or {})
        self.outlet_pt = None
        if session_state and isinstance(session_state.get("layer_map"), dict):
            self.layer_map = dict(session_state["layer_map"])
        else:
            self.layer_map = mep_setting_access.load_layer_map(self.doc, self.settings_key + "_layers")

        # MEP Setting of the project prefills the dialog (the modeler may still change it).
        self.mep_system = mep_setting_access.DISCIPLINE_SYSTEM.get(discipline)
        self.mep, self.mep_error, self.setup_notes = None, None, []
        if self.mep_system:
            try:
                mep_cfg = mep_setting_access.load(self.doc)
                self.mep = mep_setting_access.water_prefill(mep_cfg, self.mep_system)
                self.setup_notes = mep_setting_access.setup_notes(
                    self.doc, mep_cfg, ("pipe_cad",), [self.mep_system])
            except Exception as ex:
                self.mep_error = u"{}".format(ex)
        mep = self.mep if self.mep and self.mep["configured"] else None
        if mep and mep["system_types"]:
            classified = [item for item in self.sys_types if item[0] in mep["system_types"]]
            if classified:
                self.sys_types = classified

        saved = settings_manager.load_settings(self.settings_key, {
            "elev_ref": "center",
            "slope_pct": self.preset.get("slope_pct", 0.0),
            "wye": bool(self.preset.get("wye", False)),
            "text_dia": True,
            "pipe_type": "",
            "system_type": "",
            "level": "",
            "dia_mm": self.preset.get("dia_mm", 32.0),
            "elev_mm": 2800.0,
            "knit_mm": 5.0,
            "min_run_mm": 50.0,
            "bridge_valves": bool(self.preset.get("bridge_valves", False)),
            "read_elev_text": False,
            "use_ceiling": False,
            "clear_mm": 100.0,
            "connect_existing": False,
        })
        state = session_state or saved

        for name, _ in self.cad_items:
            self.cb_cad.Items.Add(name)
        if self.cb_cad.Items.Count > 0:
            self.cb_cad.SelectedIndex = max(0, min(int(initial_cad_idx or 0), self.cb_cad.Items.Count - 1))
        self.cb_cad.SelectionChanged += self._on_cad_changed

        pipe_names = [n for n, _ in self.pipe_types]
        for name, _ in self.pipe_types:
            self.cb_pipe_type.Items.Add(name)
        pref_pt = (session_state.get("pipe_type") if session_state else "") or (
            mep["pipe_type"] if (mep and mep["pipe_type"] in pipe_names) else saved.get("pipe_type", "")
        )
        pt_idx = mep_tools_core.pick_preferred_index(
            pipe_names, pref_pt, self.preset.get("pipe_type_keywords") or ("ppr", "upvc", "hdpe", "standard")
        )
        if pt_idx >= 0:
            self.cb_pipe_type.SelectedIndex = pt_idx
        self.cb_pipe_type.SelectionChanged += self._on_pipe_type_changed

        sys_names = [n for n, _ in self.sys_types]
        for name, _ in self.sys_types:
            self.cb_system_type.Items.Add(name)
        saved_sys = saved.get("system_type", "")
        pref_sys = (session_state.get("system_type") if session_state else "") or (
            saved_sys if saved_sys in sys_names else (mep["system_types"][0] if (mep and mep["system_types"]) else saved_sys)
        )
        st_idx = mep_tools_core.pick_preferred_index(
            sys_names, pref_sys, self.preset.get("system_keywords") or ("cap", "supply", "water", "chws", "sanitary")
        )
        if st_idx >= 0:
            self.cb_system_type.SelectedIndex = st_idx

        active_lvl_name = ""
        try:
            gen_lvl = self.doc.ActiveView.GenLevel
            if gen_lvl is not None:
                active_lvl_name = _elem_name(gen_lvl)
        except Exception:
            pass
        for name, _ in self.levels:
            self.cb_level.Items.Add(name)
        pref_lvl = (session_state.get("level") if session_state else "") or active_lvl_name or saved.get("level", "")
        lv_idx = mep_tools_core.pick_preferred_index([n for n, _ in self.levels], pref_lvl, ())
        if lv_idx >= 0:
            self.cb_level.SelectedIndex = lv_idx

        default_dia = self.preset.get("dia_mm", 32.0)
        self._refresh_diameters(state.get("dia_mm", default_dia))
        self.tb_elev.Text = str(int(_parse_float(state.get("elev_mm", 2800.0), 2800.0)))
        self.tb_knit.Text = str(int(_parse_float(state.get("knit_mm", 5.0), 5.0)))
        self.tb_min_run.Text = str(int(_parse_float(state.get("min_run_mm", 50.0), 50.0)))
        for _, label in ELEV_REFS:
            self.cb_elev_ref.Items.Add(label)
        keys = [k for k, _ in ELEV_REFS]
        self.cb_elev_ref.SelectedIndex = keys.index(state.get("elev_ref")) if state.get("elev_ref") in keys else 0
        if session_state:
            self.tb_slope.Text = "{:g}".format(_parse_float(session_state.get("slope_pct", 0.0), 0.0))
            self.ck_wye.IsChecked = bool(session_state.get("wye", False))
        elif mep:
            self.tb_slope.Text = "{:g}".format(mep["slope_pct"])
            self.ck_wye.IsChecked = bool(mep["use_wye"])
        else:
            self.tb_slope.Text = "{:g}".format(_parse_float(saved.get("slope_pct", 0.0), 0.0))
            self.ck_wye.IsChecked = bool(saved.get("wye", False))
        self.ck_text_dia.IsChecked = bool(state.get("text_dia", True))
        if hasattr(self, "ck_bridge_valves"):
            self.ck_bridge_valves.IsChecked = bool(state.get("bridge_valves", self.preset.get("bridge_valves", False)))
        if hasattr(self, "ck_text_elev"):
            self.ck_text_elev.IsChecked = bool(state.get("read_elev_text", False))
        if hasattr(self, "ck_ceiling_elev"):
            self.ck_ceiling_elev.IsChecked = bool(state.get("use_ceiling", False))
        if hasattr(self, "tb_clear_mm"):
            self.tb_clear_mm.Text = "{:g}".format(_parse_float(state.get("clear_mm", 100.0), 100.0))
        if hasattr(self, "ck_connect_existing"):
            self.ck_connect_existing.IsChecked = bool(state.get("connect_existing", False))
        self._refresh_trace_ui()
        self._refresh_ceiling_ui()
        if self.discipline == "pccc":
            from System.Windows import Visibility
            for ctrl_name in ("lbl_slope", "grd_slope", "pnl_wye"):
                ctrl = getattr(self, ctrl_name, None)
                if ctrl is not None:
                    ctrl.Visibility = Visibility.Collapsed
            if hasattr(self, "ck_bridge_valves"):
                self.ck_bridge_valves.Visibility = Visibility.Visible
            self.tb_slope.Text = "0"
            self.ck_wye.IsChecked = False
        self._add_system_column()
        self.cb_pipe_type.SelectionChanged += self._update_mep_note
        self.cb_system_type.SelectionChanged += self._update_mep_note
        self.tb_slope.TextChanged += self._update_mep_note
        self.ck_wye.Checked += self._update_mep_note
        self.ck_wye.Unchecked += self._update_mep_note
        self._update_mep_note()

        # Auto-scan selected CAD Link on open
        self.do_scan(crop_box=self.crop_box)

    def _update_mep_note(self, *args):
        """Show what MEP Setting prescribes for this system and warn where the dialog differs."""
        box = getattr(self, "lbl_mep_setting", None)
        if box is None or not self.mep_system:
            return
        from System.Windows.Media import BrushConverter
        warn = True
        if self.mep is None:
            text = u"⚠ Không đọc được MEP Setting ({}); đang chọn theo tên.".format(self.mep_error or "")
        elif not self.mep["configured"]:
            text = (u"⚠ MEP Setting chưa thiết lập hệ {}: Pipe Type / System Type đang đoán theo tên. "
                    u"Thiết lập ở GEN › MEP Setting.").format(self.mep["label"])
        else:
            mep = self.mep
            pipe = self.pipe_types[self.cb_pipe_type.SelectedIndex][0] if self.cb_pipe_type.SelectedIndex >= 0 else ""
            slope = _parse_float(self.tb_slope.Text, 0.0)
            branch = lambda wye: u"Y" if wye else u"Tê"
            notes = mep_setting_access.difference_notes([
                (u"Pipe Type", mep["pipe_type"], pipe),
                (u"Độ dốc", u"{:g}%".format(mep["slope_pct"]), u"{:g}%".format(slope)),
                (u"Rẽ nhánh", branch(mep["use_wye"]), branch(bool(self.ck_wye.IsChecked))),
            ])
            text = u"MEP Setting · {}: Pipe Type {}; System Type {}; độ dốc {:g}%; rẽ nhánh {}.".format(
                mep["label"], mep["pipe_type"] or u"(chưa chọn)", u", ".join(mep["system_types"]) or u"(chưa gán)",
                mep["slope_pct"], branch(mep["use_wye"]))
            if notes:
                text += u"\n⚠ " + u"\n⚠ ".join(notes)
            warn = bool(notes)
        if self.setup_notes:
            text += u"\n⚠ " + u"\n".join(self.setup_notes)
            warn = True
        if 0 <= self.cb_pipe_type.SelectedIndex < len(self.pipe_types):
            missing_rp = check_pipe_type_routing(self.doc, self.pipe_types[self.cb_pipe_type.SelectedIndex][1])
            if missing_rp:
                text += u"\n⚠ Pipe Type thiếu Routing Preference: {}.".format(u", ".join(missing_rp))
                warn = True
        box.Text = text
        box.Foreground = BrushConverter().ConvertFromString("#FACC15" if warn else "#94A3B8")

    def _refresh_diameters(self, preferred_mm=32.0):
        pt = None
        if 0 <= self.cb_pipe_type.SelectedIndex < len(self.pipe_types):
            pt = self.pipe_types[self.cb_pipe_type.SelectedIndex][1]
        sizes = get_nominal_sizes_for_pipe_type(self.doc, pt)
        self.cb_dia.Items.Clear()
        best_idx = 0
        best_diff = float("inf")
        target = _parse_float(preferred_mm, 32.0)
        for idx, sz in enumerate(sizes):
            label = str(int(sz)) if abs(sz - round(sz)) < 0.05 else "{:.1f}".format(sz)
            self.cb_dia.Items.Add(label)
            if abs(sz - target) < best_diff:
                best_diff = abs(sz - target)
                best_idx = idx
        if self.cb_dia.Items.Count > 0:
            self.cb_dia.SelectedIndex = best_idx

    def _on_pipe_type_changed(self, sender, args):
        cur_dia = _parse_float(self.cb_dia.Text, 32.0)
        self._refresh_diameters(cur_dia)

    def do_scan(self, crop_box=None):
        if self.cb_cad.SelectedIndex < 0 or self.cb_cad.SelectedIndex >= len(self.cad_items):
            return
        cad_name, imp = self.cad_items[self.cb_cad.SelectedIndex]
        self.scan_data = scanner.scan_import_geometry(
            self.doc, imp, crop_box=crop_box, read_attributes=True, infer_unitless_scale=True
        )
        by_layer = self.scan_data.get("by_layer") or []
        self.layer_rows = []
        layer_kws = self.preset.get("layer_keywords")
        remembered = any(
            info["layer"] in self.layer_map and self.layer_map[info["layer"]].get("sel")
            for info in by_layer
        )
        has_match = bool(self.preset) and any(core.match_discipline_layer(i["layer"], self.preset) for i in by_layer)
        sys_names = set(n for n, _ in self.sys_types)
        sys_list = [n for n, _ in self.sys_types]
        for idx, info in enumerate(by_layer):
            mem = self.layer_map.get(info["layer"])
            if remembered:
                # Layer table from the last run of this button
                auto_sel = bool(mem and mem.get("sel"))
            elif has_match:
                # Discipline button: tick every layer named for that discipline (excluding alarm/text/head)
                auto_sel = core.match_discipline_layer(info["layer"], self.preset)
            else:
                # Auto-select top layer if not architectural
                auto_sel = (idx == 0 and not core.is_ignored_cad_layer(info["layer"]))
            has_saved_dia = bool(mem and ("dia" in mem))
            mem = mem or {}
            sys_name = mem.get("sys") if mem.get("sys") in sys_names else None
            if sys_name is None:
                sys_name = core.guess_pipe_system_name(info["layer"], sys_list, discipline=self.discipline) or SYS_DEFAULT
            self.layer_rows.append(CadLayerRow(
                info["layer"], info["count"], info["total_mm"], is_selected=auto_sel,
                custom_dia=mem.get("dia", ""), custom_elev=mem.get("elev", ""),
                system_name=sys_name,
                has_saved_dia=has_saved_dia,
            ))
        self.dg_layers.ItemsSource = None
        self.dg_layers.ItemsSource = self.layer_rows
        total_segs = len(self.scan_data.get("segments") or ())
        scope_txt = u"vùng chọn" if crop_box else u"toàn bản vẽ"
        self.lbl_scan_status.Text = u"Đã quét {} ({}) · {} lớp CAD · {} đoạn nét.".format(
            cad_name, scope_txt, len(self.layer_rows), total_segs
        )

    def header_drag(self, sender, args):
        try:
            self.DragMove()
        except Exception:
            pass

    def _on_cad_changed(self, sender, args):
        self._sync_layer_map()
        self.crop_box = None
        self.trace_pts = []
        self.chain_overrides = {}
        self._refresh_trace_ui()
        self.do_scan(crop_box=None)

    def scan_all_click(self, sender, args):
        self.crop_box = None
        self.trace_pts = []
        self.chain_overrides = {}
        self._refresh_trace_ui()
        self.do_scan(crop_box=None)

    def scan_box_click(self, sender, args):
        self._sync_layer_map()
        self.chain_overrides = {}
        self.action = "pick_box"
        self.Close()

    def trace_route_click(self, sender, args):
        self._sync_layer_map()
        self.chain_overrides = {}
        self.action = "trace_route"
        self.Close()

    def trace_clear_click(self, sender, args):
        self.trace_pts = []
        self.chain_overrides = {}
        self._refresh_trace_ui()

    def pick_ceiling_click(self, sender, args):
        self._sync_layer_map()
        self.action = "pick_ceiling"
        self.Close()

    def _refresh_trace_ui(self):
        from System.Windows import Visibility
        btn = getattr(self, "btn_trace_route", None)
        clr = getattr(self, "btn_trace_clear", None)
        if btn is not None:
            btn.Content = u"Dò thêm ({})...".format(len(self.trace_pts)) if self.trace_pts else u"Dò tuyến..."
        if clr is not None:
            clr.Visibility = Visibility.Visible if self.trace_pts else Visibility.Collapsed

    def _refresh_ceiling_ui(self):
        lbl = getattr(self, "lbl_ceiling", None)
        if lbl is not None:
            if self.ceiling_info:
                lbl.Text = self.ceiling_info[1]
            else:
                lbl.Text = u""

    def pick_outlet_click(self, sender, args):
        self._sync_layer_map()
        self.action = "pick_outlet"
        self.Close()

    def show_outlet(self):
        self.lbl_outlet.Text = u"Đã chọn điểm thoát." if self.outlet_pt else u"Tự chọn: đầu hở của ống lớn nhất."

    def _add_system_column(self):
        from System import String
        from System.Collections.ObjectModel import ObservableCollection
        from System.Windows.Controls import DataGridComboBoxColumn, DataGridLength
        from System.Windows.Data import Binding, BindingMode, UpdateSourceTrigger
        col = DataGridComboBoxColumn()
        col.Header = u"Hệ thống"
        col.Width = DataGridLength(150)
        col.ItemsSource = ObservableCollection[String]([SYS_DEFAULT] + [n for n, _ in self.sys_types])
        binding = Binding("SystemName")
        binding.Mode = BindingMode.TwoWay
        binding.UpdateSourceTrigger = UpdateSourceTrigger.PropertyChanged
        col.SelectedItemBinding = binding
        self.dg_layers.Columns.Insert(4, col)

    def _current_settings(self):
        default_dia = float(self.preset.get("dia_mm", 32.0))
        raw_dia = _parse_float(self.cb_dia.Text, None)
        if raw_dia is None:
            raw_dia = core.parse_pipe_size_text(self.cb_dia.Text)
        dia_mm = default_dia if raw_dia is None else float(raw_dia)
        return {
            "pipe_type": self.pipe_types[max(0, self.cb_pipe_type.SelectedIndex)][0],
            "system_type": self.sys_types[max(0, self.cb_system_type.SelectedIndex)][0],
            "level": self.levels[max(0, self.cb_level.SelectedIndex)][0],
            "dia_mm": max(6.0, dia_mm),
            "elev_mm": _parse_float(self.tb_elev.Text, 2800.0),
            "knit_mm": max(0.5, _parse_float(self.tb_knit.Text, 5.0)),
            "min_run_mm": max(5.0, _parse_float(self.tb_min_run.Text, 50.0)),
            "elev_ref": ELEV_REFS[max(0, self.cb_elev_ref.SelectedIndex)][0],
            "slope_pct": 0.0 if self.discipline == "pccc" else max(0.0, _parse_float(self.tb_slope.Text, 0.0)),
            "wye": False if self.discipline == "pccc" else bool(self.ck_wye.IsChecked),
            "text_dia": bool(self.ck_text_dia.IsChecked),
            "bridge_valves": bool(getattr(getattr(self, "ck_bridge_valves", None), "IsChecked", False)),
            "read_elev_text": bool(getattr(getattr(self, "ck_text_elev", None), "IsChecked", False)),
            "use_ceiling": bool(getattr(getattr(self, "ck_ceiling_elev", None), "IsChecked", False)),
            "clear_mm": max(0.0, _parse_float(getattr(getattr(self, "tb_clear_mm", None), "Text", 100.0), 100.0)),
            "connect_existing": bool(getattr(getattr(self, "ck_connect_existing", None), "IsChecked", False)),
        }

    def _sync_layer_map(self):
        """Commit DataGrid edits and update self.layer_map in memory (no Revit Transaction)."""
        try:
            self.dg_layers.CommitEdit()
        except Exception:
            pass
        for r in self.layer_rows:
            self.layer_map[r.LayerName] = {
                "sel": bool(r.IsSelected), "dia": str(r.CustomDiaMm or ""),
                "elev": str(r.CustomElevMm or ""), "sys": str(r.SystemName or SYS_DEFAULT),
            }

    def export_session_state(self):
        """Snapshot dialog selections + layer edits across PickBox / PickPoint re-opens."""
        self._sync_layer_map()
        state = self._current_settings()
        state["layer_map"] = dict(self.layer_map)
        state["chain_overrides"] = dict(self.chain_overrides)
        return state

    def _save_state(self):
        """Remember machine fallback settings + layer table in memory before building."""
        self._sync_layer_map()
        settings_manager.save_settings(self.settings_key + "_layers", self.layer_map)
        settings_manager.save_settings(self.settings_key, self._current_settings())

    def select_all_click(self, sender, args):
        for r in self.layer_rows:
            r.IsSelected = True
        self.dg_layers.Items.Refresh()

    def clear_all_click(self, sender, args):
        for r in self.layer_rows:
            r.IsSelected = False
        self.dg_layers.Items.Refresh()

    def _collect_selected_chains_and_cfg(self):
        try:
            self.dg_layers.CommitEdit()
        except Exception:
            pass
        selected_layers = set()
        overrides = {}
        sys_by_layer = {}
        sys_ids = dict((n, st.Id) for n, st in self.sys_types)
        for r in self.layer_rows:
            if r.IsSelected:
                selected_layers.add(r.LayerName)
                d_val = _parse_float(r.CustomDiaMm, 0.0) if str(r.CustomDiaMm or "").strip() else None
                e_val = _parse_float(r.CustomElevMm, 0.0) if str(r.CustomElevMm or "").strip() else None
                if d_val is not None and d_val <= 0.0:
                    d_val = None
                overrides[r.LayerName] = {"dia_mm": d_val, "elev_mm": e_val}
                if r.SystemName in sys_ids:
                    sys_by_layer[r.LayerName] = sys_ids[r.SystemName]

        if not selected_layers and not self.trace_pts:
            forms.alert(u"Vui lòng tick chọn ít nhất 1 lớp CAD trong bảng.", title=u"Vẽ ống nước từ CAD")
            return None, None

        cur = self._current_settings()
        knit_mm = cur["knit_mm"]
        min_run_mm = cur["min_run_mm"]
        default_sys_id = self.sys_types[max(0, self.cb_system_type.SelectedIndex)][1].Id

        if self.trace_pts:
            all_segs = [
                dict(
                    s,
                    sys_id=(
                        conn_utils.get_id_val(sys_by_layer.get(s.get("layer") or "0") or default_sys_id)
                        if (s.get("layer") or "0") in selected_layers else None
                    ),
                )
                for s in (self.scan_data.get("segments") if self.scan_data else ())
            ]
            segs, traced_layers = core.trace_connected_segments(
                all_segs, self.trace_pts, knit_mm=knit_mm, allowed_layers=selected_layers
            )
            if not segs:
                forms.alert(u"Không tìm thấy nét CAD nào gần điểm đã chọn.", title=u"Vẽ ống nước từ CAD")
                return None, None
            for seg in segs:
                if seg.get("sys_id") is None:
                    ly = seg.get("layer") or "0"
                    seg["sys_id"] = conn_utils.get_id_val(sys_by_layer.get(ly) or default_sys_id)
            active_layers = set(selected_layers) | set(traced_layers)
        else:
            segs = [
                dict(s, sys_id=conn_utils.get_id_val(sys_by_layer.get(s.get("layer") or "0") or default_sys_id))
                for s in (self.scan_data.get("segments") if self.scan_data else ())
                if s.get("layer") in selected_layers
            ]
            active_layers = selected_layers

        polys = [
            p for p in (self.scan_data.get("polylines") if self.scan_data else ())
            if p.get("layer") in active_layers
        ]
        clean_stats = {}
        segs = core.clean_pipe_segments(segs, polylines=polys, stats=clean_stats)
        bridged_gaps = 0
        if cur.get("bridge_valves"):
            valve_pts = _collect_valve_pts(self.scan_data, clean_stats)
            segs, bridged_gaps = core.bridge_collinear_pipe_gaps(segs, knit_mm=knit_mm, valve_pts=valve_pts)
        chains = core.build_chains(segs, knit_mm=knit_mm, min_run_mm=min_run_mm, split_t_junctions=True)
        if not chains:
            forms.alert(
                u"Không tìm thấy chuỗi tuyến ống nào đủ chiều dài (>= {:.0f} mm) trên các lớp đã chọn.".format(min_run_mm),
                title=u"Vẽ ống nước từ CAD",
            )
            return None, None
        text_sized = 0
        text_propagated = 0
        pt_name, pt_elem = self.pipe_types[max(0, self.cb_pipe_type.SelectedIndex)]
        nominal_sizes = get_nominal_sizes_for_pipe_type(self.doc, pt_elem)
        outer_map = get_outer_diameters_for_pipe_type(self.doc, pt_elem)
        if cur["text_dia"]:
            pt_low = mep_tools_core.strip_vi_accents(pt_name)
            map_steel_od = (self.discipline == "pccc") or any(
                k in pt_low for k in ("steel", "thep", "kem", "galv", "pccc", "fire")
            )
            text_sized = core.assign_pipe_size_texts(
                chains, self.scan_data.get("texts") or (),
                nominal_sizes=nominal_sizes, map_steel_od=map_steel_od, outer_map=outer_map,
            )
            text_propagated = core.propagate_pipe_sizes_along_mains(chains, knit_mm=knit_mm)
        bad_sizes = core.check_pipe_sizes_against_table(
            chains, nominal_sizes, layer_overrides=overrides, default_dia_mm=cur["dia_mm"]
        )

        elev_sized = 0
        elev_propagated = 0
        elev_conflicts = 0
        if cur.get("read_elev_text"):
            elev_sized = core.assign_pipe_elev_texts(chains, self.scan_data.get("texts") or ())
            if elev_sized:
                elev_stats = {}
                elev_propagated = core.propagate_pipe_elevs_along_mains(chains, knit_mm=knit_mm, stats=elev_stats)
                elev_conflicts = elev_stats.get("conflicts", 0)

        level_elem = self.levels[max(0, self.cb_level.SelectedIndex)][1]
        ceiling_found, ceiling_missing = 0, 0
        if cur.get("use_ceiling"):
            fb_z = self.ceiling_info[0] if self.ceiling_info else None
            ceiling_found, ceiling_missing = sample_ceiling_elevations(
                self.doc, chains, level_elem, clear_mm=cur.get("clear_mm", 100.0),
                fallback_ceiling_z_ft=fb_z, knit_mm=knit_mm,
            )

        if cur["wye"]:
            chains = core.merge_collinear_through_tees(chains, knit_mm=knit_mm)

        cfg = {
            "pipe_type_id": pt_elem.Id,
            "system_type_id": default_sys_id,
            "level": level_elem,
            "default_dia_mm": cur["dia_mm"],
            "default_elev_mm": cur["elev_mm"],
            "knit_mm": knit_mm,
            "min_run_mm": min_run_mm,
            "layer_overrides": overrides,
            "system_by_layer": sys_by_layer,
            "chain_overrides": dict(self.chain_overrides),
            "elev_ref": cur["elev_ref"],
            "slope": cur["slope_pct"] / 100.0,
            "outlet_pt": self.outlet_pt,
            "wye": cur["wye"],
            "text_sized": text_sized,
            "text_propagated": text_propagated,
            "bad_sizes": bad_sizes,
            "nominal_sizes": nominal_sizes,
            "elev_sized": elev_sized,
            "elev_propagated": elev_propagated,
            "elev_conflicts": elev_conflicts,
            "ceiling_found": ceiling_found,
            "ceiling_missing": ceiling_missing,
            "bridged_gaps": bridged_gaps,
            "connect_existing": bool(cur.get("connect_existing")),
            "clean_stats": clean_stats,
        }
        return chains, cfg

    def _update_preview_label(self, chains, cfg):
        stats = core.preview_pipe_network(
            chains, knit_mm=cfg["knit_mm"],
            layer_overrides=cfg["layer_overrides"],
            default_elev_mm=cfg["default_elev_mm"],
            default_dia_mm=cfg["default_dia_mm"],
        )
        self.lbl_preview.Text = (
            u"Xem trước: {} tuyến · {} đoạn ống ({:.1f} m) · Dự kiến {} Co (Elbow) · {} Tê (Tee) · {} Chữ thập (Cross)."
            .format(
                stats["routes"], stats["pipes"], stats["total_m"],
                stats["elbows"], stats["tees"], stats["crosses"],
            )
        )
        if stats.get("reducers"):
            self.lbl_preview.Text += u" · {} Côn thu.".format(stats["reducers"])
        if cfg["wye"]:
            segs = [{"a": c["points"][i], "b": c["points"][i + 1], "layer": c.get("layer") or "0",
                     "sys_id": c.get("sys_id")}
                    for c in chains for i in range(len(c["points"]) - 1)]
            self.lbl_preview.Text += u" · {} nhánh nối Y 45°.".format(
                len(core.find_branch_attachments(segs, tol_mm=cfg["knit_mm"])))
        self.lbl_preview.Text += u" Ø từ chữ: {} (+{} truyền dọc trục).".format(
            cfg["text_sized"], cfg.get("text_propagated", 0)
        )
        if cfg.get("elev_sized"):
            self.lbl_preview.Text += u" Cao độ chữ: {} (+{}).".format(cfg["elev_sized"], cfg.get("elev_propagated", 0))
        if cfg.get("elev_conflicts"):
            self.lbl_preview.Text += u" ⚠ {} mạng xung đột cao độ chữ.".format(cfg["elev_conflicts"])
        if cfg.get("ceiling_found") or cfg.get("ceiling_missing"):
            self.lbl_preview.Text += u" Trần: {} đoạn (thiếu trần: {}).".format(
                cfg.get("ceiling_found", 0), cfg.get("ceiling_missing", 0)
            )
        if cfg.get("bridged_gaps"):
            self.lbl_preview.Text += u" Nối qua {} khe van.".format(cfg["bridged_gaps"])
        if cfg.get("bad_sizes"):
            self.lbl_preview.Text += u" ⚠ Cỡ ngoài bảng PipeType: {}.".format(
                u", ".join("{:g}".format(s) for s in cfg["bad_sizes"])
            )
        if stats["unsupported"]:
            self.lbl_preview.Text += u" Cảnh báo: {} nút không nối được (>4 ống hoặc góc lạ).".format(stats["unsupported"])

    def preview_click(self, sender, args):
        chains, cfg = self._collect_selected_chains_and_cfg()
        if not chains:
            return
        self._update_preview_label(chains, cfg)

    def preview_2d_click(self, sender, args):
        chains, cfg = self._collect_selected_chains_and_cfg()
        if not chains:
            return
        existing = _existing_pipe_lines(self.doc)
        boxes = fitting_boxes_of(self.doc, DB.BuiltInCategory.OST_PipeFitting)
        cfg = dict(cfg)
        cfg["base_z_ft"] = cfg["level"].Elevation
        cfg["outer_map"] = get_outer_diameters_for_pipe_type(self.doc, self.doc.GetElement(cfg["pipe_type_id"]))
        dlg = cad_pipe_preview.PipePreviewWindow(
            chains, cfg,
            nominal_sizes=cfg.get("nominal_sizes"),
            existing_lines=existing,
            existing_boxes=boxes,
            chain_overrides=self.chain_overrides,
        )
        dlg.ShowDialog()
        self.chain_overrides = dict(dlg.chain_overrides)
        cfg["chain_overrides"] = dict(self.chain_overrides)
        self._update_preview_label(chains, cfg)
        if dlg.build_now:
            self.build_click(sender, args)

    def build_click(self, sender, args):
        chains, cfg = self._collect_selected_chains_and_cfg()
        if not chains:
            return
        self._save_state()
        cfg["layer_map_save"] = (self.settings_key + "_layers", dict(self.layer_map))
        cfg["discipline_label"] = self.preset.get("label") or u"PL"
        self.build_payload = (chains, cfg)
        self.action = "build"
        self.Close()

    def cancel_click(self, sender, args):
        self.action = None
        self.Close()


def _collect_valve_pts(scan_data, clean_stats):
    """Collect candidate valve symbol centers from cleaned symbols, small polylines, and valve labels."""
    pts = list((clean_stats or {}).get("symbol_pts") or ())
    max_sym_ft = mm_to_feet(350.0)
    for poly in (scan_data or {}).get("polylines") or ():
        for lp in core.polyline_loops(poly):
            xs = [p[0] for p in lp]
            ys = [p[1] for p in lp]
            if max(max(xs) - min(xs), max(ys) - min(ys)) <= max_sym_ft:
                pts.append((sum(xs) / len(xs), sum(ys) / len(ys)))
    valve_words = ("van", "valve", "gv", "bfv", "cv", "av", "fs", "os&y", "prv")
    for note in (scan_data or {}).get("texts") or ():
        low = mep_tools_core.strip_vi_accents(note.get("text") or "")
        tokens = set(low.replace("-", " ").replace("_", " ").split())
        if any(w in tokens for w in valve_words):
            pt = note.get("leader_pt") or note.get("pt")
            if pt:
                pts.append((pt[0], pt[1]))
    return pts


def _format_reasons(reasons):
    top = sorted(reasons.items(), key=lambda kv: (-kv[1], kv[0]))[:3]
    return u"; ".join(u"{} ({})".format(msg, cnt) for msg, cnt in top)


def run_pipe_from_cad(uidoc, discipline=None):
    """Entry point for the Automation pipe buttons; discipline keys core.PIPE_DISCIPLINES."""
    doc = uidoc.Document
    preset = core.PIPE_DISCIPLINES.get(discipline) or {}
    title = u"Dựng ống từ CAD · " + preset["label"] if preset else u"Vẽ ống nước từ CAD"

    cad_items = scanner.collect_cad_imports(doc)
    if not cad_items:
        forms.alert(
            u"Không tìm thấy bản vẽ CAD Link / Import CAD nào trong mô hình.\nHãy Insert -> Link CAD trước khi chạy lệnh.",
            title=title,
        )
        return

    pipe_types = collect_pipe_types(doc)
    sys_types = collect_piping_system_types(doc)
    levels = collect_levels(doc)
    if not pipe_types or not sys_types or not levels:
        forms.alert(u"Mô hình thiếu PipeType, PipingSystemType hoặc Level.", title=title)
        return

    crop_box = None
    trace_pts = []
    ceiling_info = None
    outlet_pt = None
    selected_cad_idx = 0
    session_state = None

    while True:
        win = PipeFromCadWindow(
            uidoc, cad_items, pipe_types, sys_types, levels, discipline,
            session_state=session_state, initial_cad_idx=selected_cad_idx,
            initial_crop_box=crop_box, initial_trace_pts=trace_pts, initial_ceiling=ceiling_info,
        )
        win.outlet_pt = outlet_pt
        win.show_outlet()
        win.ShowDialog()

        if win.action == "trace_route":
            selected_cad_idx = win.cb_cad.SelectedIndex
            session_state = win.export_session_state()
            try:
                pt = uidoc.Selection.PickPoint(u"Click vào 1 nét CAD trên mặt bằng để dò tuyến nối liền (ESC để hủy):")
                trace_pts.append((pt.X, pt.Y))
            except OperationCanceledException:
                pass
            except Exception as ex:
                forms.alert(u"Không chọn được điểm trên view này:\n{}".format(ex), title=title)
            continue

        if win.action == "pick_ceiling":
            selected_cad_idx = win.cb_cad.SelectedIndex
            session_state = win.export_session_state()
            z_ft, clabel = _pick_ceiling(uidoc)
            if z_ft is not None:
                ceiling_info = (z_ft, clabel)
                session_state["use_ceiling"] = True
            continue

        if win.action == "pick_outlet":
            selected_cad_idx = win.cb_cad.SelectedIndex
            session_state = win.export_session_state()
            try:
                pt = uidoc.Selection.PickPoint(u"Click điểm thoát của tuyến ống (đầu ống ra trục đứng/hố ga), ESC để hủy:")
                outlet_pt = (pt.X, pt.Y)
            except OperationCanceledException:
                pass
            except Exception as ex:
                forms.alert(u"Không chọn được điểm trên view này:\n{}".format(ex), title=title)
            continue

        if win.action == "pick_box":
            selected_cad_idx = win.cb_cad.SelectedIndex
            session_state = win.export_session_state()
            try:
                box = uidoc.Selection.PickBox(
                    UI.Selection.PickBoxStyle.Enclosing,
                    u"Quét vùng chữ nhật bao quanh khu vực CAD cần vẽ ống (ESC để hủy):",
                )
                min_x = min(box.Min.X, box.Max.X)
                max_x = max(box.Min.X, box.Max.X)
                min_y = min(box.Min.Y, box.Max.Y)
                max_y = max(box.Min.Y, box.Max.Y)
                crop_box = (min_x, min_y, max_x, max_y)
            except OperationCanceledException:
                pass
            except Exception as ex:
                forms.alert(u"Không quét được vùng trên view này (hãy mở mặt bằng 2D):\n{}".format(ex), title=title)
            continue

        if win.action == "build" and getattr(win, "build_payload", None):
            chains, cfg = win.build_payload
            try:
                stats = execute_pipe_from_cad(doc, chains, cfg)
                msg = (
                    u"Hoàn tất dựng ống từ CAD:\n"
                    u"- Số tuyến: {}\n"
                    u"- Số đoạn ống: {} ({:.1f} m)\n"
                    u"- Phụ kiện tự nối: {} Co (Elbow), {} Tê (Tee), {} Chữ thập (Cross), {} Y 45°, {} Côn thu, {} nối thẳng".format(
                        stats["routes"], stats["pipes"], stats["total_m"],
                        stats["elbows"], stats["tees"], stats["crosses"], stats["wyes"],
                        stats["reducers"], stats["joins"],
                    )
                )
                if cfg.get("text_sized"):
                    msg += u"\n- Ø lấy từ chữ trên bản vẽ: {} tuyến (+{} truyền dọc trục).".format(
                        cfg["text_sized"], cfg.get("text_propagated", 0)
                    )
                if cfg.get("bridged_gaps"):
                    msg += u"\n- Nối thẳng qua {} khe hở van.".format(cfg["bridged_gaps"])
                if cfg.get("elev_conflicts"):
                    msg += u"\n- Cảnh báo: {} mạng có xung đột cao độ chữ (đã dừng lan truyền).".format(cfg["elev_conflicts"])
                if cfg.get("bad_sizes"):
                    msg += u"\n- Cảnh báo cỡ ngoài bảng PipeType: {}.".format(
                        u", ".join("{:g}".format(s) for s in cfg["bad_sizes"])
                    )
                if stats.get("existing_connected"):
                    broken_cnt = len(stats.get("existing_broken_ids") or ())
                    msg += u"\n- Đã nối vào ống Revit có sẵn: {} đầu nối (cắt {} ống cũ cùng System Type).".format(
                        stats["existing_connected"], broken_cnt
                    )
                if stats.get("existing_fail"):
                    msg += u"\n- Không nối được {} đầu vào ống cũ ({}).".format(
                        stats["existing_fail"], _format_reasons(stats.get("existing_fail_reasons") or {})
                    )
                if cfg.get("slope"):
                    msg += u"\n- Dốc {:g}% về {} điểm thoát{}.".format(
                        cfg["slope"] * 100.0, stats["outlets"], u" (đã chọn)" if cfg.get("outlet_pt") else u" (tự chọn)")
                if stats["duplicates"]:
                    msg += u"\n- Bỏ qua {} đoạn trùng ống đã có.".format(stats["duplicates"])
                if stats["pipe_fail"]:
                    msg += u"\n- Không tạo được {} đoạn ống ({}).".format(
                        stats["pipe_fail"], _format_reasons(stats.get("pipe_fail_reasons") or {})
                    )
                if stats.get("resolved_errors"):
                    msg += u"\n- Revit báo {} lỗi, đã tách/xóa phần tử lỗi thay vì hủy cả lần dựng ({}).".format(
                        stats["resolved_errors"], u"; ".join((stats.get("resolved_error_msgs") or [])[:3])
                    )
                if stats.get("layer_map_error"):
                    msg += u"\n- Cảnh báo lưu bảng layer vào RVT: {}".format(stats["layer_map_error"])
                failed_ids = stats["failed_pipe_ids"]
                if stats["failed_knots"]:
                    reason_txt = _format_reasons(stats.get("knot_fail_reasons") or {})
                    msg += u"\n- {} nút KHÔNG nối được ({}); đã chọn sẵn {} ống tại các nút này để kiểm tra.".format(
                        stats["failed_knots"], reason_txt or u"đoạn quá ngắn, góc lạ hoặc >4 ống", len(failed_ids)
                    )
                    try:
                        from System.Collections.Generic import List
                        uidoc.Selection.SetElementIds(List[DB.ElementId](failed_ids))
                    except Exception:
                        pass
                forms.alert(msg, title=title)
            except Exception as ex:
                forms.alert(u"Lỗi khi dựng ống từ CAD:\n{}".format(ex), title=title)
        break
