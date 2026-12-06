"""Weather feed tests on a recorded Open-Meteo response (tests/data, 2026-12-06)."""

from __future__ import annotations

import io
import json
import urllib.parse
from pathlib import Path
from typing import Any

import pytest
from weather_feed._formats._json import FormatError

from weather_feed import handler
from weather_feed._formats import live

RECORDED = json.loads((Path(__file__).parent / "data" / "forecast_current.json").read_text())


class FakeS3:
    def __init__(self) -> None:
        self.puts: dict[str, dict[str, Any]] = {}

    def put_object(self, Bucket: str, Key: str, **kw: Any) -> None:
        self.puts[Key] = {"Bucket": Bucket, **kw}


def test_writes_current_block_as_is() -> None:
    s3 = FakeS3()
    urls: list[str] = []
    r = handler.run(s3, "b", lambda u: urls.append(u) or RECORDED, now=1796536900)
    assert r == {"time": 1796536800, "temperature_2m": 4.4}

    put = s3.puts["live/weather/latest.json"]
    assert put["Bucket"] == "b" and put["ContentType"] == "application/json"
    w = live.load_weather(put["Body"])
    assert w["fetched"] == 1796536900 and w["current"] == RECORDED["current"]

    q = urllib.parse.parse_qs(urllib.parse.urlsplit(urls[0]).query)
    assert q["timeformat"] == ["unixtime"]
    assert q["latitude"] == ["48.8566"] and q["longitude"] == ["2.3522"]
    assert q["current"][0].split(",") == [
        "temperature_2m",
        "precipitation",
        "cloud_cover",
        "visibility",
        "weather_code",
        "is_day",
    ]


def test_nulls_and_extra_keys_are_kept() -> None:
    s3 = FakeS3()
    current = dict(RECORDED["current"], visibility=None, wind_speed_10m=3.2)
    handler.run(s3, "b", lambda u: {"current": current}, now=1)
    assert live.load_weather(s3.puts["live/weather/latest.json"]["Body"])["current"] == current


def test_rejects_iso_time() -> None:
    """Without timeformat=unixtime Open-Meteo returns ISO strings: fail loudly, write nothing."""
    s3 = FakeS3()
    current = dict(RECORDED["current"], time="2026-12-06T06:00")
    with pytest.raises(FormatError):
        handler.run(s3, "b", lambda u: {"current": current}, now=1)
    assert s3.puts == {}


def test_http_sends_user_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = {}

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def urlopen(req, timeout):
        seen["ua"] = req.get_header("User-agent")
        return Resp(b'{"ok":1}')

    monkeypatch.setattr(handler.urllib.request, "urlopen", urlopen)
    assert handler.http_json(handler.URL) == {"ok": 1}
    assert seen["ua"].startswith("petit-paris/")
