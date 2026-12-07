"""`petit-paris ingest`: download every source (HTTP-cached) and normalize it into
`data/work/{area}/`. `sources.json` there records each source's fetch date and checksums; the
manifest's `sources` list is built from it."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Iterable

from .. import paths
from ..areas import Area
from ..http import Fetched
from . import dem, gtfs, normalize, osm
from .sources import LAYER_SOURCES, SOURCES, SOURCES_BY_ID

log = logging.getLogger(__name__)


def _record(area: Area, source_id: str, files: list[Fetched]) -> None:
    p = paths.work(area.name) / "sources.json"
    reg = json.loads(p.read_text()) if p.exists() else {}
    src = SOURCES_BY_ID[source_id]
    reg[source_id] = {
        "id": source_id,
        "licence": src.licence,
        "title": src.title,
        "fetched": max(f.fetched for f in files),
        "files": [{"url": f.url, "sha256": f.sha256, "size": f.size} for f in files],
    }
    p.write_text(json.dumps(dict(sorted(reg.items())), indent=1, ensure_ascii=False) + "\n")


def _normalize(area: Area, source_id: str, files: list[Fetched]) -> None:
    w = paths.work(area.name)
    match source_id:
        case "apur-emprise-batie":
            bd = sorted((paths.RAW / "bdtopo" / area.name).glob("page-*.geojson"))
            b = normalize.normalize_buildings(area, [f.path for f in files], bd)
            b.to_parquet(w / "buildings.parquet")
            log.info(
                "buildings: %d polygons (%s)", len(b), b["height_source"].value_counts().to_dict()
            )
        case "ign-bdtopo":
            pass  # consumed by the buildings step
        case "ign-admin-express":
            _check_outline(files[0].path)
        case "ign-rge-alti":
            log.info("rge alti: %s", dem.normalize_dtm(area, w))
        case "osm":
            clip = osm.extract(files[0].path, area.bake_bbox_wgs84, w / "osm.pbf")
            for name, gdf in osm.read_osm(clip).items():
                gdf.to_parquet(w / f"osm_{name}.parquet")
                log.info("osm %s: %d", name, len(gdf))
        case "idfm-gtfs":
            src = gtfs.unzip(files[0].path, paths.RAW / "gtfs" / "txt")
            counts = gtfs.normalize_gtfs(src, area.bake_bbox_l93, w)
            log.info("gtfs: %s", counts)
        case "idfm-acces":
            e = normalize.normalize_entrances(files[0].path, area.bake_bbox_l93)
            e.to_parquet(w / "entrances.parquet")
            log.info("entrances: %d", len(e))
        case "idfm-validations":
            daily, prof = normalize.normalize_ridership(files[0].path, files[1].path)
            daily.to_parquet(w / "ridership_daily.parquet")
            prof.to_parquet(w / "ridership_profile.parquet")
            log.info("ridership: %d stop areas", daily["id_zdc"].nunique())
        case "paris-comptages-routiers":
            prof, seg = normalize.normalize_road_counters(files[0].path, files[1].path)
            prof.to_parquet(w / "road_profile.parquet")
            seg.to_parquet(w / "road_segments.parquet")
            log.info("road counters: %d segments", len(seg))
        case "paris-comptages-velo":
            prof, sites = normalize.normalize_bike_counters(files[0].path)
            prof.to_parquet(w / "bike_profile.parquet")
            sites.to_parquet(w / "bike_sites.parquet")
            log.info("bike counters: %d sites", len(sites))
        case "velib-gbfs":
            v = normalize.normalize_velib_stations(files[0].path)
            v.to_parquet(w / "velib_stations.parquet")
            log.info("velib stations: %d", len(v))
        case _:
            raise ValueError(source_id)


OUTLINE_DRIFT_M2 = 1000.0


def _check_outline(path) -> None:
    """Warn when the published commune no longer matches the vendored `paris` outline."""
    import shapely
    from shapely.geometry import shape

    from ..areas import paris_outline

    fc = json.loads(path.read_bytes())
    if not fc.get("features"):
        log.warning("admin express: no commune in the response")
        return
    now = shape(fc["features"][0]["geometry"])
    drift = shapely.symmetric_difference(now, paris_outline()).area
    (log.warning if drift > OUTLINE_DRIFT_M2 else log.info)(
        "admin express: commune differs from data/paris.geojson by %.0f m²%s", drift,
        " — update the vendored outline" if drift > OUTLINE_DRIFT_M2 else "",
    )  # fmt: skip


def run(area: Area, only: Iterable[str] | None = None, layer: str | None = None) -> None:
    """Ingest `only` (source ids), else the sources of `layer`, else every source."""
    if only:
        wanted = list(only)
    elif layer:
        wanted = list(LAYER_SOURCES[layer])
    else:
        wanted = [s.id for s in SOURCES]
    unknown = set(wanted) - set(SOURCES_BY_ID)
    if unknown:
        raise SystemExit(f"unknown sources: {sorted(unknown)}")
    # BD TOPO feeds the Apur step, so fetch it first.
    order = sorted(wanted, key=lambda s: s != "ign-bdtopo")
    for sid in order:
        t = time.monotonic()
        files = SOURCES_BY_ID[sid].download(area)
        _record(area, sid, files)
        _normalize(area, sid, files)
        log.info("%s done in %.0f s", sid, time.monotonic() - t)
