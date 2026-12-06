"""Car access rules (destination / delivery / conditional / busway), the ZTL and the through-traffic
filter on car routes (M1.1 §1.2)."""

from __future__ import annotations

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
import shapely
from shapely.geometry import LineString

from petit_paris.areas import ZTL_BOUNDARY_MARGIN, ztl_paris_centre
from petit_paris.bake import movers
from petit_paris.bake.graph import DRIVE_SPEED, build_graph, car_access
from petit_paris.geo import CITY_ORIGIN, wgs84_to_l93

OX, OY = CITY_ORIGIN
STEP = 100.0
N = 12
TAGS = [
    "name",
    "junction",
    "access",
    "motorcar",
    "motor_vehicle",
    "vehicle",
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
    "motor_vehicle:conditional",
    "access:conditional",
    "oneway",
]


def _roads(tags=None, hw=None) -> gpd.GeoDataFrame:
    """N × N grid of 100 m blocks around the city origin. `tags(i, j, horizontal)` → dict of
    extra tags for that street block, `hw(...)` → highway class."""
    rows, geoms = [], []
    x0, y0 = OX - STEP * (N // 2), OY - STEP * (N // 2)
    nid = lambda i, j: 1_000 + i * N + j  # noqa: E731
    for horizontal in (True, False):
        for i in range(N):
            for j in range(N - 1):
                a, b = ((i, j), (i, j + 1)) if horizontal else ((j, i), (j + 1, i))
                row = dict.fromkeys(TAGS)
                row.update(
                    osm_id=len(rows) + 1,
                    highway=(hw(*a, horizontal) if hw else None) or "residential",
                    nodes=[nid(*a), nid(*b)],
                )
                row.update(tags(*a, horizontal) if tags else {})
                rows.append(row)
                pt = lambda p: (x0 + STEP * p[1], y0 + STEP * p[0])  # noqa: E731
                geoms.append(LineString([pt(a), pt(b)]))
    return gpd.GeoDataFrame(pd.DataFrame(rows), geometry=geoms, crs="EPSG:2154")


@pytest.mark.parametrize(
    ("tags", "expected"),
    [
        ({}, "open"),
        ({"motor_vehicle": "no"}, "closed"),
        ({"motor_vehicle": "private"}, "closed"),
        ({"access": "no"}, "closed"),
        ({"access": "customers"}, "closed"),
        ({"access": "destination"}, "local"),
        ({"motor_vehicle": "destination"}, "local"),
        ({"motor_vehicle": "destination;permit"}, "local"),  # Paris Centre ZTL streets
        ({"motor_vehicle": "delivery"}, "local"),
        ({"motorcar": "no"}, "closed"),
        ({"vehicle": "destination"}, "local"),
        ({"vehicle": "no"}, "closed"),
        # The most specific key wins.
        ({"access": "no", "motor_vehicle": "yes"}, "open"),
        ({"access": "yes", "motor_vehicle": "no"}, "closed"),
        ({"vehicle": "no", "motorcar": "yes"}, "open"),
        # Conditional bans apply at some hour: dropped.
        ({"motor_vehicle:conditional": "no @ (Mo-Fr 08:00-09:00)"}, "closed"),
        ({"motor_vehicle:conditional": "delivery @ (Sa 08:00-12:00)"}, "open"),
        ({"service": "parking_aisle"}, "closed"),
        ({"service": "driveway"}, "closed"),
    ],
)
def test_car_access(tags, expected):
    assert car_access({"highway": "residential", **tags}) == expected


@pytest.mark.parametrize("hw", ["cycleway", "busway", "footway", "pedestrian", "path", "track"])
def test_no_car_on_bike_bus_or_foot_ways(hw):
    assert hw not in DRIVE_SPEED
    assert car_access({"highway": hw}) == "closed"


def test_local_edges_are_restricted_and_expensive():
    def tags(i, j, horizontal):
        return {"motor_vehicle": "destination;permit"} if horizontal and i == 4 else {}

    gr = build_graph(_roads(tags), "car")
    r = np.array(gr.g.es["restricted"])
    assert r.any() and not r.all()
    ratio = np.array(gr.g.es["cost"]) / np.array(gr.g.es["length"])
    assert np.isclose(ratio[r].mean() / ratio[~r].mean(), 6.0)


def test_through_restricted():
    f = movers.through_restricted
    assert not f([]) and not f([False] * 3) and not f([True] * 4)
    assert not f([True, True, False, False, True])  # starts and ends in the zone
    assert not f([False, False, True, True])  # ends in it
    assert f([False, True, False])  # drives through it
    assert f([True, False, True, False, False])  # leaves, then crosses a second zone


def test_ztl_polygon_covers_paris_centre():
    z = ztl_paris_centre()
    pt = lambda lon, lat: shapely.Point(wgs84_to_l93(lon, lat))  # noqa: E731
    assert z.contains(pt(2.3470, 48.8606))  # Châtelet
    assert z.contains(pt(2.3522, 48.8560))  # Hôtel de Ville
    assert z.contains(pt(2.3500, 48.8630))  # Les Halles
    assert not z.contains(pt(2.3720, 48.8450))  # 12e
    assert not z.contains(pt(2.3400, 48.8460))  # 5e
    assert not z.contains(pt(2.3500, 48.8760))  # 9e
    assert not z.contains(pt(2.3050, 48.8700))  # 8e
    assert 4.5e6 < z.area < 6.5e6  # four arrondissements ≈ 5.6 km² before the margin
    assert ZTL_BOUNDARY_MARGIN > 0


def _ztl_block() -> shapely.Polygon:
    """A zone in the middle of the toy grid: x, y ∈ ±260 m around the origin."""
    return shapely.box(OX - 260, OY - 260, OX + 260, OY + 260)


def test_ztl_marks_inner_edges_except_bridges():
    roads = _roads(lambda i, j, h: {"bridge": "yes"} if h and i == N // 2 else {})
    gr = build_graph(roads, "car", _ztl_block())
    mids = np.array([(g[0] + g[-1]) / 2 for g in gr.geom]) + CITY_ORIGIN
    inside = np.array([_ztl_block().contains(shapely.Point(m)) for m in mids])
    bridge = np.isclose(mids[:, 1], OY, rtol=0, atol=1)
    restricted = np.array(gr.g.es["restricted"])
    assert (restricted == (inside & ~bridge)).all()
    assert restricted.any() and (inside & bridge).any()


def test_car_routes_never_cross_restricted_edges_or_the_ztl():
    ztl = _ztl_block()
    roads = _roads(
        lambda i, j, h: {"motor_vehicle": "destination;permit"} if (h and i == 8) else {},
        hw=lambda i, j, h: "cycleway" if (not h and j == 2) else None,
    )
    gr = build_graph(roads, "car", ztl)
    assert "cycleway" not in set(gr.g.es["highway"])
    tiles = [f"{i}_{j}" for i in (1303, 1304) for j in (13723, 13724, 13725)]
    routes = movers.route_library(gr, tiles, 60, "car")
    assert len(routes) > 100
    restricted = gr.g.es["restricted"]
    for r in routes:
        flags = [restricted[e] for e in r.edges]
        assert not movers.through_restricted(flags)
        assert set(gr.g.es[r.edges]["highway"]) <= set(DRIVE_SPEED)
        # A trip with both ends away from the zone never uses a zone edge: no through traffic.
        ends = [shapely.Point(r.xy[0] + CITY_ORIGIN), shapely.Point(r.xy[-1] + CITY_ORIGIN)]
        if not any(ztl.buffer(STEP).contains(p) for p in ends):
            line = shapely.LineString(r.xy + CITY_ORIGIN)
            assert not ztl.buffer(-STEP / 2 - 1).intersects(line)
    # The filter bites: some trips between outside points detour or are dropped.
    assert any(any(f) for f in ([restricted[e] for e in r.edges] for r in routes))
