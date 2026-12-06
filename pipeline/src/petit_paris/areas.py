"""Bake areas (M1-PLAN §2). An area is a set of tiles that get buildings, ground and movers, plus a
bake bbox (the tiles + a margin) from which transit, graphs and routes are baked."""

from __future__ import annotations

from dataclasses import dataclass

from .geo import TILE_SIZE, Tile, l93_to_wgs84


@dataclass(frozen=True)
class Area:
    name: str
    tiles: tuple[Tile, ...]
    margin: float  # metres around the tiles for the bake bbox

    @property
    def tile_ids(self) -> list[str]:
        return [t.id for t in self.tiles]

    @property
    def bounds_l93(self) -> tuple[float, float, float, float]:
        """Union of the area's tiles (Lambert-93)."""
        i0, i1 = min(t.i for t in self.tiles), max(t.i for t in self.tiles)
        j0, j1 = min(t.j for t in self.tiles), max(t.j for t in self.tiles)
        return i0 * TILE_SIZE, j0 * TILE_SIZE, (i1 + 1) * TILE_SIZE, (j1 + 1) * TILE_SIZE

    @property
    def bake_bbox_l93(self) -> tuple[float, float, float, float]:
        x0, y0, x1, y1 = self.bounds_l93
        m = self.margin
        return x0 - m, y0 - m, x1 + m, y1 + m

    @property
    def bake_bbox_wgs84(self) -> tuple[float, float, float, float]:
        """(lon_min, lat_min, lon_max, lat_max) enclosing the bake bbox."""
        x0, y0, x1, y1 = self.bake_bbox_l93
        pts = [l93_to_wgs84(x, y) for x in (x0, x1) for y in (y0, y1)]
        lons, lats = [p[0] for p in pts], [p[1] for p in pts]
        return min(lons), min(lats), max(lons), max(lats)


def _grid(i0: int, i1: int, j0: int, j1: int) -> tuple[Tile, ...]:
    return tuple(sorted(Tile(i, j) for i in range(i0, i1 + 1) for j in range(j0, j1 + 1)))


AREAS: dict[str, Area] = {
    # 1er + 4e around Châtelet and the islands: 6 × 5 tiles, Lambert-93 x 650 500–653 500,
    # y 6 861 000–6 863 500.
    "m1-slice": Area("m1-slice", _grid(1301, 1306, 13722, 13726), margin=1000.0),
    # A single tile, for quick local runs.
    "dev-tile": Area("dev-tile", _grid(1303, 1303, 13724, 13724), margin=500.0),
}


def get_area(name: str) -> Area:
    try:
        return AREAS[name]
    except KeyError:
        raise SystemExit(f"unknown area {name!r}; known: {', '.join(AREAS)}") from None
