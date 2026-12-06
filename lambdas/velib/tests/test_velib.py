"""Vélib' feed tests on recorded GBFS responses (tests/data, trimmed to 6 stations, 2026-12-06)."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, ClassVar

import pytest
from pyproj import Transformer

from velib_feed import feed, handler, l93
from velib_feed._formats import live

DATA = Path(__file__).parent / "data"
INFO = json.loads((DATA / "station_information.json").read_text())
STATUS_1 = json.loads((DATA / "station_status_1.json").read_text())
STATUS_2 = json.loads((DATA / "station_status_2.json").read_text())
T1, T2 = STATUS_1["lastUpdatedOther"], STATUS_2["lastUpdatedOther"]
P = "live/velib/"


class NoSuchKeyError(Exception):
    pass


class FakeS3:
    class exceptions:
        NoSuchKey = NoSuchKeyError

    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.puts: list[dict[str, Any]] = []

    def get_object(self, Bucket: str, Key: str) -> dict[str, Any]:
        if Key not in self.objects:
            raise NoSuchKeyError(Key)

        class Body:
            def read(_self) -> bytes:
                return self.objects[Key]

        return {"Body": Body()}

    def put_object(self, Bucket: str, Key: str, Body: bytes, **kw: Any) -> None:
        self.objects[Key] = Body
        self.puts.append({"Key": Key, **kw})


def fetcher(status: dict, info: dict = INFO):
    calls: list[str] = []

    def fetch(url: str) -> dict:
        calls.append(url.rsplit("/", 1)[1])
        return copy.deepcopy(info if url.endswith("station_information.json") else status)

    fetch.calls = calls  # type: ignore[attr-defined]
    return fetch


@pytest.fixture
def s3() -> FakeS3:
    return FakeS3()


def test_l93_matches_pyproj() -> None:
    tr = Transformer.from_crs("EPSG:4326", "EPSG:2154", always_xy=True)
    points = [(s["lon"], s["lat"]) for s in INFO["data"]["stations"]]
    points += [(2.3522, 48.8566), (2.2945, 48.8584), (2.5, 48.7), (3.0, 46.5)]
    for lon, lat in points:
        x, y = l93.wgs84_to_l93(lon, lat)
        ex, ey = tr.transform(lon, lat)
        assert abs(x - ex) < 1e-3 and abs(y - ey) < 1e-3, (lon, lat)


def test_first_run_writes_valid_files(s3: FakeS3) -> None:
    fetch = fetcher(STATUS_1)
    r = handler.run(handler.Store(s3, "b"), fetch, now=T1 + 20)
    assert fetch.calls == ["station_status.json", "station_information.json"]
    assert r == {"t": T1, "stations": 6, "present": 6, "events": 0, "stationsRefreshed": True}

    st = live.load_velib_stations(s3.objects[P + "stations.json"])
    assert st["fetched"] == T1 + 20
    assert [row[0] for row in st["stations"]] == [
        str(s["station_id"]) for s in INFO["data"]["stations"]
    ]
    sid, code, name, x, y, cap = st["stations"][0]
    assert (sid, code, name, cap) == ("213688169", "16107", "Benjamin Godard - Victor Hugo", 35)
    ex, ey = l93.wgs84_to_world(
        INFO["data"]["stations"][0]["lon"], INFO["data"]["stations"][0]["lat"]
    )
    assert (x, y) == (round(ex, 2), round(ey, 2))
    assert -5300 < x < -4900 and 1000 < y < 1300  # 16e arrondissement, west of the origin

    lt = live.load_velib_latest(s3.objects[P + "latest.json"])
    assert lt["t"] == T1 and lt["fetched"] == T1 + 20
    assert lt["s"][0] == [0, 7, 28] and lt["s"][3][:2] == [8, 2]

    hist = P + live.velib_history_path(T1 + 20).removeprefix(P)
    assert live.load_velib_history(s3.objects[hist])["e"] == []
    assert all(p["ContentType"] == "application/json" for p in s3.puts)
    assert s3.puts[-1]["Key"] == P + "latest.json"  # latest is written last


def test_second_run_diffs_snapshots(s3: FakeS3) -> None:
    store = handler.Store(s3, "b")
    handler.run(store, fetcher(STATUS_1), now=T1 + 20)
    fetch = fetcher(STATUS_2)
    r = handler.run(store, fetch, now=T2 + 20)
    assert fetch.calls == ["station_status.json"]  # stations.json is fresh
    assert r["events"] == 3 and not r["stationsRefreshed"]

    hist = live.load_velib_history(s3.objects[P + live.velib_history_path(T2).removeprefix(P)])
    # last_reported lags behind the snapshots, so events take the snapshot time.
    assert hist["e"] == [[T2, 3, 0, 1], [T2, 4, 0, 1], [T2, 5, 0, -1]]


def test_event_uses_last_reported_between_snapshots() -> None:
    prev = {"t": 1000, "fetched": 1010, "s": [[1, 1, 1], [2, 2, 2], None]}
    s = [[0, 1, 2], [2, 4, 0], [5, 5, 5]]
    ev = feed.diff(prev, s, [1030, 900, 1050], t=1060, now=1070)
    assert ev == [[1030, 0, -1, 0], [1060, 1, 0, 2]]


def test_no_diff_after_a_gap() -> None:
    prev = {"t": 0, "fetched": 0, "s": [[1, 1, 1]]}
    assert feed.diff(prev, [[0, 0, 0]], [None], t=1000, now=feed.DIFF_MAX_GAP_S + 1) == []
    assert feed.diff(None, [[0, 0, 0]], [None], t=1000, now=1000) == []


def test_history_split_by_utc_hour_and_merged(s3: FakeS3) -> None:
    hour = 1796734800  # 2026-12-08T13:00Z
    groups = feed.group_by_hour([[hour - 5, 1, 1, 0], [hour + 5, 0, 0, -1]], now=hour + 30)
    assert groups == {
        "live/velib/history/2026-12-08/13.json": [[hour + 5, 0, 0, -1]],
        "live/velib/history/2026-12-08/12.json": [[hour - 5, 1, 1, 0]],
    }
    assert feed.group_by_hour([], now=hour) == {"live/velib/history/2026-12-08/13.json": []}
    assert feed.merge_history([[5, 2, 1, 0], [9, 0, 1, 0]], [[5, 1, 0, 1]]) == [
        [5, 1, 0, 1],
        [5, 2, 1, 0],
        [9, 0, 1, 0],
    ]


def test_stations_are_append_only(s3: FakeS3) -> None:
    store = handler.Store(s3, "b")
    handler.run(store, fetcher(STATUS_1), now=T1)

    info = copy.deepcopy(INFO)
    gone = info["data"]["stations"].pop(0)
    new = dict(info["data"]["stations"][0], station_id=1, stationCode="99999", name="Nouvelle")
    info["data"]["stations"].append(new)
    status = copy.deepcopy(STATUS_2)
    status["data"]["stations"] = [
        s for s in status["data"]["stations"] if s["station_id"] != gone["station_id"]
    ]
    status["data"]["stations"].append(dict(status["data"]["stations"][0], station_id=1))

    now = T1 + feed.STATIONS_MAX_AGE_S
    r = handler.run(store, fetcher(status, info), now=now)
    assert r["stationsRefreshed"] and r["stations"] == 7

    rows = live.load_velib_stations(s3.objects[P + "stations.json"])["stations"]
    assert rows[0][0] == str(gone["station_id"]) and rows[0][5] == 0  # kept, capacity 0
    assert rows[0][1:5] == [gone["stationCode"], gone["name"], *rows[0][3:5]]
    assert rows[6][:3] == ["1", "99999", "Nouvelle"]  # appended
    s = live.load_velib_latest(s3.objects[P + "latest.json"])["s"]
    assert s[0] is None and s[6] is not None and len(s) == 7


def test_station_refresh_rules() -> None:
    stations = {"fetched": 0, "stations": [["1", "c", "n", 0, 0, 1]]}
    known = {"data": {"stations": [{"station_id": 1}]}}
    unknown = {"data": {"stations": [{"station_id": 1}, {"station_id": 2}]}}
    assert feed.needs_station_refresh(None, known, 0)
    assert not feed.needs_station_refresh(stations, known, feed.STATIONS_MAX_AGE_S - 1)
    assert feed.needs_station_refresh(stations, known, feed.STATIONS_MAX_AGE_S)
    assert not feed.needs_station_refresh(stations, unknown, feed.UNKNOWN_RETRY_S - 1)
    assert feed.needs_station_refresh(stations, unknown, feed.UNKNOWN_RETRY_S)


def test_http_sends_custom_user_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    import gzip
    import io

    seen = {}

    class Resp(io.BytesIO):
        headers: ClassVar = {"Content-Encoding": "gzip"}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def urlopen(req, timeout):
        seen["ua"] = req.get_header("User-agent")
        return Resp(gzip.compress(b'{"ok":1}'))

    monkeypatch.setattr(handler.urllib.request, "urlopen", urlopen)
    assert handler.http_json("https://example.invalid/x.json") == {"ok": 1}
    assert seen["ua"].startswith("petit-paris/") and "Python" not in seen["ua"]


def test_stale_snapshot_writes_nothing(s3: FakeS3) -> None:
    store = handler.Store(s3, "b")
    handler.run(store, fetcher(STATUS_2), now=T2 + 20)
    before = dict(s3.objects)
    r = handler.run(store, fetcher(STATUS_1), now=T2 + 80)  # CDN serves the older snapshot
    assert r["stale"] and s3.objects == before
    assert not feed.is_stale(None, T1)
    assert not feed.is_stale({"t": T1}, T1)
    assert not feed.is_stale({"t": T1}, T1 - feed.STALE_MAX_S)  # a reset, not a stale copy


def test_glitch_snapshot_is_skipped(s3: FakeS3, monkeypatch: pytest.MonkeyPatch) -> None:
    """2026-12-06 06:08Z: GBFS reported every station empty for one minute, then restored it."""
    # The 6-station sample has 3 genuine changes (50 %): scale the thresholds to it.
    monkeypatch.setattr(feed, "GLITCH_MIN_STATIONS", 5)
    monkeypatch.setattr(feed, "GLITCH_FRACTION", 0.6)
    store = handler.Store(s3, "b")
    handler.run(store, fetcher(STATUS_1), now=T1 + 20)
    good = dict(s3.objects)

    broken = copy.deepcopy(STATUS_2)
    for st in broken["data"]["stations"]:
        st["num_bikes_available_types"] = [{"mechanical": 0}, {"ebike": 0}]
    r = handler.run(store, fetcher(broken), now=T2 + 20)
    assert r["glitch"] and s3.objects == good

    r = handler.run(store, fetcher(STATUS_2), now=T2 + 80)  # restored: diffs against STATUS_1
    assert r["events"] == 3

    # A change that persists past the gap is accepted, without events.
    r = handler.run(store, fetcher(broken), now=T2 + 80 + feed.DIFF_MAX_GAP_S + 1)
    assert r["events"] == 0 and "glitch" not in r


def test_normal_churn_is_not_a_glitch() -> None:
    prev = {"t": 0, "fetched": 0, "s": [[5, 5, 5]] * 100}
    s = [[5, 5, 5]] * 80 + [[4, 5, 6]] * 20
    assert not feed.is_glitch(prev, s, now=60)
    assert feed.is_glitch(prev, [[5, 5, 5]] * 79 + [[4, 5, 6]] * 21, now=60)
    assert not feed.is_glitch(prev, [[0, 0, 0]] * 100, now=feed.DIFF_MAX_GAP_S + 1)
