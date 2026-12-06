import math
import struct

import pytest

from petit_paris.geo import (
    CITY_ORIGIN,
    TILE_SIZE,
    Tile,
    l93_to_wgs84,
    l93_to_world,
    paris_tiles,
    tile_of,
    wgs84_to_l93,
    world_to_l93,
)

NOTRE_DAME = (2.3499, 48.8530)


def test_origin_is_on_tile_grid():
    assert CITY_ORIGIN[0] % TILE_SIZE == 0
    assert CITY_ORIGIN[1] % TILE_SIZE == 0


def test_notre_dame_is_near_origin():
    wx, wy = l93_to_world(*wgs84_to_l93(*NOTRE_DAME))
    assert math.hypot(wx, wy) < 1_000


def test_wgs84_roundtrip():
    lon, lat = l93_to_wgs84(*wgs84_to_l93(*NOTRE_DAME))
    assert lon == pytest.approx(NOTRE_DAME[0], abs=1e-9)
    assert lat == pytest.approx(NOTRE_DAME[1], abs=1e-9)


def test_world_roundtrip():
    assert world_to_l93(*l93_to_world(651_234.5, 6_863_210.25)) == (651_234.5, 6_863_210.25)


def test_tile_of_and_bounds():
    t = tile_of(652_000.0, 6_861_999.9)
    assert t == Tile(1304, 13723)
    x0, y0, x1, y1 = t.bounds_l93
    assert x0 <= 652_000.0 < x1 and y0 <= 6_861_999.9 < y1
    assert Tile.from_id(t.id) == t


def test_paris_tile_count():
    tiles = paris_tiles()
    assert 500 <= len(tiles) <= 900
    assert tile_of(*wgs84_to_l93(*NOTRE_DAME)) in tiles


def test_float32_precision_across_paris():
    worst = 0.0
    for t in paris_tiles():
        x0, y0, x1, y1 = t.bounds_l93
        for v in (*l93_to_world(x0, y0), *l93_to_world(x1, y1)):
            f32 = struct.unpack("f", struct.pack("f", v))[0]
            worst = max(worst, abs(f32 - v))
    assert worst < 0.002  # 2 mm
