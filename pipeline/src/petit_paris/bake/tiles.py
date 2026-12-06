"""Per-tile GLBs: `tiles/{tile}/lod0.glb`, `lod1.glb` (and `ground.glb`, see ground.py)."""

from __future__ import annotations

import logging
from dataclasses import dataclass

import geopandas as gpd

from ..formats import glb
from ..geo import Tile
from . import BakeContext
from . import buildings as bld
from .gltf import build_glb, pack_many
from .ground import bake_ground as ground_meshes

log = logging.getLogger(__name__)

# docs/formats.md §3 budgets.
LOD0_MAX_TRIANGLES = 60_000
LOD0_MAX_BYTES = 400_000
LOD1_MAX_TRIANGLES = 8_000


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
    raw: dict = {}
    tris: dict = {}
    for tile in ctx.area.tile_ids:
        t = b[b["tile"] == tile]
        if t.empty:
            continue
        for kind, mb in (("lod0", bld.lod0(t, parts=parts)), ("lod1", bld.lod1(t, parts=parts))):
            path = ctx.out / "tiles" / tile / f"{kind}.glb"
            raw[path] = build_glb(tile, kind, {"buildings": mb.arrays()})
            tris[path] = (tile, kind, mb.triangles)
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


GROUND_LAYERS = ("roads", "water", "green", "plazas", "trees")


def bake_ground(ctx: BakeContext) -> dict[str, TileStats]:
    """Write ground.glb for every area tile."""
    osm = {k: gpd.read_parquet(ctx.work / f"osm_{k}.parquet") for k in GROUND_LAYERS}
    b = gpd.read_parquet(ctx.work / "buildings.parquet")
    raw, tris = {}, {}
    for tile in ctx.area.tile_ids:
        groups = ground_meshes(Tile.from_id(tile), osm, b[b["tile"] == tile].geometry)
        path = ctx.out / "tiles" / tile / "ground.glb"
        raw[path] = build_glb(tile, "ground", {k: m.arrays() for k, m in groups.items()})
        tris[path] = (tile, sum(m.triangles for m in groups.values()))
    stats = {}
    for path, data in pack_many(raw).items():
        tile, n = tris[path]
        glb.validate_tile_gltf(glb.read_glb(data)[0], "ground", tile)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        stats[tile] = TileStats(tile, "ground", n, len(data))
        log.debug("%s ground: %d triangles, %d bytes", tile, n, len(data))
    return stats
