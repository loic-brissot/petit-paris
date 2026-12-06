"""Bake areas (M1-PLAN §2). An area is a set of tiles that get buildings, ground and movers, plus a
bake bbox (the tiles + a margin) from which transit, graphs and routes are baked."""

from __future__ import annotations

from dataclasses import dataclass
from functools import cache

import shapely

from .geo import TILE_SIZE, Tile, l93_to_wgs84, wgs84_to_l93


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


# Paris Centre limited-traffic zone (ZTL, in force since 4 Nov 2024): 1er–4e, through traffic
# banned, so a car may only enter when its trip starts or ends inside. Hand-traced outline of the
# four arrondissements (lon, lat), clockwise from the Concorde; the south side follows the Seine
# around both islands.
ZTL_PARIS_CENTRE_LONLAT = (
    (2.3205, 48.8650), (2.3245, 48.8700), (2.3350, 48.8715), (2.3449, 48.8703),
    (2.3515, 48.8697), (2.3637, 48.8674), (2.3668, 48.8630), (2.3685, 48.8570),
    (2.3691, 48.8531), (2.3660, 48.8495), (2.3569, 48.8497), (2.3478, 48.8525),
    (2.3441, 48.8535), (2.3410, 48.8562), (2.3375, 48.8578), (2.3311, 48.8600),
    (2.3199, 48.8622),
)  # fmt: skip
# The boundary arteries (quays, grands boulevards, Henri-IV, Beaumarchais) stay open to through
# traffic: the zone used for routing is the outline shrunk by this margin.
ZTL_BOUNDARY_MARGIN = 80.0


@cache
def ztl_paris_centre() -> shapely.Polygon:
    """The ZTL as a Lambert-93 polygon, boundary arteries excluded."""
    ring = [wgs84_to_l93(lon, lat) for lon, lat in ZTL_PARIS_CENTRE_LONLAT]
    return shapely.Polygon(ring).buffer(-ZTL_BOUNDARY_MARGIN)
