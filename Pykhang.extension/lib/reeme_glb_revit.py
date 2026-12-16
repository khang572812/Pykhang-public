# -*- coding: utf-8 -*-
"""Export the active 3D view to GLB for REEME BIM VIEW (Revit side of reeme_glb.py).

Geometry comes from CustomExporter, so only what the view shows is written (section box,
hidden elements, visibility). Coordinates: Revit internal feet, Z-up -> glTF metres, Y-up.
Read-only: no Transaction.
"""
import os
import json
import time
from collections import OrderedDict

from pyrevit import DB
from System import Array, Byte, String
from System.Diagnostics import Process, ProcessStartInfo
from System.IO import BinaryWriter, File, FileMode, MemoryStream

import reeme_glb
import reeme_mesh

LINE_STYLES = (DB.DisplayStyle.HLR, DB.DisplayStyle.Wireframe)
SKIPPED = set(int(c) for c in (DB.BuiltInCategory.OST_Levels, DB.BuiltInCategory.OST_Grids,
                               DB.BuiltInCategory.OST_Cameras, DB.BuiltInCategory.OST_SectionBox))
LEVEL_PARAMS = (DB.BuiltInParameter.RBS_START_LEVEL_PARAM, DB.BuiltInParameter.FAMILY_LEVEL_PARAM,
                DB.BuiltInParameter.INSTANCE_REFERENCE_LEVEL_PARAM, DB.BuiltInParameter.SCHEDULE_LEVEL_PARAM)
SYSTEM_PARAMS = (DB.BuiltInParameter.RBS_PIPING_SYSTEM_TYPE_PARAM, DB.BuiltInParameter.RBS_DUCT_SYSTEM_TYPE_PARAM)
PROGRESS_EVERY = 0.25  # seconds between progress callbacks (each one repaints the bar)


class Cancelled(Exception):
    """The user pressed Cancel; no output file is left behind."""


def _rgb(colour):
    return (int(colour.Red), int(colour.Green), int(colour.Blue)) if colour is not None and colour.IsValid else None


def _surface(settings):
    if settings.SurfaceForegroundPatternId == DB.ElementId.InvalidElementId:
        return None
    return _rgb(settings.SurfaceForegroundPatternColor)


class _ViewColours(object):
    """Colour sources of one view, read once: filters in view order, system types cached."""

    def __init__(self, doc, view):
        self.doc, self.view = doc, view
        self.shaded = view.DisplayStyle not in LINE_STYLES
        self.filters = []
        for fid in view.GetOrderedFilters():
            if not view.GetFilterVisibility(fid) or not view.GetIsFilterEnabled(fid):
                continue
            settings = view.GetFilterOverrides(fid)
            line, surface = _rgb(settings.ProjectionLineColor), _surface(settings)
            if not (line or surface):
                continue
            item = doc.GetElement(fid)
            host_only = isinstance(item, DB.SelectionFilterElement)
            if host_only:
                test = (lambda ids: lambda e: e.Id.Value in ids)(set(i.Value for i in item.GetElementIds()))
            else:
                categories = set(c.Value for c in item.GetCategories())
                rule = item.GetElementFilter()
                test = (lambda cats, rule: lambda e: e.Category.Id.Value in cats
                        and (rule is None or rule.PassesFilter(e)))(categories, rule)
            self.filters.append((item.Name, line, surface, test, host_only))
        self.systems = {}

    def system(self, element):
        doc = element.Document
        for bip in SYSTEM_PARAMS:
            param = element.get_Parameter(bip)
            if param is None or not param.HasValue or param.StorageType != DB.StorageType.ElementId:
                continue
            sid = param.AsElementId()
            key = (doc.PathName or doc.Title, sid.Value)  # ids repeat across linked files
            if key not in self.systems:
                st = doc.GetElement(sid)
                line = _rgb(st.LineColor) if st is not None and hasattr(st, "LineColor") else None
                self.systems[key] = (DB.Element.Name.GetValue(st), line) if st is not None else None
            if self.systems[key]:
                return self.systems[key]
        return None

    def element(self, element, linked=False):
        """(override, matching filters, system) for reeme_glb.pick_color.

        linked: the element lives in a Revit link. Per-element overrides and selection
        filters of the view hold host ids, so only category/rule filters apply to it.
        """
        if linked:
            override = (None, None)
        else:
            settings = self.view.GetElementOverrides(element.Id)
            override = (_rgb(settings.ProjectionLineColor), _surface(settings))
        matched = []
        for name, line, surface, test, host_only in self.filters:
            if (not linked or not host_only) and test(element):
                matched.append((name, line, surface))
        return override, matched, self.system(element)


