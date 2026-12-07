"""Buildings → `tiles/{tile}/lod0.glb`, `lod1.glb` (M1-PLAN §4, §5.2).

lod0: one mesh per tile, every building extruded from its (lightly simplified) Apur footprint with a
roof by `c_forme_toit`: mansard (steep brisis + flat terrasson, zinc), gable-ish hip (terracotta),
flat (grey, green if végétal). Walls coloured by construction period, vertex AO darkens wall bases.
lod1: footprints merged per city block, simplified, flat extrusion at the block's mean height.

Landmarks (`c_tissu = Édifice remarquable`, BD TOPO churches, curated ones in `landmarks.py`) are
modelled from the OSM `building:part` pieces inside their footprint (roof shapes in `roofs.py`);
with no parts they go to Apur `h_max`, churches with a pitched roof. They are never merged into
LOD1 blocks: every LOD keeps their silhouette."""

from __future__ import annotations

import math
import zlib

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely.geometry import Polygon

from .. import landmarks
from ..geo import CITY_ORIGIN
from .mesh import MeshBuilder, band, cap, edges, inset, walls
from .roofs import make_roof, part_mesh
from .terrain import Terrain, heights_at

# On a terrain a building stands at the lowest ground under its footprint, and its walls go this far
# below it, so the uphill side sinks into the slope instead of leaving a gap.
SINK = 0.5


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
    "slate": srgb("#7d8996"),  # landmark pitched roofs: lead and slate
    "copper": srgb("#9cc2ae"),  # domes: weathered copper
}
# Hero pieces (landmarks.py) → linear rgb. `roof_*` is the pyramid-top version of a prism material.
HERO_MATERIALS = {
    "stone": MONUMENT,
    "stone_light": srgb("#e4e2da"),
    "roof_stone": srgb("#cfcdc4"),
    "glass": srgb("#b9dbe8"),
    "glass_wall": srgb("#cfe0dc"),
    "gold": srgb("#e1bf5c"),
    "white": srgb("#f4f1ea"),  # Sacré-Cœur travertine
    "copper": ROOF_COLOURS["copper"],
    "slate": ROOF_COLOURS["slate"],
    "dark_glass": srgb("#3c4652"),
    "duct_blue": srgb("#2f6fd0"),
    "duct_green": srgb("#3aa05a"),
    "duct_yellow": srgb("#f2c230"),
    "duct_red": srgb("#d8402f"),
    "aluminium": srgb("#c9ccd0"),
    "aluminium_dark": srgb("#8d939a"),
}
LANDMARK_ROOFS = {
    "gabled": "slate",
    "hipped": "slate",
    "pyramidal": "slate",
    "skillion": "slate",
    "dome": "copper",
    "onion": "copper",
    "flat": "flat",
}
AO_BASE = 0.72  # wall-base darkening
MANSARD_PITCH = math.radians(70)
FLOOR = 3.0
LEVEL = 3.2  # m per OSM building:level
MIN_PART_AREA = 3.0  # m², smaller OSM parts are dropped
LOD1_LANDMARK_SIMPLIFY = 1.0
LOD1_MIN_PART_AREA = 25.0


def opt(v):
    """None for a missing value (None, NaN or pandas NA), else `v`."""
    return None if v is None or bool(pd.isna(v)) else v


def period_of(v) -> int | None:
    v = opt(v)
    return None if v is None else int(v)


def wall_colour(period: int | None, tissu: str | None) -> np.ndarray:
    period, tissu = period_of(period), opt(tissu)
    if tissu == "ER":
        return MONUMENT
    if period is None or period not in PERIOD_COLOURS:
        return MODERN if period is not None and 8 <= period < 99 else PERIOD_COLOURS[99]
    return PERIOD_COLOURS[period]


def roof_colour(roof: str, mat: str | None) -> np.ndarray:
    if roof == "flat" and opt(mat) == "V":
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


def base_of(poly: Polygon, terrain: Terrain | None) -> float:
    """World z a footprint stands on: the lowest ground under its vertices (0 on a flat world)."""
    if terrain is None:
        return 0.0
    xy = np.asarray(poly.exterior.coords)
    return float(heights_at(terrain, xy[:, 0], xy[:, 1]).min())


