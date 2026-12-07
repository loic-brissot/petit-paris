"""Source registry and downloaders (M1-PLAN §3). Every download goes through `http.fetch`, so reruns
are conditional requests. Query-style sources (ArcGIS, WFS, Opendatasoft) have no validators and are
cached for `max_age` instead."""

from __future__ import annotations

import json
import math
import time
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


def _apur_query(**params: str) -> str:
    return f"{APUR_URL}?{urllib.parse.urlencode(params)}"


def _apur_url(bbox: tuple[float, float, float, float], after: int) -> str:
    """One page: the footprints with `OBJECTID > after` in `bbox`, in OBJECTID order. Keyset
    paging (not `resultOffset`), so a page's URL depends only on the page before it: an interrupted
    run resumes from the cached pages, and a footprint added mid-run shifts nothing."""
    return _apur_query(
        where=f"OBJECTID>{after}",
        geometry=",".join(f"{v:.0f}" for v in bbox),
        geometryType="esriGeometryEnvelope",
        inSR="2154",
        spatialRel="esriSpatialRelIntersects",
        outFields=APUR_FIELDS,
        outSR="2154",
        orderByFields="OBJECTID",
        resultRecordCount=str(APUR_PAGE),
        f="geojson",
    )


def download_apur(area: Area) -> list[Fetched]:
    """Buildings intersecting the area tiles (only area tiles get buildings), 2 000 per page."""
    out: list[Fetched] = []
    bbox = area.bounds_l93
    after = 0
    for page in range(10_000):
        path = paths.RAW / "apur" / area.name / f"page-{page:03d}.geojson"
        f = fetch(_apur_url(bbox, after), path, max_age=7 * DAY)
        out.append(f)
        feats = json.loads(path.read_bytes())["features"]
        if len(feats) < APUR_PAGE:
            break
        after = max(int(ft["properties"]["OBJECTID"]) for ft in feats)
    # Drop pages left over from a previous, larger result.
    for stale in sorted((paths.RAW / "apur" / area.name).glob("page-*.geojson"))[len(out) :]:
        stale.unlink()
    return out


def apur_signature() -> dict:
    """Cheap change signal for the whole dataset: count, max OBJECTID, last edit (one request)."""
    stats = [
        {"statisticType": t, "onStatisticField": f, "outStatisticFieldName": n}
        for t, f, n in (
            ("count", "OBJECTID", "n"),
            ("max", "OBJECTID", "o"),
            ("max", "last_edited_date", "m"),
        )
    ]
    url = _apur_query(where="1=1", outStatistics=json.dumps(stats), f="json")
    f = fetch(url, paths.RAW / "apur" / "signature.json", max_age=0)
    return json.loads(f.path.read_bytes())["features"][0]["attributes"]


# --- IGN ADMIN EXPRESS (area outline) ------------------------------------------------------------

ADMIN_EXPRESS_TYPENAME = "ADMINEXPRESS-COG.LATEST:commune"
PARIS_INSEE = "75056"


def admin_express_url(insee: str = PARIS_INSEE) -> str:
    q = {
        "SERVICE": "WFS",
        "VERSION": "2.0.0",
        "REQUEST": "GetFeature",
        "TYPENAMES": ADMIN_EXPRESS_TYPENAME,
        "SRSNAME": "EPSG:2154",
        "OUTPUTFORMAT": "application/json",
        "CQL_FILTER": f"code_insee='{insee}'",
    }
    return f"https://data.geopf.fr/wfs/ows?{urllib.parse.urlencode(q)}"


def download_admin_express(area: Area) -> list[Fetched]:
    """The Paris commune polygon (the `paris` area outline; vendored, so this only checks it)."""
    path = paths.RAW / "admin-express" / f"commune-{PARIS_INSEE}.geojson"
    return [fetch(admin_express_url(), path, max_age=DAY)]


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


# --- IGN RGE ALTI (terrain) ----------------------------------------------------------------------

WMS_URL = "https://data.geopf.fr/wms-r/wms"
DTM_LAYER = "ELEVATION.ELEVATIONGRIDCOVERAGE.HIGHRES"  # RGE ALTI, 1 m DTM in metres above sea level
DTM_STEP = 5.0  # m per pixel
DTM_BLOCK = 1000  # pixels per request side (5 km)
DTM_PAD = 100.0  # m around the bake bbox, so the smoothing has data past the heightfield's edge
DTM_PAUSE = 1.1  # s between requests: the Géoplateforme allows one per second


