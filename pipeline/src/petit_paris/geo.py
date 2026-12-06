"""Coordinate and tile conventions, shared by the pipeline, the Lambdas and the web client.

- Source CRS for all geometry: Lambert-93 (EPSG:2154), metres. x = east, y = north.
- World space = Lambert-93 minus ``CITY_ORIGIN``. Keeps coordinates within ~±15 km so float32 on the
  GPU stays millimetre-precise. The web client maps world (x, y, up) to Three.js (x, up, -y).
- Tiles: fixed ``TILE_SIZE`` grid aligned on absolute Lambert-93 multiples, id ``"{i}_{j}"`` with
  ``i = floor(X / TILE_SIZE)``, ``j = floor(Y / TILE_SIZE)``.

Keep in sync with ``web/src/geo.ts``.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from functools import cache

from pyproj import Transformer

TILE_SIZE = 500.0
CITY_ORIGIN = (652_000.0, 6_862_000.0)  # Lambert-93, Île de la Cité, on the tile grid

# Paris intra-muros, WGS84 (lon_min, lat_min, lon_max, lat_max), padded slightly.
PARIS_BBOX_WGS84 = (2.224, 48.815, 2.470, 48.902)


@cache
def _to_l93() -> Transformer:
    return Transformer.from_crs("EPSG:4326", "EPSG:2154", always_xy=True)


@cache
def _to_wgs84() -> Transformer:
    return Transformer.from_crs("EPSG:2154", "EPSG:4326", always_xy=True)


def wgs84_to_l93(lon: float, lat: float) -> tuple[float, float]:
    x, y = _to_l93().transform(lon, lat)
    return float(x), float(y)


def l93_to_wgs84(x: float, y: float) -> tuple[float, float]:
    lon, lat = _to_wgs84().transform(x, y)
    return float(lon), float(lat)


def l93_to_world(x: float, y: float) -> tuple[float, float]:
    return x - CITY_ORIGIN[0], y - CITY_ORIGIN[1]


def world_to_l93(wx: float, wy: float) -> tuple[float, float]:
    return wx + CITY_ORIGIN[0], wy + CITY_ORIGIN[1]


@dataclass(frozen=True, order=True)
class Tile:
    i: int
    j: int

    @property
    def id(self) -> str:
        return f"{self.i}_{self.j}"

    @property
    def bounds_l93(self) -> tuple[float, float, float, float]:
        x0, y0 = self.i * TILE_SIZE, self.j * TILE_SIZE
        return x0, y0, x0 + TILE_SIZE, y0 + TILE_SIZE

    @classmethod
    def from_id(cls, tile_id: str) -> Tile:
        i, j = tile_id.split("_")
        return cls(int(i), int(j))


def tile_of(x: float, y: float) -> Tile:
    """Tile containing a Lambert-93 point (lower/left edges are inclusive)."""
    return Tile(math.floor(x / TILE_SIZE), math.floor(y / TILE_SIZE))


def tiles_in_bbox_l93(xmin: float, ymin: float, xmax: float, ymax: float) -> list[Tile]:
    lo, hi = tile_of(xmin, ymin), tile_of(xmax, ymax)
    return [Tile(i, j) for i in range(lo.i, hi.i + 1) for j in range(lo.j, hi.j + 1)]


def paris_tiles() -> list[Tile]:
    lon0, lat0, lon1, lat1 = PARIS_BBOX_WGS84
    corners = [wgs84_to_l93(lon, lat) for lon in (lon0, lon1) for lat in (lat0, lat1)]
    xs, ys = [c[0] for c in corners], [c[1] for c in corners]
    return tiles_in_bbox_l93(min(xs), min(ys), max(xs), max(ys))
