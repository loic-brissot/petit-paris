"""Terrain bake (M2.1 R2): the heightfield from a synthetic DTM, geometry draped on it."""

from __future__ import annotations

import json

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import LineString, Point, box

from petit_paris.areas import get_area
from petit_paris.bake import buildings as bld
from petit_paris.bake import drape, ground, terrain
from petit_paris.bake import supertiles as st
from petit_paris.formats.terrain import Terrain, height_at, read_terrain, write_heights
from petit_paris.geo import CITY_ORIGIN, TILE_SIZE, Tile
from petit_paris.ingest import dem, sources

OX, OY = CITY_ORIGIN


def _slope(dzdx: float = 0.1, dzdy: float = 0.0, x0=-1000.0, y0=-1000.0, n=200, z0=0.0) -> Terrain:
    """z = z0 + dzdx·x + dzdy·y over [-1000, 3000]²: world coordinates, 20 m step."""
    xs = x0 + np.arange(n) * 20.0
    ys = y0 + np.arange(n) * 20.0
    z = z0 + dzdx * xs[None, :] + dzdy * ys[:, None]
    return Terrain(x0, y0, 20.0, n, n, 0.01, 30.0, np.round(z / 0.01).astype(np.int16))


# --- the DTM ingest ------------------------------------------------------------------------------


def test_dtm_blocks_tile_the_bounds_and_urls_are_wms():
    a = get_area("paris")
    x0, y0, x1, y1 = sources.dtm_bounds(a)
    assert x0 % 5 == 0 and y1 % 5 == 0 and x0 < a.bake_bbox_l93[0] - 99
    blocks = sources.dtm_blocks(a)
    assert sum(w * h for _, _, w, h in blocks) == round((x1 - x0) / 5) * round((y1 - y0) / 5)
    assert max(max(w, h) for _, _, w, h in blocks) <= sources.DTM_BLOCK
    url = sources.dtm_url(*blocks[0])
    assert "ELEVATION.ELEVATIONGRIDCOVERAGE.HIGHRES" in url and "x-bil" in url
    assert "EPSG%3A2154" in url


def test_read_block_is_south_first_with_nodata(tmp_path):
    raw = np.array([[1, 2, 3], [4, 5, -99999.0]], "<f4")  # north row first, as served
    p = tmp_path / "b.bil"
    p.write_bytes(raw.tobytes())
    a = dem.read_block(p, 3, 2)
    assert a[0, 0] == 4 and a[1, 2] == 3 and np.isnan(a[0, 2])


# --- the heightfield -----------------------------------------------------------------------------


def test_gaussian_keeps_a_plane_and_smooths_a_step():
    y, x = np.mgrid[0:60, 0:60]
    plane = 2.0 * x + y
    assert np.allclose(terrain.gaussian(plane, 2.5)[10:-10, 10:-10], plane[10:-10, 10:-10])
    step = np.where(x < 30, 0.0, 10.0)
    g = terrain.gaussian(step, 2.5)
    assert 0 < g[30, 29] < 5 < g[30, 30] < 10 and np.isclose(g[30, 0], 0.0, atol=1e-3)


def test_fill_bridges_a_river_across_its_width():
    a = np.full((20, 40), 30.0)
    a[:, 15:25] = 26.0  # the river runs north–south, 10 cells wide, 4 m lower
    a[:, :] += np.arange(40) * 0.1  # a slight slope
    m = np.zeros(a.shape, bool)
    m[:, 14:26] = True
    f = terrain.fill_masked(a, m)
    expect = np.interp(np.arange(14, 26), [13, 26], [a[0, 13], a[0, 26]])
    assert np.allclose(f[10, 14:26], expect, atol=1e-6)
    assert np.array_equal(f[~m], a[~m])


