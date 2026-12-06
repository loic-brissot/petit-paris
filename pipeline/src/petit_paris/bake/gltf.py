"""Tile meshes → glTF 2.0 binary following docs/formats.md §3, then `gltfpack -cc -km -kn -ke`."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np

from ..formats import glb

GLTFPACK_VERSION = "1.3.0"  # npm `gltfpack` (meshoptimizer)
GLTFPACK_ARGS = ("-cc", "-km", "-kn", "-ke")


def to_gltf_space(v: np.ndarray) -> np.ndarray:
    """World (x, y, z) → glTF (x, z, −y)."""
    v = np.asarray(v, np.float32)
    return np.column_stack([v[:, 0], v[:, 2], -v[:, 1]]).astype(np.float32)


def build_glb(tile: str, kind: str, groups: dict[str, dict[str, np.ndarray]]) -> bytes:
    """`groups`: group name → MeshBuilder.arrays() (world space). Empty groups are skipped."""
    gltf: dict = {
        "asset": {
            "version": "2.0",
            "generator": "petit-paris pipeline",
            "extras": {"petitParis": {"schema": 1, "tile": tile, "kind": kind}},
        },
        "scene": 0,
        "scenes": [{"nodes": []}],
        "nodes": [],
        "meshes": [],
        "materials": [],
        "accessors": [],
        "bufferViews": [],
        "buffers": [],
    }
    blob = bytearray()

    def view(data: bytes, target: int) -> int:
        blob.extend(b"\x00" * (-len(blob) % 4))
        gltf["bufferViews"].append(
            {"buffer": 0, "byteOffset": len(blob), "byteLength": len(data), "target": target}
        )
        blob.extend(data)
        return len(gltf["bufferViews"]) - 1

    def accessor(data: np.ndarray, ctype: int, type_: str, target: int, **kw) -> int:
        n = len(data)
        gltf["accessors"].append(
            {
                "bufferView": view(data.tobytes(), target),
                "componentType": ctype,
                "count": n,
                "type": type_,
                **kw,
            }
        )
        return len(gltf["accessors"]) - 1

    for name, a in groups.items():
        if not a or len(a["indices"]) == 0:
            continue
        pos = to_gltf_space(a["position"])
        nrm = to_gltf_space(a["normal"])
        nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-12)
        col = np.ascontiguousarray(a["color"], np.uint8)
        idx = np.asarray(a["indices"], np.uint32)
        small = len(pos) < 65536
        idx = idx.astype(np.uint16 if small else np.uint32)
        attrs = {
            "POSITION": accessor(
                pos, glb.FLOAT, "VEC3", 34962, min=pos.min(0).tolist(), max=pos.max(0).tolist()
            ),
            "NORMAL": accessor(nrm.astype(np.float32), glb.FLOAT, "VEC3", 34962),
            "COLOR_0": accessor(col, glb.UBYTE, "VEC4", 34962, normalized=True),
        }
        ind = accessor(idx, glb.USHORT if small else glb.UINT, "SCALAR", 34963)
        gltf["materials"].append(
            {
                "name": name,
                "pbrMetallicRoughness": {
                    "baseColorFactor": [1, 1, 1, 1],
                    "metallicFactor": 0,
                    "roughnessFactor": 1,
                },
            }
        )
        gltf["meshes"].append(
            {
                "name": name,
                "primitives": [
                    {"attributes": attrs, "indices": ind, "material": len(gltf["materials"]) - 1}
                ],
            }
        )
        gltf["nodes"].append({"name": name, "mesh": len(gltf["meshes"]) - 1})
        gltf["scenes"][0]["nodes"].append(len(gltf["nodes"]) - 1)

    blob.extend(b"\x00" * (-len(blob) % 4))
    gltf["buffers"].append({"byteLength": len(blob)})
    if not gltf["nodes"]:
        for k in ("nodes", "meshes", "materials", "accessors", "bufferViews", "buffers"):
            gltf[k] = []
        gltf["scenes"][0]["nodes"] = []
        return glb.write_glb(gltf, b"")
    return glb.write_glb(gltf, bytes(blob))


def gltfpack_cmd() -> list[str]:
    """`GLTFPACK` env var (a binary), else the pinned npm package through npx."""
    if os.environ.get("GLTFPACK"):
        return [os.environ["GLTFPACK"]]
    if shutil.which("npx") is None:
        raise SystemExit("gltfpack needs Node.js (npx) or GLTFPACK=/path/to/gltfpack")
    return ["npx", "--yes", f"gltfpack@{GLTFPACK_VERSION}"]


def flatten_nodes(gltf: dict) -> dict:
    """gltfpack -kn keeps each named node but hangs the quantized mesh under an unnamed child that
    carries the dequantization transform. §3 wants one root node per group carrying its mesh:
    hoist the child's mesh/translation/scale into the named node."""
    nodes = gltf.get("nodes", [])
    roots = []
    for ni in gltf["scenes"][0]["nodes"]:
        node = dict(nodes[ni])
        kids = node.pop("children", [])
        if "mesh" not in node and len(kids) == 1:
            child = nodes[kids[0]]
            if set(child) - {"mesh", "translation", "scale"} or "mesh" not in child:
                raise ValueError(f"unexpected gltfpack child node {child}")
            node.update(child)
        elif kids:
            raise ValueError(f"unexpected node hierarchy under {node.get('name')}")
        roots.append(node)
    for node in roots:
        gltf["meshes"][node["mesh"]]["name"] = node["name"]
    gltf["nodes"] = roots
    gltf["scenes"][0]["nodes"] = list(range(len(roots)))
    return gltf


def pack(data: bytes) -> bytes:
    """Run gltfpack on a GLB and return the packed GLB (nodes flattened, see `flatten_nodes`)."""
    with tempfile.TemporaryDirectory() as d:
        src, dst = Path(d) / "in.glb", Path(d) / "out.glb"
        src.write_bytes(data)
        subprocess.run(
            [*gltfpack_cmd(), "-i", str(src), "-o", str(dst), *GLTFPACK_ARGS],
            check=True,
            capture_output=True,
        )
        packed = dst.read_bytes()
    js, binary = glb.read_glb(packed)
    if not js.get("nodes"):
        return packed
    return glb.write_glb(flatten_nodes(js), binary)


def pack_many(files: dict[Path, bytes]) -> dict[Path, bytes]:
    """Pack several GLBs with one gltfpack process each, in parallel (npx start-up dominates)."""
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=os.cpu_count() or 4) as ex:
        return dict(zip(files, ex.map(pack, files.values()), strict=True))
