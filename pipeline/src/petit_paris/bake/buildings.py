"""Buildings → `tiles/{tile}/lod0.glb`, `lod1.glb` (M1-PLAN §4, §5.2).

lod0: one mesh per tile, every building extruded from its (lightly simplified) Apur footprint with a
roof by `c_forme_toit`: mansard (steep brisis + flat terrasson, zinc), gable-ish hip (terracotta),
flat (grey, green if végétal). Walls coloured by construction period, vertex AO darkens wall bases.
lod1: footprints merged per city block, simplified, flat extrusion at the block's mean height."""

from __future__ import annotations

import math
import zlib

import geopandas as gpd
import numpy as np
import shapely
from shapely.geometry import Polygon

from ..geo import CITY_ORIGIN
from .mesh import MeshBuilder, band, cap, edges, inset, walls


def srgb(hex_: str) -> np.ndarray:
    """'#rrggbb' → linear RGB floats."""
    c = np.array([int(hex_[i : i + 2], 16) / 255 for i in (1, 3, 5)])
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


# Wall colour by Apur `c_perconst` (M1-PLAN §4). 99 = undated → Haussmann cream (most of the slice).
PERIOD_COLOURS = {
    1: srgb("#e6c28c"),  # before 1800: warm ochre
    2: srgb("#ead8b0"),  # 1801–1850: sand
    3: srgb("#f2e7cf"),  # 1851–1914: cream / limestone
    5: srgb("#e4b0a2"),  # 1915–1939: brick rose
    6: srgb("#c7d2de"),  # 1940–1967: pale grey-blue
    7: srgb("#c7d2de"),  # 1968–1975
    99: srgb("#f2e7cf"),
}
MODERN = srgb("#d8ecdf")  # 1976 and later: mint / white
MONUMENT = srgb("#d8d8d2")  # Edifice remarquable: cooler stone
ROOF_COLOURS = {
    "mansard": srgb("#8c9bab"),  # zinc
    "gable": srgb("#c9785b"),  # terracotta
    "flat": srgb("#d9d6cf"),
    "green": srgb("#a8c798"),
}
AO_BASE = 0.72  # wall-base darkening
MANSARD_PITCH = math.radians(70)
FLOOR = 3.0


def wall_colour(period: int | None, tissu: str | None) -> np.ndarray:
    if tissu == "ER":
        return MONUMENT
    if period is None or period not in PERIOD_COLOURS:
        return MODERN if period is not None and 8 <= period < 99 else PERIOD_COLOURS[99]
    return PERIOD_COLOURS[period]


def roof_colour(roof: str, mat: str | None) -> np.ndarray:
    if roof == "flat" and mat == "V":
        return ROOF_COLOURS["green"]
    return ROOF_COLOURS[roof]


def seed(building_id: int) -> int:
    """Per-building seed byte (COLOR_0.a): crc32 of the id, mod 256."""
    return zlib.crc32(str(int(building_id)).encode()) % 256


def rgba(rgb: np.ndarray, seed_byte: int, shade: float | np.ndarray = 1.0) -> np.ndarray:
    """Linear rgb × shade → u8 RGBA with the seed in alpha. `shade` may be an array (…,)."""
    shade = np.asarray(shade, float)
    c = np.clip(np.round(rgb * shade[..., None] * 255), 0, 255)
    a = np.full((*c.shape[:-1], 1), seed_byte)
    return np.concatenate([c, a], axis=-1).astype(np.uint8)


def _local(poly: Polygon) -> Polygon:
    return shapely.affinity.translate(poly, -CITY_ORIGIN[0], -CITY_ORIGIN[1])


def _short_side(poly: Polygon) -> float:
    r = poly.minimum_rotated_rectangle
    c = np.asarray(r.exterior.coords)
    sides = np.linalg.norm(np.diff(c[:3], axis=0), axis=1)
    return float(sides.min()) if len(sides) else 0.0


def add_building(
    mb: MeshBuilder,
    poly: Polygon,
    height: float,
    roof: str,
    wall_rgb: np.ndarray,
    roof_rgb: np.ndarray,
    seed_byte: int,
    wall_base: float | np.ndarray = 0.0,
) -> None:
    """Walls + roof of one footprint (world coordinates). `wall_base` (per edge, `edges` order)
    is the height up to which a wall is hidden by a neighbour."""
    has_holes = len(poly.interiors) > 0
    top = height
    roof_tris: list[np.ndarray] = []
    if roof == "mansard" and not has_holes and height >= 2 * FLOOR:
        eave = top - FLOOR
        inner = inset(poly, FLOOR / math.tan(MANSARD_PITCH))
        if inner is not None:
            roof_tris = [band(poly, inner, eave, top), cap(inner, top)]
            top = eave
    elif roof == "gable" and not has_holes and height >= FLOOR + 1:
        w = _short_side(poly)
        rise = min(FLOOR, 0.35 * w)
        eave = top - rise
        inner = inset(poly, 0.45 * w, min_area=0.5)
        roof_tris = [band(poly, inner, eave, top)] + ([cap(inner, top)] if inner else [])
        top = eave
    if not roof_tris:
        roof_tris = [cap(poly, top)]

    w_tris, bottom = walls(poly, wall_base, top)
    shade = np.where(bottom, AO_BASE, 1.0)
    mb.add_flat(w_tris, rgba(wall_rgb, seed_byte, shade))
    rt = (
        np.concatenate([t for t in roof_tris if len(t)]) if any(len(t) for t in roof_tris) else None
    )
    if rt is not None:
        mb.add_flat(rt, rgba(roof_rgb, seed_byte, np.ones(rt.shape[:2])))