def _synthetic():
    """A 6 km × 3 km city: a 100 m hill at (650 800, 6 862 700), the river 100 m wide along
    y = 6 862 000 that the DTM shows 4 m under its banks."""
    x0, y0, step = 649_000.0, 6_860_000.0, 5.0
    nx, ny = 1400, 700
    x = x0 + (np.arange(nx) + 0.5) * step
    y = y0 + (np.arange(ny) + 0.5) * step
    xx, yy = np.meshgrid(x, y)
    alt = 30.0 + 100.0 * np.exp(-((xx - 650_800) ** 2 + (yy - 6_862_700) ** 2) / (2 * 300.0**2))
    alt = np.where(np.abs(yy - 6_862_000) < 50, 26.0, alt)
    grid = {"x0": x0, "y0": y0, "step": step, "nx": nx, "ny": ny}
    water = gpd.GeoDataFrame(
        {"osm_id": [1]}, geometry=[box(649_000, 6_861_950, 656_000, 6_862_050)], crs="EPSG:2154"
    )
    quays = [LineString([(649_000, 6_862_080), (656_000, 6_862_080)]),
             LineString([(649_000, 6_861_920), (656_000, 6_861_920)])]  # fmt: skip
    roads = gpd.GeoDataFrame(
        {"highway": ["primary"] * 2, "bridge": [None, None], "tunnel": [None, None]},
        geometry=quays,
        crs="EPSG:2154",
    )
    return alt.astype(np.float32), grid, water, roads, (649_500, 6_860_500, 655_500, 6_863_500)


def test_heightfield_has_no_river_ditch_and_the_quays_at_zero():
    alt, grid, water, roads, bbox = _synthetic()
    h, entry, water_z = terrain.compute_heightfield(alt, grid, water, roads, bbox)
    t = read_terrain(write_heights(h), entry)
    assert entry["path"] == "terrain/heights.bin" and entry["step"] == 20 and entry["scale"] == 0.01
    assert t.heights.shape == (entry["ny"], entry["nx"])
    # The datum is the street altitude along the banks, near the plain's 30 m.
    assert 30.0 <= entry["datum"] < 31.0
    ox, oy = CITY_ORIGIN
    river = height_at(t, 652_500 - ox, 6_862_000 - oy)
    quay = height_at(t, 652_500 - ox, 6_862_080 - oy)
    assert abs(quay) < 0.5 and abs(river) < 0.5  # a 4 m real ditch would be −8 here
    assert water_z == pytest.approx(-4.0, abs=1.5)  # 4 m under a flat plain
    peak = height_at(t, 650_800 - ox, 6_862_700 - oy)
    assert peak == pytest.approx(2 * (130 - entry["datum"]), abs=3.0)
    # Covers the bake bbox on a 20 m lattice anchored on the world origin.
    assert entry["x0"] % 20 == 0 and entry["x0"] + OX <= bbox[0]
    assert entry["x0"] + (entry["nx"] - 1) * 20 + OX >= bbox[2]


def test_vectorised_height_matches_the_contract():
    t = _slope(0.1, 0.03)
    rng = np.random.default_rng(1)
    x, y = rng.uniform(-1200, 3200, 200), rng.uniform(-1200, 3200, 200)  # past the edges too
    ref = [height_at(t, a, b) for a, b in zip(x, y, strict=True)]
    assert np.allclose(terrain.heights_at(t, x, y), ref)
    assert terrain.heights_at(None, x, y).tolist() == [0.0] * 200


# --- buildings -----------------------------------------------------------------------------------


def _row(poly, **kw):
    r = {"id": 1, "tile": "1302_13724", "height": 20.0, "period": 3, "tissu": "TR",
         "roof": "flat", "roof_mat": "A", "church": False, "h_max": None, **kw}  # fmt: skip
    return gpd.GeoDataFrame([r], geometry=[poly], crs="EPSG:2154")