def party_wall_heights(polys: list[Polygon], heights: np.ndarray, empty: float = 0.0
                       ) -> list[np.ndarray]:  # fmt: skip
    """For each polygon, per edge: the height of the neighbour footprint just outside that edge
    (`empty` if none). Paris blocks are continuous rows: the shared walls are hidden up to the lower
    roof, which saves ~40 % of the wall geometry. `heights` may be absolute (on a terrain)."""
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
    base = np.full(len(pts), float(empty))
    pi, gi = tree.query(pts, predicate="within")
    ok = gi != own[pi]
    np.maximum.at(base, pi[ok], heights[gi[ok]])
    return np.split(base, np.cumsum(sizes)[:-1])


def landmark_mask(buildings: gpd.GeoDataFrame) -> np.ndarray:
    """Footprints modelled as landmarks: Édifice remarquable, BD TOPO churches, curated ones."""
    m = (buildings["tissu"] == "ER").to_numpy(bool).copy()
    if "church" in buildings:
        m |= buildings["church"].fillna(False).to_numpy(bool)
    return m | buildings["id"].isin(landmarks.curated_ids(buildings)).to_numpy(bool)


def assign_parts(lm: gpd.GeoDataFrame, parts: gpd.GeoDataFrame | None) -> dict[int, list]:
    """Landmark row index → its OSM parts, by the part's representative point (±1 m)."""
    if parts is None or parts.empty or lm.empty:
        return {}
    pts = gpd.GeoDataFrame(geometry=parts.geometry.representative_point().values, index=parts.index)
    zone = gpd.GeoDataFrame(geometry=lm.geometry.buffer(1.0).values, index=lm.index)
    hit = gpd.sjoin(pts, zone, predicate="within", how="inner")
    hit = hit[~hit.index.duplicated()]
    out: dict[int, list] = {}
    for part_idx, lm_idx in hit["index_right"].items():
        out.setdefault(lm_idx, []).append(parts.loc[part_idx])
    return out


Assigned = dict  # landmark row index → list of OSM part rows


def resolve_parts(
    buildings: gpd.GeoDataFrame, parts: gpd.GeoDataFrame | Assigned | None
) -> Assigned:
    """`parts` may already be assigned (`assign_parts` over every landmark, as the tile bake does so
    a part never lands in two tiles' landmarks) or a raw parts layer, assigned here."""
    if isinstance(parts, dict):
        return parts
    return assign_parts(buildings[landmark_mask(buildings)], parts)


def claimed_union(assigned: Assigned):
    """Everything a landmark's parts cover (world coordinates): what a footprint's own extrusion
    must not repeat."""
    geoms = [_local(p.geometry).buffer(0.05) for ps in assigned.values() for p in ps]
    return shapely.union_all(geoms) if geoms else Polygon()


def _num(v) -> float | None:
    return None if v is None or v != v else float(v)


def landmark_parts(
    parts: list,
    total_fallback: float,
    focus: tuple[float, float],
    simplify: float = 0.25,
    min_area: float = MIN_PART_AREA,
) -> list[dict]:
    """OSM parts → dicts (poly, z0, eave, roof) in world coordinates. A part with no `height`
    takes `levels × 3.2 m` of wall plus its roof, else `total_fallback` as its total."""
    out = []
    for p in parts:
        g = _local(p.geometry).simplify(simplify, preserve_topology=True)
        for poly in getattr(g, "geoms", [g]):
            if poly.geom_type != "Polygon" or poly.is_empty or poly.area < min_area:
                continue
            z0 = _num(p.min_height)
            if z0 is None:
                ml = _num(p.min_level)
                z0 = ml * LEVEL if ml else 0.0
            h = _num(p.height)
            rise = _num(p.roof_height)
            direction = _num(p.roof_direction) if _is_number(p.roof_direction) else None
            if h is None:
                lv = _num(p.levels)
                if lv:
                    wall = lv * LEVEL
                    roof, _ = make_roof(poly, p.roof_shape, rise, z0, wall + 30, direction)
                    h = wall + roof.rise
                else:
                    h = total_fallback
            if h < z0 + 0.5:
                continue
            roof, eave = make_roof(poly, p.roof_shape, rise, z0, h, direction)
            out.append({"poly": poly, "z0": z0, "eave": eave, "roof": roof, "focus": focus})
    return out


def _is_number(v) -> bool:
    try:
        float(v)
        return v == v
    except (TypeError, ValueError):
        return False


