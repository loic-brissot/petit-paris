"""OSM ground → `tiles/{tile}/ground.glb` (M1-PLAN §4): groups `ground` (paper, streets, parks,
plazas, quays, bridges), `water` (the Seine, below street level) and `trees` (lollipops).

Layers are polygons stacked with small z offsets so they never z-fight, flat at z = 0 or draped on
the terrain (`drape.py`). Water sits `WATER_Z` below the ground with stone quay walls around it: on
a terrain that is 4 m under the local bank, not a single level, because the river is flat in
reality but the banks are not, and one level would flood the low ones (or leave 20 m walls where
they are high)."""

from __future__ import annotations

import zlib

import geopandas as gpd
import numpy as np
import shapely
from shapely.geometry import Polygon, box

from ..geo import CITY_ORIGIN, Tile
from . import drape
from . import woods as wd
from .buildings import srgb
from .mesh import MeshBuilder
from .terrain import WATER_Z, Terrain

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


def _local(p):
    return shapely.affinity.translate(p, -CITY_ORIGIN[0], -CITY_ORIGIN[1])


def quay_walls(p: Polygon, terrain: Terrain | None, region: Polygon, max_edge: float) -> np.ndarray:
    """Quay walls of one water polygon (world coordinates): from the water up to the ground, facing
    the water. Walls along `region`'s outline are dropped (the river goes on in the next piece)."""
    w = drape.walls(p, terrain, 0.0, WATER_Z, max_edge=max_edge)[:, ::-1]
    if len(w) == 0:
        return w
    mid = shapely.points(w.mean(axis=1)[:, :2])
    edge = shapely.distance(mid, _local(region).boundary) < 0.3
    return w[~edge]


def _add_layer(mb: MeshBuilder, g: shapely.Geometry, z: float, rgb: np.ndarray,
               terrain: Terrain | None = None) -> None:  # fmt: skip
    """A layer `z` above the ground (the terrain, or z = 0 on a flat world), cut along the
    `drape.GROUND_CELL` lattice so it follows the relief."""
    for p in _polys(g):
        t = drape.cap(_local(p), z, terrain)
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


def _tree(mb_trees: MeshBuilder, x: float, y: float, s: int, terrain: Terrain | None) -> None:
    scale = 0.85 + (s % 7) * 0.05
    mb_trees.dz = float(drape.surface_at(terrain, x, y))
    trunk = shapely.Point(x, y).buffer(0.3 * scale, quad_segs=1)  # square
    w = drape.walls(trunk, None, 2.6 * scale, z_bottom=0.0)
    mb_trees.add_flat(w, _rgba(COLOURS["trunk"], len(w)))
    crown = ICO * (2.2 * scale) + np.array([x, y, 4.4 * scale])
    mb_trees.add_flat(crown, _rgba(CROWNS[s % len(CROWNS)], len(crown)))
    mb_trees.dz = 0.0


def bake_ground(
    tile: Tile,
    osm: dict[str, gpd.GeoDataFrame],
    buildings: gpd.GeoSeries | None,
    terrain: Terrain | None = None,
) -> dict[str, MeshBuilder]:
    """The tile's ground, water and trees. With a `terrain` everything is draped on it (the
    water lies `-WATER_Z` under the ground, the quay walls reach from it up to the ground)."""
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
    _add_layer(ground, land, Z["paper"], COLOURS["paper"], terrain)
    _add_layer(ground, parks, Z["park"], COLOURS["park"], terrain)
    _add_layer(ground, wooded, Z["wood"], COLOURS["wood"], terrain)
    _add_layer(ground, plazas, Z["plaza"], COLOURS["plaza"], terrain)
    _add_layer(ground, streets, Z["street"], COLOURS["street"], terrain)
    _add_layer(water_mb, water, WATER_Z, COLOURS["water"], terrain)
    # Quay walls: the water polygons' walls from the river up to the street, facing the water.
    for p in _polys(water):
        w = quay_walls(_local(p), terrain, region, drape.GROUND_CELL)
        ground.add_flat(w, _rgba(COLOURS["quay"], len(w)))
    for p in _polys(bridges):
        lp = _local(p)
        t = drape.cap(lp, Z["bridge"], terrain)
        ground.add_flat(t, _rgba(COLOURS["bridge"], len(t)))
        w = drape.walls(lp, terrain, Z["bridge"], Z["bridge"] - BRIDGE_THICKNESS)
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
            _tree(trees, x - CITY_ORIGIN[0], y - CITY_ORIGIN[1],
                  zlib.crc32(str(int(oid)).encode()), terrain)  # fmt: skip
    wd.add_trees(
        trees,
        wd.tile_trees(
            wooded, [plazas, road_geoms, buildings], osm["trees"].geometry, tile.bounds_l93
        ),
        terrain,
    )
    return {"ground": ground, "water": water_mb, "trees": trees}