def test_building_stands_on_the_lowest_ground_and_sinks_half_a_metre():
    t = _slope(0.1)  # z = 0.1·x: a 20 m footprint spans 2 m of ground
    x0, y0 = 651_100.0, 6_862_100.0
    wx = x0 - OX  # local x of the footprint's west side
    b = _row(box(x0, y0, x0 + 20, y0 + 20))
    for fn in (bld.lod0, bld.lod1):
        pos = fn(b, terrain=t).arrays()["position"]
        base = 0.1 * wx
        assert pos[:, 2].min() == pytest.approx(base - bld.SINK, abs=0.02)
        assert pos[:, 2].max() == pytest.approx(base + 20.0, abs=0.02)
    flat = bld.lod0(b).arrays()["position"]
    assert flat[:, 2].min() == 0.0 and flat[:, 2].max() == 20.0  # a flat world is unchanged


def test_party_wall_hiding_follows_absolute_roof_heights():
    t = _slope(0.1)
    x0, y0 = 651_100.0, 6_862_100.0
    low = _row(box(x0, y0, x0 + 20, y0 + 20), height=10.0)
    high = _row(box(x0 + 20, y0, x0 + 40, y0 + 20), height=10.0, id=2)
    both = pd.concat([low, high], ignore_index=True)
    one = bld.lod0(low, terrain=t).triangles
    two = bld.lod0(both, terrain=t).triangles
    # The shared wall is hidden below the uphill neighbour's base … so the pair has fewer walls
    # than two lone buildings.
    assert two < 2 * one + 0 and two > one


def test_point_heroes_and_landmarks_stand_on_the_terrain():
    from petit_paris import landmarks

    t = _slope(0.05)
    hero = landmarks.POINT_HEROES[0]
    x, y = hero.l93()
    mb = bld.add_point_heroes(bld.MeshBuilder(), [hero], t)
    z = mb.arrays()["position"][:, 2]
    local = terrain.heights_at(t, x - OX, y - OY)
    assert z.min() <= float(local) + 20 * 0.05 - bld.SINK + 0.1  # at the lowest of the 20 m ring


# --- ground --------------------------------------------------------------------------------------

TILE = Tile(1303, 13724)
X0, Y0, X1, Y1 = TILE.bounds_l93


def _osm():
    from test_ground import _osm as base

    return base()


def test_ground_is_subdivided_and_follows_the_terrain():
    t = _slope(0.08, 0.04, z0=60.0)  # 20 … 100 m over the tile
    g = ground.bake_ground(TILE, _osm(), None, t)
    pos = g["ground"].arrays()["position"].astype(float)
    tris = pos.reshape(-1, 3, 3)
    assert drape.max_edge_length(tris) < drape.MAX_EDGE
    # Every vertex is the terrain plus one of the layer offsets (or a quay / bridge wall's).
    h = terrain.heights_at(t, pos[:, 0], pos[:, 1])
    off = pos[:, 2] - h
    allowed = [
        *ground.Z.values(),
        ground.Z["bridge"] - ground.BRIDGE_THICKNESS,
        ground.WATER_Z,
        0.0,
    ]
    assert np.isclose(off[:, None], np.array(allowed)[None, :], atol=1e-3).any(axis=1).all()
    assert (off < -3.9).any()  # the quay walls reach down to the water
    # The water lies WATER_Z under the ground, so it never floods a bank.
    wp = g["water"].arrays()["position"].astype(float)
    wh = terrain.heights_at(t, wp[:, 0], wp[:, 1])
    assert np.allclose(wp[:, 2] - wh, ground.WATER_Z, atol=1e-3)
    # Trees stand on it.
    tp = g["trees"].arrays()["position"]
    assert tp[:, 2].min() >= terrain.heights_at(t, tp[:, 0], tp[:, 1]).min() - 1e-3
    assert tp[:, 2].min() > 15  # they stand on the slope, not at 0


def test_flat_world_ground_is_unchanged():
    a = ground.bake_ground(TILE, _osm(), None)["ground"]
    b = ground.bake_ground(TILE, _osm(), None, None)["ground"]
    assert a.triangles == b.triangles
    assert a.triangles < 400  # no lattice cuts


