"""Building meshes: roofs, party walls, LODs, glTF conventions and per-tile budgets."""

from __future__ import annotations

import geopandas as gpd
import numpy as np
from shapely.geometry import Polygon, box

from petit_paris import landmarks
from petit_paris.bake import buildings as bld
from petit_paris.bake import gltf, mesh, tiles
from petit_paris.formats import glb
from petit_paris.geo import CITY_ORIGIN, tile_of, wgs84_to_l93

X0, Y0 = 651_000.0, 6_862_000.0  # tile 1302_13724
TILE = "1302_13724"


def _gdf(rows: list[dict]) -> gpd.GeoDataFrame:
    defaults = {
        "period": 3,
        "tissu": "TR",
        "roof": "flat",
        "roof_mat": "A",
        "tile": TILE,
        "church": False,
        "h_max": None,
    }
    rows = [{**defaults, "id": k + 1, **r} for k, r in enumerate(rows)]
    return gpd.GeoDataFrame(rows, geometry=[r.pop("geometry") for r in rows], crs="EPSG:2154")


def _box(dx, dy, w, h):
    return box(X0 + dx, Y0 + dy, X0 + dx + w, Y0 + dy + h)


def test_triangulate_with_hole_is_ccw():
    p = Polygon([(0, 0), (10, 0), (10, 10), (0, 10)], [[(3, 3), (3, 7), (7, 7), (7, 3)]])
    v, t = mesh.triangulate(p)
    a, b, c = v[t[:, 0]], v[t[:, 1]], v[t[:, 2]]
    cross = (b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])
    assert (cross > 0).all()
    assert np.isclose(np.abs(cross).sum() / 2, 100 - 16)


def test_walls_face_outward():
    tris, bottom = mesh.walls(box(0, 0, 10, 10), 0.0, 5.0)
    assert tris.shape == (8, 3, 3)
    n = np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])
    centre = tris.mean(axis=1)[:, :2] - 5
    assert (np.einsum("ij,ij->i", n[:, :2], centre) > 0).all()
    assert bottom.sum() == 4 * 3  # two base vertices per lower triangle, one per upper


def test_roofs():
    b = _gdf([
        {"geometry": _box(0, 0, 20, 12), "height": 20.0, "roof": "mansard"},
        {"geometry": _box(40, 0, 8, 6), "height": 9.0, "roof": "gable", "roof_mat": "T"},
        {"geometry": _box(80, 0, 10, 10), "height": 6.0, "roof": "flat", "roof_mat": "V"},
    ])  # fmt: skip
    a = bld.lod0(b).arrays()
    pos, nrm, col = a["position"], a["normal"], a["color"]
    m = pos[:, 0] < X0 - CITY_ORIGIN[0] + 30  # the mansard building
    assert np.isclose(pos[m, 2].max(), 20.0)
    # Brisis faces are steep (~70°) and zinc coloured.
    zinc = np.round(bld.ROOF_COLOURS["mansard"] * 255).astype(np.uint8)
    brisis = m & (np.abs(nrm[:, 2]) > 0.2) & (np.abs(nrm[:, 2]) < 0.5)
    assert brisis.any() and (col[brisis, :3] == zinc).all()
    # Eaves one floor below the top.
    walls_ = m & (np.abs(nrm[:, 2]) < 1e-3)
    assert np.isclose(pos[walls_, 2].max(), 20.0 - bld.FLOOR)
    green = np.round(bld.ROOF_COLOURS["green"] * 255).astype(np.uint8)
    assert ((col[:, :3] == green).all(axis=1) & (pos[:, 2] == 6.0)).any()
    # Seeds: alpha is per building.
    assert set(np.unique(col[:, 3])) == {bld.seed(1), bld.seed(2), bld.seed(3)}


def test_party_walls_hidden():
    lone = _gdf([{"geometry": _box(0, 0, 10, 10), "height": 15.0}])
    row = _gdf([
        {"geometry": _box(0, 0, 10, 10), "height": 15.0},
        {"geometry": _box(10, 0, 10, 10), "height": 10.0},
    ])  # fmt: skip
    t_lone = bld.lod0(lone).triangles
    a = bld.lod0(row).arrays()
    # Lone: 4 walls (8 tris) + cap (2). Row: the 10 m building loses its shared wall entirely; the
    # 15 m one keeps only the 5 m above the neighbour (still 2 tris). So 4 + 3 walls, 2 caps.
    assert t_lone == 10
    assert a["indices"].size // 3 == (4 + 3) * 2 + 2 * 2
    pos = a["position"]
    shared = np.isclose(pos[:, 0], X0 + 10 - CITY_ORIGIN[0]) & (np.abs(a["normal"][:, 0]) > 0.99)
    assert np.isclose(pos[shared, 2].min(), 10.0)


