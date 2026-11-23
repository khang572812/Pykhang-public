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


ACADSHARP_DLL_CANDIDATES = (
    r"C:\ProgramData\Autodesk\Revit\Addins\2025\VieBIM\ACadSharp.dll",
    r"C:\ProgramData\Autodesk\Revit\Addins\2024\VieBIM\ACadSharp.dll",
)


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


def scan_import_geometry(doc, imp, crop_box=None):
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

    def _add_seg(layer, p1, p2):
        a = _xyz_tuple(p1)
        b = _xyz_tuple(p2)
        if core.dist_2d(a, b) < min_seg_ft:
            return
        if crop_box and not core.segment_in_crop_2d(a, b, crop_box):
            return
        segments.append({"layer": layer, "a": a, "b": b})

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

            layer = resolve_layer_name(doc, obj)
            if isinstance(obj, DB.Line):
                if obj.IsBound:
                    _add_seg(layer, obj.GetEndPoint(0), obj.GetEndPoint(1))
            elif isinstance(obj, DB.PolyLine):
                coords = obj.GetCoordinates()
                if coords and coords.Count >= 2:
                    pts = [_xyz_tuple(coords[k]) for k in range(coords.Count)]
                    if crop_box:
                        if not any(
                            (crop_box[0] <= p[0] <= crop_box[2] and crop_box[1] <= p[1] <= crop_box[3])
                            for p in pts
                        ):
                            continue
                    closed = core.dist_2d(pts[0], pts[-1]) <= mm_to_feet(15.0)
                    polylines.append({"layer": layer, "points": pts, "closed": closed})
                    for i in range(coords.Count - 1):
                        _add_seg(layer, coords[i], coords[i + 1])
            elif isinstance(obj, DB.Arc):
                if obj.IsBound:
                    _add_seg(layer, obj.GetEndPoint(0), obj.GetEndPoint(1))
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
    _enrich_from_dwg_if_available(doc, imp, crop_box, segments, polylines, texts)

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


def _enrich_from_dwg_if_available(doc, imp, crop_box, segments, polylines, texts):
    """Best-effort DWG text/MLINE reader using ACadSharp if available on the machine."""
    dwg_path = _resolve_dwg_path(doc, imp)
    if not dwg_path:
        return

    dll_path = None
    for cand in ACADSHARP_DLL_CANDIDATES:
        if os.path.isfile(cand):
            dll_path = cand
            break
    if not dll_path:
        return

    try:
        import clr
        clr.AddReferenceToFileAndPath(dll_path)
        from ACadSharp.IO import DwgReader
        from ACadSharp.Entities import TextEntity, MText, MLine
        from System.IO import File, FileMode, FileAccess, FileShare
    except Exception:
        return

    try:
        tr = imp.GetTotalTransform()
    except Exception:
        return

    # Infer unit scale by comparing DWG bounding box vs Revit ImportInstance bounding box
    scale = 1.0 / 304.8  # default mm -> feet
    try:
        stream = File.Open(dwg_path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite)
        try:
            reader = DwgReader(stream)
            cad_doc = reader.Read()
        finally:
            stream.Close()

        # Check InsUnits if available
        try:
            ins_u = str(cad_doc.Header.InsUnits)
            unit_map = {
                "Millimeters": 1.0 / 304.8,
                "Centimeters": 10.0 / 304.8,
                "Meters": 1000.0 / 304.8,
                "Inches": 1.0 / 12.0,
                "Feet": 1.0,
            }
            if ins_u in unit_map:
                scale = unit_map[ins_u]
        except Exception:
            pass

        def _to_revit_pt(x, y, z=0.0):
            p = tr.OfPoint(DB.XYZ(float(x) * scale, float(y) * scale, float(z) * scale))
            return (float(p.X), float(p.Y), float(p.Z))

        for ent in cad_doc.Entities:
            try:
                layer = ent.Layer.Name if getattr(ent, "Layer", None) else "0"
            except Exception:
                layer = "0"

            if isinstance(ent, (TextEntity, MText)):
                raw_val = getattr(ent, "Value", None) or ""
                ins_pt = getattr(ent, "InsertPoint", None)
                if raw_val and ins_pt is not None:
                    rpt = _to_revit_pt(ins_pt.X, ins_pt.Y, ins_pt.Z)
                    if crop_box and not (crop_box[0] <= rpt[0] <= crop_box[2] and crop_box[1] <= rpt[1] <= crop_box[3]):
                        continue
                    texts.append({"text": raw_val, "pt": rpt, "layer": layer})
            elif isinstance(ent, MLine):
                verts = getattr(ent, "Vertices", None)
                if verts and verts.Count >= 2:
                    pts = [_to_revit_pt(v.Position.X, v.Position.Y, v.Position.Z) for v in verts]
                    for i in range(len(pts) - 1):
                        a, b = pts[i], pts[i + 1]
                        if crop_box and not core.segment_in_crop_2d(a, b, crop_box):
                            continue
                        segments.append({"layer": layer, "a": a, "b": b})
    except Exception:
        return
