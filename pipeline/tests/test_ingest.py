"""Ingest + normalize on tiny hand-made inputs (no network)."""

from __future__ import annotations

import json
import threading
from datetime import UTC, date, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import ClassVar

import numpy as np
import pandas as pd
import polars as pl
import pytest

from petit_paris import http
from petit_paris.areas import AREAS, get_area
from petit_paris.calendar import day_type, easter, holidays, service_day_origin
from petit_paris.geo import wgs84_to_l93
from petit_paris.ingest import gtfs, normalize, osm

DATA = Path(__file__).parent / "data"


# --- areas / calendar ----------------------------------------------------------------------------


def test_m1_slice_area():
    a = get_area("m1-slice")
    assert len(a.tiles) == 30
    assert a.bounds_l93 == (650_500, 6_861_000, 653_500, 6_863_500)
    assert a.bake_bbox_l93 == (649_500, 6_860_000, 654_500, 6_864_500)
    assert a.tile_ids[0] == "1301_13722" and a.tile_ids[-1] == "1306_13726"
    assert a.tile_ids == sorted(a.tile_ids)
    assert set(AREAS) >= {"m1-slice", "dev-tile"}


def test_calendar():
    assert easter(2026) == date(2026, 4, 5)
    assert easter(2027) == date(2027, 3, 28)
    assert date(2026, 5, 14) in holidays(2026)  # Ascension
    assert day_type(date(2026, 12, 8)) == "weekday"
    assert day_type(date(2026, 12, 12)) == "saturday"
    assert day_type(date(2026, 12, 25)) == "sunday_holiday"
    assert day_type(date(2026, 4, 6)) == "sunday_holiday"  # Easter Monday
    # DST start (2026-03-29): noon CEST − 12 h = 22:00 UTC the day before (23:00 CET).
    assert service_day_origin(date(2026, 3, 29)) == datetime(2026, 3, 28, 22, tzinfo=UTC)
    assert service_day_origin(date(2026, 12, 8)) == datetime(2026, 12, 7, 23, tzinfo=UTC)


# --- http cache ----------------------------------------------------------------------------------


class _Handler(BaseHTTPRequestHandler):
    hits: ClassVar[list[str]] = []
    body = b"hello"

    def do_GET(self):
        _Handler.hits.append(self.headers.get("If-None-Match") or "")
        if self.headers.get("If-None-Match") == '"v1"':
            self.send_response(304)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("ETag", '"v1"')
        self.send_header("Content-Length", str(len(self.body)))
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, *a):
        pass


@pytest.fixture
def server():
    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    _Handler.hits = []
    yield f"http://127.0.0.1:{srv.server_port}/f"
    srv.shutdown()


def test_http_cache(server, tmp_path):
    p = tmp_path / "f.bin"
    a = http.fetch(server, p)
    assert not a.from_cache and p.read_bytes() == b"hello" and a.size == 5
    b = http.fetch(server, p)
    assert b.from_cache and b.sha256 == a.sha256
    assert _Handler.hits == ["", '"v1"']
    c = http.fetch(server, p, max_age=3600)
    assert c.from_cache and len(_Handler.hits) == 2  # no request at all
    meta = json.loads((tmp_path / "f.bin.meta.json").read_text())
    assert meta["etag"] == '"v1"' and meta["url"] == server


# --- OSM -----------------------------------------------------------------------------------------


def test_read_osm():
    layers = osm.read_osm(DATA / "mini.osm")
    roads = layers["roads"]
    assert len(roads) == 1
    r = roads.iloc[0]
    assert r["highway"] == "primary" and r["oneway"] == "yes" and r["cycleway:left"] == "track"
    assert list(r["nodes"]) == [1, 2, 3]
    assert roads.crs.to_epsg() == 2154
    x, y = wgs84_to_l93(2.3470, 48.8580)
    assert np.allclose(roads.geometry.iloc[0].coords[0], (x, y))
    assert len(layers["rail"]) == 1 and layers["rail"].iloc[0]["tunnel"] == "yes"
    assert len(layers["water"]) == 1 and layers["water"].geometry.iloc[0].area > 10_000
    assert len(layers["trees"]) == 1
    green = layers["green"]  # landuse=forest and natural=wood, both flagged as wooded
    assert sorted(green["osm_id"]) == [106, 107] and green["wooded"].all()
    assert list(layers["pois"]["kind"]) == ["amenity=cafe"]
    part = layers["parts"].iloc[0]
    assert len(layers["parts"]) == 1 and part["osm_id"] == 103
    assert (part["height"], part["min_height"], part["roof_height"]) == (73.0, 69.0, 4.5)
    assert part["roof_shape"] == "pyramidal" and np.isnan(part["levels"])
    named = layers["named"]
    assert list(named["name"]) == ["Tour test"] and list(named["wikidata"]) == ["Q1"]


