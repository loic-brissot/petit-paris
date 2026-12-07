"""OSM ground → `tiles/{tile}/ground.glb` (M1-PLAN §4): groups `ground` (paper, streets, parks,
plazas, quays, bridges), `water` (the Seine, below street level) and `trees` (lollipops).

Layers are flat polygons stacked with small z offsets so they never z-fight; water sits
`WATER_Z` below the street with stone quay walls around it."""

from __future__ import annotations

import zlib

import geopandas as gpd
import numpy as np
import shapely
from shapely.geometry import Polygon, box

from ..geo import CITY_ORIGIN, Tile
from . import woods as wd
from .buildings import srgb
from .mesh import MeshBuilder, cap, walls

COLOURS = {
    "paper": srgb("#efe4d2"),
    "street": srgb("#d8c9b2"),
    "plaza": srgb("#e9dcc6"),
    "park": srgb("#cfe3c8"),
    "wood": wd.WOOD_COLOURS["wood"],
    "water": srgb("#6fb4d8"),
    "quay": srgb("#cbbda6"),
    "bridge": srgb("#d9cdb9"),
    "trunk": srgb("#9a7b5f"),
}
CROWNS = [srgb(c) for c in ("#93c283", "#86b878", "#a1cb8d", "#7fb071")]
Z = {"paper": 0.0, "park": 0.04, "wood": 0.05, "plaza": 0.06, "street": 0.08, "bridge": 0.5}
WATER_Z = -4.0
BRIDGE_THICKNESS = 1.2
STREET_WIDTH = {
    "motorway": 16, "trunk": 16, "primary": 14, "secondary": 12, "tertiary": 10,
    "motorway_link": 8, "trunk_link": 8, "primary_link": 8, "secondary_link": 8, "tertiary_link": 8,
    "residential": 8, "unclassified": 8, "living_street": 6, "pedestrian": 6, "service": 4.5,
}  # fmt: skip
MAX_TREES = 400
SIMPLIFY = 0.25


def _clip(geoms: gpd.GeoSeries, region: Polygon) -> shapely.Geometry:
    if len(geoms) == 0:
        return Polygon()
    g = shapely.unary_union(shapely.make_valid(geoms.values))
    return shapely.intersection(g, region)


def _polys(g: shapely.Geometry) -> list[Polygon]:
    g = shapely.simplify(g, SIMPLIFY, preserve_topology=True)
    out = []
    for p in getattr(g, "geoms", [g]):
        if p.geom_type == "Polygon" and p.area > 0.5:
            out.append(p)
        elif p.geom_type in ("MultiPolygon", "GeometryCollection"):
            out += _polys(p)
    return out


def _rgba(rgb: np.ndarray, n: int) -> np.ndarray:
    c = np.clip(np.round(rgb * 255), 0, 255).astype(np.uint8)
    return np.broadcast_to(np.append(c, 255).astype(np.uint8), (n, 3, 4))


def _add_layer(mb: MeshBuilder, g: shapely.Geometry, z: float, rgb: np.ndarray) -> None:
    for p in _polys(g):
        t = cap(shapely.affinity.translate(p, -CITY_ORIGIN[0], -CITY_ORIGIN[1]), z)
        mb.add_flat(t, _rgba(rgb, len(t)))


def _icosphere() -> np.ndarray:
    """Unit icosahedron triangles (20, 3, 3), outward-facing."""
    t = (1 + 5**0.5) / 2
    v = np.array(
        [[-1, t, 0], [1, t, 0], [-1, -t, 0], [1, -t, 0], [0, -1, t], [0, 1, t],
         [0, -1, -t], [0, 1, -t], [t, 0, -1], [t, 0, 1], [-t, 0, -1], [-t, 0, 1]], float
    )  # fmt: skip
    v /= np.linalg.norm(v, axis=1, keepdims=True)
    f = np.array(
        [[0, 11, 5], [0, 5, 1], [0, 1, 7], [0, 7, 10], [0, 10, 11], [1, 5, 9], [5, 11, 4],
         [11, 10, 2], [10, 7, 6], [7, 1, 8], [3, 9, 4], [3, 4, 2], [3, 2, 6], [3, 6, 8],
         [3, 8, 9], [4, 9, 5], [2, 4, 11], [6, 2, 10], [8, 6, 7], [9, 8, 1]]
    )  # fmt: skip
    tris = v[f]
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    flip = (n * tris.mean(1)).sum(1) < 0
    tris[flip] = tris[flip][:, ::-1]
    return tris


ICO = _icosphere()


def _tree(mb_trees: MeshBuilder, x: float, y: float, s: int) -> None:
    scale = 0.85 + (s % 7) * 0.05
    trunk = shapely.Point(x, y).buffer(0.3 * scale, quad_segs=1)  # square
    w, _ = walls(trunk, 0.0, 2.6 * scale)
    mb_trees.add_flat(w, _rgba(COLOURS["trunk"], len(w)))
    crown = ICO * (2.2 * scale) + np.array([x, y, 4.4 * scale])
    mb_trees.add_flat(crown, _rgba(CROWNS[s % len(CROWNS)], len(crown)))


