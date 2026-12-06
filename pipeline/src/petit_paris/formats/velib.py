"""Vélib' station placement (docs/formats.md §8): `velib/placement.bin`."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from ._binary import BinReader, BinWriter, FormatError

PLACEMENT_MAGIC = b"PPVP"
PLACEMENT_PATH = "velib/placement.bin"


@dataclass(frozen=True, eq=False)
class VelibPlacement:
    """Where each station's dock pad stands. Row k is station `ids[k]` (GBFS `station_id`)."""

    ids: list[str]  # sorted, unique
    xy: np.ndarray  # f32 (N, 2) world metres: pad centre
    yaw: np.ndarray  # f32 (N,) radians in [0, π): pad long axis, CCW from +x (east)

    @property
    def count(self) -> int:
        return len(self.ids)


def write_placement(p: VelibPlacement) -> bytes:
    n = len(p.ids)
    if p.ids != sorted(set(p.ids)):
        raise FormatError("ids must be sorted and unique")
    yaw = np.asarray(p.yaw, np.float32)
    if (yaw < 0).any() or (yaw >= math.pi).any():
        raise FormatError("yaw must be in [0, pi)")
    w = BinWriter(PLACEMENT_MAGIC, [("u32", n)])
    w.strings(p.ids)
    w.array("f32", p.xy, 2 * n)
    w.array("f32", yaw, n)
    return w.bytes()


def read_placement(data: bytes | bytearray | memoryview) -> VelibPlacement:
    r = BinReader(data, PLACEMENT_MAGIC, 1)
    n = r.u32(0)
    ids = r.strings()
    if len(ids) != n:
        raise FormatError(f"{len(ids)} ids, header says {n}")
    xy = r.array("f32", 2 * n).reshape(n, 2)
    yaw = r.array("f32", n)
    r.end()
    return VelibPlacement(ids, xy, yaw)
