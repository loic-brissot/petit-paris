"""Source registry and downloaders (M1-PLAN §3). Every download goes through `http.fetch`, so reruns
are conditional requests. Query-style sources (ArcGIS, WFS, Opendatasoft) have no validators and are
cached for `max_age` instead."""

from __future__ import annotations

import json
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

from .. import paths
from ..areas import Area
from ..http import Fetched, fetch

DAY = 86400.0


@dataclass(frozen=True)
class Source:
    id: str
    licence: str
    title: str
    download: Callable[[Area], list[Fetched]]


# --- Apur emprise bâtie (buildings) --------------------------------------------------------------

APUR_URL = (
    "https://carto2.apur.org/apur/rest/services/OPENDATA/EMPRISE_BATIE_PARIS/MapServer/0/query"
)
APUR_FIELDS = (
    "OBJECTID,h_med,h_max,an_const,c_perconst,c_forme_toit,c_toiture_mat,c_tissu,c_morpho,b_igh,"
    "al_med_mnt"
)
APUR_PAGE = 2000  # server max is 3000


def _apur_url(bbox: tuple[float, float, float, float], offset: int) -> str:
    q = {
        "where": "1=1",
        "geometry": ",".join(f"{v:.0f}" for v in bbox),
        "geometryType": "esriGeometryEnvelope",
        "inSR": "2154",
        "spatialRel": "esriSpatialRelIntersects",
        "outFields": APUR_FIELDS,
        "outSR": "2154",
        "orderByFields": "OBJECTID",
        "resultOffset": str(offset),
        "resultRecordCount": str(APUR_PAGE),
        "f": "geojson",
    }
    return f"{APUR_URL}?{urllib.parse.urlencode(q)}"


def download_apur(area: Area) -> list[Fetched]:
    """Buildings intersecting the area tiles (only area tiles get buildings)."""
    out: list[Fetched] = []
    bbox = area.bounds_l93
    for page in range(1000):
        path = paths.RAW / "apur" / area.name / f"page-{page:03d}.geojson"
        f = fetch(_apur_url(bbox, page * APUR_PAGE), path, max_age=7 * DAY)
        out.append(f)
        n = len(json.loads(path.read_bytes())["features"])
        if n < APUR_PAGE:
            break
    # Drop pages left over from a previous, larger result.
    for stale in sorted((paths.RAW / "apur" / area.name).glob("page-*.geojson"))[len(out) :]:
        stale.unlink()
    return out


# --- IGN BD TOPO (height fallback) ---------------------------------------------------------------

WFS_URL = "https://data.geopf.fr/wfs/ows"
WFS_PAGE = 5000


def download_bdtopo(area: Area) -> list[Fetched]:
    out: list[Fetched] = []
    x0, y0, x1, y1 = area.bounds_l93
    for page in range(1000):
        q = {
            "SERVICE": "WFS",
            "VERSION": "2.0.0",
            "REQUEST": "GetFeature",
            "TYPENAMES": "BDTOPO_V3:batiment",
            "SRSNAME": "EPSG:2154",
            "BBOX": f"{x0:.0f},{y0:.0f},{x1:.0f},{y1:.0f},EPSG:2154",
            "PROPERTYNAME": "geometrie,hauteur,nature",
            "OUTPUTFORMAT": "application/json",
            "SORTBY": "cleabs",
            "COUNT": str(WFS_PAGE),
            "STARTINDEX": str(page * WFS_PAGE),
        }
        path = paths.RAW / "bdtopo" / area.name / f"page-{page:03d}.geojson"
        out.append(fetch(f"{WFS_URL}?{urllib.parse.urlencode(q)}", path, max_age=7 * DAY))
        if len(json.loads(path.read_bytes())["features"]) < WFS_PAGE:
            break
    for stale in sorted((paths.RAW / "bdtopo" / area.name).glob("page-*.geojson"))[len(out) :]:
        stale.unlink()
    return out


# --- OpenStreetMap -------------------------------------------------------------------------------

GEOFABRIK_URL = "https://download.geofabrik.de/europe/france/ile-de-france-latest.osm.pbf"


def download_osm(area: Area) -> list[Fetched]:
    # Geofabrik redirects -latest to a dated file and the conditional request does not survive the
    # redirect, so rely on max_age (the extract is rebuilt once a day).
    path = paths.RAW / "osm" / "ile-de-france-latest.osm.pbf"
    return [fetch(GEOFABRIK_URL, path, max_age=20 * 3600, timeout=900)]


# --- IDFM ----------------------------------------------------------------------------------------

GTFS_URL = "https://eu.ftp.opendatasoft.com/stif/GTFS/IDFM-gtfs.zip"
IDFM_ODS = "https://data.iledefrance-mobilites.fr/api/explore/v2.1/catalog/datasets"
QUARTERS = ("1er", "2eme", "3eme", "4eme")


def download_gtfs(area: Area) -> list[Fetched]:
    return [fetch(GTFS_URL, paths.RAW / "gtfs" / "IDFM-gtfs.zip", timeout=600)]


def _ods_export(base: str, dataset: str, path: Path, max_age: float, **params: str) -> Fetched:
    q = urllib.parse.urlencode(params)
    url = f"{base}/{dataset}/exports/parquet" + (f"?{q}" if q else "")
    return fetch(url, path, max_age=max_age, timeout=600)