def bake_ground(
    tile: Tile, osm: dict[str, gpd.GeoDataFrame], buildings: gpd.GeoSeries | None
) -> dict[str, MeshBuilder]:
    region = box(*tile.bounds_l93)
    water = _clip(osm["water"].geometry, region)
    land = shapely.difference(region, water)
    roads = osm["roads"]
    roads = roads[roads["highway"].isin(STREET_WIDTH)]
    widths = roads["highway"].map(STREET_WIDTH).astype(float).values
    near = shapely.intersects(roads.geometry.values, region.buffer(20))
    road_geoms = shapely.buffer(
        roads.geometry.values[near], widths[near] / 2, cap_style="flat", quad_segs=2
    )
    is_bridge = (roads["bridge"].fillna("no") != "no").values[near]
    streets = (
        shapely.intersection(shapely.unary_union(road_geoms[~is_bridge]), land)
        if (~is_bridge).any()
        else Polygon()
    )
    bridges = (
        shapely.intersection(shapely.unary_union(road_geoms[is_bridge]), region)
        if is_bridge.any()
        else Polygon()
    )
    bridges = shapely.intersection(bridges, water)  # only the part over the river is raised
    parks = shapely.difference(_clip(osm["green"].geometry, region), water)
    plazas = shapely.difference(_clip(osm["plazas"].geometry, region), water)
    wooded = shapely.difference(_clip(wd.wooded(osm["green"]).geometry, region), water)

    ground, water_mb, trees = MeshBuilder(), MeshBuilder(), MeshBuilder()
    _add_layer(ground, land, Z["paper"], COLOURS["paper"])
    _add_layer(ground, parks, Z["park"], COLOURS["park"])
    _add_layer(ground, wooded, Z["wood"], COLOURS["wood"])
    _add_layer(ground, plazas, Z["plaza"], COLOURS["plaza"])
    _add_layer(ground, streets, Z["street"], COLOURS["street"])
    _add_layer(water_mb, water, WATER_Z, COLOURS["water"])
    # Quay walls: the water polygons' walls from the river up to the street, facing the water.
    for p in _polys(water):
        lp = shapely.affinity.translate(p, -CITY_ORIGIN[0], -CITY_ORIGIN[1])
        w, _ = walls(lp, WATER_Z, 0.0)
        w = w[:, ::-1]  # flip: face into the water
        # Drop walls along the tile edge (the river continues in the next tile).
        mid = w.mean(axis=1)[:, :2] + np.array(CITY_ORIGIN)
        x0, y0, x1, y1 = tile.bounds_l93
        edge = (np.abs(mid[:, 0] - x0) < 0.3) | (np.abs(mid[:, 0] - x1) < 0.3) | (
            np.abs(mid[:, 1] - y0) < 0.3) | (np.abs(mid[:, 1] - y1) < 0.3)  # fmt: skip
        w = w[~edge]
        ground.add_flat(w, _rgba(COLOURS["quay"], len(w)))
    for p in _polys(bridges):
        lp = shapely.affinity.translate(p, -CITY_ORIGIN[0], -CITY_ORIGIN[1])
        t = cap(lp, Z["bridge"])
        ground.add_flat(t, _rgba(COLOURS["bridge"], len(t)))
        w, _ = walls(lp, Z["bridge"] - BRIDGE_THICKNESS, Z["bridge"])
        ground.add_flat(w, _rgba(COLOURS["quay"], len(w)))

    # Trees: deterministic subset, not inside buildings or water.
    tr = osm["trees"]
    tr = tr[shapely.contains_xy(region, tr.geometry.x.values, tr.geometry.y.values)]
    if len(tr):
        pts = tr.geometry.values
        bad = shapely.intersects(pts, water) if not water.is_empty else np.zeros(len(tr), bool)
        if buildings is not None and len(buildings):
            btree = shapely.STRtree(buildings.values)
            hit, _ = btree.query(pts, predicate="within")
            bad[hit] = True
        tr = tr[~bad]
        keys = np.array([zlib.crc32(str(int(i)).encode()) for i in tr["osm_id"]])
        tr = tr.iloc[np.argsort(keys)[:MAX_TREES]]
        for oid, x, y in zip(tr["osm_id"], tr.geometry.x, tr.geometry.y, strict=True):
            _tree(trees, x - CITY_ORIGIN[0], y - CITY_ORIGIN[1], zlib.crc32(str(int(oid)).encode()))
    wd.add_trees(
        trees,
        wd.tile_trees(
            wooded, [plazas, road_geoms, buildings], osm["trees"].geometry, tile.bounds_l93
        ),
    )
    return {"ground": ground, "water": water_mb, "trees": trees}
