"""Mover graphs, route libraries, calibration and pedestrian spawns on a toy street grid."""

from __future__ import annotations

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import LineString, Point

from petit_paris import paths
from petit_paris.areas import get_area
from petit_paris.bake import BakeContext, movers
from petit_paris.bake.graph import build_graph
from petit_paris.formats import movers as fmt
from petit_paris.geo import CITY_ORIGIN

OX, OY = CITY_ORIGIN
STEP = 100.0
N = 12  # grid lines per direction, covering tiles 1303–1305 × 13723–13725 partially


def _grid(oneway_row: int | None = 3) -> gpd.GeoDataFrame:
    """N × N street grid (100 m blocks) centred on the city origin. Node ids are grid positions."""
    rows, geoms = [], []
    nid = lambda i, j: 1_000 + i * N + j  # noqa: E731
    x0, y0 = OX - STEP * (N // 2), OY - STEP * (N // 2)
    wid = 1
    for i in range(N):  # horizontal streets
        for j in range(N - 1):
            hw = "primary" if i == N // 2 else "residential"
            rows.append(
                {
                    "osm_id": wid,
                    "highway": hw,
                    "oneway": "yes" if i == oneway_row else None,
                    "nodes": [nid(i, j), nid(i, j + 1)],
                }
            )
            geoms.append(
                LineString([(x0 + STEP * j, y0 + STEP * i), (x0 + STEP * (j + 1), y0 + STEP * i)])
            )
            wid += 1
    for j in range(N):  # vertical streets
        for i in range(N - 1):
            hw = "cycleway" if j == 2 else "residential"
            rows.append(
                {"osm_id": wid, "highway": hw, "oneway": None, "nodes": [nid(i, j), nid(i + 1, j)]}
            )
            geoms.append(
                LineString([(x0 + STEP * j, y0 + STEP * i), (x0 + STEP * j, y0 + STEP * (i + 1))])
            )
            wid += 1
    df = pd.DataFrame(rows)
    for k in (
        "name",
        "junction",
        "access",
        "motor_vehicle",
        "service",
        "bicycle",
        "foot",
        "cycleway",
        "cycleway:left",
        "cycleway:right",
        "cycleway:both",
        "oneway:bicycle",
        "maxspeed",
        "area",
        "tunnel",
        "bridge",
        "layer",
        "lanes",
    ):
        df[k] = None
    return gpd.GeoDataFrame(df, geometry=geoms, crs="EPSG:2154")


def test_graph_modes_and_oneway():
    roads = _grid()
    car, bike, walk = (build_graph(roads, m) for m in ("car", "bike", "walk"))
    n_h, n_v = N * (N - 1), N * (N - 1)
    # Car: no cycleway column (N − 1 edges), the one-way row counts once.
    assert car.g.ecount() == 2 * (n_h + n_v) - 2 * (N - 1) - (N - 1)
    assert bike.g.ecount() == 2 * (n_h + n_v) - (N - 1)
    assert walk.g.ecount() == 2 * (n_h + n_v)
    # Edge polylines follow the edge direction.
    e = car.g.es[0]
    assert np.allclose(car.geom[0][0], [car.g.vs[e.source]["x"], car.g.vs[e.source]["y"]])
    # Bikes prefer the cycleway: its cost per metre is lower.
    costs = {
        h: c / ln
        for h, c, ln in zip(
            bike.g.es["highway"], bike.g.es["cost"], bike.g.es["length"], strict=True
        )
    }
    assert costs["cycleway"] < costs["residential"]


def test_calibration_converges_on_toy_graph():
    """Targets generated from known route flows are recovered (model = target at counters)."""
    roads = _grid(oneway_row=None)
    gr = build_graph(roads, "car")
    routes = movers.route_library(gr, ["1303_13723", "1304_13724"], 40, "car")
    assert len(routes) == 80
    rng = np.random.default_rng(1)
    x_true = rng.uniform(1, 20, len(routes))
    counted = rng.choice(gr.g.ecount(), 60, replace=False)
    counters = {f"c{k}": [int(e)] for k, e in enumerate(counted)}
    edges = [set(r.edges) for r in routes]
    targets = {
        c: float(sum(x_true[k] for k, es in enumerate(edges) if es & set(e)))
        for c, e in counters.items()
    }
    prior = np.full(len(routes), 5.0)
    x, err = movers.calibrate(edges, counters, targets, prior, iterations=400)
    assert err < 0.02
    _, err0 = movers.calibrate(edges, counters, targets, prior, iterations=0)
    assert err0 > 5 * err
    assert (x > 0).all()


def test_hourly_profile_fallback():
    flat = pd.DataFrame(
        [
            {"k": c, "day_type": dt, "hour": h, "mean": 10.0}
            for c in ("a", "b")
            for dt in ("weekday", "saturday", "sunday_holiday")
            for h in range(24)
        ]
    )
    p = movers.hourly_profile(flat, "k", "car")  # flat → looks broken → generic curve
    assert np.isclose(p[0].mean(), 1.0) and p[0].std() > 0.1
    assert np.allclose(p[2], p[0] * movers.DAY_FACTOR["sunday_holiday"])


def _work(ctx: BakeContext, roads: gpd.GeoDataFrame) -> None:
    w = ctx.work
    roads.to_parquet(w / "osm_roads.parquet")
    # One road counter on the primary street, one bike counter on the cycleway.
    seg = gpd.GeoDataFrame(
        {"iu_ac": ["1"], "libelle": ["Primary"]},
        geometry=[LineString([(OX - 300, OY), (OX + 300, OY)])],
        crs="EPSG:2154",
    )
    seg.to_parquet(w / "road_segments.parquet")
    hours = movers.FALLBACK_PROFILE["car"] * 400
    pd.DataFrame(
        [
            {"iu_ac": "1", "day_type": dt, "hour": h, "mean": hours[h], "count": 10}
            for dt in ("weekday", "saturday", "sunday_holiday")
            for h in range(24)
        ]
    ).to_parquet(w / "road_profile.parquet")
    sites = gpd.GeoDataFrame(
        {"id_compteur": ["b1"], "nom_compteur": ["Cycleway"]},
        geometry=[Point(OX - 400, OY + 50)],
        crs="EPSG:2154",
    )
    sites.to_parquet(w / "bike_sites.parquet")
    pd.DataFrame(
        [
            {"id_compteur": "b1", "day_type": dt, "hour": h, "mean": 50.0 + h, "count": 10}
            for dt in ("weekday", "saturday", "sunday_holiday")
            for h in range(24)
        ]
    ).to_parquet(w / "bike_profile.parquet")
    pd.DataFrame(
        {
            "id": ["e1", "e2"],
            "name": ["A", "B"],
            "x": [OX + 10, OX + 30],
            "y": [OY + 5, OY + 5],
            "entry": [True, True],
            "exit": [True, False],
        }
    ).to_parquet(w / "entrances.parquet")
    pd.DataFrame(
        {
            "id_zdc": [71264] * 3,
            "day_type": ["weekday", "saturday", "sunday_holiday"],
            "daily": [100_000.0, 80_000.0, 60_000.0],
        }
    ).to_parquet(w / "ridership_daily.parquet")
    pd.DataFrame(
        {"id_zdc": [71264] * 2, "day_type": ["weekday"] * 2, "hour": [8, 18], "frac": [0.6, 0.4]}
    ).to_parquet(w / "ridership_profile.parquet")
    gpd.GeoDataFrame(
        {"osm_id": [9], "kind": ["amenity=cafe"], "name": ["Café"]},
        geometry=[Point(OX + 160, OY - 260)],
        crs="EPSG:2154",
    ).to_parquet(w / "osm_pois.parquet")


def test_bake_movers_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "DATA", tmp_path / "data")
    monkeypatch.setattr(paths, "OUT", tmp_path / "out")
    area = get_area("m1-slice")
    ctx = BakeContext.create(area, "2026-12-08T05-00Z-0000000")
    roads = _grid(oneway_row=None)
    _work(ctx, roads)
    rep = movers.bake_vehicles(ctx, roads)
    assert rep["car"]["counters_matched"] == 1 and rep["bike"]["counters_matched"] == 1
    demand = fmt.load_demand((ctx.out / "movers/demand.json").read_bytes())
    assert demand["tiles"] == area.tile_ids and demand["hourPeriod"] == movers.HOUR_PERIOD
    car = np.array(demand["rates"]["car"]["weekday"])
    assert car.shape == (30, 24) and car.sum() > 0
    # Peak concurrency matches the display budget: Σ rate × mean duration at the busiest hour.
    for tile in area.tile_ids:
        for mode in ("car", "bike", "walk"):
            assert (ctx.out / f"movers/{mode}/{tile}.bin").exists() or mode == "walk"
    r = fmt.read_mover_routes((ctx.out / "movers/car/1304_13724.bin").read_bytes())
    assert r.count > 0 and np.isclose(r.weight.sum(), 1.0, atol=1e-4)
    assert (r.speed > 0).all() and r.speed_factor.shape == (r.count, 4)

    stations = pd.DataFrame({"stop_id": ["IDFM:71264"], "x": [OX + 20], "y": [OY]})
    rep = movers.bake_pedestrians(ctx, roads, stations)
    p = fmt.read_peds((ctx.out / "peds/1304_13724.bin").read_bytes())
    assert list(p.kind) == [0, 0]  # the two entrances (the POI is in another tile)
    assert np.allclose(p.rate[0], p.rate[1])  # same station: its entrances share the flow evenly
    w = fmt.read_mover_routes((ctx.out / "movers/walk/1304_13724.bin").read_bytes())
    assert set(w.origin) == {0, 1} and w.count == 2 * movers.WALK_ROUTES
    # Walk routes start exactly at their spawn point.
    for k in range(w.count):
        xy, _ = w.route(k)
        assert np.allclose(xy[0], p.xy[w.origin[k]], atol=0.01)
    q = fmt.read_peds((ctx.out / "peds/1304_13723.bin").read_bytes())
    assert list(q.kind) == [1]
    assert rep["spawns"] == 3


