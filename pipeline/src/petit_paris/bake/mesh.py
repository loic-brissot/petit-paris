"""Mesh building blocks: an accumulator of flat-shaded triangles with vertex colours, polygon
triangulation (earcut), extrusion and roof bands. Coordinates are world metres (x east, y north,
z up); `gltf.py` converts to glTF space."""

from __future__ import annotations

from dataclasses import dataclass, field

import mapbox_earcut as earcut
import numpy as np
import shapely
from shapely.geometry import Polygon


@dataclass
class MeshBuilder:
    """Triangle soup → indexed mesh. Each `add` call contributes vertices with one colour each."""

    pos: list[np.ndarray] = field(default_factory=list)  # (n, 3) f32 world
    nrm: list[np.ndarray] = field(default_factory=list)  # (n, 3) f32
    col: list[np.ndarray] = field(default_factory=list)  # (n, 4) u8, linear rgb + seed
    idx: list[np.ndarray] = field(default_factory=list)  # (m, 3) u32
    count: int = 0
    # Added to every vertex's z from now on: a building baked on a hill sets this to its base.
    dz: float = 0.0

    def add(self, pos: np.ndarray, nrm: np.ndarray, col: np.ndarray, tris: np.ndarray) -> None:
        n = len(pos)
        if n == 0 or len(tris) == 0:
            return
        pos = np.asarray(pos, np.float64)
        if self.dz:
            pos = pos + np.array([0.0, 0.0, self.dz])
        self.pos.append(pos.astype(np.float32))
        self.nrm.append(np.asarray(nrm, np.float32))
        self.col.append(np.asarray(col, np.uint8))
        self.idx.append(np.asarray(tris, np.uint32).reshape(-1, 3) + self.count)
        self.count += n

    def add_flat(self, tris_xyz: np.ndarray, rgba: np.ndarray) -> None:
        """Flat-shaded triangles (t, 3, 3): one normal per face, vertices not shared.
        `rgba` is (4,) or (t, 3, 4)."""
        t = np.asarray(tris_xyz, np.float64).reshape(-1, 3, 3)
        if len(t) == 0:
            return
        n = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
        ln = np.linalg.norm(n, axis=1)
        keep = ln > 1e-9
        t, n, ln = t[keep], n[keep], ln[keep]
        if len(t) == 0:
            return
        n = n / ln[:, None]
        col = np.asarray(rgba, np.uint8)
        col = (
            np.broadcast_to(col, (len(keep), 3, 4))[keep]
            if col.ndim == 3
            else np.broadcast_to(col, (len(t), 3, 4))
        )
        self.add(
            t.reshape(-1, 3),
            np.repeat(n, 3, axis=0),
            col.reshape(-1, 4),
            np.arange(len(t) * 3, dtype=np.uint32),
        )

    @property
    def triangles(self) -> int:
        return sum(len(i) for i in self.idx)

    def arrays(self) -> dict[str, np.ndarray]:
        if not self.pos:
            return {}
        return {
            "position": np.concatenate(self.pos),
            "normal": np.concatenate(self.nrm),
            "color": np.concatenate(self.col),
            "indices": np.concatenate(self.idx).reshape(-1),
        }


def _rings(poly: Polygon) -> list[np.ndarray]:
    """Exterior CCW then interiors CW, without the closing vertex, as (n, 2) float64."""
    poly = shapely.geometry.polygon.orient(poly, 1.0)
    rings = [np.asarray(poly.exterior.coords)[:-1, :2]]
    rings += [np.asarray(r.coords)[:-1, :2] for r in poly.interiors]
    return [r for r in rings if len(r) >= 3]


def triangulate(poly: Polygon) -> tuple[np.ndarray, np.ndarray]:
    """Earcut a polygon with holes → (vertices (n, 2), triangles (m, 3)), CCW in xy."""
    rings = _rings(poly)
    if not rings:
        return np.zeros((0, 2)), np.zeros((0, 3), np.uint32)
    verts = np.concatenate(rings)
    ends = np.cumsum([len(r) for r in rings]).astype(np.uint32)
    tri = earcut.triangulate_float64(verts, ends).reshape(-1, 3)
    # Earcut keeps the input winding only loosely: force CCW (up-facing).
    a, b, c = verts[tri[:, 0]], verts[tri[:, 1]], verts[tri[:, 2]]
    cw = ((b[:, 0] - a[:, 0]) * (c[:, 1] - a[:, 1]) - (b[:, 1] - a[:, 1]) * (c[:, 0] - a[:, 0])) < 0
    tri[cw] = tri[cw][:, ::-1]
    return verts, tri.astype(np.uint32)


