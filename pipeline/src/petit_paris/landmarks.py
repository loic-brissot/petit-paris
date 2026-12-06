"""Hero landmarks (M1.1 §1.6, tier 2): the shapes OSM `building:part` can't carry.

OSM parts already give Notre-Dame (towers, 96 m spire, aisles), Saint-Eustache and the Bourse de
Commerce dome. Left over: the Tour Saint-Jacques (no parts, and Apur files it as an IGH slab), the
Louvre pyramid and the Canopée des Halles (one flat box each). Each is a small low-poly model
written as code (our own work, MIT) from the `bake/roofs.py` primitives, fitted to the Apur
footprint found at its `lonlat`, so there is no binary asset to ship and the client needs no
loader: the pieces are baked into the tile's lod0/lod1 like any other building.

A hero returns pieces `(triangles (t, 3, 3), material)`; `bake/buildings.py` maps materials to
colours."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import geopandas as gpd
import numpy as np
import shapely
from shapely.geometry import Point, Polygon, box

from .bake.mesh import band, cap, inset, walls
from .bake.roofs import RoofSpec, part_mesh
from .bake.roofs import _rect as _rect_axes
from .geo import CITY_ORIGIN, tile_of, wgs84_to_l93

Piece = tuple[np.ndarray, str]


def _rect(poly: Polygon) -> Polygon:
    return poly.minimum_rotated_rectangle


def _prism(poly: Polygon, z0: float, z1: float, material: str, roof=None) -> list[Piece]:
    """Walls z0→z1 plus a flat cap (or the `roof` spec, a pyramid, standing on z1)."""
    w, _ = walls(poly, z0, z1)
    pieces: list[Piece] = [(w, material)]
    if roof is None:
        pieces.append((cap(poly, z1), material))
    else:
        _, _, r = part_mesh(poly, z1, z1, roof)
        pieces.append((r, roof_material(material)))
    return pieces


def roof_material(material: str) -> str:
    return "roof_" + material


def _square(c: tuple[float, float], side: float) -> Polygon:
    return box(c[0] - side / 2, c[1] - side / 2, c[0] + side / 2, c[1] + side / 2)


def saint_jacques(poly: Polygon) -> list[Piece]:
    """Tour Saint-Jacques: 52 m flamboyant tower, a statue of Saint James on top (54 m). A shaft,
    a slightly slimmer belfry stage, a crown with four corner pinnacles and the statue's plinth."""
    r = _rect(poly)
    belfry = inset(r, 0.5) or r
    out = _prism(r, 0.0, 38.0, "stone")
    out += _prism(belfry, 38.0, 47.0, "stone_light")
    out += _prism(r, 47.0, 50.0, "stone")
    top = r.buffer(-1.0, join_style="mitre")
    pin = RoofSpec("pyramidal", 2.0)
    for x, y in list(top.exterior.coords)[:4]:
        out += _prism(_square((x, y), 1.6), 50.0, 51.0, "stone", pin)
    c = r.centroid
    out += _prism(_square((c.x, c.y), 2.4), 50.0, 51.0, "stone")
    out += _prism(_square((c.x, c.y), 1.2), 51.0, 51.0, "stone", RoofSpec("pyramidal", 3.0))
    return out


def louvre_pyramid(poly: Polygon) -> list[Piece]:
    """Pei's glass pyramid, 21.6 m on a 35 m square base."""
    r = _rect(poly)
    _, _, tris = part_mesh(r, 0.0, 0.0, RoofSpec("pyramidal", 21.6))
    return [(tris, "glass")]


def canopee(poly: Polygon) -> list[Piece]:
    """Canopée des Halles: a low glazed band under a golden shell rising to 14.5 m."""
    eave, top = 9.0, 14.5
    out = [(walls(poly, 0.0, eave)[0], "glass_wall")]
    core = poly.buffer(-14.0, join_style="mitre", mitre_limit=3.0)
    if core.geom_type == "MultiPolygon":  # a narrow waist splits the leaf: keep the bigger lobe
        core = max(core.geoms, key=lambda g: g.area)
    core = Polygon(core.exterior) if core.geom_type == "Polygon" and core.area > 20 else None
    out.append((band(poly, core, eave, top), "gold"))
    if core is not None:
        out.append((cap(core, top), "gold"))
    return out


def _ring(poly: Polygon) -> np.ndarray:
    r = shapely.geometry.polygon.orient(poly, 1.0)
    return np.asarray(r.exterior.coords)[:-1]


