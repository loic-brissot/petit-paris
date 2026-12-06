"""GLB container and the tile glTF conventions (docs/formats.md §3).

The pipeline produces meshes with pygltflib + gltfpack (P2/P3); this module only reads/writes the
GLB container and checks the conventions, so tests can validate any tile file."""

from __future__ import annotations

import json
import struct
from typing import Any

from ._json import FormatError

# Groups allowed per file family (docs/formats.md §3). `landmarks` is optional everywhere.
GROUPS = {
    "lod": ("buildings", "landmarks"),
    "lod2": ("buildings", "landmarks", "ground", "water"),
    "ground": ("ground", "water", "trees"),
    "landmark": ("landmarks",),
}
ALLOWED_EXTENSIONS = {"EXT_meshopt_compression", "KHR_mesh_quantization"}
ATTRIBUTES = {"POSITION", "NORMAL", "COLOR_0"}
_GLB_MAGIC, _JSON, _BIN = 0x46546C67, 0x4E4F534A, 0x004E4942

# componentType constants
BYTE, UBYTE, SHORT, USHORT, UINT, FLOAT = 5120, 5121, 5122, 5123, 5125, 5126


def write_glb(gltf: dict[str, Any], binary: bytes) -> bytes:
    js = json.dumps(gltf, separators=(",", ":")).encode()
    js += b" " * (-len(js) % 4)
    binary += b"\x00" * (-len(binary) % 4)
    chunks = struct.pack("<II", len(js), _JSON) + js
    if binary:
        chunks += struct.pack("<II", len(binary), _BIN) + binary
    return struct.pack("<III", _GLB_MAGIC, 2, 12 + len(chunks)) + chunks


def read_glb(data: bytes) -> tuple[dict[str, Any], bytes]:
    magic, version, length = struct.unpack_from("<III", data, 0)
    if magic != _GLB_MAGIC or version != 2 or length != len(data):
        raise FormatError("not a glTF 2.0 GLB")
    jlen, jtype = struct.unpack_from("<II", data, 12)
    if jtype != _JSON:
        raise FormatError("first GLB chunk must be JSON")
    gltf = json.loads(data[20 : 20 + jlen])
    binary = b""
    pos = 20 + jlen
    if pos < len(data):
        blen, btype = struct.unpack_from("<II", data, pos)
        if btype != _BIN:
            raise FormatError("second GLB chunk must be BIN")
        binary = data[pos + 8 : pos + 8 + blen]
    return gltf, binary


def family_of(kind: str) -> str:
    """`lod0`, `lod1` → lod; `lod2` (supertiles), `ground`, `landmark` are their own family."""
    if kind in ("lod2", "ground", "landmark"):
        return kind
    if kind.startswith("lod") and kind[3:].isdigit():
        return "lod"
    raise FormatError(f"unknown GLB kind {kind!r}")


def validate_tile_gltf(gltf: dict[str, Any], kind: str, tile: str) -> list[str]:
    """Check §3 conventions. `kind` is lod0, lod1, lod2, ground or landmark; `tile` is the tile id,
    the supertile id (lod2) or the landmark id (landmark). Returns the groups present."""
    family = family_of(kind)
    if gltf.get("asset", {}).get("version") != "2.0":
        raise FormatError("asset.version must be 2.0")
    extras = gltf["asset"].get("extras", {}).get("petitParis")
    key = "landmark" if kind == "landmark" else "tile"
    if extras != {"schema": 1, key: tile, "kind": kind}:
        raise FormatError(f"asset.extras.petitParis mismatch: {extras!r}")
    used = set(gltf.get("extensionsUsed", []))
    if not used <= ALLOWED_EXTENSIONS or set(gltf.get("extensionsRequired", [])) != used:
        raise FormatError(f"extensions: {sorted(used)}")
    for key in ("textures", "images", "samplers", "cameras", "skins", "animations"):
        if gltf.get(key):
            raise FormatError(f"{key} not allowed")
    if gltf.get("scene") != 0 or len(gltf.get("scenes", [])) != 1:
        raise FormatError("exactly one scene, scene = 0")
    nodes, meshes, materials = gltf["nodes"], gltf["meshes"], gltf["materials"]
    accessors = gltf["accessors"]
    groups: list[str] = []
    for ni in gltf["scenes"][0]["nodes"]:
        node = nodes[ni]
        if "rotation" in node or "matrix" in node or "children" in node:
            raise FormatError(f"node {node.get('name')}: no rotation/matrix/children")
        mesh = meshes[node["mesh"]]
        name = node.get("name")
        if name not in GROUPS[family] or mesh.get("name") != name or name in groups:
            raise FormatError(f"node {name!r}: bad or duplicate group for {kind}")
        groups.append(name)
        if len(mesh["primitives"]) != 1:
            raise FormatError(f"{name}: exactly one primitive")
        prim = mesh["primitives"][0]
        if prim.get("mode", 4) != 4 or "indices" not in prim or prim.get("targets"):
            raise FormatError(f"{name}: indexed triangles, no morph targets")
        if accessors[prim["indices"]]["componentType"] not in (USHORT, UINT):
            raise FormatError(f"{name}: indices must be u16/u32")
        if set(prim["attributes"]) != ATTRIBUTES:
            raise FormatError(f"{name}: attributes must be {sorted(ATTRIBUTES)}")
        pos = accessors[prim["attributes"]["POSITION"]]
        if pos["type"] != "VEC3" or pos["componentType"] not in (FLOAT, SHORT, USHORT):
            raise FormatError(f"{name}: POSITION type")
        if pos.get("normalized") or "min" not in pos or "max" not in pos:
            raise FormatError(f"{name}: POSITION non-normalized with min/max")
        nrm = accessors[prim["attributes"]["NORMAL"]]
        if nrm["type"] != "VEC3" or not (
            nrm["componentType"] == FLOAT
            or (nrm["componentType"] in (BYTE, SHORT) and nrm.get("normalized"))
        ):
            raise FormatError(f"{name}: NORMAL type")
        col = accessors[prim["attributes"]["COLOR_0"]]
        if col["type"] != "VEC4" or col["componentType"] != UBYTE or not col.get("normalized"):
            raise FormatError(f"{name}: COLOR_0 must be normalized VEC4 u8")
        mat = materials[prim["material"]]
        pbr = mat.get("pbrMetallicRoughness", {})
        if (
            mat.get("name") != name
            or mat.get("alphaMode", "OPAQUE") != "OPAQUE"
            or mat.get("doubleSided", False)
            or pbr.get("baseColorFactor", [1, 1, 1, 1]) != [1, 1, 1, 1]
            or pbr.get("metallicFactor", 1) != 0
            or pbr.get("roughnessFactor", 1) != 1
            or "baseColorTexture" in pbr
        ):
            raise FormatError(f"{name}: material conventions")
    return groups
