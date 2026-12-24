# -*- coding: utf-8 -*-
"""Revit CAD Link / ImportInstance geometry & optional ACadSharp DWG scanner.

Compatible with IronPython 2.7 inside pyRevit (Revit 2020 - 2025+).
"""
from __future__ import division

import math
import os

from pyrevit import DB
from unit_converter import feet_to_mm, mm_to_feet
import cad_auto_route_core as core


ACADSHARP_DLL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cad_pdf", "ACadSharp.dll")


def get_cad_link_name(doc, imp):
    """Return user-friendly CAD Link / ImportInstance name."""
    try:
        param = imp.get_Parameter(DB.BuiltInParameter.IMPORT_SYMBOL_NAME)
        if param and param.AsString():
            return param.AsString()
    except Exception:
        pass
    try:
        elem_type = doc.GetElement(imp.GetTypeId())
        if elem_type is not None:
            return DB.Element.Name.__get__(elem_type)
    except Exception:
        pass
    return u"CAD #{}".format(imp.Id.Value if hasattr(imp.Id, "Value") else imp.Id.IntegerValue)


def collect_cad_imports(doc):
    """Collect all ImportInstance elements in doc sorted by display name."""
    items = []
    for imp in DB.FilteredElementCollector(doc).OfClass(DB.ImportInstance):
        items.append((get_cad_link_name(doc, imp), imp))
    items.sort(key=lambda pair: pair[0].lower())
    return items


def resolve_layer_name(doc, geom_obj):
    """Return CAD layer name of a GeometryObject via GraphicsStyle."""
    try:
        gs_id = geom_obj.GraphicsStyleId
        if gs_id and gs_id != DB.ElementId.InvalidElementId:
            gs = doc.GetElement(gs_id)
            if isinstance(gs, DB.GraphicsStyle) and gs.GraphicsStyleCategory is not None:
                return gs.GraphicsStyleCategory.Name or "0"
    except Exception:
        pass
    return "0"


def _xyz_tuple(pt):
    return (float(pt.X), float(pt.Y), float(pt.Z))


def scan_import_geometry(doc, imp, crop_box=None, read_attributes=False, infer_unitless_scale=False):
    """Extract 2D/3D segments and polylines directly from a Revit ImportInstance.

    `crop_box`: optional (min_x, min_y, max_x, max_y) in feet.
    Returns dict:
      {
        'segments': [{'layer': str, 'a': (x,y,z), 'b': (x,y,z)}, ...],
        'polylines': [{'layer': str, 'points': [(x,y,z), ...], 'closed': bool}, ...],
        'texts': [{'text': str, 'pt': (x,y,z), 'layer': str}, ...],
        'by_layer': [{'layer': str, 'count': int, 'total_mm': float}, ...],
      }
    """
    segments = []
    polylines = []
    texts = []

    opts = DB.Options()
    opts.ComputeReferences = False
    opts.IncludeNonVisibleObjects = False
    opts.DetailLevel = DB.ViewDetailLevel.Fine

    min_seg_ft = mm_to_feet(1.0)
    layer_names = {}  # GraphicsStyleId -> layer: thousands of lines share a few styles

    def _layer_of(obj):
        gs_id = obj.GraphicsStyleId
        if gs_id not in layer_names:
            layer_names[gs_id] = resolve_layer_name(doc, obj)
        return layer_names[gs_id]

    def _add_seg(layer, p1, p2, arc=None):
        a = _xyz_tuple(p1)
        b = _xyz_tuple(p2)
        if core.dist_2d(a, b) < min_seg_ft:
            return
        if crop_box and not core.segment_in_crop_2d(a, b, crop_box):
            return
        seg = {"layer": layer, "a": a, "b": b}
        if arc is not None:
            # Kept as a chord for pipe chains; ducts skip it for pairing and read elbows from it.
            seg.update(arc=True, center=_xyz_tuple(arc.Center), radius=arc.Radius)
        segments.append(seg)

    def _walk(geom_elem, depth):
        if geom_elem is None or depth > 6:
            return
        for obj in geom_elem:
            if isinstance(obj, DB.GeometryInstance):
                try:
                    inst_geom = obj.GetInstanceGeometry()
                except Exception:
                    inst_geom = None
                _walk(inst_geom, depth + 1)
                continue

            layer = _layer_of(obj)
            if isinstance(obj, DB.Line):
                if obj.IsBound:
                    _add_seg(layer, obj.GetEndPoint(0), obj.GetEndPoint(1))
            elif isinstance(obj, DB.PolyLine):
                coords = obj.GetCoordinates()
                if coords and coords.Count >= 2:
                    pts = [_xyz_tuple(coords[k]) for k in range(coords.Count)]
                    if crop_box and not core.polyline_in_crop_2d(pts, crop_box):
                        continue
                    closed = core.dist_2d(pts[0], pts[-1]) <= mm_to_feet(15.0)
                    polylines.append({"layer": layer, "points": pts, "closed": closed})
                    for i in range(coords.Count - 1):
                        _add_seg(layer, coords[i], coords[i + 1])
            elif isinstance(obj, DB.Arc):
                if obj.IsBound:
                    _add_seg(layer, obj.GetEndPoint(0), obj.GetEndPoint(1), arc=obj)
            elif isinstance(obj, DB.Curve):
                if obj.IsBound:
                    try:
                        tess = obj.Tessellate()
                    except Exception:
                        tess = None
                    if tess and tess.Count >= 2:
                        for i in range(tess.Count - 1):
                            _add_seg(layer, tess[i], tess[i + 1])

    try:
        root_geom = imp.get_Geometry(opts)
    except Exception:
        root_geom = None
    _walk(root_geom, 0)

    # Optional enrichment from DWG file via ACadSharp (texts & MLINEs) if available
    _enrich_from_dwg_if_available(
        doc, imp, crop_box, segments, polylines, texts,
        read_attributes=read_attributes, infer_unitless_scale=infer_unitless_scale,
    )

    return {
        "segments": segments,
        "polylines": polylines,
        "texts": texts,
        "by_layer": core.summarize_segments_by_layer(segments),
    }


