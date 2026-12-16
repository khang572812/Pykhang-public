# -*- coding: utf-8 -*-
"""MEP connectors of the elements in a REEME GLB, written as <glb name>.connections.json.

Coordinates and units match the GLB geometry (reeme_glb_revit): Revit internal feet, Z-up,
through the element's link transform -> glTF metres, Y-up (x, z, -y). Sizes are in mm.
The top part has no Revit import so tests can run it; read_elements needs the Revit API.

File layout:
{"version": 1, "model": doc title, "exported_at": ISO time,
 "elements": [{"uid", "elementId", "category", ["linkDocument"],
               "connectors": [{"index", "origin", "direction", "shape", "size", "domain",
                               "system", "connected_to": [{"uid", "connector_index"}]}]}]}
"""
import datetime
import io
import json
import os

FEET = 0.3048
MM_PER_FOOT = 304.8
VERSION = 1


def connections_path(glb_path):
    """foo/bar.glb -> foo/bar.connections.json"""
    return os.path.splitext(glb_path)[0] + ".connections.json"


def gltf_point(x, y, z):
    """Revit feet (Z-up) -> glTF metres (Y-up), like reeme_glb_revit.OnPolymesh."""
    return [round(x * FEET, 6), round(z * FEET, 6), round(-y * FEET, 6)]


def gltf_vector(x, y, z):
    """Direction in the same axes as gltf_point, unscaled."""
    return [round(x, 6), round(z, 6), round(-y, 6)]


def size_mm(shape, radius=None, width=None, height=None):
    """Connector size in mm from Revit feet: {"diameter"} or {"width", "height"}; None if unknown."""
    if shape == "Round" and radius is not None:
        return {"diameter": round(radius * 2.0 * MM_PER_FOOT, 2)}
    if width is not None and height is not None:
        return {"width": round(width * MM_PER_FOOT, 2), "height": round(height * MM_PER_FOOT, 2)}
    return None


def iso_now():
    """Local time with UTC offset, seconds precision."""
    now = datetime.datetime.now().replace(microsecond=0)
    try:
        return now.astimezone().isoformat()
    except (AttributeError, TypeError, ValueError):  # IronPython 2.7: naive time only
        return now.isoformat()


def build_document(model, elements, exported_at=None):
    return {"version": VERSION, "model": model, "exported_at": exported_at or iso_now(), "elements": elements}


def write_document(path, document):
    """Write through a temporary file so a failed write never leaves half a JSON."""
    temporary = path + ".tmp"
    with io.open(temporary, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(document, ensure_ascii=False, separators=(",", ":")))
    if os.path.exists(path):
        os.remove(path)
    os.rename(temporary, path)


# ---- Revit side -------------------------------------------------------------------------

def _enum_name(value):
    text = str(value)
    return text.rsplit(".", 1)[-1]


def _optional(read):
    try:
        return read()
    except Exception:
        return None


class _Reader(object):
    """Reads connectors of one element at a time; Revit enums and masks resolved once."""

    def __init__(self):
        from pyrevit import DB
        import conn_utils
        self.DB, self.conn_utils = DB, conn_utils
        # Physical = End | Curve; Logical / Reference connectors are left out.
        self.physical = int(DB.ConnectorType.End) | int(DB.ConnectorType.Curve) | int(DB.ConnectorType.Physical)

    def _connected_to(self, connector, element_id):
        found = []
        for ref in connector.AllRefs:
            owner = ref.Owner
            if owner is None or owner.Id == element_id or isinstance(owner, self.DB.MEPSystem):
                continue
            if not int(ref.ConnectorType) & self.physical:
                continue
            found.append({"uid": owner.UniqueId, "connector_index": int(ref.Id)})
        return found

    def _connector(self, connector, transform, element_id):
        origin = transform.OfPoint(connector.Origin)
        basis = _optional(lambda: transform.OfVector(connector.CoordinateSystem.BasisZ))
        shape = _optional(lambda: _enum_name(connector.Shape))
        if shape == "Round":
            size = _optional(lambda: size_mm(shape, radius=connector.Radius))
        else:
            size = _optional(lambda: size_mm(shape, width=connector.Width, height=connector.Height))
        system = _optional(lambda: connector.MEPSystem.Name if connector.MEPSystem is not None else None)
        return {"index": int(connector.Id),
                "origin": gltf_point(origin.X, origin.Y, origin.Z),
                "direction": gltf_vector(basis.X, basis.Y, basis.Z) if basis is not None else None,
                "shape": shape, "size": size, "domain": _optional(lambda: _enum_name(connector.Domain)),
                "system": system, "connected_to": self._connected_to(connector, element_id)}

    def element(self, element, transform, linked_title=None):
        """Record for one element, or None when it has no physical connectors."""
        connectors = self.conn_utils.get_all_connectors(element)
        if not connectors:
            return None
        record = {"uid": element.UniqueId, "elementId": int(element.Id.Value),
                  "category": element.Category.Name if element.Category is not None else None}
        if linked_title:
            record["linkDocument"] = linked_title
        record["connectors"] = [self._connector(c, transform, element.Id) for c in connectors]
        return record


def read_elements(sources):
    """sources: (element, document, transform, linked) from reeme_glb_revit.export_view.

    Returns (records, skipped): an element whose connectors cannot be read is skipped and counted.
    """
    reader = _Reader()
    records, skipped = [], 0
    for element, document, transform, linked in sources:
        try:
            record = reader.element(element, transform, document.Title if linked else None)
        except Exception:
            skipped += 1
            continue
        if record is not None:
            records.append(record)
    return records, skipped


def export(glb_path, model, sources):
    """Write the connections file beside `glb_path`. Returns (path, element count, skipped)."""
    records, skipped = read_elements(sources)
    path = connections_path(glb_path)
    write_document(path, build_document(model, records))
    return path, len(records), skipped


def export_update(glb_path, model, sources, checkpoint, stats):
    """Read changed owners first, then refresh both sides of changed connections."""
    plan = checkpoint.BeginConnectors()
    reader = _Reader()

    def refresh(indices):
        for i in indices:
            element, document, transform, linked = sources[i]
            try:
                record = reader.element(element, transform, document.Title if linked else None)
                text = json.dumps(record, ensure_ascii=False, separators=(",", ":")) if record else None
                plan.Set(i, element.UniqueId, text)
            except Exception:
                plan.Skip(i)

    refresh(plan.Primary)
    refresh(plan.Neighbours())
    path = connections_path(glb_path)
    plan.Write(path, model, iso_now())
    stats.update(conn_reused=plan.Reused, conn_read=len(sources) - plan.Reused, conn_cached=plan.Cached)
    return path, plan.Count, plan.Skipped
