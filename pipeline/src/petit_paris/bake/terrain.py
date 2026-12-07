"""Terrain heightfield → `terrain/heights.bin` and the manifest's `terrain` entry
(docs/formats.md §2.2, §10; M2.1-PLAN §2).

From the RGE ALTI mosaic (`ingest/dem.py`, 5 m, metres above sea level):

1. average to 10 m;
2. fill the water polygons (+ 15 m) from their banks, so the river is not a ditch: the DTM there is
   the water surface, several metres under the quays;
3. smooth with a Gaussian, σ = 25 m, which also flattens trenches and the sunken périphérique;
4. `datum` = median smoothed altitude of the street points within 100 m of the Seine's banks, so the
   quays stay at world z ≈ 0 and `waterZ` keeps its meaning;
5. `z = 2 × (altitude − datum)` (the relief reads flat from the overview otherwise), sampled on a
   20 m grid over the bake bbox and written with `formats.terrain.write_heights`.

The water is not at one level: the river is flat but the banks are not (the low ones, in the
west, sit 10 m of world z under the central quays), so the baked water lies `-WATER_Z` under the
local ground and the manifest's `waterZ` is the lowest of it (the client keeps its underlay below).

`heights_at` is the vectorised twin of `formats.terrain.height_at` (same bilinear, same clamp)."""

from __future__ import annotations

import json
import logging
import math

import geopandas as gpd
import numpy as np
import shapely

from ..formats.manifest import TerrainEntry
from ..formats.terrain import TERRAIN_PATH, Terrain, read_terrain, write_heights
from ..geo import CITY_ORIGIN, wgs84_to_l93
from . import BakeContext

log = logging.getLogger(__name__)

WATER_Z = -4.0  # m under the ground: the water's depth below the banks (and the flat default)
EXAGGERATION = 2.0
STEP = 20.0  # m between heightfield samples
SCALE = 0.01  # metres per stored unit (centimetres)
QUANTUM = 0.05  # m: heights are rounded to this, 592 kB of brotli at 1 cm, 407 kB at 5 cm
SIGMA = 25.0  # m, Gaussian smoothing
WATER_BUFFER = 15.0  # m, water polygons are filled this far past their edge
DATUM_RADIUS = 100.0  # m from the Seine's banks
SEINE_MIN_AREA = 250_000.0  # m², the river's polygons (the lakes and basins are smaller)
STREET_SAMPLE = 10.0  # m between street points
WORK_STEP = 10.0  # m, the grid the filling and smoothing run on
TERRAIN_JSON = "terrain.json"  # the manifest entry, in `data/work/{area}/`

# lon, lat of the places the bake logs (expected world z: Sacré-Cœur +190–200 m, quays about 0).
CHECKPOINTS = {
    "Sacré-Cœur": (2.3431, 48.8867),
    "Belleville": (2.3881, 48.8720),
    "Panthéon": (2.3461, 48.8462),
    "Seine at Châtelet": (2.3469, 48.8569),
}


_RING = np.array([(dx, dy) for dx in range(-150, 151, 25) for dy in range(-150, 151, 25)], float)


# --- grids ---------------------------------------------------------------------------------------


