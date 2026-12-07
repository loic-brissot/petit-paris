"""Woods (M2.1-PLAN W1): trees scattered inside OSM wooded polygons (`landuse=forest`,
`natural=wood`, `natural=scrub`; ingest flags them `wooded` in the `green` layer), and merged
canopy blobs for LOD2.

The scatter is a jittered hexagonal grid anchored on Lambert-93 (0, 0), so a point depends only on
its location: tiles agree on their seams and a rebake gives the same trees. Jitter
stays under 0.18 of the spacing per axis, so two trees are never closer than about half of it."""

from __future__ import annotations

import geopandas as gpd
import numpy as np
import shapely
from shapely.geometry import Polygon

from ..geo import CITY_ORIGIN
from . import drape
from .buildings import srgb
from .mesh import MeshBuilder
from .terrain import Terrain

SPACING = 14.0  # m between trees
JITTER = 0.18  # of the spacing, on each axis
CLEARANCE = 1.5  # m kept free beside roads (on top of half their width) and buildings
STREET_TREE_GAP = 5.0  # m from an OSM street tree
MAX_WOOD_TREES = 3000
WOOD_COLOURS = {
    "wood": srgb("#b6d1a4"),  # woodland floor, a shade darker than lawn (`park`)
    "canopy_top": srgb("#6f9f63"),
    "canopy_wall": srgb("#5c8a52"),
}
CROWNS = [srgb(c) for c in ("#6f9f63", "#5f9158", "#7aab6c", "#6a9a5c", "#82b073")]
WOOD_DZ = 0.01  # above `park`, below `plaza`
CANOPY_HEIGHT = 7.0  # m, LOD2 blobs
_BASE = np.array([[1, 0, 0], [0, 1, 0], [-1, 0, 0], [0, -1, 0]], float)  # crown outline
# Cheap tree: a 4-sided bipyramid, 8 triangles. Faces wind outward.
_TRI = np.array(
    [[0, 1, 4], [1, 2, 4], [2, 3, 4], [3, 0, 4], [1, 0, 5], [2, 1, 5], [3, 2, 5], [0, 3, 5]]
)