PARTY_PROBE = 0.5  # m outward from a wall's midpoint to find the neighbour it is built against


def party_wall_heights(polys: list[Polygon], heights: np.ndarray) -> list[np.ndarray]:
    """For each polygon, per edge: the height of the neighbour footprint just outside that edge
    (0 if none). Paris blocks are continuous rows: the shared walls are hidden up to the lower
    roof, which saves ~40 % of the wall geometry."""
    tree = shapely.STRtree(polys)
    probes, owner, sizes = [], [], []
    for k, p in enumerate(polys):
        a, b = edges(p)
        d = b - a
        ln = np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-9)
        out = np.column_stack([d[:, 1], -d[:, 0]]) / ln  # right of a→b = outward
        probes.append((a + b) / 2 + out * PARTY_PROBE)
        owner.append(np.full(len(a), k))
        sizes.append(len(a))
    if not probes:
        return []
    pts = shapely.points(np.concatenate(probes))
    own = np.concatenate(owner)
    base = np.zeros(len(pts))
    pi, gi = tree.query(pts, predicate="within")
    ok = gi != own[pi]
    np.maximum.at(base, pi[ok], heights[gi[ok]])
    return np.split(base, np.cumsum(sizes)[:-1])


def lod0(buildings: gpd.GeoDataFrame, simplify: float = 0.35) -> MeshBuilder:
    rows, polys = [], []
    for b in buildings.itertuples():
        poly = _local(b.geometry).simplify(simplify, preserve_topology=True)
        if poly.is_empty or poly.geom_type != "Polygon" or poly.area < 4.0:
            continue
        rows.append(b)
        polys.append(poly)
    heights = np.array([float(b.height) for b in rows])
    bases = party_wall_heights(polys, heights)
    mb = MeshBuilder()
    for b, poly, base in zip(rows, polys, bases, strict=True):
        period = None if b.period is None or b.period != b.period else int(b.period)
        add_building(
            mb,
            poly,
            float(b.height),
            b.roof,
            wall_colour(period, b.tissu),
            roof_colour(b.roof, b.roof_mat),
            seed(b.id),
            base,
        )
    return mb


def blocks(buildings: gpd.GeoDataFrame, gap: float = 0.6) -> list[dict]:
    """Group touching footprints into blocks: union of slightly grown footprints."""
    geoms = buildings.geometry.values
    grown = shapely.buffer(geoms, gap / 2, join_style="mitre")
    merged = shapely.unary_union(grown)
    parts = list(getattr(merged, "geoms", [merged]))
    tree = shapely.STRtree(geoms)
    out = []
    for part in parts:
        if part.geom_type != "Polygon":
            continue
        members = tree.query(part, predicate="intersects")
        if len(members) == 0:
            continue
        m = buildings.iloc[members]
        area = m.geometry.area.values
        h = float(np.average(m["height"].values, weights=area))
        dominant = m.iloc[int(np.argmax(area))]
        out.append(
            {
                "geometry": part.buffer(-gap / 2, join_style="mitre"),
                "height": h,
                "period": dominant["period"],
                "tissu": dominant["tissu"],
                "roof": dominant["roof"],
                "roof_mat": dominant["roof_mat"],
                "id": int(m["id"].min()),
            }
        )
    return out


def lod1(buildings: gpd.GeoDataFrame, simplify: float = 2.0) -> MeshBuilder:
    mb = MeshBuilder()
    for blk in blocks(buildings):
        g = _local(blk["geometry"]).simplify(simplify, preserve_topology=True)
        for poly in getattr(g, "geoms", [g]):
            if poly.geom_type != "Polygon" or poly.area < 8.0:
                continue
            # Drop small courtyards: invisible from far away, costly in triangles.
            poly = Polygon(poly.exterior, [r for r in poly.interiors if Polygon(r).area > 150])
            period = blk["period"]
            period = None if period is None or period != period else int(period)
            w = wall_colour(period, blk["tissu"])
            r = roof_colour(blk["roof"], blk["roof_mat"])
            add_building(mb, poly, blk["height"], "flat", w, r, seed(blk["id"]))
    return mb
