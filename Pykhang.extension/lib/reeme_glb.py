# -*- coding: utf-8 -*-
"""Pure helpers of the REEME GLB export: colour choice, glTF JSON and GLB framing.

No Revit imports, so CPython tests cover it; reeme_glb_revit.py feeds it Revit data.
Binary layout: each distinct part stores POSITION (float32 xyz) then indices (uint32).
"""
import json
import re
import struct

GLB_MAGIC = 0x46546C67
CHUNK_JSON = 0x4E4F534A
CHUNK_BIN = 0x004E4942
DEFAULT_RGB = (200, 200, 200)
# Export quality: ViewNode.LevelOfDetail, 0..15 or -1 for Revit's default (8 is Revit's "normal").
QUALITY = [
    (u"Cao (như view)", -1),
    (u"Trung bình", 5),
    (u"Thấp", 1),
]


def quality_level(label):
    """LevelOfDetail of a QUALITY label; -1 (Revit default) for an unknown label."""
    for name, level in QUALITY:
        if name == label:
            return level
    return -1


def srgb_to_linear(value):
    c = value / 255.0
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def pick_color(shaded, override, filters, system, material):
    """Return (rgb, source) the way the view shows the element.

    override: (line_rgb, surface_rgb) of Override Graphics by element, either may be None.
    filters: [(name, line_rgb, surface_rgb)] of matching view filters in view order.
    system: (system_type_name, line_rgb) or None. material: rgb or None.
    Shaded views paint surfaces (override/filter surface, else material); Hidden Line and
    Wireframe paint lines (override/filter line, else system line colour).
    """
    slot = 1 if shaded else 0
    if override and override[slot]:
        return override[slot], "element override"
    for name, line, surface in filters:
        colour = surface if shaded else line
        if colour:
            return colour, "filter " + name
    if not shaded and system and system[1]:
        return system[1], "system " + system[0]
    return material or DEFAULT_RGB, "material"


def _pad(data, fill):
    return data + fill * ((4 - len(data) % 4) % 4)


class EncodedParameters(object):
    """A complete JSON object produced by the native property reader."""
    __slots__ = ("text",)

    def __init__(self, text):
        self.text = text


class EncodedExtras(EncodedParameters):
    """Complete extras from a verified previous raw GLB node."""
    __slots__ = ()


def _document_json(document):
    # The encoder visits nodes in order. Only native property objects and cached extras get slots.
    # An embedded quote in a string is escaped, so a text value cannot match
    # this complete JSON key and delimiter. Reject any unexpected null slot.
    fragments = []

    def reserve(value):
        if not isinstance(value, EncodedParameters):
            raise TypeError("Unsupported GLB value: {}".format(type(value)))
        fragments.append(value)
        return None

    text = json.dumps(document, separators=(",", ":"), ensure_ascii=False, default=reserve)
    if not fragments:
        return text
    fields = re.split(u'("(?:parameters|extras)":)null', text)
    if len(fields) != 2 * len(fragments) + 1:
        raise ValueError("Unexpected number of GLB metadata slots")
    pieces = [fields[0]]
    for index, fragment in enumerate(fragments):
        key = fields[2 * index + 1]
        if (key == u'"extras":') != isinstance(fragment, EncodedExtras):
            raise ValueError("GLB metadata slot mismatch")
        pieces.extend((key, fragment.text, fields[2 * index + 2]))
    return u"".join(pieces)


def gltf_json(nodes, generator, payload=None, pool=None, stats=None):
    """glTF JSON (bytes, space padded) for `nodes`.

    nodes: [{"extras": {...}, "parts": [{"rgb", "alpha", "nv", "nt", "min", "max"}]}].
    Parts of equal colour/alpha share one material. With a pool, payload receives
    only the stream pairs referenced by new accessors, in bufferView order.
    """
    buffer_views, accessors, meshes, materials, out_nodes = [], [], [], [], []
    if pool is not None and payload is None:
        raise ValueError("Instancing requires an ordered payload")
    material_index, geometry_index, mesh_index = {}, {}, {}
    shared = saved = 0
    offset = 0
    for node in nodes:
        primitives = []
        matrix = node.get("matrix")
        share = pool is not None and matrix is not None
        signature = []
        for part in node["parts"]:
            geometry = pool.Intern(*part["data"]) if share else None
            if geometry in geometry_index:
                position = geometry_index[geometry]
                saved += 12 * (part["nv"] + part["nt"])
            else:
                position = len(accessors)
                if share:
                    geometry_index[geometry] = position
                if payload is not None:
                    payload.append(part["data"])
                for length, target in ((part["nv"] * 12, 34962), (part["nt"] * 12, 34963)):
                    buffer_views.append({"buffer": 0, "byteOffset": offset, "byteLength": length, "target": target})
                    offset += length
                accessors.append({"bufferView": len(buffer_views) - 2, "componentType": 5126, "count": part["nv"],
                                  "type": "VEC3", "min": list(part["min"]), "max": list(part["max"])})
                accessors.append({"bufferView": len(buffer_views) - 1, "componentType": 5125,
                                  "count": part["nt"] * 3, "type": "SCALAR"})
            key = (tuple(part["rgb"]), round(part["alpha"], 3))
            if key not in material_index:
                material = {"pbrMetallicRoughness": {
                    "baseColorFactor": [srgb_to_linear(v) for v in key[0]] + [key[1]],
                    "metallicFactor": 0, "roughnessFactor": 0.8}, "doubleSided": True}
                if key[1] < 1:
                    material["alphaMode"] = "BLEND"
                material_index[key] = len(materials)
                materials.append(material)
            material = material_index[key]
            primitives.append({"attributes": {"POSITION": position}, "indices": position + 1,
                               "material": material})
            if share:
                signature.append((position, material))
        signature = tuple(signature)
        if share and signature in mesh_index:
            index = mesh_index[signature]
            shared += 1
        else:
            index = len(meshes)
            meshes.append({"primitives": primitives})
            if share:
                mesh_index[signature] = index
        entry = {"mesh": index, "extras": node["extras"]}
        if matrix is not None:
            entry["matrix"] = matrix
        out_nodes.append(entry)
    if stats is not None:
        stats.update(shared_meshes=shared, saved_bytes=saved)
    document = {
        "asset": {"version": "2.0", "generator": generator}, "scene": 0,
        "scenes": [{"nodes": list(range(len(out_nodes)))}], "nodes": out_nodes, "meshes": meshes,
        "materials": materials, "accessors": accessors, "bufferViews": buffer_views,
        "buffers": [{"byteLength": offset}],
    }
    text = _document_json(document)
    return _pad(text.encode("utf-8"), b" "), offset


def glb_head(json_bytes, bin_length):
    """Bytes before the binary payload: GLB header, JSON chunk and BIN chunk header."""
    bin_padded = bin_length + (4 - bin_length % 4) % 4
    total = 12 + 8 + len(json_bytes) + 8 + bin_padded
    return (struct.pack("<III", GLB_MAGIC, 2, total) + struct.pack("<II", len(json_bytes), CHUNK_JSON)
            + json_bytes + struct.pack("<II", bin_padded, CHUNK_BIN)), bin_padded - bin_length


def output_name(document_title, view_name, stamp):
    """`<model>_<view>_<stamp>.glb` with characters Windows rejects replaced by "-"."""
    clean = lambda text: re.sub(r'[\\/:*?"<>|{}\s]+', "-", text).strip("-") or "view"
    return u"{}_{}_{}.glb".format(clean(document_title), clean(view_name), stamp)