@pytest.mark.parametrize("mode", ["car", "bike"])
def test_route_library_is_deterministic(mode):
    gr = build_graph(_grid(), mode)
    a = movers.route_library(gr, ["1304_13724"], 10, mode)
    b = movers.route_library(gr, ["1304_13724"], 10, mode)
    assert [r.edges for r in a] == [r.edges for r in b]


def _lengths(r: fmt.MoverRoutes) -> np.ndarray:
    return r.dist[r.vertex_offset[1:] - 1]


def test_density_ratio_cars_bikes_walkers(tmp_path, monkeypatch):
    """Cars : bikes : walkers on screen = 1 : 2 : 10 per tile and hour (bikes minus the Vélib'
    share), with the peak of cars over the area at `CAR_PEAK`."""
    monkeypatch.setattr(paths, "DATA", tmp_path / "data")
    monkeypatch.setattr(paths, "OUT", tmp_path / "out")
    area = get_area("m1-slice")
    ctx = BakeContext.create(area, "2026-12-08T05-00Z-0000000")
    roads = _grid(oneway_row=None)
    _work(ctx, roads)
    rep = movers.bake_vehicles(ctx, roads)
    stations = pd.DataFrame({"stop_id": ["IDFM:71264"], "x": [OX + 20], "y": [OY]})
    movers.bake_pedestrians(ctx, roads, stations)
    D = np.load(ctx.work / "movers_density.npy")
    assert D.shape == (3, 30, 24)
    assert np.isclose(D.sum(axis=1).max(), movers.CAR_PEAK)
    assert np.isclose(rep["car"]["peak_on_screen"], movers.CAR_PEAK, rtol=1e-3)
    demand = fmt.load_demand((ctx.out / "movers/demand.json").read_bytes())
    for i, tile in enumerate(area.tile_ids):
        if D[:, i].sum() == 0:
            continue
        for mode, ratio in (("car", 1.0), ("bike", 2.0 * (1 - movers.VELIB_SHARE))):
            r = fmt.read_mover_routes((ctx.out / f"movers/{mode}/{tile}.bin").read_bytes())
            trip_h = (
                float((r.weight * _lengths(r) / r.speed).sum()) / movers._mode_factor(mode) / 3600
            )
            for d, dt in enumerate(("weekday", "saturday", "sunday_holiday")):
                on_screen = np.array(demand["rates"][mode][dt][i]) * trip_h
                assert np.allclose(on_screen, ratio * D[d, i], rtol=2e-3, atol=2e-3), (mode, tile)
    # Walkers: in the tile with spawns (the pedestrian fixture has them in 1304_13724).
    i = area.tile_ids.index("1304_13724")
    p = fmt.read_peds((ctx.out / "peds/1304_13724.bin").read_bytes())
    w = fmt.read_mover_routes((ctx.out / "movers/walk/1304_13724.bin").read_bytes())
    dur = np.zeros(p.count)
    for k in range(w.count):
        dur[w.origin[k]] += _lengths(w)[k] / w.speed[k] / 3600 / np.bincount(w.origin)[w.origin[k]]
    on_screen = (p.rate * dur[:, None, None]).sum(axis=0)
    assert np.allclose(on_screen, 10.0 * D[:, i], rtol=2e-3, atol=2e-3)