def frustum(bottom: Polygon, top: Polygon, z0: float, z1: float) -> np.ndarray:
    """Side walls between two rings with the same vertex count (CCW), outward."""
    a, b = _ring(bottom), _ring(top)
    assert len(a) == len(b)
    lo = np.column_stack([a, np.full(len(a), z0)])
    hi = np.column_stack([b, np.full(len(b), z1)])
    lo2, hi2 = np.roll(lo, -1, axis=0), np.roll(hi, -1, axis=0)
    return np.concatenate([np.stack([lo, lo2, hi2], axis=1), np.stack([lo, hi2, hi], axis=1)])


def _frame(c, u):
    """Local frame: centre c (2,), unit axis u (2,), normal n."""
    c, u = np.asarray(c, float), np.asarray(u, float)
    return c, u, np.array([-u[1], u[0]])


def _rect_at(c, u, n, along: float, across: float, length: float, w: float) -> Polygon:
    """Rectangle `length` (along u) × `w` (along n), centred at c + along·u + across·n."""
    m = c + along * u + across * n
    hu, hn = u * length / 2, n * w / 2
    return Polygon([m - hu - hn, m + hu - hn, m + hu + hn, m - hu + hn])


def _square_ring(c, u, n, side: float) -> Polygon:
    return _rect_at(c, u, n, 0, 0, side, side)


def _slab(poly: Polygon, z0: float, z1: float, material: str) -> list[Piece]:
    w, _ = walls(poly, z0, z1)
    return [(w, material), (cap(poly, z1), material)]