def test_drape_cap_covers_the_polygon_exactly_without_cracks():
    t = _slope(0.1)
    poly = box(10, 10, 130, 77).difference(box(40, 30, 70, 50)).union(Point(100, 60).buffer(12))
    for cell in (drape.GROUND_CELL, 25.0, 40.0):
        tris = drape.cap(poly.buffer(0), 0.0, t, cell)
        d1, d2 = tris[:, 1, :2] - tris[:, 0, :2], tris[:, 2, :2] - tris[:, 0, :2]
        cross = d1[:, 0] * d2[:, 1] - d1[:, 1] * d2[:, 0]
        assert (cross > 0).all()  # up-facing
        area = 0.5 * cross.sum()
        assert area == pytest.approx(poly.area, rel=1e-6)
        assert drape.max_edge_length(tris) <= cell * 2**0.5 + 1e-6


def test_lod2_ground_is_draped_at_20_to_40_m_and_in_budget():
    from test_supertiles import SID, TILES, _city  # noqa: F401
    from test_supertiles import _osm as st_osm

    t = _slope(0.05)
    x0, y0 = 1300 * TILE_SIZE, 13720 * TILE_SIZE
    water = [box(x0, y0 + 900, x0 + 2000, y0 + 1050)]
    green = [box(x0 + 1200, y0 + 1200, x0 + 1500, y0 + 1500)]
    b = _city(tissu=["ER"] * 3)
    for lv in st.LEVELS:
        groups = st.supertile_groups(TILES, b, st_osm(water, green), None, lv, t)
        g = groups["ground"].arrays()["position"].astype(float).reshape(-1, 3, 3)
        assert drape.max_edge_length(g) <= lv.ground_cell * 2**0.5 + 1e-6
        assert 20 <= lv.ground_cell <= 40
        h = terrain.heights_at(t, g[..., 0], g[..., 1])
        assert (g[..., 2] >= h + ground.WATER_Z - 1e-3).all()  # only quay walls go under
        assert (groups["buildings"].arrays()["position"][:, 2] >= h.min() - 1).all()
    flat = st.supertile_groups(TILES, b, st_osm(water, green), None, st.LEVELS[0])
    hilly = st.supertile_groups(TILES, b, st_osm(water, green), None, st.LEVELS[0], t)
    assert hilly["ground"].triangles > flat["ground"].triangles
    assert sum(m.triangles for m in hilly.values()) <= st.LOD2_MAX_TRIANGLES


# --- the stage and the manifest ------------------------------------------------------------------


def test_manifest_carries_terrain_and_the_lowest_water(tmp_path, monkeypatch):
    from test_publish import _bake

    from petit_paris.bake import STAGES
    from petit_paris.bake.manifest import write_manifests
    from petit_paris.formats.manifest import load_world_manifest

    ctx = _bake(tmp_path, monkeypatch)
    write_manifests(ctx, list(STAGES))
    w = load_world_manifest((ctx.out / "manifest.json").read_bytes())
    assert "terrain" not in w and w["waterZ"] == ground.WATER_Z  # no terrain stage: flat world
    assert terrain.load_terrain(ctx) is None

    t = _slope(0.05, z0=10.0)
    entry = {"path": "terrain/heights.bin", "x0": t.x0, "y0": t.y0, "step": t.step, "nx": t.nx,
             "ny": t.ny, "scale": t.scale, "datum": 30.0}  # fmt: skip
    ctx.write("terrain/heights.bin", write_heights(t.heights))
    (ctx.work / "terrain.json").write_text(json.dumps({"entry": entry, "waterZ": -9.0}))
    write_manifests(ctx, list(STAGES))
    w = load_world_manifest((ctx.out / "manifest.json").read_bytes())
    assert w["terrain"] == entry and w["waterZ"] == -9.0
    got = terrain.load_terrain(ctx)
    assert got is not None and height_at(got, 100.0, 100.0) == height_at(t, 100.0, 100.0)