def _dense_calibrate(route_edges, counters, targets, prior, iterations=100, damping=0.7):
    """The M1 (dense) IPF, kept as the reference for the sparse one."""
    ids = [c for c in counters if c in targets and targets[c] > 0]
    use = [[k for k, es in enumerate(route_edges) if es & set(counters[c])] for c in ids]
    keep = [i for i, u in enumerate(use) if u]
    ids, use = [ids[i] for i in keep], [use[i] for i in keep]
    x = prior.astype(float).copy()
    tgt = np.array([targets[c] for c in ids])
    for _ in range(iterations):
        model = np.array([x[u].sum() for u in use])
        ratio = tgt / np.maximum(model, 1e-9)
        logr, cnt = np.zeros(len(x)), np.zeros(len(x))
        for u, r in zip(use, np.log(ratio), strict=True):
            logr[u] += r
            cnt[u] += 1
        x *= np.exp(
            damping * np.where(cnt > 0, logr / np.maximum(cnt, 1), np.median(np.log(ratio)))
        )
    model = np.array([x[u].sum() for u in use])
    return x, float(np.median(np.abs(np.log(model / tgt))))


def test_sparse_calibration_matches_the_dense_one():
    rng = np.random.default_rng(3)
    route_edges = [
        set(rng.choice(400, rng.integers(3, 30), replace=False).tolist()) for _ in range(300)
    ]
    # Overlapping counters (an edge in two counters), and one no route crosses.
    counters = {f"c{k}": rng.choice(400, 3, replace=False).tolist() for k in range(80)}
    counters["empty"] = [10_000]
    targets = {c: float(rng.uniform(5, 500)) for c in counters}
    prior = rng.uniform(1, 10, len(route_edges))
    x0, e0 = _dense_calibrate(route_edges, counters, targets, prior)
    x1, e1 = movers.calibrate(route_edges, counters, targets, prior)
    assert np.allclose(x0, x1, rtol=1e-9) and np.isclose(e0, e1)
    f = movers.calibrate_fit(route_edges, counters, targets, prior)
    assert f.stats["counters_used"] == 80 and f.stats["method"] == "ipf"