def add_landmark(mb: MeshBuilder, poly: Polygon, row, parts: list[dict], claimed,
                 wall_base: float | np.ndarray, seed_byte: int,
                 hero: landmarks.Hero | None = None) -> None:  # fmt: skip
    """One landmark: a curated hero model, else its parts with their roofs plus the footprint's
    uncovered remainder as a plain extrusion; with no parts, the footprint to `h_max` (churches:
    with a pitched roof)."""
    wall = MONUMENT
    if hero is not None:
        for tris, material in hero.build(poly):
            mb.add_flat(tris, rgba(HERO_MATERIALS[material], seed_byte, np.ones(tris.shape[:2])))
        return
    church = bool(getattr(row, "church", False))
    h_max = _num(getattr(row, "h_max", None))
    h_med = float(row.height)
    if not parts and not poly.intersects(claimed):
        h = max(h_med, h_max) if h_max else h_med
        shape = "gabled" if church else None
        roof, eave = make_roof(poly, shape, None, 0.0, h)
        if roof.shape == "flat":
            add_building(mb, poly, h, row.roof, wall, roof_colour(row.roof, row.roof_mat),
                         seed_byte, wall_base)  # fmt: skip
        else:
            _add_part(mb, poly, 0.0, eave, roof, wall, seed_byte, wall_base)
        return
    for d in parts:
        _add_part(mb, d["poly"], d["z0"], d["eave"], d["roof"], wall, seed_byte, 0.0, d["focus"])
    covered = shapely.union_all([claimed, *(d["poly"].buffer(0.05) for d in parts)])
    rest = poly.difference(covered).buffer(-0.4).buffer(0.4, join_style="mitre")
    for g in getattr(rest, "geoms", [rest]):
        if g.geom_type != "Polygon" or g.area < 8.0:
            continue
        add_building(mb, g, h_med, row.roof, wall, roof_colour(row.roof, row.roof_mat), seed_byte)


def add_point_heroes(mb: MeshBuilder, heroes: list[landmarks.Hero],
                     terrain: Terrain | None = None) -> MeshBuilder:  # fmt: skip
    """Point heroes (`landmarks.POINT_HEROES`): at their own point, replacing no footprint. On a
    terrain a hero stands at the lowest ground within 20 m of its point."""
    for h in heroes:
        sb = zlib.crc32(h.key.encode()) % 256
        x, y = h.l93()
        x, y = x - CITY_ORIGIN[0], y - CITY_ORIGIN[1]
        ring_x, ring_y = [x, x + 20, x - 20, x, x], [y, y, y, y + 20, y - 20]
        mb.dz = float(heights_at(terrain, ring_x, ring_y).min()) - (SINK if terrain else 0.0)
        for tris, material in h.point_pieces():
            mb.add_flat(tris, rgba(HERO_MATERIALS[material], sb, np.ones(tris.shape[:2])))
        mb.dz = 0.0
    return mb


def _add_part(mb, poly, z0, eave, roof, wall_rgb, seed_byte, wall_base, focus=None) -> None:
    w, bottom, r = part_mesh(poly, z0, eave, roof, wall_base, focus)
    mb.add_flat(w, rgba(wall_rgb, seed_byte, np.where(bottom, AO_BASE, 1.0)))
    if len(r):
        rgb = ROOF_COLOURS[LANDMARK_ROOFS[roof.shape]]
        mb.add_flat(r, rgba(rgb, seed_byte, np.ones(r.shape[:2])))


def lod0(buildings: gpd.GeoDataFrame, simplify: float = 0.35,
         parts: gpd.GeoDataFrame | Assigned | None = None,
         landmarks_mb: MeshBuilder | None = None,
         terrain: Terrain | None = None) -> MeshBuilder:  # fmt: skip
    """Full-detail buildings. Landmarks go to `landmarks_mb` if given (the `landmarks` group),
    else into the returned mesh. With a `terrain` each building stands at its footprint's lowest
    ground, walls going `SINK` below."""
    rows, polys = [], []
    for b in buildings.itertuples():
        poly = _local(b.geometry).simplify(simplify, preserve_topology=True)
        if poly.is_empty or poly.geom_type != "Polygon" or poly.area < 4.0:
            continue
        rows.append(b)
        polys.append(poly)
    lm_all = pd.Series(landmark_mask(buildings), index=buildings.index)
    is_lm = lm_all.loc[[b.Index for b in rows]].to_numpy()
    lm_parts = resolve_parts(buildings, parts)
    claimed = claimed_union(lm_parts)
    heroes = landmarks.match(buildings)
    # A landmark's roofline is uneven: it never hides the walls of its neighbours.
    # On a terrain, roof heights are absolute so a neighbour's roof is compared with the right wall.
    floor = np.array([base_of(p, terrain) for p in polys])
    none = -np.inf if terrain else 0.0
    tops = np.array([none if m else z + float(b.height)
                     for b, m, z in zip(rows, is_lm, floor, strict=True)])  # fmt: skip
    bases = party_wall_heights(polys, tops, empty=none)
    sink = SINK if terrain else 0.0
    mb = MeshBuilder()
    lmb = landmarks_mb if landmarks_mb is not None else mb
    for b, poly, party, z, m in zip(rows, polys, bases, floor, is_lm, strict=True):
        if m:
            focus = (poly.centroid.x, poly.centroid.y)
            ps = landmark_parts(lm_parts.get(b.Index, []), float(b.height), focus)
            lmb.dz = z - sink
            add_landmark(lmb, poly, b, ps, claimed, np.maximum(party - lmb.dz, 0.0),
                         seed(b.id), heroes.get(int(b.id)))  # fmt: skip
            lmb.dz = 0.0
            continue
        period = period_of(b.period)
        mb.dz = z
        add_building(
            mb,
            poly,
            float(b.height),
            b.roof,
            wall_colour(period, b.tissu),
            roof_colour(b.roof, b.roof_mat),
            seed(b.id),
            np.maximum(party - z, -sink),
        )
        mb.dz = 0.0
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


