"""Search index bake (docs/formats.md §9)."""

from __future__ import annotations

import geopandas as gpd
import pandas as pd
import pytest
from shapely.geometry import LineString, box

from petit_paris import paths
from petit_paris.areas import get_area
from petit_paris.bake import BakeContext
from petit_paris.bake import search as sb
from petit_paris.formats.search import load_index
from petit_paris.geo import CITY_ORIGIN, wgs84_to_l93

OX, OY = CITY_ORIGIN
X0, Y0 = 651_500.0, 6_862_000.0  # inside dev-tile's bake bbox


def _ctx(tmp_path, monkeypatch) -> BakeContext:
    monkeypatch.setattr(paths, "DATA", tmp_path / "data")
    monkeypatch.setattr(paths, "OUT", tmp_path / "out")
    return BakeContext.create(get_area("dev-tile"), "2026-12-08T05-00Z-1a2b3c4")


def _roads(rows):
    return gpd.GeoDataFrame(
        [{"name": n, "highway": h} for n, h, _ in rows],
        geometry=[g for _, _, g in rows],
        crs="EPSG:2154",
    )


def test_streets_merge_ways_and_split_far_namesakes(tmp_path, monkeypatch):
    ctx = _ctx(tmp_path, monkeypatch)
    far = LineString([(X0 + 2000, Y0 + 900), (X0 + 2300, Y0 + 900)])
    roads = _roads(
        [
            ("Rue de Rivoli", "primary", LineString([(X0, Y0), (X0 + 400, Y0)])),
            ("Rue de Rivoli", "primary", LineString([(X0 + 400, Y0), (X0 + 1000, Y0)])),
            ("Rue de la Paix", "residential", LineString([(X0, Y0 + 200), (X0 + 100, Y0 + 200)])),
            ("Rue de la Paix", "residential", far),
            (None, "residential", LineString([(X0, Y0 + 300), (X0 + 50, Y0 + 300)])),
            ("Voie ferrée", "proposed", LineString([(X0, Y0 + 400), (X0 + 50, Y0 + 400)])),
        ]
    )
    es = sorted(sb.street_entries(ctx, roads), key=lambda e: (e["name"], e["x"]))
    assert [e["name"] for e in es] == ["Rue de Rivoli", "Rue de la Paix", "Rue de la Paix"]
    riv = es[0]
    assert riv["width"] == pytest.approx(1000) and riv["x"] == pytest.approx(X0 + 500 - OX)
    assert es[1]["width"] == sb.MIN_WIDTH  # 100 m street, framed at the narrowest view
    assert es[2]["width"] == pytest.approx(300)
    assert all("ref" not in e for e in es)


def test_index_kinds_refs_and_bbox(tmp_path, monkeypatch):
    ctx = _ctx(tmp_path, monkeypatch)
    stops = pd.DataFrame({
        "stop_id": ["IDFM:1", "IDFM:2", "IDFM:3"], "stop_name": ["Châtelet", "Quai", "Loin"],
        "location_type": ["1", "0", "1"], "x": [X0, X0, X0 + 50_000], "y": [Y0, Y0, Y0],
    })  # fmt: skip
    velib = pd.DataFrame({"station_id": ["17", "18"], "name": ["Rivoli - Louvre", None],
                          "x": [X0 + 10, X0], "y": [Y0, Y0]})  # fmt: skip
    st = sb.station_entries(ctx, stops)
    assert st == [{"name": "Châtelet", "kind": "station", "x": X0 - OX, "y": Y0 - OY,
                   "ref": "IDFM:1"}]  # fmt: skip
    vl = sb.velib_entries(ctx, velib)
    assert [(e["ref"], e["name"]) for e in vl] == [("17", "Rivoli - Louvre")]
    (tmp_path / "data/work/dev-tile").mkdir(parents=True, exist_ok=True)
    w = ctx.work
    gpd.GeoDataFrame(stops.assign(geometry=None), geometry="geometry", crs="EPSG:2154").drop(
        columns="geometry"
    ).to_parquet(w / "gtfs_stops.parquet")
    velib.to_parquet(w / "velib_stations.parquet")
    _roads([("Rue de Rivoli", "primary", LineString([(X0, Y0), (X0 + 400, Y0)]))]).to_parquet(
        w / "osm_roads.parquet"
    )
    buildings, named = _landmarks()
    buildings.to_parquet(w / "buildings.parquet")
    named.to_parquet(w / "osm_named.parquet")
    entries = sb.bake_search(ctx)
    assert load_index((ctx.out / "search/index.json").read_bytes()) == entries
    assert [e["kind"] for e in entries] == ["station", "velib", *["landmark"] * 3, "street"]


def _landmarks():
    tx, ty = wgs84_to_l93(2.34892, 48.858)  # Tour Saint-Jacques, a footprint hero
    rows = [
        (1, "ER", box(tx - 6, ty - 6, tx + 6, ty + 6)),
        (2, "ER", box(X0, Y0, X0 + 20, Y0 + 20)),  # a chapel…
        (3, "ER", box(X0 + 30, Y0, X0 + 40, Y0 + 10)),  # …and its sacristy
        (4, "ER", box(X0 + 100, Y0, X0 + 120, Y0 + 20)),  # in the hospital, not the chapel
        (5, "ER", box(X0 + 200, Y0, X0 + 220, Y0 + 20)),  # in no named outline
        (6, None, box(X0 + 300, Y0, X0 + 320, Y0 + 20)),  # an ordinary building
    ]
    buildings = gpd.GeoDataFrame(
        [{"id": i, "tile": "1303_13724", "height": 15.0, "h_max": 20.0, "tissu": t,
          "church": False} for i, t, _ in rows],
        geometry=[g for *_, g in rows], crs="EPSG:2154",
    )  # fmt: skip
    named = gpd.GeoDataFrame(
        {"osm_id": [10, 11, 12], "name": ["Hôpital", "Chapelle Saint-Louis", "Rien"],
         "wikidata": [None, "Q1", None]},
        geometry=[box(X0 - 10, Y0 - 10, X0 + 150, Y0 + 40), box(X0 - 5, Y0 - 5, X0 + 45, Y0 + 25),
                  box(X0 + 300, Y0, X0 + 320, Y0 + 20)],
        crs="EPSG:2154",
    )  # fmt: skip
    return buildings, named


def test_landmarks_heroes_first_then_named_outlines(tmp_path, monkeypatch):
    ctx = _ctx(tmp_path, monkeypatch)
    out = sb.landmark_entries(ctx, *_landmarks())
    assert [(e["name"], e["ref"]) for e in out] == [
        ("Tour Saint-Jacques", "1"),
        ("Chapelle Saint-Louis", "2"),  # the largest of its two footprints
        ("Hôpital", "4"),
    ]
    chapel = out[1]
    assert chapel["x"] > X0 - OX + 10  # the centre of both footprints, not of the chapel alone
