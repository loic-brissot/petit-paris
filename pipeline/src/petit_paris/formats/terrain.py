"""Terrain heightfield (docs/formats.md §10): `terrain/heights.bin` and the normative height_at."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from ._binary import BinReader, BinWriter, FormatError
from .manifest import TerrainEntry

TERRAIN_MAGIC = b"PPTH"
TERRAIN_PATH = "terrain/heights.bin"
_I16 = np.iinfo(np.int16)


@dataclass(frozen=True, eq=False)
class Terrain:
    """A decoded heightfield. `heights[j, i]` (centimetres of world z, absolute) is the sample at
    `(x0 + i·step, y0 + j·step)`: row 0 is the southern row, column 0 the western column."""

    x0: float
    y0: float
    step: float
    nx: int
    ny: int
    scale: float  # metres per stored unit
    datum: float
    heights: np.ndarray  # i16 (ny, nx)


def write_heights(heights: np.ndarray) -> bytes:
    """`heights` is `(ny, nx)` centimetres of world z. Rows are delta-coded (§10.1)."""
    h = np.asarray(heights)
    if h.ndim != 2 or min(h.shape) < 2:
        raise FormatError("heights must be (ny, nx) with ny, nx >= 2")
    ny, nx = h.shape
    h = h.astype(np.int64)
    if h.min() < _I16.min or h.max() > _I16.max:
        raise FormatError("height outside the int16 range (+-327.67 m of world z)")
    delta = np.diff(h, axis=1, prepend=0)
    if delta.min() < _I16.min or delta.max() > _I16.max:
        raise FormatError("row delta outside the int16 range")
    w = BinWriter(TERRAIN_MAGIC, [("u32", nx), ("u32", ny)])
    w.array("i16", delta, nx * ny)
    return w.bytes()


def read_heights(data: bytes | bytearray | memoryview) -> np.ndarray:
    """Decoded `(ny, nx)` int16 centimetres."""
    r = BinReader(data, TERRAIN_MAGIC, 2)
    nx, ny = r.u32(0), r.u32(1)
    if nx < 2 or ny < 2:
        raise FormatError("nx and ny must be >= 2")
    delta = r.array("i16", nx * ny).reshape(ny, nx)
    r.end()
    h = np.cumsum(delta, axis=1, dtype=np.int64)
    if h.min() < _I16.min or h.max() > _I16.max:
        raise FormatError("decoded height outside the int16 range")
    return h.astype(np.int16)


def read_terrain(data: bytes | bytearray | memoryview, entry: TerrainEntry) -> Terrain:
    """The file's heights with the manifest's grid. `nx`, `ny` must match the header."""
    h = read_heights(data)
    if h.shape != (entry["ny"], entry["nx"]):
        raise FormatError(
            f"file is {h.shape[1]}x{h.shape[0]}, manifest says {entry['nx']}x{entry['ny']}"
        )
    return Terrain(
        entry["x0"],
        entry["y0"],
        entry["step"],
        entry["nx"],
        entry["ny"],
        entry["scale"],
        entry["datum"],
        h,
    )


def height_at(terrain: Terrain | None, x: float, y: float) -> float:
    """World z (metres) of the ground at world `(x, y)`: the normative heightAt (formats.md §10.2).

    Bilinear between the four surrounding samples, with `(x, y)` clamped to the grid, so outside it
    the height is that of the nearest edge. `terrain=None` (a world with no terrain) is flat: 0."""
    if terrain is None:
        return 0.0
    u = min(max((x - terrain.x0) / terrain.step, 0.0), terrain.nx - 1.0)
    v = min(max((y - terrain.y0) / terrain.step, 0.0), terrain.ny - 1.0)
    i = min(math.floor(u), terrain.nx - 2)
    j = min(math.floor(v), terrain.ny - 2)
    fx, fy = u - i, v - j
    h = terrain.heights
    south = int(h[j, i]) * (1 - fx) + int(h[j, i + 1]) * fx
    north = int(h[j + 1, i]) * (1 - fx) + int(h[j + 1, i + 1]) * fx
    return (south * (1 - fy) + north * fy) * terrain.scale