def block_mean(a: np.ndarray, k: int) -> np.ndarray:
    ny, nx = (a.shape[0] // k) * k, (a.shape[1] // k) * k
    return a[:ny, :nx].reshape(ny // k, k, nx // k, k).mean(axis=(1, 3))


def sample_bilinear(
    a: np.ndarray, x0: float, y0: float, step: float, x: np.ndarray, y: np.ndarray
) -> np.ndarray:
    """`a[j, i]` sits at `(x0 + (i + ½)·step, y0 + (j + ½)·step)`; clamped at the edges."""
    u = np.clip((np.asarray(x, float) - x0) / step - 0.5, 0, a.shape[1] - 1)
    v = np.clip((np.asarray(y, float) - y0) / step - 0.5, 0, a.shape[0] - 1)
    i = np.minimum(np.floor(u).astype(int), a.shape[1] - 2)
    j = np.minimum(np.floor(v).astype(int), a.shape[0] - 2)
    fx, fy = u - i, v - j
    return (
        a[j, i] * (1 - fx) * (1 - fy)
        + a[j, i + 1] * fx * (1 - fy)
        + a[j + 1, i] * (1 - fx) * fy
        + a[j + 1, i + 1] * fx * fy
    )


def gaussian(a: np.ndarray, sigma_px: float) -> np.ndarray:
    """Separable Gaussian blur, edge values repeated past the border."""
    r = max(1, math.ceil(4 * sigma_px))
    k = np.exp(-0.5 * (np.arange(-r, r + 1) / sigma_px) ** 2)
    k /= k.sum()
    out = a.astype(np.float64)
    for axis in (0, 1):
        pad = [(0, 0), (0, 0)]
        pad[axis] = (r, r)
        p = np.pad(out, pad, mode="edge")
        n = out.shape[axis]
        acc = np.zeros_like(out)
        for t, w in enumerate(k):
            acc += w * (p[t : t + n, :] if axis == 0 else p[:, t : t + n])
        out = acc
    return out


def _fill_axis(a: np.ndarray, mask: np.ndarray, axis: int) -> tuple[np.ndarray, np.ndarray]:
    """Linear interpolation of the masked cells between the nearest unmasked ones along `axis`
    (edge values held where there is only one side) and the length of the masked run each cell
    sits in (in cells)."""
    if axis == 1:
        f, span = _fill_axis(a.T, mask.T, 0)
        return f.T, span.T
    n = a.shape[0]
    idx = np.arange(n)[:, None]
    valid = ~mask
    prev = np.maximum.accumulate(np.where(valid, idx, -1), axis=0)
    nxt = np.minimum.accumulate(np.where(valid, idx, n)[::-1], axis=0)[::-1]
    cols = np.arange(a.shape[1])[None, :]
    lo, hi = np.clip(prev, 0, n - 1), np.clip(nxt, 0, n - 1)
    va, vb = a[lo, cols], a[hi, cols]
    t = np.where(hi > lo, (idx - lo) / np.maximum(hi - lo, 1), 0.0)
    out = np.where(prev < 0, vb, np.where(nxt >= n, va, va * (1 - t) + vb * t))
    span = np.where(mask, np.where((prev < 0) | (nxt >= n), 1e6, nxt - prev), 1)
    return out, span


def fill_masked(a: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Replace `a[mask]` by what its banks imply: interpolated along rows and columns, each
    weighted by the inverse square of the masked span it crosses, so a river is bridged across
    its width, not along its length."""
    if not mask.any():
        return a
    if mask.all():
        return np.zeros_like(a)
    fx, sx = _fill_axis(a, mask, 1)
    fy, sy = _fill_axis(a, mask, 0)
    wx, wy = 1.0 / sx.astype(float) ** 2, 1.0 / sy.astype(float) ** 2
    out = a.astype(np.float64).copy()
    out[mask] = ((fx * wx + fy * wy) / (wx + wy))[mask]
    return out


def rasterize(geoms, x0: float, y0: float, step: float, shape: tuple[int, int]) -> np.ndarray:
    """Boolean mask of the cells whose centre is inside any of `geoms` (Lambert-93)."""
    ny, nx = shape
    mask = np.zeros(shape, bool)
    for g in geoms:
        if g.is_empty:
            continue
        bx0, by0, bx1, by1 = g.bounds
        i0 = max(0, math.floor((bx0 - x0) / step) - 1)
        i1 = min(nx, math.ceil((bx1 - x0) / step) + 1)
        j0 = max(0, math.floor((by0 - y0) / step) - 1)
        j1 = min(ny, math.ceil((by1 - y0) / step) + 1)
        if i0 >= i1 or j0 >= j1:
            continue
        xs = x0 + (np.arange(i0, i1) + 0.5) * step
        ys = y0 + (np.arange(j0, j1) + 0.5) * step
        xx, yy = np.meshgrid(xs, ys)
        shapely.prepare(g)
        mask[j0:j1, i0:i1] |= shapely.contains_xy(g, xx, yy)
    return mask


# --- the heightfield -----------------------------------------------------------------------------


def seine_polygons(water: gpd.GeoDataFrame) -> list:
    geoms = shapely.make_valid(water.geometry.values)
    parts = [p for g in geoms for p in getattr(g, "geoms", [g]) if p.geom_type == "Polygon"]
    return [p for p in parts if p.area >= SEINE_MIN_AREA]


def street_points(roads: gpd.GeoDataFrame, near: shapely.Geometry) -> np.ndarray:
    """Points every `STREET_SAMPLE` m along the surface streets (no bridge, no tunnel) within
    `near`, as (n, 2) Lambert-93."""
    r = roads
    for col in ("bridge", "tunnel"):
        if col in r:
            r = r[r[col].fillna("no") == "no"]
    r = r[shapely.intersects(r.geometry.values, near)]
    pts = []
    for g in r.geometry.values:
        for line in getattr(g, "geoms", [g]):
            if line.geom_type != "LineString" or line.length == 0:
                continue
            d = np.arange(0, line.length, STREET_SAMPLE)
            pts.append(shapely.get_coordinates(shapely.line_interpolate_point(line, d)))
    return np.concatenate(pts) if pts else np.zeros((0, 2))


def compute_heightfield(
    alt: np.ndarray,
    grid: dict,
    water: gpd.GeoDataFrame,
    roads: gpd.GeoDataFrame,
    bbox: tuple[float, float, float, float],
) -> tuple[np.ndarray, TerrainEntry, float]:
    """`(heights (ny, nx) integer centimetres of world z, manifest entry, waterZ)` for the
    Lambert-93 `bbox`. `alt` is the DTM on `grid` (`x0, y0, step, nx, ny`)."""
    k = round(WORK_STEP / grid["step"])
    a = block_mean(alt.astype(np.float64), k)
    x0, y0, step = grid["x0"], grid["y0"], grid["step"] * k
    ws = water.geometry.values
    ws = shapely.make_valid(ws) if len(ws) else ws
    mask = rasterize([shapely.buffer(g, WATER_BUFFER) for g in ws], x0, y0, step, a.shape)
    log.info("terrain: %.1f%% of the DTM is under water and filled from the banks",
             100 * mask.mean())  # fmt: skip
    smooth = gaussian(fill_masked(a, mask), SIGMA / step)

    # Datum: where the streets along the Seine's banks stand.
    seine = seine_polygons(water)
    if not seine:
        raise SystemExit("terrain: no river polygon in the water layer, cannot set the datum")
    banks = shapely.union_all([shapely.buffer(p, DATUM_RADIUS) for p in seine])
    pts = street_points(roads, shapely.difference(banks, shapely.union_all(seine)))
    if len(pts) < 100:
        raise SystemExit(f"terrain: only {len(pts)} street points near the Seine, cannot set datum")
    street_alt = sample_bilinear(smooth, x0, y0, step, pts[:, 0], pts[:, 1])
    datum = float(np.median(street_alt))
    log.info("terrain: datum %.2f m from %d street points (p10 %.2f, p90 %.2f)", datum, len(pts),
             *np.percentile(street_alt, [10, 90]))  # fmt: skip

    ox, oy = CITY_ORIGIN
    gx0 = math.floor((bbox[0] - ox) / STEP) * STEP
    gy0 = math.floor((bbox[1] - oy) / STEP) * STEP
    nx = math.ceil((bbox[2] - ox - gx0) / STEP) + 1
    ny = math.ceil((bbox[3] - oy - gy0) / STEP) + 1
    xs = ox + gx0 + np.arange(nx) * STEP
    ys = oy + gy0 + np.arange(ny) * STEP
    xx, yy = np.meshgrid(xs, ys)
    z = EXAGGERATION * (sample_bilinear(smooth, x0, y0, step, xx, yy) - datum)
    heights = np.round(z / QUANTUM).astype(np.int64) * round(QUANTUM / SCALE)
    entry: TerrainEntry = {
        "path": TERRAIN_PATH,
        "x0": gx0,
        "y0": gy0,
        "step": STEP,
        "nx": nx,
        "ny": ny,
        "scale": SCALE,
        "datum": round(datum, 2),
    }
    # The lowest the baked water gets: `-WATER_Z` under the lowest ground it lies on.
    on_water = rasterize(
        [shapely.buffer(g, STEP) for g in ws],
        ox + gx0 - STEP / 2,
        oy + gy0 - STEP / 2,
        STEP,
        z.shape,
    )
    water_z = math.floor(z[on_water].min()) + WATER_Z if on_water.any() else WATER_Z
    return heights, entry, float(water_z)


def bake_terrain(ctx: BakeContext) -> Terrain:
    """Stage `terrain`: write `terrain/heights.bin` and `data/work/{area}/terrain.json`."""
    alt = np.load(ctx.work / "dtm.npy")
    grid = json.loads((ctx.work / "dtm.json").read_text())
    water = gpd.read_parquet(ctx.work / "osm_water.parquet")
    roads = gpd.read_parquet(ctx.work / "osm_roads.parquet")
    heights, entry, water_z = compute_heightfield(alt, grid, water, roads, ctx.area.bake_bbox_l93)
    data = write_heights(heights)
    ctx.write(TERRAIN_PATH, data)
    (ctx.work / TERRAIN_JSON).write_text(
        json.dumps({"entry": entry, "waterZ": water_z}, indent=1) + "\n"
    )
    t = read_terrain(data, entry)
    log.info("terrain: waterZ %g (the lowest baked water)", water_z)
    log.info("terrain: %dx%d at %g m, %d bytes; world z %.1f … %.1f m", t.nx, t.ny, t.step,
             len(data), t.heights.min() * t.scale, t.heights.max() * t.scale)  # fmt: skip
    ox, oy = CITY_ORIGIN
    for name, (lon, lat) in CHECKPOINTS.items():
        x, y = wgs84_to_l93(lon, lat)
        zz = float(heights_at(t, x - ox, y - oy))
        around = heights_at(t, x - ox + _RING[:, 0], y - oy + _RING[:, 1])
        log.info("terrain: z at %s = %.1f m (highest within 150 m: %.1f)", name, zz, around.max())
    return t


def load_terrain(ctx: BakeContext) -> Terrain | None:
    """The terrain of this build, or None (a flat world) when the `terrain` stage has not run."""
    p, e = ctx.out / TERRAIN_PATH, ctx.work / TERRAIN_JSON
    if not (p.exists() and e.exists()):
        return None
    return read_terrain(p.read_bytes(), json.loads(e.read_text())["entry"])


def terrain_entry(ctx: BakeContext) -> TerrainEntry | None:
    p, e = ctx.out / TERRAIN_PATH, ctx.work / TERRAIN_JSON
    return json.loads(e.read_text())["entry"] if p.exists() and e.exists() else None


def load_water_z(ctx: BakeContext) -> float:
    """The manifest's `waterZ`: the lowest baked water of this build (`WATER_Z` on a flat world)."""
    p, e = ctx.out / TERRAIN_PATH, ctx.work / TERRAIN_JSON
    return float(json.loads(e.read_text())["waterZ"]) if p.exists() and e.exists() else WATER_Z


# --- sampling ------------------------------------------------------------------------------------


def heights_at(terrain: Terrain | None, x, y) -> np.ndarray:
    """`formats.terrain.height_at` over arrays (world metres in, world z out)."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    if terrain is None:
        return np.zeros(np.broadcast(x, y).shape)
    u = np.clip((x - terrain.x0) / terrain.step, 0.0, terrain.nx - 1.0)
    v = np.clip((y - terrain.y0) / terrain.step, 0.0, terrain.ny - 1.0)
    i = np.minimum(np.floor(u).astype(int), terrain.nx - 2)
    j = np.minimum(np.floor(v).astype(int), terrain.ny - 2)
    fx, fy = u - i, v - j
    h = terrain.heights.astype(np.int64)
    south = h[j, i] * (1 - fx) + h[j, i + 1] * fx
    north = h[j + 1, i] * (1 - fx) + h[j + 1, i + 1] * fx
    return (south * (1 - fy) + north * fy) * terrain.scale