def cap(poly: Polygon, z: float) -> np.ndarray:
    """Horizontal up-facing cap → triangles (t, 3, 3)."""
    v, t = triangulate(poly)
    if len(t) == 0:
        return np.zeros((0, 3, 3))
    v3 = np.column_stack([v, np.full(len(v), z)])
    return v3[t]


def edges(poly: Polygon) -> tuple[np.ndarray, np.ndarray]:
    """Ring edges in `walls` order → (a (e, 2), b (e, 2)); exterior CCW, interiors CW, so the
    outward normal is always to the right of a→b."""
    rs = _rings(poly)
    if not rs:
        return np.zeros((0, 2)), np.zeros((0, 2))
    return np.concatenate(rs), np.concatenate([np.roll(r, -1, axis=0) for r in rs])


def walls(poly: Polygon, z0: float | np.ndarray, z1: float) -> tuple[np.ndarray, np.ndarray]:
    """Outward wall quads, one per ring edge → (triangles (t, 3, 3), is_bottom (t, 3)).
    `z0` may be per edge (`edges` order); edges with z0 >= z1 are skipped (hidden party walls)."""
    a, b = edges(poly)
    if len(a) == 0:
        return np.zeros((0, 3, 3)), np.zeros((0, 3), bool)
    za = np.broadcast_to(np.asarray(z0, float), (len(a),))
    keep = za < z1 - 1e-3
    a, b, za = a[keep], b[keep], za[keep]
    n = len(a)
    zb = np.full(n, z1)
    p00 = np.column_stack([a, za])
    p10 = np.column_stack([b, za])
    p11 = np.column_stack([b, zb])
    p01 = np.column_stack([a, zb])
    tris = np.concatenate([np.stack([p00, p10, p11], axis=1), np.stack([p00, p11, p01], axis=1)])
    ground = (za <= 1e-3)[:, None]
    bottom = np.concatenate(
        [
            np.tile([True, True, False], (n, 1)) & ground,
            np.tile([True, False, False], (n, 1)) & ground,
        ]
    )
    return tris, bottom


def band(outer: Polygon, inner: Polygon | None, z_outer: float, z_inner: float) -> np.ndarray:
    """Sloped band between `outer` (at z_outer) and `inner` (inset, at z_inner): triangulate
    outer − inner as a polygon with holes and lift each vertex by which ring it came from. With
    `inner` None (fully collapsed) the band becomes a pyramid-ish cap at the centroid."""
    if inner is None or inner.is_empty:
        # Fan to the centre: cheap hip roof for tiny footprints.
        c = outer.representative_point()
        ring = _rings(outer)[0]
        a = np.column_stack([ring, np.full(len(ring), z_outer)])
        b = np.roll(a, -1, axis=0)
        apex = np.tile([c.x, c.y, z_inner], (len(ring), 1))
        return np.stack([a, b, apex], axis=1)
    hole = Polygon(shapely.geometry.polygon.orient(inner, 1.0).exterior)
    ring_poly = Polygon(
        shapely.geometry.polygon.orient(outer, 1.0).exterior, [hole.exterior.coords[::-1]]
    )
    v, t = triangulate(ring_poly)
    if len(t) == 0:
        return np.zeros((0, 3, 3))
    n_outer = len(_rings(outer)[0])
    z = np.where(np.arange(len(v)) < n_outer, z_outer, z_inner)
    v3 = np.column_stack([v, z])
    return v3[t]


def inset(poly: Polygon, d: float, min_area: float = 2.0) -> Polygon | None:
    """Mitred inward offset; None when the polygon collapses or splits."""
    g = poly.buffer(-d, join_style="mitre", mitre_limit=3.0)
    if g.is_empty or g.geom_type != "Polygon" or g.area < min_area:
        return None
    return Polygon(g.exterior)


__all__ = ["MeshBuilder", "band", "cap", "edges", "inset", "triangulate", "walls"]