def _level(doc, element):
    level_id = element.LevelId
    for bip in LEVEL_PARAMS:
        if level_id != DB.ElementId.InvalidElementId:
            break
        param = element.get_Parameter(bip)
        if param is not None and param.StorageType == DB.StorageType.ElementId:
            level_id = param.AsElementId()
    level = doc.GetElement(level_id) if level_id != DB.ElementId.InvalidElementId else None
    return level.Name if level is not None else None


def _type_name(doc, element):
    element_type = doc.GetElement(element.GetTypeId())
    if element_type is None:
        return None
    family = getattr(element_type, "FamilyName", "")
    name = DB.Element.Name.GetValue(element_type)
    return u"{}: {}".format(family, name) if family else name


_GROUP_LABELS = {}
# Group order of the Properties palette (the API exposes no order); groups not listed follow.
_GROUP_ORDER = [getattr(DB.GroupTypeId, name).TypeId for name in (
    "Constraints", "Construction", "Graphics", "Materials", "Text", "Geometry", "Mechanical",
    "MechanicalAirflow", "MechanicalLoads", "Plumbing", "FireProtection", "Electrical",
    "ElectricalEngineering", "Insulation", "Lining", "IdentityData", "Data", "Phasing", "Ifc",
    "General") if hasattr(DB.GroupTypeId, name)]


def _text(param, units):
    if param.StorageType == DB.StorageType.String:
        return param.AsString()
    if param.StorageType == DB.StorageType.Double:
        # forEditing=True matches the palette ("2950.0"); AsValueString groups digits ("2,950").
        return DB.UnitFormatUtils.Format(units, param.Definition.GetDataType(), param.AsDouble(), True)
    return param.AsValueString()


def _parameters(element, units):
    """Instance parameters as the Properties palette shows them: {group label: {name: text}}.

    Values are display strings in project units; empty values are left out.
    """
    found = {}
    for param in element.GetOrderedParameters():
        if not param.HasValue:
            continue
        try:
            value = _text(param, units)
        except Exception:  # a spec UnitFormatUtils rejects: keep Revit's own text
            value = param.AsValueString()
        if value is None or value == "":
            continue
        found.setdefault(param.Definition.GetGroupTypeId().TypeId, []).append((param.Definition.Name, value))
    groups = OrderedDict()
    rank = lambda key: _GROUP_ORDER.index(key) if key in _GROUP_ORDER else len(_GROUP_ORDER)
    for key in sorted(found, key=rank):
        if key not in _GROUP_LABELS:
            _GROUP_LABELS[key] = DB.LabelUtils.GetLabelForGroup(DB.ForgeTypeId(key)) if key else u"Khác"
        groups[_GROUP_LABELS[key]] = OrderedDict(found[key])
    return groups


def _property_order(keys):
    # Match IronPython dict iteration for unranked groups, including ties.
    groups = {}
    for key in keys:
        groups.setdefault(key, None)
    rank = lambda key: _GROUP_ORDER.index(key) if key in _GROUP_ORDER else len(_GROUP_ORDER)
    return Array[String](sorted(groups, key=rank))