def _circle(c, r: float, k: int = 16) -> Polygon:
    return Point(*c).buffer(r, quad_segs=max(1, k // 4))


def _dome(c, r: float, z0: float, rise: float, material: str, shape: str = "dome") -> list[Piece]:
    _, _, roof = part_mesh(_circle(c, r), z0, z0, RoofSpec(shape, rise))
    return [(roof, material)]


def _drum(c, r: float, z0: float, z1: float, material: str) -> list[Piece]:
    w, _ = walls(_circle(c, r), z0, z1)
    return [(w, material)]


def _spire(c, r: float, z0: float, z1: float, material: str, k: int = 8) -> list[Piece]:
    _, _, roof = part_mesh(_circle(c, r, k), z0, z0, RoofSpec("pyramidal", z1 - z0))
    return [(roof, material)]


def domed(
    c,
    r_drum: float,
    z_drum: float,
    z_dome: float,
    dome_rise: float,
    lantern: float,
    top: float,
    drum_mat: str,
    dome_mat: str,
) -> list[Piece]:
    """Drum (z_drum → z_dome), dome (rise), lantern and spire to `top`."""
    out = _drum(c, r_drum, z_drum, z_dome, drum_mat)
    out += [(cap(_circle(c, r_drum), z_dome), drum_mat)]
    out += _dome(c, r_drum * 0.98, z_dome, dome_rise, dome_mat)
    zl = z_dome + dome_rise * 0.97
    out += _drum(c, lantern, zl, zl + (top - zl) * 0.45, drum_mat)
    out += _spire(c, lantern, zl + (top - zl) * 0.45, top, dome_mat)
    return out


def arc_de_triomphe(c, u) -> list[Piece]:
    """Arc de Triomphe: 50 m high, 45 m wide (along u), 22 m deep; the great arch 14.6 m wide,
    29.2 m high, through the depth; the attic from 37 m."""
    c, u, n = _frame(c, u)
    out: list[Piece] = []
    pier = (45 - 14.6) / 2
    for s in (-1, 1):
        p = _rect_at(c, u, n, s * (14.6 / 2 + pier / 2), 0, pier, 22)
        out += _slab(p, 0, 29.2, "stone")
    out += _slab(_rect_at(c, u, n, 0, 0, 45, 22), 29.2, 45.0, "stone")
    out += _slab(_rect_at(c, u, n, 0, 0, 44, 21), 45.0, 50.0, "stone_light")
    # The arch's ceiling, seen from below.
    ceil = _rect_at(c, u, n, 0, 0, 14.6, 22)
    out.append((cap(ceil, 29.2)[:, ::-1], "stone"))
    return out


def _rect_frame(poly: Polygon):
    """Footprint → (centre, long axis u, normal n, (L, W))."""
    c, u, (L, W) = _rect_axes(poly)
    return c, u, np.array([-u[1], u[0]]), (L, W)


def invalides(poly: Polygon) -> list[Piece]:
    """Dôme des Invalides: a square church to 30 m, a drum to 60 m, the gilded dome and lantern
    to 107 m."""
    c, u, n, (L, W) = _rect_frame(poly)
    out = _slab(_rect_at(c, u, n, 0, 0, min(L, 60), min(W, 60)), 0, 30, "stone")
    out += domed(c, 14.0, 30, 58, 22, 3.0, 107, "stone", "gold")
    return out


def pantheon(poly: Polygon) -> list[Piece]:
    """Panthéon: the Greek-cross nave to 30 m, the colonnaded drum to 56 m, the dome and lantern
    to 83 m."""
    c, u, n, (L, W) = _rect_frame(poly)
    out = _slab(_rect_at(c, u, n, 0, 0, L * 0.92, W * 0.45), 0, 30, "stone")
    out += _slab(_rect_at(c, u, n, 0, 0, W * 0.45, W * 0.92), 0, 30, "stone")
    out += _drum(c, 17.0, 30, 42, "stone_light")
    out += [(cap(_circle(c, 17.0), 42), "stone")]
    out += domed(c, 13.5, 42, 56, 18, 2.5, 83, "stone_light", "slate")
    return out


def montparnasse(poly: Polygon) -> list[Piece]:
    """Tour Montparnasse: 210 m of dark glass on its own footprint."""
    return _slab(poly, 0, 210, "dark_glass")


def opera_garnier(poly: Polygon) -> list[Piece]:
    """Opéra Garnier: the 24 m palace, the green dome over the auditorium (to 47 m) and the stage
    house behind it (north) with its gabled copper roof to 56 m."""
    c, u, n, (L, _) = _rect_frame(poly)
    if u @ np.array([0.0, 1.0]) < 0:
        u, n = -u, -n
    out = _slab(poly, 0, 24, "stone")
    out += domed(c - u * L * 0.08, 20.0, 24, 34, 11, 1.5, 47, "stone", "copper")
    stage = _rect_at(c, u, n, L * 0.24, 0, 36, 50)
    w, _, r = part_mesh(stage, 24, 47, RoofSpec("gabled", 9.0))
    out += [(w, "stone"), (r, "copper")]
    return out


def pompidou(poly: Polygon) -> list[Piece]:
    """Centre Pompidou: a 42 m glass box wrapped in its colour-coded ducts (blue air, green water,
    yellow electricity, red circulation) up both long façades and on the roof."""
    c, u, n, (L, W) = _rect_frame(poly)
    out = _slab(_rect_at(c, u, n, 0, 0, L, W), 0, 42, "glass_wall")
    colours = ("duct_blue", "duct_green", "duct_yellow", "duct_red")
    for side in (-1, 1):
        for k in range(10):
            a = -L / 2 + L * (k + 0.5) / 10
            out += _slab(_rect_at(c, u, n, a, side * (W / 2 + 1.5), 5.0, 3.0), 0, 45,
                         colours[(k + (side > 0)) % 4])  # fmt: skip
    for k in range(6):
        a = -L / 2 + L * (k + 0.5) / 6
        out += _slab(_rect_at(c, u, n, a, 0, 6.0, 6.0), 42, 49, colours[(k + 2) % 4])
    return out


def glass_tower(height: float, material: str = "glass"):
    def build(poly: Polygon) -> list[Piece]:
        return _slab(poly, 0, height, material)

    return build


def philharmonie(poly: Polygon) -> list[Piece]:
    """Philharmonie de Paris: a 37 m aluminium hill rising to the 52 m belvedere blade."""
    c, u, n, (L, _) = _rect_frame(poly)
    w, _, r = part_mesh(poly, 0, 30, RoofSpec("skillion", 7.0))
    out = [(w, "aluminium"), (r, "aluminium")]
    blade = _rect_at(c, u, n, -L * 0.1, 0, L * 0.45, 9)
    out += _slab(blade, 0, 52, "aluminium_dark")
    return out


def tours_duo(c, u) -> list[Piece]:
    """Tours Duo (Jean Nouvel, 2021; not in Apur yet): Duo 1, 180 m, leaning out over Duo 2,
    122 m, on a shared podium by the périphérique. The lean is drawn as stepped setbacks."""
    c, u, n = _frame(c, u)
    out = _slab(_rect_at(c, u, n, 0, 0, 90, 40), 0, 12, "glass_wall")
    for k, (z0, z1) in enumerate(((12, 60), (60, 120), (120, 180))):
        out += _slab(_rect_at(c, u, n, -18 - 3 * k, 0, 36, 30), z0, z1, "glass")
    for k, (z0, z1) in enumerate(((12, 70), (70, 122))):
        out += _slab(_rect_at(c, u, n, 22 + 3 * k, 0, 30, 26), z0, z1, "glass")
    return out


@dataclass(frozen=True)
class Hero:
    """A code-modelled landmark. Footprint heroes replace the Apur footprint that contains
    `lonlat` (`build(poly)`, world coordinates); point heroes (`axis` set) stand at `lonlat` with
    their main axis along `axis` (a Lambert-93 direction) and replace nothing (`build(c, u)`)."""

    key: str
    name: str
    lonlat: tuple[float, float]  # a point inside its Apur footprint, or the point hero's centre
    build: Callable[..., list[Piece]]
    axis: tuple[float, float] | None = None

    @property
    def is_point(self) -> bool:
        return self.axis is not None

    def l93(self) -> tuple[float, float]:
        return wgs84_to_l93(*self.lonlat)

    def point_pieces(self) -> list[Piece]:
        x, y = self.l93()
        u = np.asarray(self.axis, float)
        return self.build((x - CITY_ORIGIN[0], y - CITY_ORIGIN[1]), u / np.linalg.norm(u))


# Axes: the Champs-Élysées toward the Concorde (the great arch opens along it); Avenue de France.
HEROES = (
    # M1.1 (OSM parts already carry Notre-Dame, Saint-Eustache and the Bourse de Commerce).
    Hero("tour-saint-jacques", "Tour Saint-Jacques", (2.34892, 48.85800), saint_jacques),
    Hero("pyramide-du-louvre", "Pyramide du Louvre", (2.33583, 48.86097), louvre_pyramid),
    Hero("canopee-des-halles", "Canopée des Halles", (2.34772, 48.86223), canopee),
    # M2 (OSM parts already carry the Eiffel Tower, Sacré-Cœur, the Grand Palais, the BnF).
    Hero(
        "arc-de-triomphe",
        "Arc de Triomphe",
        (2.295028, 48.873792),
        arc_de_triomphe,
        axis=(0.4366, 0.8997),
    ),
    Hero("dome-des-invalides", "Dôme des Invalides", (2.31253, 48.85502), invalides),
    Hero("pantheon", "Panthéon", (2.34640, 48.84622), pantheon),
    Hero("tour-montparnasse", "Tour Montparnasse", (2.32170, 48.84212), montparnasse),
    Hero("opera-garnier", "Opéra Garnier", (2.33169, 48.87196), opera_garnier),
    Hero("centre-pompidou", "Centre Pompidou", (2.35220, 48.86061), pompidou),
    Hero("philharmonie-de-paris", "Philharmonie de Paris", (2.39404, 48.89186), philharmonie),
    Hero("tours-duo", "Tours Duo", (2.38200, 48.82370), tours_duo, axis=(0.60, 0.80)),
)
FOOTPRINT_HEROES = tuple(h for h in HEROES if not h.is_point)
POINT_HEROES = tuple(h for h in HEROES if h.is_point)


def point_heroes_in(tiles: list[str]) -> list[Hero]:
    """Point heroes whose centre lies in one of `tiles`."""
    ts = set(tiles)
    return [h for h in POINT_HEROES if tile_of(*h.l93()).id in ts]


def match(buildings: gpd.GeoDataFrame) -> dict[int, Hero]:
    """Apur footprint id → the hero modelled there (the footprint containing its point; a tile's
    subset of buildings gives the same answer for the footprints it holds)."""
    out: dict[int, Hero] = {}
    if buildings.empty:
        return out
    tree = shapely.STRtree(buildings.geometry.values)
    for h in FOOTPRINT_HEROES:
        pt = shapely.Point(*wgs84_to_l93(*h.lonlat))
        for i in tree.query(pt, predicate="within"):
            out[int(buildings["id"].iloc[i])] = h
    return out


def curated_ids(buildings: gpd.GeoDataFrame) -> set[int]:
    """Apur ids of footprints that are landmarks although `c_tissu` is not Édifice remarquable."""
    return set(match(buildings))