def _resolve_dwg_path(doc, imp):
    try:
        cad_type = doc.GetElement(imp.GetTypeId())
        if cad_type is None:
            return None
        ext_ref = cad_type.GetExternalFileReference()
        if ext_ref is None:
            return None
        model_path = ext_ref.GetAbsolutePath()
        if model_path is None:
            return None
        user_path = DB.ModelPathUtils.ConvertModelPathToUserVisiblePath(model_path)
        if user_path and os.path.isfile(user_path):
            return user_path
    except Exception:
        pass
    return None


def _handle(ent):
    try:
        return int(ent.Handle)
    except Exception:
        return None


def _text_label(ent, is_mtext, xf, layer):
    """Scan record of a DWG TEXT/MTEXT: centre (not insertion point), reading direction, handle."""
    raw_val = core.clean_cad_text(getattr(ent, "Value", None) or u"")
    ins = getattr(ent, "InsertPoint", None)
    if not raw_val or ins is None:
        return None
    info = {"kind": "MTEXT" if is_mtext else "TEXT", "text": raw_val, "insert": (ins.X, ins.Y),
            "height": float(getattr(ent, "Height", 0.0) or 0.0),
            "rotation": float(getattr(ent, "Rotation", 0.0) or 0.0)}
    al = getattr(ent, "AlignmentPoint", None)
    if is_mtext:
        info["dir"] = (al.X, al.Y) if al is not None else None
        info["attach"] = str(getattr(ent, "AttachmentPoint", "TopLeft"))
        info["width"] = float(getattr(ent, "RectangleWidth", 0.0) or 0.0)
    else:
        info["align"] = (al.X, al.Y) if al is not None else None
        info["halign"] = str(getattr(ent, "HorizontalAlignment", "Left"))
        info["valign"] = str(getattr(ent, "VerticalAlignment", "Baseline"))
    try:
        (cx, cy), (ux, uy), half = core.text_label_frame(info)
    except Exception:
        (cx, cy), (ux, uy), half = (ins.X, ins.Y), (1.0, 0.0), 0.0
    reach = half if half > 0.0 else 1.0
    pt = xf(cx, cy, ins.Z)
    far = xf(cx + ux * reach, cy + uy * reach, ins.Z)
    dx, dy = far[0] - pt[0], far[1] - pt[1]
    n = math.hypot(dx, dy)
    return {"text": raw_val, "pt": pt, "layer": layer, "handle": _handle(ent),
            "dir": (dx / n, dy / n) if n > 1e-12 else None, "half_len": n if half > 0.0 else 0.0}