def lod1(buildings: gpd.GeoDataFrame, simplify: float = 2.0,
         parts: gpd.GeoDataFrame | Assigned | None = None,
         landmarks_mb: MeshBuilder | None = None,
         terrain: Terrain | None = None) -> MeshBuilder:  # fmt: skip
    """Blocks; landmarks as `lod0` places them."""
    mb = MeshBuilder()
    lm_mask = landmark_mask(buildings)
    for blk in blocks(buildings[~lm_mask]):
        g = _local(blk["geometry"]).simplify(simplify, preserve_topology=True)
        for poly in getattr(g, "geoms", [g]):
            if poly.geom_type != "Polygon" or poly.area < 8.0:
                continue
            # Drop small courtyards: invisible from far away, costly in triangles.
            poly = Polygon(poly.exterior, [r for r in poly.interiors if Polygon(r).area > 150])
            w = wall_colour(blk["period"], blk["tissu"])
            r = roof_colour(blk["roof"], blk["roof_mat"])
            add_block(mb, poly, blk["height"], w, r, seed(blk["id"]), terrain)
    # Landmarks keep their own silhouette: coarser outline, small parts dropped.
    landmark_mesh(buildings, parts, mb=landmarks_mb if landmarks_mb is not None else mb,
                  terrain=terrain)  # fmt: skip
    return mb


def add_block(mb: MeshBuilder, poly: Polygon, height: float, wall_rgb, roof_rgb, seed_byte: int,
              terrain: Terrain | None) -> None:  # fmt: skip
    """A merged block (LOD1, LOD2): flat roof, standing on the lowest ground under its outline."""
    z = base_of(poly, terrain)
    mb.dz = z
    add_building(mb, poly, height, "flat", wall_rgb, roof_rgb, seed_byte,
                 -SINK if terrain else 0.0)  # fmt: skip
    mb.dz = 0.0


def landmark_mesh(
    buildings: gpd.GeoDataFrame,
    parts: gpd.GeoDataFrame | Assigned | None = None,
    simplify: float = LOD1_LANDMARK_SIMPLIFY,
    min_part_area: float = LOD1_MIN_PART_AREA,
    mb: MeshBuilder | None = None,
    terrain: Terrain | None = None,
) -> MeshBuilder:
    """The landmarks among `buildings` at LOD1 detail (coarser outline, small parts dropped), as
    LOD1 and LOD2 draw them: never merged into blocks."""
    mb = mb if mb is not None else MeshBuilder()
    lm = buildings[landmark_mask(buildings)]
    if lm.empty:
        return mb
    lm_parts = resolve_parts(buildings, parts)
    claimed = claimed_union(lm_parts)
    heroes = landmarks.match(buildings)
    for b in lm.itertuples():
        poly = _local(b.geometry).simplify(simplify, preserve_topology=True)
        if poly.is_empty or poly.geom_type != "Polygon" or poly.area < 8.0:
            continue
        focus = (poly.centroid.x, poly.centroid.y)
        ps = landmark_parts(lm_parts.get(b.Index, []), float(b.height), focus, simplify,
                            min_part_area)  # fmt: skip
        mb.dz = base_of(poly, terrain) - (SINK if terrain else 0.0)
        add_landmark(mb, poly, b, ps, claimed, 0.0, seed(b.id), heroes.get(int(b.id)))
        mb.dz = 0.0
    return mb
