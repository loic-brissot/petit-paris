"""Transit bake: calendar, stop projection, depth profile, OSM alignment on a real mini-extract,
and an end-to-end bake of a tiny GTFS checked against its stop times."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import geopandas as gpd
import numpy as np
import osmium
import polars as pl
import pytest

from petit_paris import paths
from petit_paris.areas import get_area
from petit_paris.bake import BakeContext
from petit_paris.bake import transit as tr
from petit_paris.formats import transit as fmt
from petit_paris.geo import CITY_ORIGIN, wgs84_to_l93
from petit_paris.ingest.gtfs import lonlat_to_l93

DATA = Path(__file__).parent / "data"


def test_active_services():
    cal = pl.DataFrame(
        {"service_id": ["W", "S"], "monday": ["1", "0"], "tuesday": ["1", "0"],
         "wednesday": ["1", "0"], "thursday": ["1", "0"], "friday": ["1", "0"],
         "saturday": ["0", "1"], "sunday": ["0", "1"], "start_date": ["20261201"] * 2,
         "end_date": ["20261231"] * 2}
    )  # fmt: skip
    dates = pl.DataFrame(
        {"service_id": ["W", "X"], "date": ["20261208", "20261208"], "exception_type": ["2", "1"]}
    )
    assert tr.active_services(cal, dates, date(2026, 12, 7)) == {"W"}
    assert tr.active_services(cal, dates, date(2026, 12, 8)) == {"X"}
    assert tr.active_services(cal, dates, date(2026, 12, 12)) == {"S"}
    assert tr.active_services(cal, dates, date(2027, 1, 4)) == set()


def test_gtfs_seconds_past_midnight():
    df = pl.DataFrame({"t": ["05:30:00", "25:01:02"]})
    assert df.select(tr.gtfs_seconds(pl.col("t")))["t"].to_list() == [19800, 90062]


def test_project_monotonic_on_a_loop():
    # A U-turn: the second stop is near the first one in space but further along the line.
    xy = np.array([[0, 0], [100, 0], [100, 10], [0, 10]], float)
    d, off = tr.project_monotonic(xy, np.array([[10, 1], [50, 0.5], [10, 9]]))
    assert np.allclose(d, [10, 50, 200], atol=0.01)
    assert (off < 1.01).all()


def test_depth_profile_ramps_inside_tunnels():
    d = np.arange(0, 401, 20.0)
    tunnel = (d >= 100) & (d <= 300)
    z = tr.depth_profile(d, tunnel, -12.0)
    assert (z[~tunnel] == 0).all()
    assert z[d == 100][0] == pytest.approx(-12 * 20 / 80)  # 20 m from the nearest surface vertex
    assert z[d == 200][0] == -12.0
    assert (z >= -12).all() and np.all(np.diff(z[d <= 200]) <= 0)


def test_gtfs_shape_matches_osm_track():
    """Median distance between a real GTFS metro-1 shape and the OSM tracks (mini-extract around
    Châtelet, ODbL / IDFM, see data/README.md) stays under the plan's 10 m threshold, and the shape
    is detected as underground."""
    rail = gpd.read_file(DATA / "mini_rail.geojson").to_crs("EPSG:2154")
    shp = pl.read_csv(DATA / "mini_shape_m1.csv").sort("shape_pt_sequence")
    x, y = lonlat_to_l93(shp["shape_pt_lon"].to_numpy(), shp["shape_pt_lat"].to_numpy())
    xy, _ = tr.densify(np.column_stack([x, y]))
    # Keep the part inside the rail extract's box.
    xy = xy[
        (xy[:, 0] > 651_750)
        & (xy[:, 0] < 652_650)
        & (xy[:, 1] > 6_861_950)
        & (xy[:, 1] < 6_862_450)
    ]
    assert len(xy) > 20
    assert np.median(tr.alignment(xy, rail.geometry)) < tr.ALIGN_MAX_MEDIAN
    tunnels = rail[rail["tunnel"] == "yes"].geometry
    assert tr.tunnel_mask(xy, tunnels).mean() > 0.9
    # A shape shifted 40 m north is flagged.
    assert np.median(tr.alignment(xy + np.array([0, 40]), rail.geometry)) > tr.ALIGN_MAX_MEDIAN


def test_tunnel_state_carries_outside_the_extract():
    xy = np.column_stack([np.arange(0, 200, 10.0), np.zeros(20)])
    covered = xy[:, 0] < 100
    tunnels = gpd.GeoSeries.from_wkt(["LINESTRING (0 0, 100 0)"])
    m = tr.tunnel_mask(xy, tunnels, covered)
    assert m.all()


# --- end to end ----------------------------------------------------------------------------------


def _ll(wx: float, wy: float) -> tuple[float, float]:
    """World xy → (lon, lat)."""
    from petit_paris.geo import l93_to_wgs84

    return l93_to_wgs84(wx + CITY_ORIGIN[0], wy + CITY_ORIGIN[1])


# (route_id, short, route_type, y, stop xs, start seconds of each trip)
LINES = (
    # Metro running east along y = 0 from x = −2900 (outside the bake bbox) to x = 1600, stations
    # every 500 m, two trips, the second past midnight.
    ("R1", "1", 1, 0.0, np.arange(-2900, 1601, 500.0), (8 * 3600 + 55 * 60, 24 * 3600 + 58 * 60)),
    # A tram inside the area's tiles (world x −1500…1500), sharing no station with the metro.
    ("RT9", "T9", 0, 300.0, np.arange(-1000, 1001, 400.0), (9 * 3600,)),
    # A tram in the bake bbox (x ≤ 2500) but with no stop in the area's tiles: dropped.
    ("RT4", "T4", 0, -800.0, np.arange(1700, 2400, 300.0), (9 * 3600,)),
)


def _mini_work(work: Path) -> None:
    stops, parents, shp, routes, trips, st = [], [], [], [], [], []
    for rid, short, rtype, y, xs, starts in LINES:
        for k, x in enumerate(xs):
            lon, lat = _ll(x, y + 2.0)
            px, py = wgs84_to_l93(lon, lat)
            stops.append((f"{rid}Q{k}", f"{short} stop {k}", lon, lat, "0", f"{rid}P{k}", px, py))
            parents.append((f"{rid}P{k}", f"{short} stop {k}", lon, lat, "1", None, px, py))
        for k, x in enumerate(np.arange(xs[0] - 300, xs[-1] + 101, 100.0)):
            lon, lat = _ll(x, y)
            px, py = wgs84_to_l93(lon, lat)
            shp.append((f"SH{rid}", lat, lon, k, px, py))
        routes.append((rid, short, f"Ligne {short}", rtype, "FFBE00", "000000"))
        for n, start in enumerate(starts):
            tid = f"{rid}t{n + 1}"
            trips.append((rid, "W", tid, "East", "0", f"SH{rid}"))
            for k in range(len(xs)):
                t = start + 60 * k
                hms = f"{t // 3600:02d}:{t // 60 % 60:02d}:{t % 60:02d}"
                hms2 = f"{t // 3600:02d}:{t // 60 % 60:02d}:20"
                st.append((tid, hms, hms2, f"{rid}Q{k}", k, "0", "0"))
    cols = ["stop_id", "stop_name", "stop_lon", "stop_lat", "location_type", "parent_station",
            "x", "y"]  # fmt: skip
    pl.DataFrame(stops + parents, schema=cols, orient="row").write_parquet(
        work / "gtfs_stops.parquet"
    )
    pl.DataFrame(
        shp, schema=["shape_id", "shape_pt_lat", "shape_pt_lon", "shape_pt_sequence", "x", "y"],
        orient="row",
    ).write_parquet(work / "gtfs_shapes.parquet")  # fmt: skip
    pl.DataFrame(
        routes, schema=[("route_id", pl.Utf8), ("route_short_name", pl.Utf8),
                        ("route_long_name", pl.Utf8), ("route_type", pl.Int32),
                        ("route_color", pl.Utf8), ("route_text_color", pl.Utf8)], orient="row",
    ).write_parquet(work / "gtfs_routes.parquet")  # fmt: skip
    pl.DataFrame(
        trips, schema=["route_id", "service_id", "trip_id", "trip_headsign", "direction_id",
                       "shape_id"], orient="row",
    ).write_parquet(work / "gtfs_trips.parquet")  # fmt: skip
    pl.DataFrame(
        st, schema=["trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence",
                    "pickup_type", "drop_off_type"], orient="row",
    ).write_parquet(work / "gtfs_stop_times.parquet")  # fmt: skip
    pl.DataFrame(
        {"service_id": ["W"], "monday": ["1"], "tuesday": ["1"], "wednesday": ["1"],
         "thursday": ["1"], "friday": ["1"], "saturday": ["0"], "sunday": ["0"],
         "start_date": ["20261201"], "end_date": ["20261231"]}
    ).write_parquet(work / "gtfs_calendar.parquet")  # fmt: skip
    pl.DataFrame({"service_id": [], "date": [], "exception_type": []}, schema=[
        ("service_id", pl.Utf8), ("date", pl.Utf8), ("exception_type", pl.Utf8)]
    ).write_parquet(work / "gtfs_calendar_dates.parquet")  # fmt: skip
    # A metro tunnel under the whole metro line, crossing the tram (which must stay on the surface).
    tunnel = gpd.GeoDataFrame(
        {"osm_id": [1], "railway": ["subway"], "tunnel": ["yes"], "layer": ["-1"], "name": [None],
         "service": [None], "usage": [None]},
        geometry=gpd.GeoSeries.from_wkt([f"LINESTRING ({CITY_ORIGIN[0] - 900} {CITY_ORIGIN[1]}, "
                                         f"{CITY_ORIGIN[0] + 1700} {CITY_ORIGIN[1]})"]),
        crs="EPSG:2154",
    )  # fmt: skip
    tunnel.to_parquet(work / "osm_rail.parquet")
    _osm_tram(work / "osm.pbf")
    # A lawn the tram crosses at x = 600…900 (the grass strips of Paris are mapped as areas).
    ox, oy = CITY_ORIGIN
    gpd.GeoDataFrame(
        {"osm_id": [9], "from_way": [True], "name": [None]},
        geometry=gpd.GeoSeries.from_wkt(
            [f"POLYGON (({ox + 600} {oy + 280}, {ox + 900} {oy + 280}, {ox + 900} {oy + 320}, "
             f"{ox + 600} {oy + 320}, {ox + 600} {oy + 280}))"]
        ),
        crs="EPSG:2154",
    ).to_parquet(work / "osm_green.parquet")  # fmt: skip


def _osm_tram(path: Path) -> None:
    """An OSM PBF with the T9 track, half tagged as grass, and a street."""
    refs = list(range(1, 14))
    half = len(refs) // 2
    w = osmium.SimpleWriter(str(path), overwrite=True)
    for n, x in zip(refs, np.arange(-1300, 1101, 200.0), strict=True):
        w.add_node(osmium.osm.mutable.Node(id=n, version=1, location=_ll(x, 300.0)))
    for i, ns, tags in (
        (1, refs[: half + 1], {"railway": "tram", "embedded": "grass"}),
        (2, refs[half:], {"railway": "tram"}),
        (3, refs[:2], {"highway": "residential"}),
    ):
        w.add_way(osmium.osm.mutable.Way(id=i, version=1, nodes=ns, tags=tags))
    w.close()


def test_bake_transit_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setattr(paths, "DATA", tmp_path / "data")
    monkeypatch.setattr(paths, "OUT", tmp_path / "out")
    area = get_area("m1-slice")  # bake bbox x −2500…2500 world
    ctx = BakeContext.create(area, "2026-12-08T05-00Z-0000000")
    _mini_work(ctx.work)
    res = tr.bake_transit(ctx, [date(2026, 12, 8)])
    assert res.trip_hours == {"2026-12-08": [8, 9, 24, 25]}
    routes = fmt.load_routes((ctx.out / "transit/routes.json").read_bytes())
    # T4 has no stop inside the area's tiles; metro first, then tram.
    assert [(r["short"], r["mode"]) for r in routes] == [("1", "metro"), ("T9", "tram")]
    assert routes[0]["color"] == "#ffbe00"
    stations = fmt.load_stations((ctx.out / "transit/stations.json").read_bytes())
    # Metro stops at x = −2400 … 1600 lie in the bbox: 9 stations; and the 6 tram stations.
    metro = [s for s in stations if s["id"].startswith("R1P")]
    assert [s["id"] for s in metro] == [f"R1P{k}" for k in range(1, 10)]
    assert all(s["modes"] == ["metro"] for s in metro)
    tram = [s for s in stations if s["id"].startswith("RT9P")]
    assert len(tram) == 6 and all(s["modes"] == ["tram"] for s in tram)
    shapes = fmt.read_shapes((ctx.out / "transit/shapes.bin").read_bytes())
    # The tram crosses the metro tunnel's extent yet stays on the surface.
    assert shapes.count == 2 and shapes.route[1] == 1
    assert (shapes.shape(1)[0][:, 2] == 0).all()
    # Track bed: metro all paved; the tram is grass where OSM tags it (x ≤ −100) and on the lawn.
    assert shapes.bed is not None
    a, b = shapes.vertex_offset[1], shapes.vertex_offset[2]
    assert (shapes.bed[:a] == fmt.BED_PAVED).all()
    txyz, tbed = shapes.xyz[a:b], shapes.bed[a:b]

    def bed_at(x: float) -> int:
        k = int(np.searchsorted(txyz[:, 0], x)) - 1
        return int(tbed[k])

    assert [bed_at(x) for x in (-900, -300, 300, 750, 980)] == [1, 1, 0, 1, 0]
    # Every line passes the alignment check (T9 against its OSM tram track) and the timetable test.
    assert set(res.alignment) == {"1", "T9"}
    assert res.alignment["T9"] < tr.ALIGN_MAX_MEDIAN
    assert res.trips == {"1": 2, "T9": 1}
    assert max(res.timetable.values()) < 1.0
    xyz, dist = shapes.shape(0)
    # Cut from one stop before the bbox (x = −2900) to the last stop (x = 1600).
    assert xyz[0, 0] == pytest.approx(-2900, abs=1) and xyz[-1, 0] == pytest.approx(1600, abs=1)
    assert xyz[:, 2].min() == tr.DEPTH["metro"] and xyz[0, 2] == 0
    t8 = fmt.read_trips((ctx.out / "transit/2026-12-08/08.bin").read_bytes())
    t9 = fmt.read_trips((ctx.out / "transit/2026-12-08/09.bin").read_bytes())
    # 09.bin also holds the tram trip.
    assert t8.count == 1 and t9.count == 2 and t8.trip_key[0] == t9.trip_key[0]
    assert t9.route.tolist() == [0, 1] and t9.shape.tolist() == [0, 1]
    t25 = fmt.read_trips((ctx.out / "transit/2026-12-08/25.bin").read_bytes())
    # Spot check against the stop times: at 24:58 + k min the train is at x = −2900 + 500 k.
    n = t25.stop_offset[1]
    assert n == 10
    for k in range(n):
        assert t25.arr[k] == 24 * 3600 + 58 * 60 + 60 * k
        assert t25.dep[k] == t25.arr[k] + 20
        x = np.interp(t25.stop_dist[k], dist, xyz[:, 0])
        assert x == pytest.approx(-2900 + 500 * k, abs=3)
    assert t25.station[0] == 0xFFFF and stations[t25.station[1]]["id"] == "R1P1"
    assert t25.headsigns == ["East"] and t25.direction[0] == 0


def test_read_tram_ways_keeps_bed_tags(tmp_path):
    _osm_tram(tmp_path / "osm.pbf")
    ways = tr.read_tram_ways(tmp_path / "osm.pbf")
    assert len(ways) == 2 and ways.crs.to_epsg() == 2154
    assert sorted(ways["embedded"].fillna("-")) == ["-", "grass"]
    assert tr.read_tram_ways(tmp_path / "missing.pbf").empty


def test_in_tiles():
    xy = np.array([[650_499.0, 6_861_000.0], [650_500.0, 6_861_499.9]])
    assert tr.in_tiles(xy, {(1301, 13722)}).tolist() == [False, True]


def test_timetable_error_flags_a_misplaced_stop_and_a_shifted_time():
    """The M1 timetable test: a train 10 m/s fast, stops every 500 m. A platform 20 m beside the
    track is fine; a stop placed 200 m down the line is 20 s off; a time moved by 15 s is 15 s
    off."""
    stop = np.array([[0.0, 20.0], [500.0, 20.0], [1000.0, 20.0]])
    dist = np.array([0.0, 500.0, 1000.0])
    arr = np.array([0, 70, 140])
    dep = arr + 20
    pos = np.column_stack([dist, np.zeros(3)])
    lat = np.full(3, 20.0)
    ok = tr.timetable_error(stop, pos, lat, dist, arr, dep, arr, dep)
    assert ok.max() < 1e-6
    moved = pos.copy()
    moved[1, 0] += 200
    assert tr.timetable_error(stop, moved, lat, dist, arr, dep, arr, dep)[1] == pytest.approx(
        20, abs=0.5
    )
    late = tr.timetable_error(stop, pos, lat, dist, arr, dep, arr - np.array([0, 15, 0]), dep)
    assert late.max() == 15 and late.max() > tr.TIMETABLE_MAX_S