# --- GTFS ----------------------------------------------------------------------------------------


def _write(d: Path, name: str, rows: list[str]) -> None:
    (d / f"{name}.txt").write_text("\n".join(rows) + "\n")


def test_normalize_gtfs(tmp_path):
    src = tmp_path / "gtfs"
    src.mkdir()
    _write(src, "routes", [
        "route_id,agency_id,route_short_name,route_long_name,route_type,route_color,route_text_color",
        "M1,a,1,Ligne 1,1,FFBE00,000000",
        "RB,a,B,RER B,2,3C91DC,FFFFFF",
        "TER,a,TER,TER,2,AAAAAA,000000",
        "BUS,a,21,Bus 21,3,000000,FFFFFF",
        "M9,a,9,Ligne 9,1,D2D200,000000",
    ])  # fmt: skip
    _write(src, "stops", [
        "stop_id,stop_name,stop_lon,stop_lat,location_type,parent_station",
        "P1,Châtelet,2.3470,48.8580,1,",
        "S1,Châtelet,2.3471,48.8581,0,P1",
        "S2,Louvre,2.3420,48.8610,0,",
        "S3,Far away,2.2000,48.9000,0,",
    ])  # fmt: skip
    _write(src, "trips", [
        "route_id,service_id,trip_id,trip_headsign,direction_id,shape_id",
        "M1,W,t1,La Défense,0,sh1",
        "RB,W,t2,Robinson,1,sh2",
        "TER,W,t3,Dijon,0,sh3",
        "BUS,W,t4,Bus,0,sh4",
        "M9,W,t5,Far,0,sh5",
    ])  # fmt: skip
    _write(src, "stop_times", [
        "trip_id,arrival_time,departure_time,stop_id,stop_sequence,pickup_type,drop_off_type",
        "t1,08:00:00,08:00:30,S1,1,0,0", "t1,08:02:00,08:02:00,S2,2,0,0",
        "t2,25:10:00,25:10:00,S3,1,0,0", "t2,25:20:00,25:20:00,S1,2,0,0",
        "t3,09:00:00,09:00:00,S1,1,0,0", "t4,09:00:00,09:00:00,S1,1,0,0",
        "t5,09:00:00,09:00:00,S3,1,0,0", "t5,09:05:00,09:05:00,S3,2,0,0",
    ])  # fmt: skip
    _write(src, "shapes", [
        "shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence",
        "sh1,48.8580,2.3470,0", "sh1,48.8610,2.3420,1",
        "sh2,48.9,2.2,1", "sh2,48.8580,2.3470,2", "sh5,48.9,2.2,0",
    ])  # fmt: skip
    _write(src, "calendar", [
        "service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date",
        "W,1,1,1,1,1,0,0,20261201,20261231",
    ])  # fmt: skip
    _write(src, "calendar_dates", ["service_id,date,exception_type", "W,20261225,2"])
    out = tmp_path / "out"
    out.mkdir()
    counts = gtfs.normalize_gtfs(src, get_area("m1-slice").bake_bbox_l93, out)
    assert counts["routes"] == 2 and counts["trips"] == 2  # metro 1 + RER B; not TER/bus/far M9
    st = pl.read_parquet(out / "gtfs_stop_times.parquet")
    assert st["trip_id"].to_list() == ["t1", "t1", "t2", "t2"]  # t2 kept whole (S3 outside)
    stops = pl.read_parquet(out / "gtfs_stops.parquet")
    assert sorted(stops["stop_id"]) == ["P1", "S1", "S2", "S3"]  # parent P1 included
    sh = pl.read_parquet(out / "gtfs_shapes.parquet")
    assert sh["shape_id"].to_list() == ["sh1", "sh1", "sh2", "sh2"]
    assert {"x", "y"} <= set(sh.columns)


# --- buildings / ridership / counters ------------------------------------------------------------


def _square(x, y, s=10.0):
    return [[[x, y], [x + s, y], [x + s, y + s], [x, y + s], [x, y]]]


def _feature(coords, **props):
    return {"type": "Feature", "geometry": {"type": "Polygon", "coordinates": coords},
            "properties": props}  # fmt: skip


APUR_NULLS = dict(h_med=None, h_max=None, an_const=None, c_morpho=None, al_med_mnt=None)


