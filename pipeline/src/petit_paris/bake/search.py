"""Search index → `search/index.json` (docs/formats.md §9, M2-PLAN P12).

Entries, in this order:

- `station`: GTFS parent stations (metro, RER, tram) in the bake bbox, as `transit/stations.json`
  lists them; `ref` = the parent `stop_id`, stable across builds.
- `velib`: Vélib' stations in the bake bbox (GBFS snapshot), `ref` = `station_id`.
- `landmark`: the code-modelled heroes (`landmarks.HEROES`: `ref` = the Apur footprint a footprint
  hero replaces, the hero key for a point hero), then the `Édifice remarquable` footprints named by
  the OSM building or monument outline holding them (`osm_named`): one entry per OSM outline at the
  centre of its footprints, `ref` = its largest footprint (nested outlines: the one with a
  Wikidata id, then the smallest). Same-named entries closer than `STREET_GAP` are one landmark
  (the largest).
- `street`: named OSM streets inside Paris, one entry per street: a street's ways are merged and
  split where pieces lie more than `STREET_GAP` apart (two streets may share a name). The point is
  the street's point nearest its middle, `width` its length (at least `MIN_WIDTH`)."""

from __future__ import annotations

import logging

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely import ops

from .. import landmarks as heroes
from ..formats.search import SEARCH_PATH, Entry, dump_index, fold
from ..geo import CITY_ORIGIN
from . import BakeContext
from .buildings import landmark_mask

log = logging.getLogger(__name__)

STREET_HIGHWAYS = {
    "motorway", "trunk", "primary", "secondary", "tertiary", "unclassified", "residential",
    "living_street", "pedestrian", "service", "footway", "steps", "path", "cycleway", "track",
    "primary_link", "secondary_link", "tertiary_link", "trunk_link", "motorway_link",
}  # fmt: skip
STREET_GAP = 300.0  # m between two pieces of a same-named street that are still one street
MIN_WIDTH = 150.0  # the client's narrowest view


def _xy(x: float, y: float) -> tuple[float, float]:
    return round(float(x) - CITY_ORIGIN[0], 2), round(float(y) - CITY_ORIGIN[1], 2)


def _in_bbox(ctx: BakeContext, x, y) -> np.ndarray:
    x0, y0, x1, y1 = ctx.area.bake_bbox_l93
    x, y = np.asarray(x, float), np.asarray(y, float)
    return (x0 <= x) & (x <= x1) & (y0 <= y) & (y <= y1)


def station_entries(ctx: BakeContext, stops: pd.DataFrame) -> list[Entry]:
    s = stops[stops["location_type"].astype(str) == "1"]
    s = s[_in_bbox(ctx, s["x"], s["y"])]
    out: list[Entry] = []
    for r in s.sort_values("stop_id").itertuples():
        x, y = _xy(r.x, r.y)
        out.append({"name": r.stop_name, "kind": "station", "x": x, "y": y, "ref": r.stop_id})
    return out


def velib_entries(ctx: BakeContext, velib: pd.DataFrame) -> list[Entry]:
    v = velib[_in_bbox(ctx, velib["x"], velib["y"]) & velib["name"].notna()]
    out: list[Entry] = []
    for r in v.itertuples():
        x, y = _xy(r.x, r.y)
        out.append({"name": r.name, "kind": "velib", "x": x, "y": y, "ref": str(r.station_id)})
    return out


