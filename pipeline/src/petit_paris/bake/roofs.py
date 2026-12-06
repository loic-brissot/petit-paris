"""Landmark parts: one OSM `building:part` (or one footprint) → wall and roof triangles.

`part_mesh` extrudes a polygon from `z0` to `height` and caps it with a roof: flat, gabled,
hipped, pyramidal (also cone), dome, onion or skillion. `height` is the total height to the roof
top, like OSM's `height`; the walls stop at the eave `height - rise`. World metres, z up."""

from __future__ import annotations

import math
from dataclasses import dataclass
from itertools import pairwise

import numpy as np
from shapely.geometry import LineString, Polygon
from shapely.ops import split

from .mesh import _rings, band, cap, edges, inset, triangulate, walls

# OSM `roof:shape` → the family drawn here.
SHAPES = {
    "flat": "flat",
    "gabled": "gabled",
    "gambrel": "gabled",
    "saltbox": "gabled",
    "cross_gabled": "gabled",
    "apse_gabled": "gabled",
    "round": "gabled",
    "hipped": "hipped",
    "half-hipped": "hipped",
    "side_hipped": "hipped",
    "round_hipped": "hipped",
    "mansard": "hipped",
    "pyramidal": "pyramidal",
    "round_pyramidal": "pyramidal",
    "cone": "pyramidal",
    "dome": "dome",
    "onion": "onion",
    "skillion": "skillion",
}
# Default rise, as a fraction of the footprint's short side, when OSM has no `roof:height`.
DEFAULT_RISE = {
    "gabled": 0.35,
    "hipped": 0.3,
    "pyramidal": 0.8,
    "dome": 0.5,
    "onion": 0.9,
    "skillion": 0.15,
}
# Dome and onion profiles: (ring scale, fraction of the rise), from the eave to the apex.
PROFILES = {
    "dome": [(1.0, 0.0), (0.92, 0.38), (0.71, 0.71), (0.38, 0.92), (0.0, 1.0)],
    "onion": [(1.0, 0.0), (1.18, 0.22), (1.02, 0.5), (0.55, 0.78), (0.14, 0.94), (0.0, 1.0)],
}
MIN_WALL = 0.5  # m of wall kept below the roof, whatever the rise


@dataclass(frozen=True)
class RoofSpec:
    shape: str  # one of SHAPES' values
    rise: float  # m
    direction: float | None = None  # skillion: compass bearing the roof descends toward, degrees


def roof_family(shape: str | None) -> str:
    return SHAPES.get(shape.strip().lower(), "flat") if isinstance(shape, str) else "flat"


def short_side(poly: Polygon) -> float:
    return float(_rect(poly)[2][1])


def _rect(poly: Polygon) -> tuple[np.ndarray, np.ndarray, tuple[float, float]]:
    """Min rotated rectangle → (centre, unit long axis, (long, short) lengths)."""
    c = np.asarray(poly.minimum_rotated_rectangle.exterior.coords)[:4]
    e0, e1 = c[1] - c[0], c[2] - c[1]
    l0, l1 = float(np.linalg.norm(e0)), float(np.linalg.norm(e1))
    u = e0 / l0 if l0 >= l1 else e1 / l1
    return c.mean(axis=0), u, (max(l0, l1), min(l0, l1))


def make_roof(poly: Polygon, shape: str | None, rise: float | None, z0: float, total: float,
              direction: float | None = None) -> tuple[RoofSpec, float]:  # fmt: skip
    """Pick the roof family and rise, and the eave height the walls stop at."""
    fam = roof_family(shape)
    if fam == "flat":
        return RoofSpec("flat", 0.0), total
    if rise is None or rise <= 0:  # no `roof:height`: a typical pitch, never most of the wall
        rise = min(DEFAULT_RISE[fam] * short_side(poly), 0.7 * (total - z0))
    rise = min(rise, total - z0)
    if rise < 0.3:
        return RoofSpec("flat", 0.0), total
    return RoofSpec(fam, rise, direction), total - rise


def _centre(poly: Polygon) -> tuple[float, float]:
    c = poly.centroid
    if not poly.contains(c):
        c = poly.representative_point()
    return c.x, c.y


def _lift(poly: Polygon, zfunc) -> np.ndarray:
    v, t = triangulate(poly)
    if len(t) == 0:
        return np.zeros((0, 3, 3))
    return np.column_stack([v, zfunc(v)])[t]


def _gabled(poly: Polygon, eave: float, rise: float):
    c, u, (_, w) = _rect(poly)
    n = np.array([-u[1], u[0]])
    hw = max(w / 2, 1e-6)

    def z(v: np.ndarray) -> np.ndarray:
        return eave + rise * np.clip(1 - np.abs((v - c) @ n) / hw, 0, 1)

    reach = 2 * poly.length
    ridge = LineString([c - u * reach, c + u * reach])
    pieces = [g for g in split(poly, ridge).geoms if g.geom_type == "Polygon"]
    roof = [_lift(p, z) for p in pieces]
    return np.concatenate(roof) if roof else np.zeros((0, 3, 3)), z, (c, n)


