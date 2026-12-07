"""Per-tile GLBs: `tiles/{tile}/lod0.glb`, `lod1.glb` (and `ground.glb`, see ground.py)."""

from __future__ import annotations

import logging
import multiprocessing
import os
from collections.abc import Callable, Iterable
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass

import geopandas as gpd

from .. import landmarks
from ..formats import glb
from ..geo import Tile
from . import BakeContext
from . import buildings as bld
from .gltf import build_glb, pack_many
from .ground import bake_ground as ground_meshes
from .mesh import MeshBuilder
from .terrain import load_terrain

log = logging.getLogger(__name__)

# docs/formats.md §3 budgets.
LOD0_MAX_TRIANGLES = 60_000
LOD0_MAX_BYTES = 400_000
LOD1_MAX_TRIANGLES = 8_000


# Per-tile meshing runs in worker processes forked after the inputs are loaded into `_SHARED`, so
# nothing big is pickled. Below `PARALLEL_MIN` tiles (tests, dev areas) it runs inline.
PARALLEL_MIN = 8
_SHARED: dict = {}


def parallel_map(fn: Callable, items: Iterable, shared: dict) -> list:
    """`[fn(x) for x in items]`, over every CPU when there are enough items. `fn` reads `shared`
    from the module-level `_SHARED` (inherited by fork)."""
    items = list(items)
    _SHARED.clear()
    _SHARED.update(shared)
    try:
        if len(items) < PARALLEL_MIN or "fork" not in multiprocessing.get_all_start_methods():
            return [fn(x) for x in items]
        ctx = multiprocessing.get_context("fork")
        with ProcessPoolExecutor(os.cpu_count() or 2, mp_context=ctx) as ex:
            return list(ex.map(fn, items, chunksize=2))
    finally:
        _SHARED.clear()


@dataclass
class TileStats:
    tile: str
    kind: str
    triangles: int
    bytes: int


def bake_buildings(ctx: BakeContext) -> dict[str, list[TileStats]]:
    """Write lod0/lod1 for every area tile. Returns per-tile stats (empty list = no buildings)."""
    b = gpd.read_parquet(ctx.work / "buildings.parquet")
    pp = ctx.work / "osm_parts.parquet"
    if pp.exists():
        parts = bld.assign_parts(b[bld.landmark_mask(b)], gpd.read_parquet(pp))
    else:
        parts = None
        log.warning("no osm_parts.parquet: landmarks have no 3D parts (rerun ingest osm)")
    by_tile = {t: g for t, g in b.groupby("tile", sort=False)}
    points = {t: landmarks.point_heroes_in([t]) for t in ctx.area.tile_ids}
    todo = [t for t in ctx.area.tile_ids if t in by_tile or points[t]]
    shared = {
        "by_tile": by_tile,
        "parts": parts,
        "points": points,
        "empty": b.iloc[:0],
        "terrain": load_terrain(ctx),
    }
    meshes = parallel_map(_building_meshes, todo, shared)
    raw: dict = {}
    tris: dict = {}
    for tile, kinds in zip(todo, meshes, strict=True):
        for kind, (groups, n) in kinds.items():
            path = ctx.out / "tiles" / tile / f"{kind}.glb"
            raw[path] = build_glb(tile, kind, groups)
            tris[path] = (tile, kind, n)
    stats: dict[str, list[TileStats]] = {t: [] for t in ctx.area.tile_ids}
    for path, data in pack_many(raw).items():
        tile, kind, n = tris[path]
        glb.validate_tile_gltf(glb.read_glb(data)[0], kind, tile)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        stats[tile].append(TileStats(tile, kind, n, len(data)))
    for tile, ss in stats.items():
        ss.sort(key=lambda s: s.kind)
        for s in ss:
            over = (
                s.kind == "lod0" and (s.triangles > LOD0_MAX_TRIANGLES or s.bytes > LOD0_MAX_BYTES)
            ) or (s.kind == "lod1" and s.triangles > LOD1_MAX_TRIANGLES)
            (log.warning if over else log.debug)(
                "%s %s: %d triangles, %d bytes%s", tile, s.kind, s.triangles, s.bytes,
                " OVER BUDGET" if over else "",
            )  # fmt: skip
    return stats


def _building_meshes(tile: str) -> dict:
    """lod0/lod1 groups of one tile: `buildings`, `landmarks` (Édifices remarquables, heroes)."""
    t = _SHARED["by_tile"].get(tile, _SHARED["empty"])
    parts, points, terrain = _SHARED["parts"], _SHARED["points"][tile], _SHARED["terrain"]
    out = {}
    for kind, fn in (("lod0", bld.lod0), ("lod1", bld.lod1)):
        lm = bld.add_point_heroes(MeshBuilder(), points, terrain)
        mb = fn(t, parts=parts, landmarks_mb=lm, terrain=terrain) if len(t) else MeshBuilder()
        out[kind] = (
            {"buildings": mb.arrays(), "landmarks": lm.arrays()},
            mb.triangles + lm.triangles,
        )
    return out


GROUND_LAYERS = ("roads", "water", "green", "plazas", "trees")


def _ground_meshes(tile: str) -> tuple[dict, int]:
    osm, b = _SHARED["osm"], _SHARED["buildings"]
    groups = ground_meshes(Tile.from_id(tile), osm, b.get(tile), _SHARED["terrain"])
    return {k: m.arrays() for k, m in groups.items()}, sum(m.triangles for m in groups.values())


def bake_ground(ctx: BakeContext) -> dict[str, TileStats]:
    """Write ground.glb for every area tile."""
    osm = {k: gpd.read_parquet(ctx.work / f"osm_{k}.parquet") for k in GROUND_LAYERS}
    b = gpd.read_parquet(ctx.work / "buildings.parquet")
    footprints = {t: g.geometry for t, g in b.groupby("tile", sort=False)}
    tiles = ctx.area.tile_ids
    shared = {"osm": osm, "buildings": footprints, "terrain": load_terrain(ctx)}
    meshes = parallel_map(_ground_meshes, tiles, shared)
    raw, tris = {}, {}
    for tile, (arrays, n) in zip(tiles, meshes, strict=True):
        path = ctx.out / "tiles" / tile / "ground.glb"
        raw[path] = build_glb(tile, "ground", arrays)
        tris[path] = (tile, n)
    stats = {}
    for path, data in pack_many(raw).items():
        tile, n = tris[path]
        glb.validate_tile_gltf(glb.read_glb(data)[0], "ground", tile)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        stats[tile] = TileStats(tile, "ground", n, len(data))
        log.debug("%s ground: %d triangles, %d bytes", tile, n, len(data))
    return stats
