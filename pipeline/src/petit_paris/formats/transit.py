"""Transit formats (docs/formats.md §4): routes, stations, shapes.bin, trips hour files."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal, NotRequired, TypedDict

import numpy as np

from ._binary import NONE_U8, NONE_U16, BinReader, BinWriter, FormatError
from ._json import dumps, enum, int_, list_, loads, num, obj_, str_

COLOR_RE = re.compile(r"^#[0-9a-f]{6}$")
SHAPES_MAGIC = b"PPSH"
SHAPES_FLAG_BED = 0x1  # shapes.bin carries the `bed` section
BED_PAVED, BED_GRASS = 0, 1
TRIPS_MAGIC = b"PPTR"
# Route modes, in the order a station lists them (`Station.modes`).
TRANSIT_MODES = ("metro", "rer", "tram")


class Route(TypedDict):
    id: str
    short: str
    long: str
    mode: Literal["metro", "rer", "tram"]
    color: str
    textColor: str


class Station(TypedDict):
    id: str
    name: str
    x: float
    y: float
    routes: list[int]
    modes: NotRequired[list[str]]


def station_modes(routes: list[Route], station: Station) -> list[str]:
    """Modes served by a station, in `TRANSIT_MODES` order (what `Station.modes` must hold)."""
    served = {routes[r]["mode"] for r in station["routes"]}
    return [m for m in TRANSIT_MODES if m in served]


def dump_routes(routes: list[Route]) -> bytes:
    return dumps(validate_routes({"schema": 1, "routes": routes}))


def load_routes(data: bytes | str) -> list[Route]:
    return validate_routes(loads(data))["routes"]


def validate_routes(o: dict[str, Any]) -> dict[str, Any]:
    for k, r in enumerate(list_(o.get("routes"), "$.routes")):
        p = f"$.routes[{k}]"
        r = obj_(r, p)
        for key in ("id", "short", "long"):
            str_(r.get(key), f"{p}.{key}")
        enum(r.get("mode"), f"{p}.mode", TRANSIT_MODES)
        str_(r.get("color"), f"{p}.color", COLOR_RE)
        str_(r.get("textColor"), f"{p}.textColor", COLOR_RE)
    return o


def dump_stations(stations: list[Station]) -> bytes:
    return dumps(validate_stations({"schema": 1, "stations": stations}))


def load_stations(data: bytes | str) -> list[Station]:
    return validate_stations(loads(data))["stations"]


def validate_stations(o: dict[str, Any]) -> dict[str, Any]:
    for k, s in enumerate(list_(o.get("stations"), "$.stations")):
        p = f"$.stations[{k}]"
        s = obj_(s, p)
        str_(s.get("id"), f"{p}.id")
        str_(s.get("name"), f"{p}.name")
        num(s.get("x"), f"{p}.x")
        num(s.get("y"), f"{p}.y")
        rs = [int_(r, f"{p}.routes[]", min_=0) for r in list_(s.get("routes"), f"{p}.routes")]
        if rs != sorted(set(rs)):
            raise FormatError(f"{p}.routes: must be strictly ascending")
        if "modes" in s:
            ms = [enum(m, f"{p}.modes[]", TRANSIT_MODES) for m in list_(s["modes"], f"{p}.modes")]
            if ms != [m for m in TRANSIT_MODES if m in ms] or not ms:
                raise FormatError(f"{p}.modes: non-empty, unique, in {TRANSIT_MODES} order")
    return o


def _ragged(lengths: list[int]) -> np.ndarray:
    off = np.zeros(len(lengths) + 1, dtype=np.uint32)
    off[1:] = np.cumsum(lengths)
    return off


def _check_dist(dist: np.ndarray, off: np.ndarray, what: str) -> None:
    for k in range(len(off) - 1):
        d = dist[off[k] : off[k + 1]]
        if len(d) < 2:
            raise FormatError(f"{what} {k}: fewer than 2 vertices")
        if d[0] != 0 or (np.diff(d) < 0).any():
            raise FormatError(f"{what} {k}: dist must start at 0 and be non-decreasing")


@dataclass(frozen=True, eq=False)
class Shapes:
    """`transit/shapes.bin`. Flat arrays; shape k spans `vertex_offset[k]:vertex_offset[k+1]`."""

    vertex_offset: np.ndarray  # u32 (S+1,)
    route: np.ndarray  # u16 (S,)
    xyz: np.ndarray  # f32 (V, 3)
    dist: np.ndarray  # f32 (V,)
    ids: list[str]
    bed: np.ndarray | None = None  # u8 (V,): track bed of the segment from each vertex, optional

    @property
    def count(self) -> int:
        return len(self.route)

    def shape(self, k: int) -> tuple[np.ndarray, np.ndarray]:
        a, b = self.vertex_offset[k], self.vertex_offset[k + 1]
        return self.xyz[a:b], self.dist[a:b]

    @classmethod
    def from_lists(
        cls,
        ids: list[str],
        route: list[int],
        xyz: list[np.ndarray],
        dist: list[np.ndarray] | None = None,
        bed: list[np.ndarray] | None = None,
    ) -> Shapes:
        """Build from per-shape polylines; `dist` defaults to the 3D cumulative length."""
        pts = [np.asarray(p, dtype=np.float32).reshape(-1, 3) for p in xyz]
        if dist is None:
            dist = [
                np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))])
                for p in pts
            ]
        return cls(
            vertex_offset=_ragged([len(p) for p in pts]),
            route=np.asarray(route, dtype=np.uint16),
            xyz=np.concatenate(pts) if pts else np.zeros((0, 3), np.float32),
            dist=np.concatenate([np.asarray(d, np.float32) for d in dist])
            if dist
            else np.zeros(0, np.float32),
            ids=list(ids),
            bed=np.concatenate([np.asarray(b, np.uint8) for b in bed]) if bed is not None else None,
        )


def write_shapes(s: Shapes) -> bytes:
    n, v = len(s.route), len(s.dist)
    if len(s.ids) != n or len(s.vertex_offset) != n + 1 or s.vertex_offset[-1] != v:
        raise FormatError("inconsistent shapes")
    _check_dist(np.asarray(s.dist, np.float32), np.asarray(s.vertex_offset), "shape")
    if s.bed is not None:
        _check_bed(np.asarray(s.bed), v)
    flags = SHAPES_FLAG_BED if s.bed is not None else 0
    w = BinWriter(SHAPES_MAGIC, [("u32", n), ("u32", v)], flags)
    w.array("u32", s.vertex_offset, n + 1)
    w.array("u16", s.route, n)
    w.array("f32", s.xyz, 3 * v)
    w.array("f32", s.dist, v)
    if s.bed is not None:
        w.array("u8", s.bed, v)
    w.strings(s.ids)
    return w.bytes()


def read_shapes(data: bytes | bytearray | memoryview) -> Shapes:
    r = BinReader(data, SHAPES_MAGIC, 2, SHAPES_FLAG_BED)
    n, v = r.u32(0), r.u32(1)
    off = r.offsets(n, v)
    route = r.array("u16", n)
    xyz = r.array("f32", 3 * v).reshape(v, 3)
    dist = r.array("f32", v)
    bed = r.array("u8", v) if r.flags & SHAPES_FLAG_BED else None
    ids = r.strings()
    r.end()
    if len(ids) != n:
        raise FormatError("shape ids count mismatch")
    if bed is not None:
        _check_bed(bed, v)
    return Shapes(off, route, xyz, dist, ids, bed)


def _check_bed(bed: np.ndarray, v: int) -> None:
    if len(bed) != v or (bed > BED_GRASS).any():
        raise FormatError(f"shapes bed: {v} values in {{{BED_PAVED}, {BED_GRASS}}}")


@dataclass(frozen=True, eq=False)
class Trips:
    """`transit/{serviceDay}/{HH}.bin`. Trip k's stops span `stop_offset[k]:stop_offset[k+1]`."""

    service_day: str  # YYYY-MM-DD
    hour: int
    trip_key: np.ndarray  # u32 (T,)
    stop_offset: np.ndarray  # u32 (T+1,)
    route: np.ndarray  # u16 (T,)
    shape: np.ndarray  # u16 (T,)
    headsign: np.ndarray  # u16 (T,)
    direction: np.ndarray  # u8 (T,), 0xFF = none
    stop_dist: np.ndarray  # f32 (N,)
    arr: np.ndarray  # i32 (N,), service-day seconds
    dep: np.ndarray  # i32 (N,)
    station: np.ndarray  # u16 (N,), 0xFFFF = none
    headsigns: list[str]

    @property
    def count(self) -> int:
        return len(self.trip_key)

    @classmethod
    def from_trips(cls, service_day: str, hour: int, trips: list[dict[str, Any]]) -> Trips:
        """Build from dicts with keys tripKey, route, shape, headsign (str), direction (int | None)
        and stops: list of (dist, arr, dep, station | None). Trips are sorted by tripKey."""
        trips = sorted(trips, key=lambda t: t["tripKey"])
        headsigns: list[str] = []
        hs_index: dict[str, int] = {}
        for t in trips:
            if t["headsign"] not in hs_index:
                hs_index[t["headsign"]] = len(headsigns)
                headsigns.append(t["headsign"])
        stops = [s for t in trips for s in t["stops"]]
        return cls(
            service_day=service_day,
            hour=hour,
            trip_key=np.asarray([t["tripKey"] for t in trips], np.uint32),
            stop_offset=_ragged([len(t["stops"]) for t in trips]),
            route=np.asarray([t["route"] for t in trips], np.uint16),
            shape=np.asarray([t["shape"] for t in trips], np.uint16),
            headsign=np.asarray([hs_index[t["headsign"]] for t in trips], np.uint16),
            direction=np.asarray(
                [NONE_U8 if t["direction"] is None else t["direction"] for t in trips], np.uint8
            ),
            stop_dist=np.asarray([s[0] for s in stops], np.float32),
            arr=np.asarray([s[1] for s in stops], np.int32),
            dep=np.asarray([s[2] for s in stops], np.int32),
            station=np.asarray([NONE_U16 if s[3] is None else s[3] for s in stops], np.uint16),
            headsigns=headsigns,
        )