class _Properties(object):
    """Export-local readers. Linked documents may use different units."""
    def __init__(self):
        self.documents = {}
        self.reason = None
        self.count = 0
        try:
            self.factory = reeme_mesh.property_reader()
        except Exception as error:
            self.factory = None
            self.reason = unicode(error)

    def read(self, doc, element):
        self.references = None
        if doc not in self.documents:
            self.documents[doc] = (doc.GetUnits(), None)
        units, reader = self.documents[doc]
        if self.factory is not None:
            try:
                if reader is None:
                    reader = self.factory(units, _property_order)
                    self.documents[doc] = (units, reader)
                text = reader.Read(element)
                self.references = reader.References
                result = reeme_glb.EncodedParameters(text) if text else None
                self.count += 1
                return result
            except Exception as error:
                # Discard this element's entire partial result and retry in Python.
                self.factory = None
                self.reason = unicode(error)
        return _parameters(element, units)

    @property
    def hits(self):
        return sum(reader.Hits for units, reader in self.documents.values() if reader is not None)


def _link_document(node):
    """Linked file a LinkNode draws (nested links too): its element ids resolve there."""
    return node.GetDocument()


def _element_count(doc, view):
    """Elements the view shows, links included: an estimate for the progress bar."""
    total = DB.FilteredElementCollector(doc, view.Id).WhereElementIsNotElementType().GetElementCount()
    links = DB.FilteredElementCollector(doc, view.Id).OfClass(DB.RevitLinkInstance).ToElementIds()
    for link_id in links:
        try:  # host view filtered to one link (Revit 2024+)
            total += DB.FilteredElementCollector(doc, view.Id, link_id) \
                .WhereElementIsNotElementType().GetElementCount()
        except Exception:
            linked = doc.GetElement(link_id).GetLinkDocument()
            if linked is not None:
                total += DB.FilteredElementCollector(linked).WhereElementIsNotElementType().GetElementCount()
    return total


class _Part(object):
    __slots__ = ("pos", "idx", "pw", "iw", "nv", "nt", "lo", "hi")

    def __init__(self):
        self.pos, self.idx = MemoryStream(), MemoryStream()
        self.pw, self.iw = BinaryWriter(self.pos), BinaryWriter(self.idx)
        self.nv = self.nt = 0
        self.lo, self.hi = [1e30] * 3, [-1e30] * 3


def _gltf_matrix(frame):
    """Column-major C * frame * inverse(C), C converts feet Z-up to metres Y-up."""
    x, y, z, o = frame.BasisX, frame.BasisY, frame.BasisZ, frame.Origin
    return [x.X, x.Z, -x.Y, 0, z.X, z.Z, -z.Y, 0, -y.X, -y.Z, y.Y, 0,
            o.X * 0.3048, o.Z * 0.3048, -o.Y * 0.3048, 1]


def _mesh_transform(current, stack):
    """Use one frame for all parts, including nested symbols and linked files."""
    world = stack[-1]
    if "depth" not in current:
        return world
    if "frame" not in current:
        depth = current["depth"]
        try:
            # Prefer the actual instance callback. Some cut families arrive in
            # document coordinates with no instance callback at all.
            frame = stack[depth] if len(stack) > depth else world.Multiply(current["element"].GetTransform())
            if not frame.IsConformal:
                raise ValueError("Non-conformal instance")
            inverse = frame.Inverse
            matrix = _gltf_matrix(frame)
        except Exception:
            del current["depth"]
            return world
        current.update(frame=frame, inverse=inverse, matrix=matrix)
    if world is current["frame"]:
        return DB.Transform.Identity
    return current["inverse"].Multiply(world)


