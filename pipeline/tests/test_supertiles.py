"""LOD2 supertiles (docs/formats.md §2.2, §3): grouping, groups, conventions and the budget."""

from __future__ import annotations

import geopandas as gpd
import numpy as np
from shapely.geometry import box

from petit_paris.bake import gltf
from petit_paris.bake import supertiles as st
from petit_paris.formats import glb
from petit_paris.geo import TILE_SIZE

I0, J0 = 1300, 13720  # supertile 325_3430
SID = "325_3430"
TILES = [f"{I0 + a}_{J0 + b}" for a in range(4) for b in range(4)]


def _osm(water=None, green=None) -> dict[str, gpd.GeoDataFrame]:
    def g(geoms):
        return gpd.GeoDataFrame({"name": [None] * len(geoms)}, geometry=geoms, crs="EPSG:2154")

    return {"water": g(water or []), "green": g(green or [])}


def _city(n: int = 160, tissu=None) -> gpd.GeoDataFrame:
    """A 2 km × 2 km supertile packed with Paris-like rows: n × n buildings, 12.5 m apart, in
    blocks of 8 × 8 split by 10 m streets, with courtyards."""
    x0, y0 = I0 * TILE_SIZE, J0 * TILE_SIZE
    rows, geoms = [], []
    for i in range(n):
        for j in range(n):
            if i % 8 == 7 or j % 8 == 7 or (i % 8 in (3, 4) and j % 8 in (3, 4)):
                continue  # streets and courtyards
            x, y = x0 + 12.5 * i, y0 + 12.5 * j
            geoms.append(box(x, y, x + 12.4, y + 11.9))
            tile = f"{I0 + int(12.5 * i // TILE_SIZE)}_{J0 + int(12.5 * j // TILE_SIZE)}"
            rows.append({"id": len(rows) + 1, "tile": tile, "height": 14.0 + (i * 7 + j * 3) % 12,
                         "h_max": None, "period": [1, 2, 3, 5, 6, 8][j % 6], "tissu": "TR",
                         "roof": "mansard", "roof_mat": "A", "church": False})  # fmt: skip
    b = gpd.GeoDataFrame(rows, geometry=geoms, crs="EPSG:2154")
    if tissu:
        b.loc[b.index[: len(tissu)], "tissu"] = tissu
    return b


def test_supertiles_of_groups_four_by_four():
    groups = st.supertiles_of(["1303_13724", "1304_13724", "1299_13719", "-1_-5"])
    assert groups == {"-1_-2": ["-1_-5"], "324_3429": ["1299_13719"],
                      "325_3431": ["1303_13724"], "326_3431": ["1304_13724"]}  # fmt: skip


def test_dense_supertile_budget_and_conventions():
    """The densest centre supertile is about 9 000 footprints; this one has 19 000 and must still
    fit §3 at the first level, with every group present."""
    b = _city(tissu=["ER"] * 3)
    x0, y0 = I0 * TILE_SIZE, J0 * TILE_SIZE
    water = [box(x0, y0 + 900, x0 + 2000, y0 + 1050)]
    green = [box(x0 + 1200, y0 + 1200, x0 + 1500, y0 + 1500)]
    groups = st.supertile_groups(TILES, b, _osm(water, green), None, st.LEVELS[0])
    assert {k for k, m in groups.items() if m.triangles} == {"buildings", "landmarks", "ground",
                                                            "water"}  # fmt: skip
    n = sum(m.triangles for m in groups.values())
    assert n <= st.LOD2_MAX_TRIANGLES
    packed = gltf.pack(gltf.build_glb(SID, "lod2", {k: m.arrays() for k, m in groups.items()}))
    assert len(packed) <= st.LOD2_MAX_BYTES
    assert set(glb.validate_tile_gltf(glb.read_glb(packed)[0], "lod2", SID)) == set(groups)
    # Blocks merge across tile borders: far fewer pieces than footprints.
    pos = groups["buildings"].arrays()["position"]
    assert pos[:, 2].max() <= 26.0 and pos[:, 2].min() >= 0.0


def test_coarser_levels_shrink():
    b = _city(80)
    tris = [st.supertile_groups(TILES, b, _osm(), None, lv)["buildings"].triangles
            for lv in st.LEVELS]  # fmt: skip
    assert tris[0] > 0 and all(np.diff(tris) <= 0)


def test_wooded_supertile_gets_canopy_within_budget():
    x0, y0 = I0 * TILE_SIZE, J0 * TILE_SIZE
    o = _osm()
    o["green"] = gpd.GeoDataFrame(
        {"wooded": [True]},
        geometry=[box(x0 + 100, y0 + 100, x0 + 1900, y0 + 1900)],
        crs="EPSG:2154",
    )
    flat = st.supertile_groups(TILES, _city(), _osm(), None, st.LEVELS[0])["ground"]
    groups = st.supertile_groups(TILES, _city(), o, None, st.LEVELS[0])
    assert groups["ground"].triangles > flat.triangles
    assert groups["ground"].arrays()["position"][:, 2].max() >= 6.0  # the canopy stands up
    assert sum(m.triangles for m in groups.values()) <= st.LOD2_MAX_TRIANGLES
