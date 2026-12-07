"""LOD2 supertiles → `supertiles/{I}_{J}/lod2.glb` (docs/formats.md §2.2, §3; M2-PLAN §3).

One GLB per 4 × 4 tiles (2 km × 2 km), for the overview:

- `buildings`: every ordinary footprint merged into blocks across the whole supertile, simplified
  hard, small courtyards and specks dropped, flat extrusion at the block's mean height.
- `landmarks`: the landmarks keep their LOD1 shape (parts or `h_max`, heroes), never merged;
  coarser levels simplify them a little too.
- `ground`: the paper of the supertile's area tiles with the big parks on it, flat, plus low
  merged canopy blobs over the wooded polygons (W1).
- `water`: the Seine, flat, just below the paper.

Budgets: ≤ 60 000 triangles and ≤ 400 kB encoded per supertile. A supertile over budget is baked
again with coarser simplification (`LEVELS`) until it fits."""

from __future__ import annotations

import logging
from dataclasses import dataclass

import geopandas as gpd
import numpy as np
import shapely
from shapely.geometry import Polygon, box

from .. import landmarks
from ..formats import glb
from ..formats.manifest import supertile_of
from ..geo import CITY_ORIGIN, Tile
from . import BakeContext, drape
from . import buildings as bld
from . import woods as wd
from .gltf import build_glb, pack_many
from .ground import COLOURS, quay_walls
from .mesh import MeshBuilder
from .terrain import WATER_Z, Terrain, load_terrain

log = logging.getLogger(__name__)

LOD2_MAX_TRIANGLES = 60_000
LOD2_MAX_BYTES = 400_000
WATER_DZ = -0.3  # flat world: water just under the paper, no quay walls at this distance
PARK_DZ = 0.05


@dataclass(frozen=True)
class Level:
    """How hard a supertile is simplified."""

    simplify: float  # m, block outlines
    min_area: float  # m², smaller blocks are dropped
    min_hole: float  # m², smaller courtyards are filled
    ground_simplify: float  # m, park and water outlines
    min_park: float  # m²
    landmark_simplify: float = bld.LOD1_LANDMARK_SIMPLIFY  # m, landmark outlines and parts
    landmark_min_part: float = bld.LOD1_MIN_PART_AREA  # m², smaller parts are dropped
    ground_cell: float = drape.LOD2_CELL  # m, the lattice the ground is cut along on a terrain


LEVELS = (
    Level(3.0, 40.0, 400.0, 3.0, 2_000.0),
    Level(5.0, 80.0, 1_200.0, 5.0, 5_000.0, 1.5, 50.0),
    Level(8.0, 150.0, 4_000.0, 8.0, 10_000.0, 2.5, 100.0),
    Level(12.0, 300.0, 1e9, 12.0, 25_000.0, 4.0, 200.0),
)


@dataclass
class SupertileStats:
    supertile: str
    triangles: int
    bytes: int
    level: int


def supertiles_of(tile_ids: list[str]) -> dict[str, list[str]]:
    """Supertile id → its area tiles, sorted."""
    out: dict[str, list[str]] = {}
    for t in tile_ids:
        out.setdefault(supertile_of(t), []).append(t)
    return dict(sorted(out.items()))


def _local(g):
    return shapely.affinity.translate(g, -CITY_ORIGIN[0], -CITY_ORIGIN[1])


def _rgba(rgb: np.ndarray, n: int) -> np.ndarray:
    c = np.clip(np.round(rgb * 255), 0, 255).astype(np.uint8)
    return np.broadcast_to(np.append(c, 255).astype(np.uint8), (n, 3, 4))


def _polys(g, simplify: float, min_area: float) -> list[Polygon]:
    g = shapely.simplify(g, simplify, preserve_topology=True)
    out = []
    for p in getattr(g, "geoms", [g]):
        if p.geom_type == "Polygon" and p.area >= min_area:
            out.append(p)
        elif p.geom_type in ("MultiPolygon", "GeometryCollection"):
            out += _polys(p, simplify, min_area)
    return out


def block_mesh(buildings: gpd.GeoDataFrame, lv: Level, terrain: Terrain | None = None
               ) -> MeshBuilder:  # fmt: skip
    """Ordinary footprints merged into blocks over the supertile, flat roofs."""
    mb = MeshBuilder()
    if buildings.empty:
        return mb
    for blk in bld.blocks(buildings, gap=1.0):
        g = _local(blk["geometry"]).simplify(lv.simplify, preserve_topology=True)
        for poly in getattr(g, "geoms", [g]):
            if poly.geom_type != "Polygon" or poly.area < lv.min_area:
                continue
            poly = Polygon(
                poly.exterior, [r for r in poly.interiors if Polygon(r).area > lv.min_hole]
            )
            w = bld.wall_colour(blk["period"], blk["tissu"])
            r = bld.roof_colour(blk["roof"], blk["roof_mat"])
            bld.add_block(mb, poly, blk["height"], w, r, bld.seed(blk["id"]), terrain)
    return mb