def wooded(green: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """The wooded rows of an OSM `green` layer (none if the layer has no `wooded` flag)."""
    if "wooded" not in green.columns:
        return green.iloc[:0]
    return green[green["wooded"].fillna(False).astype(bool)]


def _hash(ix: np.ndarray, iy: np.ndarray, salt: int) -> np.ndarray:
    """Deterministic uniform [0, 1) per integer cell."""
    h = (ix.astype(np.uint64) * np.uint64(0x9E3779B1)) ^ (
        iy.astype(np.uint64) * np.uint64(0x85EBCA77)
    )
    h ^= np.uint64(salt * 0xC2B2AE3D & 0xFFFFFFFF)
    h ^= h >> np.uint64(15)
    h *= np.uint64(0x2C1B3C6D)
    h ^= h >> np.uint64(12)
    h *= np.uint64(0x297A2D39)
    h ^= h >> np.uint64(15)
    return (h & np.uint64(0xFFFFFF)).astype(float) / float(0x1000000)


def scatter(
    area: shapely.Geometry, bounds: tuple[float, float, float, float], spacing: float = SPACING
) -> np.ndarray:
    """Jittered hex-grid points (n, 2, Lambert-93) of `area` with x0 ≤ x < x1 and y0 ≤ y < y1."""
    if area.is_empty:
        return np.zeros((0, 2))
    x0, y0, x1, y1 = bounds
    dy = spacing * 3**0.5 / 2
    j0, j1 = int(np.floor(y0 / dy)) - 1, int(np.ceil(y1 / dy)) + 1
    i0, i1 = int(np.floor(x0 / spacing)) - 1, int(np.ceil(x1 / spacing)) + 1
    ii, jj = np.meshgrid(np.arange(i0, i1 + 1), np.arange(j0, j1 + 1))
    ii, jj = ii.ravel(), jj.ravel()
    x = (ii + 0.5 * (jj & 1)) * spacing + (_hash(ii, jj, 1) - 0.5) * 2 * JITTER * spacing
    y = jj * dy + (_hash(ii, jj, 2) - 0.5) * 2 * JITTER * spacing
    keep = (x >= x0) & (x < x1) & (y >= y0) & (y < y1)
    x, y = x[keep], y[keep]
    shapely.prepare(area)
    ok = shapely.contains_xy(area, x, y)
    return np.column_stack([x[ok], y[ok]])


def wood_trees(
    woods: shapely.Geometry,
    keep_out: shapely.Geometry,
    street_trees: np.ndarray,
    bounds: tuple[float, float, float, float],
) -> np.ndarray:
    """Tree positions (n, 2, Lambert-93) inside `woods` (already clipped to the tile), minus
    `keep_out` (water, buildings, roads, plazas) and within `STREET_TREE_GAP` of `street_trees`."""
    if woods.is_empty:
        return np.zeros((0, 2))
    area = shapely.difference(woods, keep_out) if not keep_out.is_empty else woods
    pts = scatter(area, bounds)
    if len(pts) and len(street_trees):
        tree = shapely.STRtree(shapely.points(street_trees))
        near, _ = tree.query(shapely.points(pts), predicate="dwithin", distance=STREET_TREE_GAP)
        bad = np.zeros(len(pts), bool)
        bad[near] = True
        pts = pts[~bad]
    return pts[:MAX_WOOD_TREES]


def tile_trees(
    woods: shapely.Geometry,
    obstacles: list,
    street_trees: gpd.GeoSeries,
    bounds: tuple[float, float, float, float],
) -> np.ndarray:
    """Wood trees of one tile. `woods`: its wooded polygons minus water. `obstacles`: geometries,
    arrays or series of them (plazas, road bands, buildings). Roads and buildings are kept
    `CLEARANCE` clear (roads are already half-width bands)."""
    if woods.is_empty:
        return np.zeros((0, 2))
    parts = []
    for o in obstacles:
        if o is None:
            continue
        g = getattr(o, "values", o)
        g = shapely.union_all(g) if not isinstance(g, shapely.Geometry) else g
        if not g.is_empty:
            parts.append(shapely.buffer(g, CLEARANCE, quad_segs=1))
    keep_out = shapely.union_all(parts) if parts else Polygon()
    st = (
        np.column_stack([street_trees.x, street_trees.y]) if len(street_trees) else np.zeros((0, 2))
    )
    return wood_trees(woods, keep_out, st, bounds)


def _rgba(rgb: np.ndarray, n: int) -> np.ndarray:
    c = np.clip(np.round(rgb * 255), 0, 255).astype(np.uint8)
    return np.broadcast_to(np.append(c, 255).astype(np.uint8), (n, 3, 4))


def add_trees(mb: MeshBuilder, pts: np.ndarray, terrain: Terrain | None = None) -> None:
    """One 8-triangle bipyramid per point, size and colour varying with its location, standing on
    the terrain."""
    for x, y in pts:
        ix, iy = np.array([int(x // 1)]), np.array([int(y // 1)])
        size = 0.75 + 0.6 * _hash(ix, iy, 3)[0]  # 0.75 – 1.35
        col = CROWNS[int(_hash(ix, iy, 4)[0] * len(CROWNS)) % len(CROWNS)]
        lean = 0.9 + 0.3 * _hash(ix, iy, 5)[0]
        top, bot = 9.0 * size * lean, 1.2 * size
        r = 2.6 * size
        verts = np.vstack([_BASE * r, [[0, 0, top]], [[0, 0, bot]]])
        verts[:4, 2] = (top + bot) * 0.5
        verts = verts + np.array([x - CITY_ORIGIN[0], y - CITY_ORIGIN[1], 0.0])
        tris = verts[_TRI]
        mb.dz = float(drape.surface_at(terrain, x - CITY_ORIGIN[0], y - CITY_ORIGIN[1]))
        mb.add_flat(tris, _rgba(col, len(tris)))
        mb.dz = 0.0


def add_canopy(
    mb: MeshBuilder,
    woods: shapely.Geometry,
    simplify: float,
    min_area: float,
    terrain: Terrain | None = None,
    cell: float = drape.LOD2_CELL,
) -> None:
    """LOD2 blobs: the wood shrunk and rounded, simplified hard, as a low flat-topped mass, as
    high above the terrain as it is above the flat ground."""
    if woods.is_empty:
        return
    blob = shapely.simplify(
        shapely.buffer(shapely.buffer(woods, -8.0, quad_segs=1), 3.0, quad_segs=1),
        max(simplify * 2, 6.0),
        preserve_topology=True,
    )
    for p in getattr(blob, "geoms", [blob]):
        if p.geom_type != "Polygon" or p.area < min_area:
            continue
        lp = shapely.affinity.translate(p, -CITY_ORIGIN[0], -CITY_ORIGIN[1])
        t = drape.cap(lp, CANOPY_HEIGHT, terrain, cell)
        mb.add_flat(t, _rgba(WOOD_COLOURS["canopy_top"], len(t)))
        w = drape.walls(lp, terrain, CANOPY_HEIGHT, 0.0, max_edge=cell)
        mb.add_flat(w, _rgba(WOOD_COLOURS["canopy_wall"], len(w)))