def test_normalize_buildings(tmp_path):
    feats = [
        _feature(_square(651_000, 6_862_000), OBJECTID=1, h_med=20.5, h_max=25, an_const=1870,
                 c_perconst=3, c_forme_toit=4, c_toiture_mat="A", c_tissu="TR", c_morpho=4,
                 b_igh="N", al_med_mnt=35.0),
        _feature(_square(651_100, 6_862_000), OBJECTID=2, **APUR_NULLS, c_perconst=99,
                 c_forme_toit=1, c_toiture_mat="V", c_tissu="ER", b_igh="N"),
        _feature(_square(640_000, 6_862_000), OBJECTID=3, **{**APUR_NULLS, "h_med": 9},
                 c_perconst=1, c_forme_toit=2, c_toiture_mat="T", c_tissu="TR", b_igh="N"),
    ]  # fmt: skip
    apur = tmp_path / "apur.geojson"
    apur.write_text(json.dumps({"type": "FeatureCollection", "features": feats}))
    bd = tmp_path / "bd.geojson"
    bd_feat = _feature(_square(651_090, 6_861_990, 30), hauteur=14.0)
    bd.write_text(json.dumps({"type": "FeatureCollection", "features": [bd_feat]}))
    b = normalize.normalize_buildings(get_area("m1-slice"), [apur], [bd])
    assert list(b["id"]) == [1, 2]  # building 3 is outside the area tiles
    assert list(b["tile"]) == ["1302_13724", "1302_13724"]
    assert list(b["height"]) == [20.5, 14.0]
    assert list(b["height_source"]) == ["apur", "bdtopo"]
    assert list(b["roof"]) == ["mansard", "flat"]
    assert not b["church"].any()
    assert b.crs.to_epsg() == 2154


def test_normalize_buildings_flags_churches(tmp_path):
    feats = [
        _feature(_square(651_000, 6_862_000), OBJECTID=1, **{**APUR_NULLS, "h_med": 12},
                 c_perconst=1, c_forme_toit=2, c_toiture_mat="A", c_tissu="TR", b_igh="N"),
        _feature(_square(651_100, 6_862_000), OBJECTID=2, **{**APUR_NULLS, "h_med": 9},
                 c_perconst=1, c_forme_toit=2, c_toiture_mat="A", c_tissu="TR", b_igh="N"),
    ]  # fmt: skip
    apur = tmp_path / "apur.geojson"
    apur.write_text(json.dumps({"type": "FeatureCollection", "features": feats}))
    bd = tmp_path / "bd.geojson"
    bd_feats = [
        _feature(_square(650_995, 6_861_995, 20), hauteur=14.0, nature="Eglise"),
        _feature(_square(651_095, 6_861_995, 20), hauteur=14.0, nature="Indifférenciée"),
    ]  # fmt: skip
    bd.write_text(json.dumps({"type": "FeatureCollection", "features": bd_feats}))
    b = normalize.normalize_buildings(get_area("m1-slice"), [apur], [bd])
    assert list(b["church"]) == [True, False]


def test_normalize_ridership(tmp_path):
    pl.DataFrame({
        "jour": [date(2026, 12, 7), date(2026, 12, 7), date(2026, 12, 8), date(2026, 12, 12)],
        "id_zdc": [71264.0, 71264.0, 71264.0, 71264.0],
        "nb_vald": [100.0, 50.0, 250.0, 80.0],
    }).write_parquet(tmp_path / "v.parquet")  # fmt: skip
    pl.DataFrame({
        "id_zdc": [71264.0] * 3,
        "cat_jour": ["JOHV", "JOHV", "SAVS"],
        "trnc_horr_60": ["8H-9H", "23H-0H", "8H-9H"],
        "pourcentage_validations": [30.0, 10.0, 5.0],
    }).write_parquet(tmp_path / "p.parquet")  # fmt: skip
    daily, prof = normalize.normalize_ridership(tmp_path / "v.parquet", tmp_path / "p.parquet")
    d = daily.set_index("day_type")["daily"]
    assert d["weekday"] == 200.0 and d["saturday"] == 80.0
    assert sorted(prof["hour"]) == [8, 23]
    assert np.isclose(prof["frac"].sum(), 1.0)


def test_local_profile_uses_paris_time():
    df = pd.DataFrame(
        {
            "k": ["a", "a"],
            "t": ["2026-12-08T07:00:00+00:00", "2026-12-09T07:00:00+00:00"],
            "q": [10, 30],
        }
    )
    p = normalize._local_profile(df, "t", "k", "q")
    assert p.to_dict("records") == [
        {"k": "a", "day_type": "weekday", "hour": 8, "mean": 20.0, "count": 2}
    ]