def ground_meshes(region: shapely.Geometry, osm: dict[str, gpd.GeoDataFrame], lv: Level,
                  terrain: Terrain | None = None) -> dict[str, MeshBuilder]:  # fmt: skip
    """`ground`: the paper of `region` (Lambert-93) minus the river, with the big parks on it;
    `water`: the river. Flat, or draped on the terrain (cut along a `lv.ground_cell` lattice). On a
    terrain the water lies `-WATER_Z` under the ground, as in the tiles, with quay walls; a flat
    world keeps it `WATER_DZ` under the paper with none."""

    def clip(gdf: gpd.GeoDataFrame):
        if gdf.empty:
            return Polygon()
        near = gdf[gdf.intersects(region)]
        if near.empty:
            return Polygon()
        return shapely.intersection(shapely.unary_union(shapely.make_valid(near.geometry.values)),
                                    region)  # fmt: skip

    water = clip(osm["water"])
    green = osm["green"]
    wooded = shapely.difference(clip(wd.wooded(green)), water)
    parks = shapely.difference(clip(green), water)
    land = shapely.difference(region, water)
    ground, water_mb = MeshBuilder(), MeshBuilder()
    for p in _polys(land, lv.ground_simplify, 1.0):
        t = drape.cap(_local(p), 0.0, terrain, lv.ground_cell)
        ground.add_flat(t, _rgba(COLOURS["paper"], len(t)))
    for p in _polys(parks, lv.ground_simplify, lv.min_park):
        t = drape.cap(_local(p), PARK_DZ, terrain, lv.ground_cell)
        ground.add_flat(t, _rgba(COLOURS["park"], len(t)))
    for p in _polys(wooded, lv.ground_simplify, lv.min_park):
        t = drape.cap(_local(p), PARK_DZ + wd.WOOD_DZ, terrain, lv.ground_cell)
        ground.add_flat(t, _rgba(wd.WOOD_COLOURS["wood"], len(t)))
    wd.add_canopy(ground, wooded, lv.ground_simplify, lv.min_park, terrain, lv.ground_cell)
    for p in _polys(water, lv.ground_simplify, 50.0):
        t = drape.cap(_local(p), WATER_Z if terrain else WATER_DZ, terrain, lv.ground_cell)
        water_mb.add_flat(t, _rgba(COLOURS["water"], len(t)))
        if terrain is not None:
            w = quay_walls(_local(p), terrain, region, lv.ground_cell)
            ground.add_flat(w, _rgba(COLOURS["quay"], len(w)))
    return {"ground": ground, "water": water_mb}


def supertile_groups(
    tiles: list[str],
    buildings: gpd.GeoDataFrame,
    osm: dict[str, gpd.GeoDataFrame],
    parts: bld.Assigned | None,
    lv: Level,
    terrain: Terrain | None = None,
) -> dict[str, MeshBuilder]:
    """The four LOD2 groups of one supertile. `buildings`: those of its tiles. With a `terrain`
    blocks and landmarks stand on it and the ground follows it."""
    lm = bld.landmark_mask(buildings) if len(buildings) else np.zeros(0, bool)
    region = shapely.union_all([box(*Tile.from_id(t).bounds_l93) for t in tiles])
    groups = {
        "buildings": block_mesh(buildings[~lm], lv, terrain),
        "landmarks": bld.add_point_heroes(
            bld.landmark_mesh(
                buildings, parts, lv.landmark_simplify, lv.landmark_min_part, terrain=terrain
            ),
            landmarks.point_heroes_in(tiles),
            terrain,
        ),
        **ground_meshes(region, osm, lv, terrain),
    }
    return groups


def bake_supertiles(ctx: BakeContext) -> dict[str, SupertileStats | None]:
    """Write `supertiles/{id}/lod2.glb` for every supertile of the area (None: empty)."""
    b = gpd.read_parquet(ctx.work / "buildings.parquet")
    pp = ctx.work / "osm_parts.parquet"
    parts = bld.assign_parts(b[bld.landmark_mask(b)], gpd.read_parquet(pp)) if pp.exists() else None
    osm = {k: gpd.read_parquet(ctx.work / f"osm_{k}.parquet") for k in ("water", "green")}
    terrain = load_terrain(ctx)
    sts = supertiles_of(ctx.area.tile_ids)
    (ctx.out / "supertiles").mkdir(parents=True, exist_ok=True)
    by_st = {sid: b[b["tile"].isin(ts)] for sid, ts in sts.items()}
    stats: dict[str, SupertileStats | None] = {}
    todo = dict.fromkeys(sts, 0)  # supertile → level to try
    while todo:
        raw, tris = {}, {}
        for sid, level in todo.items():
            groups = supertile_groups(sts[sid], by_st[sid], osm, parts, LEVELS[level], terrain)
            n = sum(m.triangles for m in groups.values())
            if n == 0:
                stats[sid] = None
                continue
            path = ctx.out / "supertiles" / sid / "lod2.glb"
            raw[path] = build_glb(sid, "lod2", {k: m.arrays() for k, m in groups.items()})
            tris[path] = (sid, n, level)
        nxt = {}
        for path, data in pack_many(raw).items():
            sid, n, level = tris[path]
            over = n > LOD2_MAX_TRIANGLES or len(data) > LOD2_MAX_BYTES
            if over and level + 1 < len(LEVELS):
                log.info("%s lod2: %d triangles, %d bytes at level %d, coarser", sid, n, len(data),
                         level)  # fmt: skip
                nxt[sid] = level + 1
                continue
            glb.validate_tile_gltf(glb.read_glb(data)[0], "lod2", sid)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            stats[sid] = SupertileStats(sid, n, len(data), level)
            (log.warning if over else log.info)(
                "%s lod2: %d triangles, %d bytes, level %d%s", sid, n, len(data), level,
                " OVER BUDGET" if over else "",
            )  # fmt: skip
        todo = nxt
    return dict(sorted(stats.items()))
