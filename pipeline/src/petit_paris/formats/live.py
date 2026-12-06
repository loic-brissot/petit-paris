"""Live feed files written by the Lambdas (docs/formats.md §6). Stdlib only: the Lambdas vendor
this module together with `_json.py`."""

from __future__ import annotations

from typing import Any, TypedDict

from ._json import FormatError, dumps, int_, list_, loads, num, obj_, str_

# [id, code, name, x, y, capacity]
VelibStation = tuple[str, str, str, float, float, int]


class VelibStations(TypedDict):
    schema: int
    fetched: int
    stations: list[list[Any]]


class VelibLatest(TypedDict):
    schema: int
    t: int
    fetched: int
    s: list[list[int] | None]  # [mech, ebike, docks] per station index, or None


class VelibHistory(TypedDict):
    schema: int
    fetched: int
    e: list[list[int]]  # [t, station, dMech, dEbike]


class WeatherCurrent(TypedDict):
    time: int
    interval: int
    temperature_2m: float | None
    precipitation: float | None
    cloud_cover: float | None
    visibility: float | None
    weather_code: int | None
    is_day: int | None


class Weather(TypedDict):
    schema: int
    fetched: int
    current: WeatherCurrent


def _base(o: dict[str, Any]) -> None:
    int_(o.get("fetched"), "$.fetched", min_=0)


def validate_velib_stations(o: dict[str, Any]) -> VelibStations:
    _base(o)
    for k, s in enumerate(list_(o.get("stations"), "$.stations")):
        p = f"$.stations[{k}]"
        s = list_(s, p, 6)
        str_(s[0], f"{p}[0] id")
        str_(s[1], f"{p}[1] code")
        str_(s[2], f"{p}[2] name")
        num(s[3], f"{p}[3] x")
        num(s[4], f"{p}[4] y")
        int_(s[5], f"{p}[5] capacity", min_=0)
    return o  # type: ignore[return-value]


def validate_velib_latest(o: dict[str, Any]) -> VelibLatest:
    _base(o)
    int_(o.get("t"), "$.t", min_=0)
    for k, s in enumerate(list_(o.get("s"), "$.s")):
        if s is None:
            continue
        for c, v in enumerate(list_(s, f"$.s[{k}]", 3)):
            int_(v, f"$.s[{k}][{c}]", min_=0)
    return o  # type: ignore[return-value]


def validate_velib_history(o: dict[str, Any]) -> VelibHistory:
    _base(o)
    prev: tuple[int, int] | None = None
    for k, e in enumerate(list_(o.get("e"), "$.e")):
        p = f"$.e[{k}]"
        e = list_(e, p, 4)
        t = int_(e[0], f"{p}[0] t", min_=0)
        st = int_(e[1], f"{p}[1] station", min_=0)
        dm, de = int_(e[2], f"{p}[2] dMech"), int_(e[3], f"{p}[3] dEbike")
        if dm == 0 and de == 0:
            raise FormatError(f"{p}: both deltas are 0")
        if prev is not None and (t, st) < prev:
            raise FormatError(f"{p}: events must be sorted by (t, station)")
        prev = (t, st)
    return o  # type: ignore[return-value]


def validate_weather(o: dict[str, Any]) -> Weather:
    _base(o)
    c = obj_(o.get("current"), "$.current")
    int_(c.get("time"), "$.current.time", min_=0)
    int_(c.get("interval"), "$.current.interval", min_=0)
    for key in ("temperature_2m", "precipitation", "cloud_cover", "visibility"):
        num(c.get(key), f"$.current.{key}", nullable=True)
    int_(c.get("weather_code"), "$.current.weather_code", nullable=True)
    int_(c.get("is_day"), "$.current.is_day", nullable=True)
    return o  # type: ignore[return-value]


def dump_velib_stations(fetched: int, stations: list[VelibStation]) -> bytes:
    rows = [
        [sid, code, name, round(x, 2), round(y, 2), cap] for sid, code, name, x, y, cap in stations
    ]
    return dumps(validate_velib_stations({"schema": 1, "fetched": fetched, "stations": rows}))


def load_velib_stations(data: bytes | str) -> VelibStations:
    return validate_velib_stations(loads(data))


def dump_velib_latest(t: int, fetched: int, s: list[list[int] | None]) -> bytes:
    return dumps(validate_velib_latest({"schema": 1, "t": t, "fetched": fetched, "s": s}))


def load_velib_latest(data: bytes | str) -> VelibLatest:
    return validate_velib_latest(loads(data))


def dump_velib_history(fetched: int, events: list[list[int]]) -> bytes:
    return dumps(validate_velib_history({"schema": 1, "fetched": fetched, "e": events}))


def load_velib_history(data: bytes | str) -> VelibHistory:
    return validate_velib_history(loads(data))


def dump_weather(fetched: int, current: dict[str, Any]) -> bytes:
    return dumps(validate_weather({"schema": 1, "fetched": fetched, "current": current}))


def load_weather(data: bytes | str) -> Weather:
    return validate_weather(loads(data))


def velib_history_path(t_utc: int) -> str:
    """`live/velib/history/{YYYY-MM-DD}/{HH}.json` for an epoch second, in UTC."""
    import time

    g = time.gmtime(t_utc)
    return f"live/velib/history/{g.tm_year:04d}-{g.tm_mon:02d}-{g.tm_mday:02d}/{g.tm_hour:02d}.json"