def dtm_bounds(area: Area) -> tuple[float, float, float, float]:
    """The DTM's extent (Lambert-93): the bake bbox + `DTM_PAD`, snapped out to a multiple of the
    pixel size."""
    x0, y0, x1, y1 = area.bake_bbox_l93
    s = DTM_STEP
    return (
        math.floor((x0 - DTM_PAD) / s) * s,
        math.floor((y0 - DTM_PAD) / s) * s,
        math.ceil((x1 + DTM_PAD) / s) * s,
        math.ceil((y1 + DTM_PAD) / s) * s,
    )


def dtm_blocks(area: Area) -> list[tuple[float, float, int, int]]:
    """The requests covering `dtm_bounds`: `(x0, y0, width_px, height_px)`, south-west first."""
    x0, y0, x1, y1 = dtm_bounds(area)
    nx, ny = round((x1 - x0) / DTM_STEP), round((y1 - y0) / DTM_STEP)
    return [
        (x0 + i * DTM_STEP, y0 + j * DTM_STEP, min(DTM_BLOCK, nx - i), min(DTM_BLOCK, ny - j))
        for j in range(0, ny, DTM_BLOCK)
        for i in range(0, nx, DTM_BLOCK)
    ]


def dtm_url(x: float, y: float, w: int, h: int) -> str:
    q = {
        "SERVICE": "WMS",
        "VERSION": "1.3.0",
        "REQUEST": "GetMap",
        "LAYERS": DTM_LAYER,
        "STYLES": "",
        "FORMAT": "image/x-bil;bits=32",
        "CRS": "EPSG:2154",
        "BBOX": f"{x:.0f},{y:.0f},{x + w * DTM_STEP:.0f},{y + h * DTM_STEP:.0f}",
        "WIDTH": str(w),
        "HEIGHT": str(h),
    }
    return f"{WMS_URL}?{urllib.parse.urlencode(q)}"


def dtm_block_path(area: Area, block: tuple[float, float, int, int]):
    x, y, w, h = block
    return paths.RAW / "rge-alti" / area.name / f"{x:.0f}_{y:.0f}_{w}x{h}.bil"


def download_rge_alti(area: Area) -> list[Fetched]:
    """The DTM as 32-bit little-endian floats, one BIL per block, rows north to south."""
    out: list[Fetched] = []
    for block in dtm_blocks(area):
        f = fetch(dtm_url(*block), dtm_block_path(area, block), max_age=90 * DAY)
        if not f.from_cache:
            time.sleep(DTM_PAUSE)
        if f.size != block[2] * block[3] * 4:
            want = block[2] * block[3] * 4
            raise RuntimeError(f"RGE ALTI {f.path.name}: {f.size} bytes, not {want}")
        out.append(f)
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
    Source(
        "ign-admin-express", "etalab-2.0", "IGN ADMIN EXPRESS, communes", download_admin_express
    ),
    Source("ign-rge-alti", "etalab-2.0", "IGN RGE ALTI, terrain 1 m", download_rge_alti),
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
# What each build layer reads (formats.md §1.6). The world layer uses every source: pedestrians
# spawn at GTFS stations and the search index lists them.
LAYER_SOURCES = {
    "world": tuple(s.id for s in SOURCES),
    "transit": ("idfm-gtfs", "osm"),
}
# Sources whose change triggers a world rebake between the weekly ones (`world.yml`). OSM changes
# every day and the weekly bake picks it up; the movers' counters are rolling 8-week windows.
WORLD_TRIGGER_SOURCES = ("apur-emprise-batie", "ign-admin-express")


def world_digest() -> str:
    """SHA-256 over the cheap change signals of `WORLD_TRIGGER_SOURCES`."""
    import hashlib

    admin = download_admin_express(None)[0]  # type: ignore[arg-type]
    sig = {"apur-emprise-batie": apur_signature(), "ign-admin-express": admin.sha256}
    return hashlib.sha256(json.dumps(sig, sort_keys=True).encode()).hexdigest()
