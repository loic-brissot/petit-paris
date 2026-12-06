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
from shapely.geometry import Polygon, box

from .bake.mesh import band, cap, inset, walls
from .bake.roofs import RoofSpec, part_mesh
from .geo import wgs84_to_l93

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


@dataclass(frozen=True)
class Hero:
    key: str
    name: str
    lonlat: tuple[float, float]  # a point inside its Apur footprint
    build: Callable[[Polygon], list[Piece]]


HEROES = (
    Hero("tour-saint-jacques", "Tour Saint-Jacques", (2.34892, 48.85800), saint_jacques),
    Hero("pyramide-du-louvre", "Pyramide du Louvre", (2.33583, 48.86097), louvre_pyramid),
    Hero("canopee-des-halles", "Canopée des Halles", (2.34772, 48.86223), canopee),
)


def match(buildings: gpd.GeoDataFrame) -> dict[int, Hero]:
    """Apur footprint id → the hero modelled there (the footprint containing its point; a tile's
    subset of buildings gives the same answer for the footprints it holds)."""
    out: dict[int, Hero] = {}
    if buildings.empty:
        return out
    tree = shapely.STRtree(buildings.geometry.values)
    for h in HEROES:
        pt = shapely.Point(*wgs84_to_l93(*h.lonlat))
        for i in tree.query(pt, predicate="within"):
            out[int(buildings["id"].iloc[i])] = h
    return out


def curated_ids(buildings: gpd.GeoDataFrame) -> set[int]:
    """Apur ids of footprints that are landmarks although `c_tissu` is not Édifice remarquable."""
    return set(match(buildings))