def _wall_strips(poly: Polygon, z0: float, z, ridge: tuple[np.ndarray, np.ndarray] | None):
    """Walls whose top follows the roof surface `z(points)`. With `ridge` (centre, normal) an edge
    that crosses the ridge line gets a gable peak."""
    a, b = edges(poly)
    if len(a) == 0:
        return np.zeros((0, 3, 3))
    za, zb = z(a), z(b)
    tris = []
    if ridge is not None:
        c, n = ridge
        da, db = (a - c) @ n, (b - c) @ n
        cross = da * db < 0
    else:
        cross = np.zeros(len(a), bool)
    for i in range(len(a)):
        p0, p1 = np.append(a[i], z0), np.append(b[i], z0)
        t1, t0 = np.append(b[i], zb[i]), np.append(a[i], za[i])
        if cross[i]:
            f = da[i] / (da[i] - db[i])
            m = a[i] + f * (b[i] - a[i])
            tm = np.append(m, z(m[None])[0])
            tris += [(p0, p1, t1), (p0, t1, tm), (p0, tm, t0)]
        else:
            tris += [(p0, p1, t1), (p0, t1, t0)]
    return np.array(tris)


def _skillion(poly: Polygon, eave: float, rise: float, direction: float | None,
              focus: tuple[float, float] | None):  # fmt: skip
    c, u, (_, w) = _rect(poly)
    n = np.array([-u[1], u[0]])
    if direction is not None:
        rad = math.radians(direction)  # compass bearing of the downslope → up-slope is opposite
        up = -np.array([math.sin(rad), math.cos(rad)])
        n = n if n @ up >= 0 else -n
    elif focus is not None and (np.asarray(focus) - c) @ n < 0:
        n = -n
    half = max(w / 2, 1e-6)

    def z(v: np.ndarray) -> np.ndarray:
        return eave + rise * np.clip(((v - c) @ n) / (2 * half) + 0.5, 0, 1)

    return _lift(poly, z), z


def _fan(poly: Polygon, apex_z: float, eave: float) -> np.ndarray:
    ring = _rings(poly)[0]
    cx, cy = _centre(poly)
    a = np.column_stack([ring, np.full(len(ring), eave)])
    b = np.roll(a, -1, axis=0)
    apex = np.tile([cx, cy, apex_z], (len(ring), 1))
    return np.stack([a, b, apex], axis=1)


def _revolve(poly: Polygon, eave: float, rise: float, profile) -> np.ndarray:
    """Dome-like roof: rings of the footprint scaled about its centre, one per profile step."""
    ring = _rings(poly)[0]
    cx, cy = _centre(poly)
    c = np.array([cx, cy])
    rings = [np.column_stack([c + (ring - c) * s, np.full(len(ring), eave + rise * f)])
             for s, f in profile]  # fmt: skip
    tris = []
    for lo, hi in pairwise(rings):
        lo2, hi2 = np.roll(lo, -1, axis=0), np.roll(hi, -1, axis=0)
        tris += [np.stack([lo, lo2, hi2], axis=1), np.stack([lo, hi2, hi], axis=1)]
    return np.concatenate(tris)


def part_mesh(
    poly: Polygon,
    z0: float,
    eave: float,
    roof: RoofSpec,
    wall_base: float | np.ndarray = 0.0,
    focus: tuple[float, float] | None = None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """→ (wall triangles, bottom flags, roof triangles). `eave` is the wall top (the roof's base);
    `wall_base` (per edge or scalar) hides party walls, and defaults to `z0`."""
    base = np.maximum(wall_base, z0)
    shape = roof.shape
    if shape == "gabled" and not poly.interiors:
        r, z, ridge = _gabled(poly, eave, roof.rise)
        w = _wall_strips(poly, float(np.max(base)), z, ridge)
        return w, np.zeros((len(w), 3), bool), r
    if shape == "skillion" and not poly.interiors:
        r, z = _skillion(poly, eave, roof.rise, roof.direction, focus)
        w = _wall_strips(poly, float(np.max(base)), z, None)
        return w, np.zeros((len(w), 3), bool), r
    w, bottom = walls(poly, base, eave)
    top = eave + roof.rise
    if shape == "pyramidal":
        r = _fan(poly, top, eave)
    elif shape in PROFILES:
        r = _revolve(poly, eave, roof.rise, PROFILES[shape])
    elif shape in ("hipped", "gabled", "skillion"):  # hole-bearing footprints: a hip roof
        inner = inset(poly, 0.45 * short_side(poly), min_area=0.5)
        r = np.concatenate(
            [band(poly, inner, eave, top)] + ([cap(inner, top)] if inner is not None else [])
        )
    else:
        r = cap(poly, eave)
    return w, bottom, r