def download_idfm_acces(area: Area) -> list[Fetched]:
    return [_ods_export(IDFM_ODS, "acces", paths.RAW / "idfm" / "acces.parquet", DAY)]


def _latest_quarter() -> str:
    """Quarter (`1er`…`4eme`) whose `nombre-validations-par-jour` dataset has the latest data.
    Portal `modified` dates are unreliable (old years get re-published), so look at `max(jour)`."""
    best: tuple[str, str] | None = None
    for q in QUARTERS:
        ds = f"validations-reseau-ferre-nombre-validations-par-jour-{q}-trimestre"
        url = f"{IDFM_ODS}/{ds}/records?" + urllib.parse.urlencode({"select": "max(jour) as m"})
        f = fetch(url, paths.RAW / "idfm" / f"latest-{q}.json", max_age=DAY)
        latest = json.loads(f.path.read_bytes())["results"][0]["m"] or ""
        if best is None or latest > best[0]:
            best = (latest, q)
    assert best
    return best[1]


def download_idfm_validations(area: Area) -> list[Fetched]:
    q = _latest_quarter()
    counts = f"validations-reseau-ferre-nombre-validations-par-jour-{q}-trimestre"
    profiles = f"validations-reseau-ferre-profils-horaires-par-jour-type-{q}-trimestre"
    return [
        _ods_export(IDFM_ODS, counts, paths.RAW / "idfm" / "validations.parquet", 7 * DAY),
        _ods_export(IDFM_ODS, profiles, paths.RAW / "idfm" / "profils.parquet", 7 * DAY),
    ]


# --- Ville de Paris counters ---------------------------------------------------------------------

PARIS_ODS = "https://opendata.paris.fr/api/explore/v2.1/catalog/datasets"
COUNTER_WEEKS = 8


def _in_bbox(field: str, area: Area) -> str:
    lon0, lat0, lon1, lat1 = area.bake_bbox_wgs84
    return f"in_bbox({field},{lat0:.5f},{lon0:.5f},{lat1:.5f},{lon1:.5f})"


def download_road_counters(area: Area) -> list[Fetched]:
    since = (datetime.now(UTC) - timedelta(weeks=COUNTER_WEEKS)).strftime("%Y-%m-%d")
    ds = "comptages-routiers-permanents"
    base = paths.RAW / "paris" / area.name
    counts = _ods_export(
        PARIS_ODS,
        ds,
        base / "road-counts.parquet",
        DAY,
        where=f"{_in_bbox('geo_point_2d', area)} and t_1h >= '{since}'",
        select="iu_ac,t_1h,q,etat_barre",
    )
    segments = _ods_export(
        PARIS_ODS,
        ds,
        base / "road-segments.parquet",
        7 * DAY,
        # One row per segment: every segment has a row (maybe with q null) for every hour.
        where=f"{_in_bbox('geo_point_2d', area)} and t_1h = date'{since}T12:00:00+00:00'",
        select="iu_ac,libelle,geo_shape",
    )
    return [counts, segments]


def download_bike_counters(area: Area) -> list[Fetched]:
    since = (datetime.now(UTC) - timedelta(weeks=COUNTER_WEEKS)).strftime("%Y-%m-%d")
    return [
        _ods_export(
            PARIS_ODS,
            "comptage-velo-donnees-compteurs",
            paths.RAW / "paris" / area.name / "bike-counts.parquet",
            DAY,
            where=f"{_in_bbox('coordinates', area)} and date >= '{since}'",
            select="id_compteur,nom_compteur,sum_counts,date,coordinates",
        )
    ]


# --- Vélib' stations (GBFS) ----------------------------------------------------------------------

VELIB_GBFS = "https://velib-metropole-opendata.smovengo.cloud/opendata/Velib_Metropole"


def download_velib_stations(area: Area) -> list[Fetched]:
    path = paths.RAW / "velib" / "station_information.json"
    return [fetch(f"{VELIB_GBFS}/station_information.json", path, max_age=DAY)]


SOURCES: list[Source] = [
    Source("apur-emprise-batie", "ODbL-1.0", "Apur, emprise bâtie", download_apur),
    Source("ign-bdtopo", "etalab-2.0", "IGN BD TOPO, bâtiments", download_bdtopo),
    Source("osm", "ODbL-1.0", "OpenStreetMap (Geofabrik)", download_osm),
    Source("idfm-gtfs", "ODbL-1.0", "IDFM, GTFS", download_gtfs),
    Source("idfm-acces", "etalab-2.0", "IDFM, accès", download_idfm_acces),
    Source("idfm-validations", "ODbL-1.0", "IDFM, validations", download_idfm_validations),
    Source(
        "paris-comptages-routiers", "ODbL-1.0", "Paris, comptages routiers", download_road_counters
    ),
    Source("paris-comptages-velo", "ODbL-1.0", "Paris, comptages vélo", download_bike_counters),
    Source("velib-gbfs", "ODbL-1.0", "Vélib' Métropole, GBFS stations", download_velib_stations),
]
SOURCES_BY_ID = {s.id: s for s in SOURCES}