def _day_int(service_day: str) -> int:
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", service_day):
        raise FormatError(f"bad service day {service_day!r}")
    return int(service_day.replace("-", ""))


def write_trips(t: Trips) -> bytes:
    n_trips, n = len(t.trip_key), len(t.arr)
    off = np.asarray(t.stop_offset)
    if len(off) != n_trips + 1 or off[-1] != n:
        raise FormatError("inconsistent trips")
    keys = np.asarray(t.trip_key, np.int64)
    if (np.diff(keys) <= 0).any():
        raise FormatError("tripKey must be strictly ascending")
    if len(t.headsign) and int(np.max(t.headsign)) >= len(t.headsigns):
        raise FormatError("headsign index out of range")
    lo, hi = t.hour * 3600, (t.hour + 1) * 3600
    for k in range(n_trips):
        a, b = off[k], off[k + 1]
        if b - a < 2:
            raise FormatError(f"trip {k}: fewer than 2 stops")
        arr, dep, d = t.arr[a:b], t.dep[a:b], t.stop_dist[a:b]
        if (arr > dep).any() or (dep[:-1] > arr[1:]).any() or (np.diff(d) < 0).any():
            raise FormatError(f"trip {k}: stop times or distances out of order")
        if dep[0] >= hi or arr[-1] < lo:
            raise FormatError(f"trip {k}: not active during hour {t.hour}")
    w = BinWriter(
        TRIPS_MAGIC,
        [("u32", n_trips), ("u32", n), ("u32", _day_int(t.service_day)), ("u32", t.hour)],
    )
    w.array("u32", t.trip_key, n_trips)
    w.array("u32", off, n_trips + 1)
    w.array("u16", t.route, n_trips)
    w.array("u16", t.shape, n_trips)
    w.array("u16", t.headsign, n_trips)
    w.array("u8", t.direction, n_trips)
    w.array("f32", t.stop_dist, n)
    w.array("i32", t.arr, n)
    w.array("i32", t.dep, n)
    w.array("u16", t.station, n)
    w.strings(t.headsigns)
    return w.bytes()


def read_trips(data: bytes | bytearray | memoryview) -> Trips:
    r = BinReader(data, TRIPS_MAGIC, 4)
    n_trips, n, day, hour = r.u32(0), r.u32(1), r.u32(2), r.u32(3)
    trip_key = r.array("u32", n_trips)
    off = r.offsets(n_trips, n)
    route = r.array("u16", n_trips)
    shape = r.array("u16", n_trips)
    headsign = r.array("u16", n_trips)
    direction = r.array("u8", n_trips)
    stop_dist = r.array("f32", n)
    arr = r.array("i32", n)
    dep = r.array("i32", n)
    station = r.array("u16", n)
    headsigns = r.strings()
    r.end()
    service_day = f"{day // 10000:04d}-{day // 100 % 100:02d}-{day % 100:02d}"
    return Trips(
        service_day, hour, trip_key, off, route, shape, headsign, direction,
        stop_dist, arr, dep, station, headsigns,
    )  # fmt: skip