def test_lod1_merges_blocks():
    b = _gdf([{"geometry": _box(12 * k, 0, 12, 15), "height": 18.0 + k} for k in range(8)])
    lod0, lod1 = bld.lod0(b), bld.lod1(b)
    assert len(bld.blocks(b)) == 1
    assert lod1.triangles == 10  # one box: 4 walls + 2 cap triangles
    assert lod1.triangles * 6 <= lod0.triangles


def test_glb_conventions_and_packing():
    b = _gdf([{"geometry": _box(0, 0, 20, 12), "height": 20.0, "roof": "mansard"}])
    raw = gltf.build_glb(TILE, "lod0", {"buildings": bld.lod0(b).arrays()})
    js, _ = glb.read_glb(raw)
    assert glb.validate_tile_gltf(js, "lod0", TILE) == ["buildings"]
    # glTF space: x, up, −north.
    acc = js["accessors"][js["meshes"][0]["primitives"][0]["attributes"]["POSITION"]]
    assert np.isclose(acc["max"][1], 20.0)
    assert np.isclose(acc["min"][2], -(Y0 + 12 - CITY_ORIGIN[1]), atol=1e-3)
    packed = gltf.pack(raw)
    pj, _ = glb.read_glb(packed)
    assert glb.validate_tile_gltf(pj, "lod0", TILE) == ["buildings"]
    assert set(pj["extensionsUsed"]) == {"EXT_meshopt_compression", "KHR_mesh_quantization"}
    assert len(packed) < len(raw)


def test_dense_tile_budget():
    """A synthetic tile denser than any in the slice (1 600 mansard buildings in rows) stays within
    the §3 budgets."""
    rows = []
    for i in range(40):
        for j in range(40):
            h = 14.0 + (i * 7 + j * 3) % 12
            rows.append(
                {"geometry": _box(12 * i, 12 * j, 11.5 if j % 4 else 12, 9.5), "height": h,
                 "roof": "mansard" if (i + j) % 3 else "flat", "period": [1, 2, 3, 5, 6, 8][j % 6]}
            )  # fmt: skip
    b = _gdf(rows)
    lod0, lod1 = bld.lod0(b), bld.lod1(b)
    assert lod0.triangles <= tiles.LOD0_MAX_TRIANGLES
    assert lod1.triangles <= tiles.LOD1_MAX_TRIANGLES
    packed = gltf.pack(gltf.build_glb(TILE, "lod0", {"buildings": lod0.arrays()}))
    assert len(packed) <= tiles.LOD0_MAX_BYTES


# --- landmarks (M1.1 §1.6) -----------------------------------------------------------------------


def _parts(rows: list[dict]) -> gpd.GeoDataFrame:
    cols = {"height": None, "min_height": None, "roof_shape": None, "roof_height": None,
            "roof_direction": None, "levels": None, "min_level": None}  # fmt: skip
    rows = [{**cols, **r} for r in rows]
    return gpd.GeoDataFrame(
        rows, geometry=[r.pop("geometry") for r in rows], crs="EPSG:2154"
    ).astype({k: float for k in cols if k != "roof_shape" and k != "roof_direction"})


def _top(mb) -> float:
    return float(mb.arrays()["position"][:, 2].max())


def test_landmark_uses_osm_parts_with_roofs():
    church = _gdf([{"geometry": _box(0, 0, 30, 20), "height": 20.0, "h_max": 60.0, "tissu": "ER",
                    "church": True}])  # fmt: skip
    parts = _parts([
        {"geometry": _box(0, 0, 20, 20), "height": 30.0, "roof_shape": "gabled", "roof_height": 8},
        {"geometry": _box(20, 0, 10, 10), "height": 52.0, "roof_shape": "pyramidal",
         "roof_height": 12},
    ])  # fmt: skip
    a = bld.lod0(church, parts=parts).arrays()
    assert np.isclose(a["position"][:, 2].max(), 52.0)
    slate = np.round(bld.ROOF_COLOURS["slate"] * 255).astype(np.uint8)
    assert (a["color"][:, :3] == slate).all(axis=1).any()
    # The part-less quarter of the footprint is extruded to h_med (20 m), not to h_max.
    rest = a["position"][a["position"][:, 0] > 20 + X0 - CITY_ORIGIN[0] + 1]
    assert (rest[rest[:, 1] > Y0 - CITY_ORIGIN[1] + 11][:, 2] <= 20.0 + 1e-3).all()