def landmark_entries(ctx: BakeContext, buildings: gpd.GeoDataFrame,
                     named: gpd.GeoDataFrame) -> list[Entry]:  # fmt: skip
    lm = buildings[landmark_mask(buildings)]
    if ctx.area.outline is not None:
        lm = lm[lm.intersects(ctx.area.outline)]
    out: list[Entry] = []
    hero_ids = heroes.match(lm)
    for fid, h in sorted(hero_ids.items(), key=lambda kv: kv[1].key):
        c = lm.geometry[lm["id"] == fid].iloc[0].centroid
        x, y = _xy(c.x, c.y)
        out.append({"name": h.name, "kind": "landmark", "x": x, "y": y, "ref": str(fid)})
    for h in heroes.point_heroes_in(ctx.area.tile_ids):
        x, y = _xy(*h.l93())
        out.append({"name": h.name, "kind": "landmark", "x": x, "y": y, "ref": h.key})
    taken = {fold(e["name"]) for e in out}
    rest = lm[~lm["id"].isin(list(hero_ids))]
    named = named[named["name"].notna() & named.geom_type.isin(["Polygon", "MultiPolygon"])]
    if rest.empty or named.empty:
        return out
    pts = gpd.GeoDataFrame(
        {"id": rest["id"].to_numpy(), "area": rest.area.to_numpy()},
        geometry=rest.geometry.representative_point().to_numpy(),
        crs=rest.crs,
    )
    hit = gpd.sjoin(pts, named[["osm_id", "name", "geometry"]], predicate="within")
    # A footprint in nested outlines takes the notable one (with a Wikidata id: the Eiffel Tower,
    # not its "3e étage"), then the smallest (a chapel in a hospital).
    hit["outline"] = named.area.reindex(hit["index_right"]).to_numpy()
    hit["minor"] = named["wikidata"].isna().reindex(hit["index_right"]).to_numpy()
    hit = hit.sort_values(["minor", "outline"]).drop_duplicates("id")
    found = []
    for (_, name), grp in hit.groupby(["osm_id", "name"], sort=False):
        if not fold(str(name)) or fold(str(name)) in taken:
            continue
        geom = shapely.union_all(rest.geometry[rest["id"].isin(grp["id"])].to_numpy())
        found.append((str(name), geom.centroid, float(geom.area),
                      int(grp.sort_values("area")["id"].iloc[-1])))  # fmt: skip
    # Same name, close by: one landmark, the largest.
    found.sort(key=lambda f: -f[2])
    kept: list = []
    for name, c, area, fid in found:
        if any(fold(k[0]) == fold(name) and k[1].distance(c) < STREET_GAP for k in kept):
            continue
        kept.append((name, c, area, fid))
    for name, c, _, fid in sorted(kept, key=lambda k: k[3]):
        x, y = _xy(c.x, c.y)
        out.append({"name": name, "kind": "landmark", "x": x, "y": y, "ref": str(fid)})
    return out


def _streets_of(name: str, lines: list) -> list[tuple[float, float, float]]:
    """(x, y, length) per street of that name: merged ways, clustered by `STREET_GAP`."""
    u = shapely.union_all(lines)
    merged = ops.linemerge(u) if u.geom_type == "MultiLineString" else u
    pieces = list(getattr(merged, "geoms", [merged]))
    # Cluster pieces whose buffers touch.
    zones = shapely.union_all([p.buffer(STREET_GAP / 2) for p in pieces])
    out = []
    for z in getattr(zones, "geoms", [zones]):
        mine = [p for p in pieces if p.intersects(z)]
        length = sum(p.length for p in mine)
        if length <= 0:
            continue
        longest = max(mine, key=lambda p: p.length)
        if len(mine) == 1:
            pt = longest.interpolate(0.5, normalized=True)
        else:
            c = shapely.MultiLineString(mine).centroid
            pt = shapely.ops.nearest_points(shapely.MultiLineString(mine), c)[0]
        out.append((pt.x, pt.y, length))
    return out


def street_entries(ctx: BakeContext, roads: gpd.GeoDataFrame) -> list[Entry]:
    r = roads[roads["name"].notna() & roads["highway"].isin(STREET_HIGHWAYS)]
    if ctx.area.outline is not None:
        r = r[r.intersects(ctx.area.outline)]
    r = r[r.geom_type.isin(["LineString", "MultiLineString"])]
    out: list[Entry] = []
    for name, grp in r.groupby("name", sort=True):
        if not fold(str(name)):
            continue
        for x, y, length in _streets_of(str(name), list(grp.geometry.values)):
            wx, wy = _xy(x, y)
            out.append({"name": str(name), "kind": "street", "x": wx, "y": wy,
                        "width": round(max(length, MIN_WIDTH), 1)})  # fmt: skip
    return out


def bake_search(ctx: BakeContext) -> list[Entry]:
    import polars as pl

    stops = pl.read_parquet(ctx.work / "gtfs_stops.parquet").to_pandas()
    velib = pd.read_parquet(ctx.work / "velib_stations.parquet")
    roads = gpd.read_parquet(ctx.work / "osm_roads.parquet")
    buildings = gpd.read_parquet(ctx.work / "buildings.parquet")
    named = gpd.read_parquet(ctx.work / "osm_named.parquet")
    entries = [
        *station_entries(ctx, stops),
        *velib_entries(ctx, velib),
        *landmark_entries(ctx, buildings, named),
        *street_entries(ctx, roads),
    ]
    data = dump_index(entries)
    ctx.write(SEARCH_PATH, data)
    kinds = pd.Series([e["kind"] for e in entries]).value_counts().to_dict()
    log.info("search: %d entries %s, %d bytes", len(entries), kinds, len(data))
    return entries
