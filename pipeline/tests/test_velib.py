"""Vélib' pad placement on a toy street (world metres; the street runs west → east along y = 0)."""

from __future__ import annotations

import math

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import LineString, box

from petit_paris.bake import velib
from petit_paris.formats import velib as fmt
from petit_paris.geo import CITY_ORIGIN

OX, OY = CITY_ORIGIN


def _roads(*lines: tuple[str, list[tuple[float, float]]]) -> gpd.GeoDataFrame:
    return gpd.GeoDataFrame(
        {"highway": [h for h, _ in lines], "tunnel": [None] * len(lines)},
        geometry=[LineString([(OX + x, OY + y) for x, y in pts]) for _, pts in lines],
        crs="EPSG:2154",
    )


def _buildings(*boxes: tuple[float, float, float, float]) -> gpd.GeoSeries:
    return gpd.GeoSeries(
        [box(OX + a, OY + b, OX + c, OY + d) for a, b, c, d in boxes], crs="EPSG:2154"
    )


def _stations(*rows: tuple[str, float, float, int]) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=["station_id", "x", "y", "capacity"])


STREET = ("residential", [(-100.0, 0.0), (100.0, 0.0)])  # 8 m wide → pad axis at ±(4 + 1.5)


def _one(p: fmt.VelibPlacement, sid: str = "a") -> tuple[float, float, float]:
    k = p.ids.index(sid)
    return float(p.xy[k, 0]), float(p.xy[k, 1]), float(p.yaw[k])


def test_pad_goes_to_the_sidewalk_on_the_stations_side() -> None:
    p = velib.place_stations(
        _stations(("a", 3.0, 1.0, 20), ("b", -7.0, -2.0, 20)), _roads(STREET), None
    )
    x, y, yaw = _one(p)
    assert (x, y, yaw) == (3.0, 5.5, 0.0)  # north side, parallel to the street
    x, y, yaw = _one(p, "b")
    assert (x, y, yaw) == (-7.0, -5.5, 0.0)


def test_width_depends_on_the_street_class() -> None:
    primary = _roads(("primary", STREET[1]))  # 14 m
    cycleway = _roads(("cycleway", STREET[1]))  # 3 m
    st = _stations(("a", 0.0, 1.0, 20))
    assert _one(velib.place_stations(st, primary, None))[1] == 7 + 1.5
    assert _one(velib.place_stations(st, cycleway, None))[1] == 1.5 + 1.5


def test_pad_is_parallel_to_a_diagonal_street() -> None:
    diag = _roads(("residential", [(-50.0, -50.0), (50.0, 50.0)]))
    p = velib.place_stations(_stations(("a", 10.0, 14.0, 20)), diag, None)
    x, y, yaw = _one(p)
    assert math.isclose(yaw, math.pi / 4, abs_tol=1e-6)
    # On the left of the travel direction (north-west), 5.5 m from the centre line.
    assert math.isclose((y - x) / math.sqrt(2), 5.5, abs_tol=1e-4)
    assert 0 <= yaw < math.pi


def test_yaw_is_an_axis_in_zero_to_pi() -> None:
    westbound = _roads(("residential", [(100.0, 0.0), (-100.0, 0.0)]))
    p = velib.place_stations(_stations(("a", 0.0, 1.0, 20)), westbound, None)
    _, y, yaw = _one(p)
    assert yaw == 0.0  # atan2(0, -1) = π folds to 0
    assert y == 5.5  # still the station's side (north), whichever way the line runs


def test_slides_along_the_edge_to_avoid_a_building() -> None:
    blocked = _buildings((-10.0, 4.5, 10.0, 30.0))
    p = velib.place_stations(_stations(("a", 0.0, 1.0, 20)), _roads(STREET), blocked)
    x, y, _ = _one(p)
    half = velib.pad_length(20) / 2
    assert y == 5.5 and abs(x) >= 10 + half  # same side, pad clear of the wall


def test_other_side_when_the_whole_side_is_built() -> None:
    wall = _buildings((-100.0, 4.5, 100.0, 30.0))
    p = velib.place_stations(_stations(("a", 0.0, 1.0, 20)), _roads(STREET), wall)
    assert _one(p)[1] == -5.5


def test_far_stations_and_tunnels_are_left_out() -> None:
    roads = _roads(STREET, ("residential", [(-100.0, 80.0), (100.0, 80.0)]))
    roads.loc[1, "tunnel"] = "yes"
    p = velib.place_stations(_stations(("far", 0.0, 90.0, 20), ("near", 0.0, 1.0, 20)), roads, None)
    assert p.ids == ["near"]


def test_snaps_to_the_nearest_street() -> None:
    roads = _roads(STREET, ("residential", [(-100.0, 30.0), (100.0, 30.0)]))
    p = velib.place_stations(_stations(("a", 0.0, 22.0, 20)), roads, None)
    assert _one(p)[1] == 30 - 5.5  # the south side of the street at y = 30


def test_output_is_sorted_and_round_trips() -> None:
    st = _stations(("b", 5.0, 1.0, 10), ("a", 6.0, -1.0, 10), ("10", 7.0, 1.0, 10))
    p = velib.place_stations(st, _roads(STREET), None)
    assert p.ids == ["10", "a", "b"]
    q = fmt.read_placement(fmt.write_placement(p))
    assert q.ids == p.ids and np.array_equal(q.xy, p.xy) and np.array_equal(q.yaw, p.yaw)


def test_normalize_gbfs(tmp_path) -> None:
    from petit_paris.ingest.normalize import normalize_velib_stations

    f = tmp_path / "station_information.json"
    f.write_text(
        '{"data":{"stations":[{"station_id":213688169,"lon":2.3522,"lat":48.8566,"capacity":35},'
        '{"station_id":"7","lon":2.3,"lat":48.85}]}}'
    )
    df = normalize_velib_stations(f)
    assert list(df["station_id"]) == ["213688169", "7"]
    assert list(df["capacity"]) == [35, 0]
    assert 650_000 < df["x"].iloc[0] < 654_000 and 6_860_000 < df["y"].iloc[0] < 6_864_000