def _cached_node(saved, meshes):
    if saved.Mesh not in meshes:
        meshes[saved.Mesh] = [
            dict(rgb=tuple(p.Rgb), alpha=p.Alpha, nv=int(p.Pos.Length // 12), nt=int(p.Idx.Length // 12),
                 min=list(p.Min), max=list(p.Max), data=(p.Pos, p.Idx)) for p in saved.Parts
        ]
    node = {"extras": reeme_glb.EncodedExtras(saved.Extras), "parts": meshes[saved.Mesh]}
    if saved.Matrix is not None:
        matrix = list(saved.Matrix)
        matrix[3::4] = [0, 0, 0, 1]
        node["matrix"] = matrix
    return node


class _Context(DB.IExportContext):
    def __init__(self, doc, colours, level_of_detail=-1, progress=None, total=0, sources=None):
        self.doc, self.colours = doc, colours
        self.properties = _Properties()
        self.delta = None
        self.writer = reeme_mesh.Writer()
        try:
            self.pool = reeme_mesh.geometry_pool()
            self.pool_error = None
        except Exception as error:
            self.pool, self.pool_error = None, unicode(error)
        self.parameter_seconds = 0.0
        # Optional list filled with (element, document, transform, linked) for each written node.
        self.sources = sources
        self.level_of_detail = level_of_detail
        self.transforms = [DB.Transform.Identity]
        # Element ids inside OnLinkBegin/End belong to the linked file, not to `doc`.
        self.docs = [doc]
        self.nodes, self.current, self.material = [], None, (None, 1.0)
        # progress(done, total) -> True to cancel; total is an estimate (links add more).
        self.progress, self.total, self.done, self.cancelled, self.last = progress, total, 0, False, 0.0

    def Start(self): return True
    def Finish(self): pass
    def IsCanceled(self): return self.cancelled

    def _tick(self):
        self.done += 1
        if self.progress is None or self.cancelled:
            return
        now = time.time()
        if now - self.last >= PROGRESS_EVERY:
            self.last = now
            self.cancelled = bool(self.progress(min(self.done, self.total), self.total))
    def OnViewBegin(self, node):
        # Fewer facets on curved faces (round pipes, bolts) when below Revit's default.
        if self.level_of_detail >= 0:
            node.LevelOfDetail = self.level_of_detail
        return DB.RenderNodeAction.Proceed

    def OnViewEnd(self, element_id): pass
    def OnFaceBegin(self, node): return DB.RenderNodeAction.Proceed
    def OnFaceEnd(self, node): pass
    def OnRPC(self, node): pass
    def OnLight(self, node): pass

    def OnElementBegin(self, element_id):
        self._tick()
        if self.cancelled:
            self.current = None
            return DB.RenderNodeAction.Skip
        source = self.docs[-1]
        element = source.GetElement(element_id)
        category = element.Category if element is not None else None
        if category is None or category.CategoryType != DB.CategoryType.Model or category.Id.Value in SKIPPED:
            self.current = None
            return DB.RenderNodeAction.Skip
        linked = len(self.docs) > 1
        stamp = None
        if self.delta is not None:
            stamp = self.delta.Identify(element, self.transforms[-1], linked)
            saved = self.delta.Lookup(stamp)
            if saved >= 0:
                self.current = None
                self.nodes.append(saved)
                if self.sources is not None:
                    self.sources.append((element, source, self.transforms[-1], linked))
                return DB.RenderNodeAction.Skip
        override, filters, system = self.colours.element(element, linked)
        self.current = {"element": element, "doc": source, "linked": linked, "override": override,
                        "filters": filters, "system": system, "parts": {},
                        "transform": self.transforms[-1]}
        self.current["stamp"] = stamp
        if self.pool is not None and isinstance(element, DB.FamilyInstance):
            self.current["depth"] = len(self.transforms)
        return DB.RenderNodeAction.Proceed

    def OnElementEnd(self, element_id):
        current, self.current = self.current, None
        if not current or not current["parts"]:
            return
        element, system, source = current["element"], current["system"], current["doc"]
        started = time.time()
        parameters = self.properties.read(source, element)
        self.parameter_seconds += time.time() - started
        extras = {"uniqueId": element.UniqueId, "elementId": int(element.Id.Value), "category": element.Category.Name,
                  "level": _level(source, element), "typeName": _type_name(source, element),
                  "system": system[0] if system else None, "colorSource": current["source"],
                  "systemLineColor": list(system[1]) if system and system[1] else None,
                  # Linked elements cannot be changed from the host file.
                  "linkDocument": source.Title if current["linked"] else None,
                  "parameters": parameters or None}
        parts = [dict(rgb=key[0], alpha=key[1], nv=p.nv, nt=p.nt, min=p.lo, max=p.hi, data=(p.pos, p.idx))
                 for key, p in current["parts"].items()]
        node = {"extras": dict((k, v) for k, v in extras.items() if v is not None), "parts": parts}
        if "matrix" in current:
            node["matrix"] = current["matrix"]
        self.nodes.append(node)
        if self.delta is not None:
            self.delta.Record(current["stamp"], self.properties.references)
        if self.sources is not None:
            self.sources.append((element, source, current["transform"], current["linked"]))

    def OnInstanceBegin(self, node):
        self.transforms.append(self.transforms[-1].Multiply(node.GetTransform()))
        return DB.RenderNodeAction.Proceed

    def OnInstanceEnd(self, node): self.transforms.pop()

    def OnLinkBegin(self, node):
        self.transforms.append(self.transforms[-1].Multiply(node.GetTransform()))
        self.docs.append(_link_document(node))
        return DB.RenderNodeAction.Proceed

    def OnLinkEnd(self, node):
        self.transforms.pop()
        self.docs.pop()

    def OnMaterial(self, node):
        self.material = (_rgb(node.Color), 1.0 - float(node.Transparency))

    def OnPolymesh(self, mesh):
        current = self.current
        if current is None:
            return
        rgb, source = reeme_glb.pick_color(self.colours.shaded, current["override"], current["filters"],
                                           current["system"], self.material[0])
        current["source"] = source
        key = (rgb, round(self.material[1], 3))
        part = current["parts"].get(key)
        if part is None:
            part = current["parts"][key] = self.writer.new_part(_Part)
        self.writer.append(part, mesh, _mesh_transform(current, self.transforms))


def export_view(doc, view, path, level_of_detail=-1, progress=None, sources=None, stats=None):
    """Write `view` to `path` as GLB. Returns (element count, triangle count).

    level_of_detail: ViewNode.LevelOfDetail (0..15), or -1 for Revit's default tessellation.
    progress: optional callable(done, total) called a few times a second while Revit reads
    geometry; returning True stops the export and raises Cancelled before `path` is written.
    stats: optional counters. Set incremental=True to request a verified prior snapshot,
    force_full=True to bypass it. Commit the returned checkpoint only after successful delivery.
    sources: optional list; receives (element, document, transform, linked) for every GLB node,
    in node order, where transform maps the element's document to host coordinates.
    """
    total = _element_count(doc, view)
    context =_Context(doc, _ViewColours(doc, view), level_of_detail, progress, total, sources)
    if stats is not None and stats.get("incremental"):
        try:
            context.delta = reeme_mesh.begin_update(doc, view, level_of_detail, bool(stats.get("force_full")))
        except Exception as error:
            stats["cache_error"] = unicode(error)
    started = time.time()
    delta = context.delta
    copied = False
    try:
        exporter = DB.CustomExporter(doc, context)
        exporter.IncludeGeometricObjects = False
        exporter.ShouldStopOnError = False
        try:
            exporter.Export(view)
        finally:
            context.writer.flush()
        if delta is not None and not context.cancelled:
            copied = delta.CopyUnchanged(path, len(context.nodes))
            if not copied and delta.Reused:
                meshes = {}
                for i, node in enumerate(context.nodes):
                    if not isinstance(node, dict):
                        context.nodes[i] = _cached_node(delta.Read(node), meshes)
    finally:
        if delta is not None:
            delta.CloseReader()
    if stats is not None:
        stats.update(export=time.time() - started, mesh=context.writer.seconds,
                     parameters=context.parameter_seconds, native=context.writer.count,
                     parallel=context.writer.parallel, fallback=context.writer.reason,
                     batched=context.writer.batched, batches=context.writer.batches,
                     property_count=context.properties.count, format_hits=context.properties.hits,
                     property_fallback=context.properties.reason)
    if context.cancelled:
        raise Cancelled()
    payload = []
    if stats is not None:
        stats["pool_error"] = context.pool_error
    if copied:
        stats.update(checkpoint=delta, shared_meshes=delta.Shared, saved_bytes=delta.SavedBytes)
        return len(context.nodes), delta.Triangles
    json_bytes, bin_length = reeme_glb.gltf_json(context.nodes, "Pykhang REEME GLB",
                                                payload, context.pool, stats)
    head, padding = reeme_glb.glb_head(json_bytes, bin_length)
    stream = File.Open(path, FileMode.Create)
    try:
        writer = BinaryWriter(stream)
        writer.Write(Array[Byte](bytearray(head)))
        for pair in payload:
            for data in pair:
                data.WriteTo(stream)
        writer.Write(Array[Byte](bytearray(padding)))
        writer.Flush()
    finally:
        stream.Close()
    triangles = sum(part["nt"] for node in context.nodes for part in node["parts"])
    if context.delta is not None:
        context.delta.SetSummary(triangles, stats["shared_meshes"], stats["saved_bytes"])
        stats["checkpoint"] = context.delta
    return len(context.nodes), triangles


def _remove(*paths):
    for path in paths:
        if os.path.exists(path):
            os.remove(path)


def _pack_blocks(script, modules, source, target, cache, force, cancelled):
    info = ProcessStartInfo("node.exe")
    info.UseShellExecute, info.CreateNoWindow = False, True
    for arg in (script, source, target, cache, modules, "full" if force else "update"):
        info.ArgumentList.Add(arg)
    info.RedirectStandardError = info.RedirectStandardOutput = True
    process = Process.Start(info)
    try:
        out, err = process.StandardOutput.ReadToEndAsync(), process.StandardError.ReadToEndAsync()
        while not process.WaitForExit(int(PROGRESS_EVERY * 1000)):
            if cancelled is not None and cancelled():
                process.Kill(True)
                process.WaitForExit()
                _remove(target)
                raise Cancelled()
        process.WaitForExit()
        if process.ExitCode != 0:
            raise RuntimeError(err.Result.strip()[-300:] or "Meshopt")
        return json.loads(out.Result)
    finally:
        process.Dispose()


def compress_update(tool, source, target, stats, cancelled=None):
    """Use content-addressed Meshopt blocks. Fall back to the original CLI."""
    checkpoint = stats.get("checkpoint")
    if checkpoint is not None:
        script = os.path.join(os.environ["APPDATA"], "Pykhang", "tools", "reeme-mesh", "v96", "pack.mjs")
        modules = os.path.dirname(os.path.dirname(tool))
        try:
            stats["pack"] = _pack_blocks(script, modules, source, target, checkpoint.PackedPath,
                                         stats.get("force_full"), cancelled)
            return None
        except Cancelled:
            raise
        except Exception as error:
            stats["pack_error"] = unicode(error)
            _remove(target)
    return compress(tool, source, target, cancelled)


def compress(tool, source, target, cancelled=None):
    """weld + meshopt (16-bit positions) with gltf-transform. Returns an error text or None.

    cancelled: optional callable polled a few times a second; returning True kills
    gltf-transform, removes its partial files and raises Cancelled.
    """
    welded = source + ".weld.glb"
    for args in (u'weld "{}" "{}"'.format(source, welded),
                 u'meshopt "{}" "{}" --quantize-position 16'.format(welded, target)):
        info = ProcessStartInfo("cmd.exe", u'/c ""{}" {}"'.format(tool, args))
        info.UseShellExecute, info.CreateNoWindow = False, True
        info.RedirectStandardError = info.RedirectStandardOutput = True
        process = Process.Start(info)
        # Read both pipes in the background so a full pipe never blocks the child.
        out, err = process.StandardOutput.ReadToEndAsync(), process.StandardError.ReadToEndAsync()
        while not process.WaitForExit(int(PROGRESS_EVERY * 1000)):
            if cancelled is not None and cancelled():
                process.Kill(True)  # cmd.exe and the node process under it
                process.WaitForExit()
                _remove(welded, target)
                raise Cancelled()
        process.WaitForExit()
        if process.ExitCode != 0:
            output = out.Result + err.Result
            return output.strip()[-400:] or u"gltf-transform lỗi {}".format(process.ExitCode)
    _remove(welded)
    return None
