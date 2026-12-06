"""`assets/current.json` and `assets/v{build}/manifest.json` (docs/formats.md §2). Stdlib only."""

from __future__ import annotations

from typing import Any, Literal, TypedDict

from ._json import (
    BUILD_RE,
    DATE_RE,
    DAY_TYPES,
    SCHEMA,
    TILE_RE,
    dumps,
    enum,
    fail,
    int_,
    list_,
    loads,
    num,
    obj_,
    str_,
)

DayType = Literal["weekday", "saturday", "sunday_holiday"]
MODES = ("car", "bike", "walk")


class Current(TypedDict):
    schema: int
    build: str
    manifest: str


class Area(TypedDict):
    name: str
    tiles: list[str]


class Source(TypedDict):
    id: str
    fetched: str
    licence: str


class TileEntry(TypedDict):
    buildings: list[str]
    ground: str | None
    bytes: int


class Transit(TypedDict):
    serviceDays: list[str]
    routes: str
    shapes: str
    stations: str
    trips: str
    tripHours: dict[str, list[int]]


class Movers(TypedDict):
    modes: list[str]
    routes: str
    demand: str
    peds: str


class Manifest(TypedDict):
    schema: int
    build: str
    area: Area
    waterZ: float
    sources: list[Source]
    calendar: dict[str, DayType]
    tiles: dict[str, TileEntry]
    transit: Transit
    movers: Movers


def dump_current(c: Current) -> bytes:
    return dumps(validate_current(dict(c)))


def load_current(data: bytes | str) -> Current:
    return validate_current(loads(data))


def validate_current(o: dict[str, Any]) -> Current:
    if o.get("schema") != SCHEMA:
        raise fail("$.schema", f"unsupported {o.get('schema')!r}")
    build = str_(o.get("build"), "$.build", BUILD_RE)
    if str_(o.get("manifest"), "$.manifest") != f"v{build}/manifest.json":
        raise fail("$.manifest", "must be v{build}/manifest.json")
    return o  # type: ignore[return-value]


def dump_manifest(m: Manifest) -> bytes:
    return dumps(validate_manifest(dict(m)))


def load_manifest(data: bytes | str) -> Manifest:
    return validate_manifest(loads(data))


def validate_manifest(o: dict[str, Any]) -> Manifest:
    if o.get("schema") != SCHEMA:
        raise fail("$.schema", f"unsupported {o.get('schema')!r}")
    str_(o.get("build"), "$.build", BUILD_RE)
    area = obj_(o.get("area"), "$.area")
    str_(area.get("name"), "$.area.name")
    if "waterZ" in o and num(o["waterZ"], "$.waterZ") > 0:
        raise fail("$.waterZ", "must be <= 0")
    area_tiles = [
        str_(t, f"$.area.tiles[{k}]", TILE_RE)
        for k, t in enumerate(list_(area.get("tiles"), "$.area.tiles"))
    ]
    for k, s in enumerate(list_(o.get("sources"), "$.sources")):
        s = obj_(s, f"$.sources[{k}]")
        str_(s.get("id"), f"$.sources[{k}].id")
        str_(s.get("fetched"), f"$.sources[{k}].fetched", DATE_RE)
        str_(s.get("licence"), f"$.sources[{k}].licence")
    calendar = obj_(o.get("calendar"), "$.calendar")
    for day, dt in calendar.items():
        str_(day, "$.calendar key", DATE_RE)
        enum(dt, f"$.calendar.{day}", DAY_TYPES)
    tiles = obj_(o.get("tiles"), "$.tiles")
    if sorted(tiles) != sorted(area_tiles):
        raise fail("$.tiles", "keys must equal area.tiles")
    for tid, e in tiles.items():
        p = f"$.tiles.{tid}"
        e = obj_(e, p)
        for k, b in enumerate(list_(e.get("buildings"), f"{p}.buildings")):
            str_(b, f"{p}.buildings[{k}]")
        if e.get("ground") is not None:
            str_(e.get("ground"), f"{p}.ground")
        elif "ground" not in e:
            raise fail(f"{p}.ground", "missing")
        int_(e.get("bytes"), f"{p}.bytes", min_=0)
    tr = obj_(o.get("transit"), "$.transit")
    days = [
        str_(d, f"$.transit.serviceDays[{k}]", DATE_RE)
        for k, d in enumerate(list_(tr.get("serviceDays"), "$.transit.serviceDays"))
    ]
    if days != sorted(set(days)):
        raise fail("$.transit.serviceDays", "must be strictly ascending")
    for d in days:
        if d not in calendar:
            raise fail("$.calendar", f"missing service day {d}")
    for key in ("routes", "shapes", "stations", "trips"):
        str_(tr.get(key), f"$.transit.{key}")
    hours = obj_(tr.get("tripHours"), "$.transit.tripHours")
    for d, hs in hours.items():
        if d not in days:
            raise fail(f"$.transit.tripHours.{d}", "not a service day")
        hs = [
            int_(h, f"$.transit.tripHours.{d}[]", min_=0)
            for h in list_(hs, f"$.transit.tripHours.{d}")
        ]
        if hs != sorted(set(hs)):
            raise fail(f"$.transit.tripHours.{d}", "must be strictly ascending")
    mv = obj_(o.get("movers"), "$.movers")
    for k, m in enumerate(list_(mv.get("modes"), "$.movers.modes")):
        enum(m, f"$.movers.modes[{k}]", MODES)
    for key in ("routes", "demand", "peds"):
        str_(mv.get(key), f"$.movers.{key}")
    return o  # type: ignore[return-value]


def trips_path(m: Manifest, service_day: str, hour: int) -> str:
    return m["transit"]["trips"].replace("{serviceDay}", service_day).replace("{HH}", f"{hour:02d}")


def mover_routes_path(m: Manifest, mode: str, tile: str) -> str:
    return m["movers"]["routes"].replace("{mode}", mode).replace("{tile}", tile)


def peds_path(m: Manifest, tile: str) -> str:
    return m["movers"]["peds"].replace("{tile}", tile)