def test_landmark_without_parts_goes_to_h_max_church_gets_a_pitched_roof():
    b = _gdf([
        {"geometry": _box(0, 0, 12, 30), "height": 15.0, "h_max": 30.0, "tissu": "ER"},
        {"geometry": _box(40, 0, 12, 30), "height": 15.0, "h_max": 30.0, "church": True},
        {"geometry": _box(80, 0, 12, 30), "height": 15.0, "h_max": 30.0},
    ])  # fmt: skip
    a = bld.lod0(b).arrays()
    z = a["position"][:, 2]
    x = a["position"][:, 0] + CITY_ORIGIN[0] - X0
    assert np.isclose(z[x < 20].max(), 30.0)  # ER → h_max
    nz = np.abs(a["normal"][:, 2])
    church = (x > 30) & (x < 60)
    assert ((nz > 0.2) & (nz < 0.99) & church).any()  # sloped faces: pitched roof
    assert np.isclose(z[church].max(), 30.0)
    assert np.isclose(z[x > 70].max(), 15.0)  # an ordinary building stays at h_med


def test_landmarks_never_merge_into_lod1_blocks():
    row = [{"geometry": _box(12 * k, 0, 12, 15), "height": 18.0} for k in range(5)]
    row[2] = {**row[2], "tissu": "ER", "h_max": 50.0}
    b = _gdf(row)
    a = bld.lod1(b).arrays()
    pos = a["position"]
    x0 = X0 - CITY_ORIGIN[0]
    mid = (pos[:, 0] > x0 + 23.5) & (pos[:, 0] < x0 + 36.5)
    assert np.isclose(pos[mid, 2].max(), 50.0)  # own silhouette, not the block's mean height
    assert np.isclose(pos[~mid][:, 2].max(), 18.0)
    assert len(bld.blocks(b[b.tissu != "ER"])) == 2


def test_landmark_parts_with_levels_and_unknown_heights():
    b = _gdf([{"geometry": _box(0, 0, 20, 20), "height": 14.0, "tissu": "ER", "h_max": 14.0}])
    parts = _parts([
        {"geometry": _box(0, 0, 10, 20), "levels": 5.0},
        {"geometry": _box(10, 0, 10, 20)},  # nothing known: the footprint's h_med
    ])  # fmt: skip
    a = bld.lod0(b, parts=parts).arrays()
    x = a["position"][:, 0] + CITY_ORIGIN[0] - X0
    assert np.isclose(a["position"][x < 10, 2].max(), 5 * bld.LEVEL)
    assert np.isclose(a["position"][x > 10, 2].max(), 14.0)


def test_part_assignment_is_global_and_one_to_one():
    b = _gdf([
        {"geometry": _box(0, 0, 20, 20), "tissu": "ER"},
        {"geometry": _box(20, 0, 20, 20), "tissu": "ER"},
    ])  # fmt: skip
    parts = _parts([{"geometry": _box(19.5, 5, 1, 1), "height": 9.0}])  # on the shared wall
    asg = bld.assign_parts(b, parts)
    assert sum(len(v) for v in asg.values()) == 1
    assert bld.assign_parts(b, None) == {}


def _at(hero_key: str, w: float, h: float):
    hero = next(x for x in landmarks.HEROES if x.key == hero_key)
    x, y = wgs84_to_l93(*hero.lonlat)
    return box(x - w / 2, y - h / 2, x + w / 2, y + h / 2)