def test_district_scaling_recovers_per_district_factors():
    """Each district's routes are off by one factor: district scaling fixes it exactly."""
    rng = np.random.default_rng(5)
    n = 200
    district = np.array(["a" if k < 100 else "b" for k in range(n)])
    # Disjoint edge sets per district, so counters see one district each.
    route_edges = [
        set((rng.choice(50, 5, replace=False) + (0 if d == "a" else 50)).tolist()) for d in district
    ]
    x_true = np.where(district == "a", 3.0, 0.5) * rng.uniform(1, 2, n)
    prior = x_true / np.where(district == "a", 3.0, 0.5)
    counters = {f"c{e}": [e] for e in range(100)}
    targets = {
        c: float(sum(x_true[k] for k, es in enumerate(route_edges) if es & set(e)))
        for c, e in counters.items()
    }
    f = movers.district_scaling(route_edges, counters, targets, prior, district)
    assert f.stats["method"] == "district"
    assert f.err < 0.05
    assert np.allclose(f.x / prior, np.where(district == "a", 3.0, 0.5), rtol=0.1)


def test_display_density_peak_holds_on_the_busiest_tiles():
    """City-wide, the peak is held by the `REF_TILES` busiest tiles (the slice keeps its density);
    on an area of REF_TILES tiles or fewer it is the whole-area peak, as in M1.1."""
    rng = np.random.default_rng(7)
    prof = {m: np.ones((3, 24)) for m in ("car", "bike")}
    for n in (30, 500):
        w = rng.uniform(0, 1, n)
        shares = {m: w / w.sum() for m in prof}
        d = movers.display_density(shares, prof)
        top = np.sort(d[0, :, 0])[::-1][: movers.REF_TILES].sum()
        assert np.isclose(top, movers.CAR_PEAK)
        if n == 30:
            assert np.isclose(d.sum(axis=1).max(), movers.CAR_PEAK)
        else:
            assert d.sum(axis=1).max() > 3 * movers.CAR_PEAK
