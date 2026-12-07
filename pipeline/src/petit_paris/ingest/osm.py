"""OpenStreetMap: clip the Geofabrik PBF to the bake bbox with `osmium extract`, then read the
features the bake needs into GeoDataFrames (Lambert-93)."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import geopandas as gpd
import osmium
import pandas as pd
import shapely

ROAD_TAGS = (
    "highway",
    "name",
    "oneway",
    "junction",
    "access",
    "motor_vehicle",
    "service",
    "bicycle",
    "foot",
    "cycleway",
    "cycleway:left",
    "cycleway:right",
    "cycleway:both",
    "oneway:bicycle",
    "maxspeed",
    "area",
    "tunnel",
    "bridge",
    "layer",
    "lanes",
)
RAIL_TAGS = ("railway", "name", "tunnel", "layer", "service", "usage")
# Wooded polygons: trees are scattered inside them (bake/woods.py).
# `natural=scrub` too: in the Bois it is young woodland and undergrowth (629 polygons in Boulogne,
# 2026-12 extract), and leaving it bare punches clearings into the woods.
WOODED = {("landuse", "forest"), ("natural", "wood"), ("natural", "scrub")}
GREEN = {
    ("leisure", "park"),
    ("leisure", "garden"),
    ("leisure", "playground"),
    ("leisure", "pitch"),
    ("landuse", "grass"),
    ("landuse", "recreation_ground"),
    ("landuse", "cemetery"),
    ("landuse", "forest"),
    ("natural", "wood"),
    ("natural", "scrub"),
    ("natural", "grassland"),
}
# `building:part` tags the landmark meshes read (bake/buildings.py); numbers are parsed to floats.
PART_TAGS = ("roof:shape", "roof:direction", "roof:orientation", "name")
PART_METRES = {
    "height": "height",
    "min_height": "min_height",
    "roof:height": "roof_height",
}
PART_COUNTS = {
    "building:levels": "levels",
    "building:min_level": "min_level",
    "roof:levels": "roof_levels",
}
_NUM = re.compile(r"\s*(-?\d+(?:[.,]\d+)?)\s*(?:m|metres?)?\s*")
POI_KEYS = ("amenity", "shop", "tourism", "leisure")
POI_AMENITIES = {
    "restaurant",
    "cafe",
    "bar",
    "pub",
    "fast_food",
    "cinema",
    "theatre",
    "school",
    "university",
    "college",
    "library",
    "marketplace",
    "place_of_worship",
    "townhall",
    "hospital",
    "pharmacy",
    "bank",
    "post_office",
    "arts_centre",
    "museum",
    "nightclub",
    "ice_cream",
}


def extract(pbf: Path, bbox_wgs84: tuple[float, float, float, float], out: Path) -> Path:
    """`osmium extract -b` with the `smart` strategy, so multipolygons (the Seine) stay complete."""
    if out.exists() and out.stat().st_mtime > pbf.stat().st_mtime:
        return out
    if shutil.which("osmium") is None:
        raise SystemExit(
            "osmium-tool is required (brew install osmium-tool / apt install osmium-tool)"
        )
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp.pbf")
    b = ",".join(f"{v:.6f}" for v in bbox_wgs84)
    subprocess.run(
        ["osmium", "extract", "-b", b, "-s", "smart", "--overwrite", "-o", str(tmp), str(pbf)],
        check=True,
    )
    tmp.replace(out)
    return out


class _Collector(osmium.SimpleHandler):
    def __init__(self) -> None:
        super().__init__()
        self.wkb = osmium.geom.WKBFactory()
        self.roads: list[dict] = []
        self.rail: list[dict] = []
        self.water: list[dict] = []
        self.green: list[dict] = []
        self.plazas: list[dict] = []
        self.trees: list[dict] = []
        self.parts: list[dict] = []
        self.pois: list[dict] = []
        self.named: list[dict] = []

    def node(self, n: osmium.osm.Node) -> None:
        t = n.tags
        if t.get("natural") == "tree":
            self.trees.append({"osm_id": n.id, "geometry": self.wkb.create_point(n)})
            return
        kind = _poi_kind(t)
        if kind:
            self.pois.append(
                {
                    "osm_id": n.id,
                    "kind": kind,
                    "name": t.get("name"),
                    "geometry": self.wkb.create_point(n),
                }
            )

    def way(self, w: osmium.osm.Way) -> None:
        t = w.tags
        if "highway" in t and t.get("area") != "yes":
            if len(w.nodes) < 2:
                return
            try:
                g = self.wkb.create_linestring(w)
            except osmium.InvalidLocationError:
                return
            row = {"osm_id": w.id, "geometry": g}
            row.update({k: t.get(k) for k in ROAD_TAGS})
            row["nodes"] = [n.ref for n in w.nodes]
            self.roads.append(row)
        elif t.get("railway") in ("subway", "rail", "light_rail"):
            try:
                g = self.wkb.create_linestring(w)
            except osmium.InvalidLocationError:
                return
            row = {"osm_id": w.id, "geometry": g}
            row.update({k: t.get(k) for k in RAIL_TAGS})
            self.rail.append(row)

    def area(self, a: osmium.osm.Area) -> None:
        t = a.tags
        target = None
        if (
            t.get("natural") == "water"
            or t.get("waterway") == "riverbank"
            or t.get("water") in ("river", "canal", "basin")
        ):
            target = self.water
        elif any((k, t.get(k)) in GREEN for k in ("leisure", "landuse", "natural")):
            target = self.green
        elif (t.get("highway") == "pedestrian" and t.get("area") == "yes") or t.get(
            "place"
        ) == "square":
            target = self.plazas
        kind = _poi_kind(t)
        is_part = t.get("building:part") not in (None, "no")
        is_named = _is_named_building(t)
        if target is None and not kind and not is_part and not is_named:
            return
        try:
            g = self.wkb.create_multipolygon(a)
        except (osmium.InvalidLocationError, RuntimeError):
            return
        oid = a.orig_id()
        if target is not None:
            row = {"osm_id": oid, "from_way": a.from_way(), "name": t.get("name"), "geometry": g}
            if target is self.green:
                row["wooded"] = any((k, t.get(k)) in WOODED for k in ("landuse", "natural"))
            target.append(row)
        if kind:
            self.pois.append({"osm_id": oid, "kind": kind, "name": t.get("name"), "geometry": g})
        if is_named:
            self.named.append({"osm_id": oid, "name": t.get("name"), "wikidata": t.get("wikidata"),
                               "geometry": g})  # fmt: skip
        if is_part:
            row = {"osm_id": oid, "geometry": g}
            row.update({k.replace(":", "_"): t.get(k) for k in PART_TAGS})
            row.update({col: _number(t.get(k)) for k, col in PART_METRES.items()})
            row.update({col: _number(t.get(k)) for k, col in PART_COUNTS.items()})
            self.parts.append(row)


def _number(v: str | None) -> float | None:
    """'69', '12,5', '3.3 m' → float; anything else (ranges, words) → None."""
    m = _NUM.fullmatch(v) if v else None
    return float(m.group(1).replace(",", ".")) if m else None


NAMED_KEYS = ("building", "historic", "tourism", "amenity", "man_made")


def _is_named_building(t: osmium.osm.TagList) -> bool:
    """A named building or monument outline: names the landmarks in the search index."""
    return bool(t.get("name")) and any(k in t for k in NAMED_KEYS) and "highway" not in t


def _poi_kind(t: osmium.osm.TagList) -> str | None:
    if t.get("amenity") in POI_AMENITIES:
        return f"amenity={t.get('amenity')}"
    for k in ("shop", "tourism"):
        if k in t:
            return f"{k}={t.get(k)}"
    if t.get("leisure") in ("park", "garden"):
        return f"leisure={t.get('leisure')}"
    return None


def _gdf(rows: list[dict], columns: list[str]) -> gpd.GeoDataFrame:
    df = pd.DataFrame(rows, columns=[*columns, "geometry"])
    geom = shapely.from_wkb([bytes.fromhex(g) for g in df["geometry"]]) if len(df) else []
    gdf = gpd.GeoDataFrame(df.drop(columns="geometry"), geometry=list(geom), crs="EPSG:4326")
    return gdf.to_crs("EPSG:2154")


def read_osm(path: Path) -> dict[str, gpd.GeoDataFrame]:
    """Parse an OSM file (PBF or XML) into layers roads, rail, water, green, plazas, trees, parts
    (`building:part`), pois, named (named building and monument outlines)."""
    c = _Collector()
    c.apply_file(str(path), locations=True)
    area_cols = ["osm_id", "from_way", "name"]
    layers = {
        "roads": _gdf(c.roads, ["osm_id", *ROAD_TAGS, "nodes"]),
        "rail": _gdf(c.rail, ["osm_id", *RAIL_TAGS]),
        "water": _gdf(c.water, area_cols),
        "green": _gdf(c.green, [*area_cols, "wooded"]),
        "plazas": _gdf(c.plazas, area_cols),
        "trees": _gdf(c.trees, ["osm_id"]),
        "parts": _gdf(
            c.parts,
            [
                "osm_id",
                *(k.replace(":", "_") for k in PART_TAGS),
                *PART_METRES.values(),
                *PART_COUNTS.values(),
            ],
        ),
        "pois": _gdf(c.pois, ["osm_id", "kind", "name"]),
        "named": _gdf(c.named, ["osm_id", "name", "wikidata"]),
    }
    num = [*PART_METRES.values(), *PART_COUNTS.values()]
    layers["parts"][num] = layers["parts"][num].astype(float)
    # POIs: one point per feature.
    pois = layers["pois"]
    pois["geometry"] = pois.geometry.representative_point()
    return layers
