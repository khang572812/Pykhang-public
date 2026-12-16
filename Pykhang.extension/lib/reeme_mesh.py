# -*- coding: utf-8 -*-
"""Optional Windows x64 mesh accelerator for the REEME exporter."""
from System import Environment, Single, UInt32
from System.Diagnostics import Stopwatch
from System.IO import Path


def _reference():
    import clr
    path = Path.Combine(Environment.GetEnvironmentVariable("APPDATA"), r"Pykhang\tools\reeme-mesh\v96\ReemeMesh.dll")
    from System.Reflection import Assembly
    clr.AddReference(Assembly.LoadFrom(path))


def begin_update(doc, view, quality, force):
    _reference()
    from Pykhang.Reeme import ExportDelta
    return ExportDelta(doc, view, quality, force)


def geometry_pool():
    _reference()
    from Pykhang.Reeme import GeometryPool
    return GeometryPool()


def property_reader():
    _reference()
    from Pykhang.Reeme import PropertyReader
    return PropertyReader


def _load():
    _reference()
    from Pykhang.Reeme import MeshWriter
    return MeshWriter()


class Writer(object):
    def __init__(self):
        self.seconds = 0.0
        self.reason = None
        self.native = None
        self.count = 0
        self.parallel = self.batched = self.batches = 0
        try:
            self.native = _load()
        except Exception as error:
            self.reason = unicode(error)

    def new_part(self, fallback):
        return self.native.NewPart() if self.native is not None else fallback()

    def flush(self):
        if self.native is not None:
            started = Stopwatch.GetTimestamp()
            self.native.Flush()
            self.parallel = self.native.ParallelMeshes
            self.batched = self.native.BatchedMeshes
            self.batches = self.native.BatchCount
            self.seconds += (Stopwatch.GetTimestamp() - started) / float(Stopwatch.Frequency)

    def append(self, part, mesh, transform):
        started = Stopwatch.GetTimestamp()
        if self.native is not None:
            try:
                self.native.Queue(part, mesh, transform)
                self.count += 1
            except Exception as error:
                # A capture failure can be retried while this Revit mesh is alive.
                # A failed background batch must abort before the GLB is written.
                self.flush()
                self.native = None
                self.reason = unicode(error)
                started = Stopwatch.GetTimestamp()
        if self.native is None:
            _legacy(part, mesh, transform)
            part.nv += mesh.NumberOfPoints
            part.nt += mesh.NumberOfFacets
        self.seconds += (Stopwatch.GetTimestamp() - started) / float(Stopwatch.Frequency)


def _legacy(part, mesh, transform):
    base, pw, lo, hi = part.nv, part.pw, part.lo, part.hi
    for point in mesh.GetPoints():
        q = transform.OfPoint(point)
        for axis, value in enumerate((q.X * 0.3048, q.Z * 0.3048, -q.Y * 0.3048)):
            pw.Write(Single(value))
            if value < lo[axis]: lo[axis] = value
            if value > hi[axis]: hi[axis] = value
    iw = part.iw
    for facet in mesh.GetFacets():
        iw.Write(UInt32(base + facet.V1))
        iw.Write(UInt32(base + facet.V2))
        iw.Write(UInt32(base + facet.V3))