def _enrich_from_dwg_if_available(doc, imp, crop_box, segments, polylines, texts,
                                  read_attributes=False, infer_unitless_scale=False):
    """Best-effort DWG text/MLINE reader using ACadSharp if available on the machine."""
    dwg_path = _resolve_dwg_path(doc, imp)
    if not dwg_path:
        return

    if not os.path.isfile(ACADSHARP_DLL):
        return

    try:
        import clr
        clr.AddReferenceToFileAndPath(ACADSHARP_DLL)
        from ACadSharp.IO import DwgReader, DxfReader
        from ACadSharp.Entities import TextEntity, MText, MLine, Insert, Leader
        from System.IO import File, FileMode, FileAccess, FileShare
    except Exception:
        return
    try:
        from ACadSharp.Entities import MultiLeader, AttributeEntity
    except Exception:
        MultiLeader = None
        AttributeEntity = None

    try:
        tr = imp.GetTotalTransform()
    except Exception:
        return

    # Infer unit scale by comparing DWG bounding box vs Revit ImportInstance bounding box
    scale = 1.0 / 304.8  # default mm -> feet
    try:
        stream = File.Open(dwg_path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite)
        try:
            is_dxf = dwg_path.lower().endswith(".dxf")
            reader = DxfReader(stream) if is_dxf else DwgReader(stream)
            cad_doc = reader.Read()
        finally:
            stream.Close()

        # Check InsUnits if available; for Unitless/Unspecified infer from extents ratio.
        unit_map = {
            "Millimeters": 1.0 / 304.8,
            "Centimeters": 10.0 / 304.8,
            "Meters": 1000.0 / 304.8,
            "Inches": 1.0 / 12.0,
            "Feet": 1.0,
        }
        try:
            ins_u = str(cad_doc.Header.InsUnits)
            if ins_u in unit_map:
                scale = unit_map[ins_u]
            elif infer_unitless_scale:
                bb = imp.get_BoundingBox(None)
                ext_min = getattr(cad_doc.Header, "ModelSpaceExtentsMin", None)
                ext_max = getattr(cad_doc.Header, "ModelSpaceExtentsMax", None)
                if bb is not None and ext_min is not None and ext_max is not None:
                    coords = (float(ext_min.X), float(ext_min.Y), float(ext_max.X), float(ext_max.Y))
                    if max(abs(v) for v in coords) < 1e9:
                        dwg_span = max(abs(coords[2] - coords[0]), abs(coords[3] - coords[1]))
                        rvt_span = max(abs(float(bb.Max.X) - float(bb.Min.X)), abs(float(bb.Max.Y) - float(bb.Min.Y)))
                        if dwg_span > 1e-6 and rvt_span > 1e-6:
                            ratio = rvt_span / dwg_span
                            cand = min(unit_map.values(), key=lambda s: abs(s - ratio))
                            if abs(cand - ratio) <= 0.25 * ratio:
                                scale = cand
        except Exception:
            pass

        def _to_revit_pt(x, y, z=0.0):
            p = tr.OfPoint(DB.XYZ(float(x) * scale, float(y) * scale, float(z) * scale))
            return (float(p.X), float(p.Y), float(p.Z))

        def _insert_xf(ins, outer):
            """Map block-local coords through this Insert (scale, rotation, base point) then `outer`."""
            base = ins.Block.BlockEntity.BasePoint
            ip = ins.InsertPoint
            sx, sy = float(ins.XScale or 1.0), float(ins.YScale or 1.0)
            c, s = math.cos(float(ins.Rotation or 0.0)), math.sin(float(ins.Rotation or 0.0))

            def _xf(x, y, z=0.0):
                lx, ly = (float(x) - base.X) * sx, (float(y) - base.Y) * sy
                return outer(lx * c - ly * s + ip.X, lx * s + ly * c + ip.Y, float(z) + ip.Z)
            return _xf

        def _multileader_label(ent, xf, layer):
            ctx = getattr(ent, "ContextData", None)
            if ctx is None:
                return None
            raw_val = core.clean_cad_text(getattr(ctx, "TextLabel", None) or u"")
            if not raw_val:
                return None
            tloc = getattr(ctx, "TextLocation", None)
            roots = list(getattr(ctx, "LeaderRoots", None) or ())
            arrow = None
            if roots:
                r0 = roots[0]
                lines = list(getattr(r0, "Lines", None) or ())
                if lines:
                    pts = list(getattr(lines[0], "Points", None) or ())
                    if pts:
                        arrow = pts[0]
                if arrow is None:
                    arrow = getattr(r0, "ConnectionPoint", None)
                if tloc is None:
                    tloc = getattr(r0, "ConnectionPoint", None)
            if tloc is None:
                return None
            pt = xf(tloc.X, tloc.Y, getattr(tloc, "Z", 0.0))
            label = {"text": raw_val, "pt": pt, "layer": layer, "handle": _handle(ent)}
            if arrow is not None:
                ap = xf(arrow.X, arrow.Y, getattr(arrow, "Z", 0.0))
                label["leader_pt"] = (ap[0], ap[1], 0.0)
            return label

        raw_texts = []

        def _walk(entities, xf, parent_layer, depth):
            # Many drawings wrap the whole sheet in one block, so read inside Inserts too.
            for ent in entities:
                try:
                    layer = ent.Layer.Name if getattr(ent, "Layer", None) else "0"
                except Exception:
                    layer = "0"
                if layer == "0" and parent_layer:
                    layer = parent_layer  # layer-0 block content takes the insert's layer

                if isinstance(ent, Insert):
                    if depth < 4 and getattr(ent, "Block", None) is not None:
                        try:
                            _walk(ent.Block.Entities, _insert_xf(ent, xf), layer, depth + 1)
                        except Exception:
                            pass
                    if read_attributes:
                        for attr in (getattr(ent, "Attributes", None) or ()):
                            if AttributeEntity is not None and not isinstance(attr, AttributeEntity):
                                continue
                            try:
                                alayer = attr.Layer.Name if getattr(attr, "Layer", None) else layer
                            except Exception:
                                alayer = layer
                            if alayer == "0" and layer:
                                alayer = layer
                            label = _text_label(attr, False, xf, alayer)
                            if label is not None:
                                raw_texts.append(label)
                elif isinstance(ent, (TextEntity, MText)):
                    label = _text_label(ent, isinstance(ent, MText), xf, layer)
                    if label is not None:
                        raw_texts.append(label)
                elif MultiLeader is not None and isinstance(ent, MultiLeader):
                    label = _multileader_label(ent, xf, layer)
                    if label is not None:
                        raw_texts.append(label)
                elif isinstance(ent, Leader):
                    verts = getattr(ent, "Vertices", None)
                    if verts is not None and verts.Count >= 2:
                        assoc = getattr(ent, "AssociatedAnnotation", None)
                        leaders.append({"pts": [xf(v.X, v.Y, v.Z) for v in verts],
                                        "assoc": _handle(assoc) if assoc is not None else None})
                elif isinstance(ent, MLine):
                    verts = getattr(ent, "Vertices", None)
                    if verts and verts.Count >= 2:
                        pts = [xf(v.Position.X, v.Position.Y, v.Position.Z) for v in verts]
                        for i in range(len(pts) - 1):
                            a, b = pts[i], pts[i + 1]
                            if crop_box and not core.segment_in_crop_2d(a, b, crop_box):
                                continue
                            segments.append({"layer": layer, "a": a, "b": b})

        leaders = []
        _walk(cad_doc.Entities, _to_revit_pt, None, 0)
        # A label with a leader names the duct/pipe under its arrow, not beside the text.
        core.attach_leaders_to_texts(raw_texts, leaders)
        for label in raw_texts:
            if crop_box:
                pts_to_check = [label["pt"]]
                if label.get("leader_pt"):
                    pts_to_check.append(label["leader_pt"])
                if not any(crop_box[0] <= p[0] <= crop_box[2] and crop_box[1] <= p[1] <= crop_box[3] for p in pts_to_check):
                    continue
            texts.append(label)
    except Exception:
        return