def test_hero_overrides_replace_the_footprint_extrusion():
    b = gpd.GeoDataFrame(
        [
            {"id": 1, "tile": TILE, "height": 47.0, "h_max": 59.0, "tissu": "IGH", "church": False,
             "period": 1, "roof": "mansard", "roof_mat": "A"},
            {"id": 2, "tile": TILE, "height": 11.0, "h_max": 24.0, "tissu": "ER", "church": False,
             "period": 9, "roof": "flat", "roof_mat": "A"},
            {"id": 3, "tile": TILE, "height": 14.0, "h_max": 23.0, "tissu": "ER", "church": False,
             "period": 9, "roof": "flat", "roof_mat": "A"},
            {"id": 4, "tile": TILE, "height": 20.0, "h_max": 20.0, "tissu": "IGH", "church": False,
             "period": 1, "roof": "mansard", "roof_mat": "A"},
        ],
        geometry=[_at("tour-saint-jacques", 12, 13), _at("pyramide-du-louvre", 35, 35),
                  _at("canopee-des-halles", 120, 60), _box(0, 0, 10, 10)],
        crs="EPSG:2154",
    )  # fmt: skip
    assert landmarks.curated_ids(b) == {1, 2, 3}  # the IGH slab elsewhere is not a landmark
    for lod in (bld.lod0, bld.lod1):
        a = lod(b).arrays()
        pos, col = a["position"], a["color"]
        x, y = pos[:, 0] + CITY_ORIGIN[0], pos[:, 1] + CITY_ORIGIN[1]
        tx, ty = wgs84_to_l93(2.34892, 48.858)
        tower = np.hypot(x - tx, y - ty) < 9
        assert np.isclose(pos[tower, 2].max(), 54.0)  # the statue, not Apur's 59 m h_max
        glass = np.round(bld.HERO_MATERIALS["glass"] * 255).astype(np.uint8)
        g = (col[:, :3] == glass).all(axis=1)
        assert g.any() and np.isclose(pos[g, 2].max(), 21.6)
        gold = np.round(bld.HERO_MATERIALS["gold"] * 255).astype(np.uint8)
        k = (col[:, :3] == gold).all(axis=1)
        assert k.any() and np.isclose(pos[k, 2].max(), 14.5)


# Real heights (m), within 10 %: the overview reads a hero by its silhouette and height.
HERO_HEIGHTS = {
    "tour-saint-jacques": 54, "pyramide-du-louvre": 21.6, "canopee-des-halles": 14.5,
    "arc-de-triomphe": 50, "dome-des-invalides": 107, "pantheon": 83, "tour-montparnasse": 210,
    "opera-garnier": 56, "centre-pompidou": 45.5, "philharmonie-de-paris": 52, "tours-duo": 180,
}  # fmt: skip


def _hero_pieces(h: landmarks.Hero):
    if h.is_point:
        return h.point_pieces()
    x, y = wgs84_to_l93(*h.lonlat)
    x, y = x - CITY_ORIGIN[0], y - CITY_ORIGIN[1]
    return h.build(box(x - 30, y - 30, x + 30, y + 30))


def test_every_hero_builds_at_its_height_with_known_materials():
    assert {h.key for h in landmarks.HEROES} == set(HERO_HEIGHTS)
    for h in landmarks.HEROES:
        pieces = [(t, m) for t, m in _hero_pieces(h) if len(t)]
        assert pieces, h.key
        for t, m in pieces:
            assert m in bld.HERO_MATERIALS, (h.key, m)
            assert t.shape[1:] == (3, 3) and np.isfinite(t).all(), h.key
        top = max(float(t[..., 2].max()) for t, _ in pieces)
        assert abs(top - HERO_HEIGHTS[h.key]) <= 0.1 * HERO_HEIGHTS[h.key], (h.key, top)


def test_landmarks_go_to_their_own_group_and_point_heroes_to_their_tile():
    b = _gdf([
        {"geometry": _box(0, 0, 10, 10), "height": 15.0},
        {"geometry": _box(40, 0, 12, 30), "height": 15.0, "h_max": 30.0, "tissu": "ER"},
    ])  # fmt: skip
    for lod in (bld.lod0, bld.lod1):
        lm = mesh.MeshBuilder()
        a = lod(b, landmarks_mb=lm).arrays()
        assert np.isclose(a["position"][:, 2].max(), 15.0)  # the landmark is not in `buildings`
        assert np.isclose(lm.arrays()["position"][:, 2].max(), 30.0)
    arc = next(h for h in landmarks.POINT_HEROES if h.key == "arc-de-triomphe")
    tile = tile_of(*arc.l93()).id
    assert arc in landmarks.point_heroes_in([tile])
    assert arc not in landmarks.point_heroes_in([TILE])
    lm = bld.add_point_heroes(mesh.MeshBuilder(), [arc])
    assert np.isclose(lm.arrays()["position"][:, 2].max(), 50.0)
