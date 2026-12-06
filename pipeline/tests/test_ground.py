"""Ground tiles: layers, water below the street with quays, bridges, trees."""

from __future__ import annotations

import geopandas as gpd
import numpy as np
from shapely.geometry import LineString, Point, box

from petit_paris.bake import gltf, ground
from petit_paris.formats import glb
from petit_paris.geo import CITY_ORIGIN, Tile

TILE = Tile(1303, 13724)
X0, Y0, X1, Y1 = TILE.bounds_l93


def _gdf(geoms, **cols):
    return gpd.GeoDataFrame(cols, geometry=list(geoms), crs="EPSG:2154")


def _osm(n_trees=3):
    river = box(X0 - 100, Y0 + 200, X1 + 100, Y0 + 300)  # crosses the whole tile west → east
    road = LineString([(X0 + 50, Y0 + 20), (X0 + 50, Y1 - 20)])  # north–south, crosses the river
    bridge = LineString([(X0 + 250, Y0 + 180), (X0 + 250, Y0 + 320)])
    trees = [Point(X0 + 20 + (k % 40) * 10, Y0 + 10 + (k // 40) * 10) for k in range(n_trees)]
    trees += [Point(X0 + 400, Y0 + 250), Point(X0 + 450, Y0 + 450)]  # in water, in a building
    return {
        "water": _gdf([river], osm_id=[1], from_way=[True], name=["Seine"]),
        "roads": _gdf(
            [road, bridge],
            osm_id=[2, 3],
            highway=["primary", "secondary"],
            bridge=[None, "yes"],
        ),
        "green": _gdf(
            [box(X0 + 300, Y0 + 20, X0 + 400, Y0 + 120)], osm_id=[4], from_way=[True], name=[None]
        ),
        "plazas": _gdf([], osm_id=[], from_way=[], name=[]),
        "trees": _gdf(trees, osm_id=list(range(10, 10 + len(trees)))),
    }


def test_ground_layers():
    buildings = gpd.GeoSeries([box(X0 + 440, Y0 + 440, X0 + 460, Y0 + 460)], crs="EPSG:2154")
    g = ground.bake_ground(TILE, _osm(), buildings)
    w = g["water"].arrays()
    assert np.allclose(w["position"][:, 2], ground.WATER_Z)
    wx = w["position"][:, 0] + CITY_ORIGIN[0]
    assert wx.min() >= X0 - 1e-3 and wx.max() <= X1 + 1e-3  # clipped to the tile
    a = g["ground"].arrays()
    pos, col = a["position"], a["color"][:, :3]

    def has(name):
        c = np.round(ground.COLOURS[name] * 255).astype(np.uint8)
        return (col == c).all(axis=1)

    # Street over land only; the bridge deck spans the river above it.
    street = has("street")
    sy = pos[street, 1] + CITY_ORIGIN[1]
    assert street.any() and not ((sy > Y0 + 201) & (sy < Y0 + 299)).any()
    assert np.isclose(pos[has("bridge"), 2], ground.Z["bridge"]).all()
    # Quay walls go from the river up to street level, but not along the tile edges.
    quay = pos[has("quay") & (pos[:, 2] < -1)]
    assert len(quay) and np.isclose(quay[:, 2].min(), ground.WATER_Z)
    assert has("park").any()
    # Trees: in water / in buildings are dropped; 2 triangles × 4 trunk sides + 20 crown each.
    assert g["trees"].triangles == 3 * (8 + 20)


def test_tree_cap_and_glb():
    g = ground.bake_ground(TILE, _osm(n_trees=ground.MAX_TREES + 50), None)
    assert g["trees"].triangles == ground.MAX_TREES * 28
    raw = gltf.build_glb(TILE.id, "ground", {k: m.arrays() for k, m in g.items()})
    assert glb.validate_tile_gltf(glb.read_glb(raw)[0], "ground", TILE.id) == [
        "ground",
        "water",
        "trees",
    ]
    packed = gltf.pack(raw)
    assert glb.validate_tile_gltf(glb.read_glb(packed)[0], "ground", TILE.id) == [
        "ground", "water", "trees",
    ]  # fmt: skip
