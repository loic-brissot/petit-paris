"""Putting flat geometry on the terrain (docs/formats.md §1.1: baked z is absolute).

The ground is a surface `S`: `height_at` sampled on a lattice of `cell`-metre squares (aligned on
multiples of `cell` in world coordinates, so tile and supertile outlines are on it), each square cut
into two triangles along its rising diagonal, and `S` linear on each. `cap` is `mesh.cap` for that
surface: the polygon is cut along the lattice and the diagonals, each piece is triangulated on its
own, and every vertex is put at `S + z_off`. So every layer, whatever its outline, lies exactly
parallel to the others, and their few-centimetre stacking offsets survive on any slope. No triangle
edge is longer than a cell's diagonal.

With `terrain=None` (a flat world) every function gives exactly what the flat baking gave."""

from __future__ import annotations

import math

import numpy as np
import shapely
from shapely.geometry import Polygon

from .mesh import cap as flat_cap
from .mesh import edges
from .terrain import Terrain, heights_at

GROUND_CELL = 12.5  # m: tile ground, so an edge is at most 17.7 m
LOD2_CELL = 40.0  # m: LOD2 ground (20–40 m; 25 m put a wooded supertile at 35 000 triangles)
MAX_EDGE = 20.0  # m, the contract for ground triangles on land


def surface_at(terrain: Terrain | None, x, y, cell: float = GROUND_CELL) -> np.ndarray:
    """World z of the ground surface `S` of the `cell` lattice at `(x, y)`."""
    x, y = np.asarray(x, float), np.asarray(y, float)
    if terrain is None:
        return np.zeros(np.broadcast(x, y).shape)
    u, v = x / cell, y / cell
    i, j = np.floor(u), np.floor(v)
    fx, fy = u - i, v - j
    x0, y0 = i * cell, j * cell
    z00 = heights_at(terrain, x0, y0)
    z10 = heights_at(terrain, x0 + cell, y0)
    z01 = heights_at(terrain, x0, y0 + cell)
    z11 = heights_at(terrain, x0 + cell, y0 + cell)
    south_east = z00 + fx * (z10 - z00) + fy * (z11 - z10)  # corners 00, 10, 11
    north_west = z00 + fx * (z11 - z01) + fy * (z01 - z00)  # corners 00, 11, 01
    return np.where(fx >= fy, south_east, north_west)


def _polygons(g) -> list[Polygon]:
    out = []
    for p in getattr(g, "geoms", [g]):
        if p.geom_type == "Polygon" and not p.is_empty and p.area > 1e-6:
            out.append(p)
        elif p.geom_type == "GeometryCollection":
            out += _polygons(p)
    return out


def cap(
    poly: Polygon, z_off: float, terrain: Terrain | None, cell: float = GROUND_CELL
) -> np.ndarray:
    """Up-facing triangles (t, 3, 3) of `poly` (world coordinates), `z_off` above the ground."""
    if terrain is None:
        return flat_cap(poly, z_off)
    x0, y0, x1, y1 = poly.bounds
    i0, i1 = math.floor(x0 / cell), math.ceil(x1 / cell)
    j0, j1 = math.floor(y0 / cell), math.ceil(y1 / cell)
    ii, jj = np.meshgrid(np.arange(i0, i1), np.arange(j0, j1))
    ii, jj = ii.ravel(), jj.ravel()
    ax, ay = ii * cell, jj * cell
    bx, by = ax + cell, ay + cell
    shapely.prepare(poly)
    boxes = shapely.box(ax, ay, bx, by)
    hit = shapely.intersects(poly, boxes)
    full = hit & shapely.contains(poly, boxes)
    tris = []
    if full.any():
        a = np.column_stack([ax[full], ay[full]])
        b = np.column_stack([bx[full], ay[full]])
        c = np.column_stack([bx[full], by[full]])
        d = np.column_stack([ax[full], by[full]])
        # Counter-clockwise: (a, b, c) below the diagonal, (a, c, d) above it.
        t = np.concatenate([np.stack([a, b, c], axis=1), np.stack([a, c, d], axis=1)])
        tris.append(np.concatenate([t, np.zeros((*t.shape[:2], 1))], axis=2))
    part = hit & ~full
    if part.any():
        px, py, qx, qy = ax[part], ay[part], bx[part], by[part]
        lower = shapely.polygons(
            np.stack([np.stack([px, py], 1), np.stack([qx, py], 1), np.stack([qx, qy], 1)], 1)
        )
        upper = shapely.polygons(
            np.stack([np.stack([px, py], 1), np.stack([qx, qy], 1), np.stack([px, qy], 1)], 1)
        )
        for facets in (lower, upper):
            for piece in shapely.intersection(poly, facets):
                for p in _polygons(piece):
                    t = flat_cap(p, 0.0)
                    if len(t):
                        tris.append(t)
    if not tris:
        return np.zeros((0, 3, 3))
    t = np.concatenate(tris)
    t[..., 2] = surface_at(terrain, t[..., 0], t[..., 1], cell) + z_off
    return t


def walls(
    poly: Polygon,
    terrain: Terrain | None,
    z_top_off: float,
    z_bottom_off: float | None = None,
    z_bottom: float | None = None,
    max_edge: float = GROUND_CELL,
) -> np.ndarray:
    """Outward wall quads along the rings of `poly` (world coordinates) whose top follows the
    ground, `z_top_off` above it. The bottom is at `z_bottom` (absolute) or `z_bottom_off` above
    the ground. Rings are cut into pieces of at most `max_edge` so the top hugs the relief.
    (t, 3, 3), same winding as `mesh.walls`."""
    if terrain is not None:
        poly = shapely.segmentize(poly, max_edge)
    a, b = edges(poly)
    if len(a) == 0:
        return np.zeros((0, 3, 3))
    top_a = surface_at(terrain, a[:, 0], a[:, 1], max_edge) + z_top_off
    top_b = surface_at(terrain, b[:, 0], b[:, 1], max_edge) + z_top_off
    if z_bottom is not None:
        bot_a = bot_b = np.full(len(a), float(z_bottom))
    else:
        off = z_bottom_off or 0.0
        bot_a = surface_at(terrain, a[:, 0], a[:, 1], max_edge) + off
        bot_b = surface_at(terrain, b[:, 0], b[:, 1], max_edge) + off
    keep = (top_a - bot_a > 1e-3) | (top_b - bot_b > 1e-3)
    a, b, top_a, top_b, bot_a, bot_b = (v[keep] for v in (a, b, top_a, top_b, bot_a, bot_b))
    p00 = np.column_stack([a, bot_a])
    p10 = np.column_stack([b, bot_b])
    p11 = np.column_stack([b, top_b])
    p01 = np.column_stack([a, top_a])
    return np.concatenate([np.stack([p00, p10, p11], axis=1), np.stack([p00, p11, p01], axis=1)])


def max_edge_length(tris: np.ndarray) -> float:
    """Longest triangle edge of `(t, 3, 3)`, in the horizontal plane."""
    if len(tris) == 0:
        return 0.0
    d = tris[:, [1, 2, 0], :2] - tris[:, :, :2]
    return float(np.linalg.norm(d, axis=2).max())
