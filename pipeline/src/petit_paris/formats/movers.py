"""Ambient mover formats (docs/formats.md §5): route libraries, demand.json, pedestrian spawns."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, TypedDict

import numpy as np

from ._binary import NONE_U32, BinReader, BinWriter, FormatError
from ._json import DAY_TYPES, TILE_RE, dumps, int_, list_, loads, num, obj_, str_

ROUTES_MAGIC = b"PPMR"
PEDS_MAGIC = b"PPPS"
MODES = ("car", "bike", "walk")
DEMAND_MODES = ("car", "bike")
PERIODS = ("night", "amPeak", "midday", "pmPeak")


@dataclass(frozen=True, eq=False)
class MoverRoutes:
    """`movers/{mode}/{tile}.bin`. Route k spans `vertex_offset[k]:vertex_offset[k+1]`."""

    mode: str  # car | bike | walk
    tile_i: int
    tile_j: int
    vertex_offset: np.ndarray  # u32 (R+1,)
    xy: np.ndarray  # f32 (V, 2)
    dist: np.ndarray  # f32 (V,)
    speed: np.ndarray  # f32 (R,) m/s
    speed_factor: np.ndarray  # f32 (R, 4) night, amPeak, midday, pmPeak
    weight: np.ndarray  # f32 (R,)
    origin: np.ndarray  # u32 (R,), spawn index (walk) or 0xFFFFFFFF

    @property
    def count(self) -> int:
        return len(self.speed)

    @property
    def tile(self) -> str:
        return f"{self.tile_i}_{self.tile_j}"

    def route(self, k: int) -> tuple[np.ndarray, np.ndarray]:
        a, b = self.vertex_offset[k], self.vertex_offset[k + 1]
        return self.xy[a:b], self.dist[a:b]

    @classmethod
    def from_lists(
        cls,
        mode: str,
        tile: str,
        polylines: list[np.ndarray],
        speed: list[float],
        speed_factor: list[list[float]],
        weight: list[float],
        origin: list[int | None] | None = None,
    ) -> MoverRoutes:
        """Build from per-route polylines; `dist` is the 2D cumulative length."""
        i, j = (int(p) for p in tile.split("_"))
        pts = [np.asarray(p, np.float32).reshape(-1, 2) for p in polylines]
        dist = [
            np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))])
            for p in pts
        ]
        off = np.zeros(len(pts) + 1, np.uint32)
        off[1:] = np.cumsum([len(p) for p in pts])
        origin = origin if origin is not None else [None] * len(pts)
        return cls(
            mode=mode,
            tile_i=i,
            tile_j=j,
            vertex_offset=off,
            xy=np.concatenate(pts) if pts else np.zeros((0, 2), np.float32),
            dist=np.concatenate(dist).astype(np.float32) if dist else np.zeros(0, np.float32),
            speed=np.asarray(speed, np.float32),
            speed_factor=np.asarray(speed_factor, np.float32).reshape(-1, 4),
            weight=np.asarray(weight, np.float32),
            origin=np.asarray([NONE_U32 if o is None else o for o in origin], np.uint32),
        )


def write_mover_routes(m: MoverRoutes) -> bytes:
    if m.mode not in MODES:
        raise FormatError(f"bad mode {m.mode!r}")
    n, v = len(m.speed), len(m.dist)
    off = np.asarray(m.vertex_offset)
    if len(off) != n + 1 or off[-1] != v:
        raise FormatError("inconsistent mover routes")
    for k in range(n):
        d = m.dist[off[k] : off[k + 1]]
        if len(d) < 2 or d[0] != 0 or (np.diff(d) < 0).any():
            raise FormatError(f"route {k}: needs >= 2 vertices, dist from 0, non-decreasing")
    if (np.asarray(m.speed) <= 0).any() or (np.asarray(m.weight) < 0).any():
        raise FormatError("speed must be > 0 and weight >= 0")
    is_walk = m.mode == "walk"
    if is_walk and (np.asarray(m.origin) == NONE_U32).any():
        raise FormatError("walk routes need an origin")
    if not is_walk and (np.asarray(m.origin) != NONE_U32).any():
        raise FormatError("car/bike routes have no origin")
    w = BinWriter(
        ROUTES_MAGIC,
        [
            ("u32", MODES.index(m.mode)),
            ("i32", m.tile_i),
            ("i32", m.tile_j),
            ("u32", n),
            ("u32", v),
        ],
    )
    w.array("u32", off, n + 1)
    w.array("f32", m.xy, 2 * v)
    w.array("f32", m.dist, v)
    w.array("f32", m.speed, n)
    w.array("f32", m.speed_factor, 4 * n)
    w.array("f32", m.weight, n)
    w.array("u32", m.origin, n)
    return w.bytes()


def read_mover_routes(data: bytes | bytearray | memoryview) -> MoverRoutes:
    r = BinReader(data, ROUTES_MAGIC, 5)
    mode, ti, tj, n, v = r.u32(0), r.i32(1), r.i32(2), r.u32(3), r.u32(4)
    if mode >= len(MODES):
        raise FormatError(f"bad mode {mode}")
    off = r.offsets(n, v)
    xy = r.array("f32", 2 * v).reshape(v, 2)
    dist = r.array("f32", v)
    speed = r.array("f32", n)
    factor = r.array("f32", 4 * n).reshape(n, 4)
    weight = r.array("f32", n)
    origin = r.array("u32", n)
    r.end()
    return MoverRoutes(MODES[mode], ti, tj, off, xy, dist, speed, factor, weight, origin)


@dataclass(frozen=True, eq=False)
class PedSpawns:
    """`peds/{tile}.bin`."""

    tile_i: int
    tile_j: int
    xy: np.ndarray  # f32 (P, 2)
    rate: np.ndarray  # f32 (P, 3, 24) departures/hour by [dayType][local hour]
    kind: np.ndarray  # u8 (P,) 0 entrance, 1 POI

    @property
    def count(self) -> int:
        return len(self.kind)

    @property
    def tile(self) -> str:
        return f"{self.tile_i}_{self.tile_j}"


def write_peds(p: PedSpawns) -> bytes:
    n = len(p.kind)
    if np.asarray(p.rate).shape != (n, 3, 24) or (np.asarray(p.rate) < 0).any():
        raise FormatError("rate must be (P, 3, 24) and >= 0")
    if (np.asarray(p.kind) > 1).any():
        raise FormatError("kind must be 0 or 1")
    w = BinWriter(PEDS_MAGIC, [("i32", p.tile_i), ("i32", p.tile_j), ("u32", n)])
    w.array("f32", p.xy, 2 * n)
    w.array("f32", p.rate, 72 * n)
    w.array("u8", p.kind, n)
    return w.bytes()


def read_peds(data: bytes | bytearray | memoryview) -> PedSpawns:
    r = BinReader(data, PEDS_MAGIC, 3)
    ti, tj, n = r.i32(0), r.i32(1), r.u32(2)
    xy = r.array("f32", 2 * n).reshape(n, 2)
    rate = r.array("f32", 72 * n).reshape(n, 3, 24)
    kind = r.array("u8", n)
    r.end()
    return PedSpawns(ti, tj, xy, rate, kind)


class Demand(TypedDict):
    schema: int
    hourPeriod: list[int]
    tiles: list[str]
    rates: dict[str, dict[str, list[list[float]]]]


def dump_demand(d: Demand) -> bytes:
    return dumps(validate_demand(dict(d)))


def load_demand(data: bytes | str) -> Demand:
    return validate_demand(loads(data))


def validate_demand(o: dict[str, Any]) -> Demand:
    hp = list_(o.get("hourPeriod"), "$.hourPeriod", 24)
    for h, p in enumerate(hp):
        if int_(p, f"$.hourPeriod[{h}]", min_=0) > 3:
            raise FormatError(f"$.hourPeriod[{h}]: expected 0..3")
    tiles = [str_(t, "$.tiles[]", TILE_RE) for t in list_(o.get("tiles"), "$.tiles")]
    rates = obj_(o.get("rates"), "$.rates")
    for mode in DEMAND_MODES:
        by_day = obj_(rates.get(mode), f"$.rates.{mode}")
        for dt in DAY_TYPES:
            p = f"$.rates.{mode}.{dt}"
            for t, row in enumerate(list_(by_day.get(dt), p, len(tiles))):
                for h, v in enumerate(list_(row, f"{p}[{t}]", 24)):
                    num(v, f"{p}[{t}][{h}]", min_=0)
    return o  # type: ignore[return-value]
