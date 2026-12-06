"""GTFS (metro, RER A–E, tram) → `transit/routes.json`, `stations.json`, `shapes.bin` and
`transit/{serviceDay}/{HH}.bin` (docs/formats.md §4).

- Lines are chosen from the data: every metro and RER route the ingest kept, and every tram route
  (`route_type` 0) with a stop inside one of the area's tiles.
- Trips are clipped to the stops inside the bake bbox plus one stop on each side, so trains enter
  and leave the scene between real stations. Shapes are cut to the span their trips use.
- Stops are placed on the shape by monotonic projection (GTFS has no shape_dist_traveled here).
- Depth: a shape vertex is underground when within `TUNNEL_SNAP` of an OSM `tunnel=yes` rail way;
  depth is per mode with `RAMP` metre ramps inside the tunnel at each portal. Trams stay on the
  surface.
- Checks, per line: GTFS shape ↔ OSM track alignment (OSM `railway=tram` ways for trams), and the
  M1 timetable test (M1-PLAN §11): at every stop time the train is at its stop within
  `TIMETABLE_MAX_S`.
"""

from __future__ import annotations

import itertools
import logging
import re
import time
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

import geopandas as gpd
import numpy as np
import osmium
import polars as pl
import shapely

from ..formats import transit as fmt
from ..geo import CITY_ORIGIN, TILE_SIZE
from . import BakeContext

log = logging.getLogger(__name__)

MODE_OF_TYPE = {1: "metro", 2: "rer", 0: "tram"}
DEPTH = {"metro": -12.0, "rer": -25.0, "tram": 0.0}
RAMP = 80.0
TUNNEL_SNAP = 15.0
MAX_SEGMENT = 20.0  # densify shapes so ramps and depth changes are smooth
ALIGN_MAX_MEDIAN = 10.0  # m, GTFS shape ↔ OSM track (per route)
TIMETABLE_MAX_S = 10.0  # s, M1-PLAN §11: positions match the timetable within 10 s
TRAM_TAGS = ("railway", "service", "embedded", "railway:track_ballast", "surface", "name")


# --- calendar ------------------------------------------------------------------------------------


def active_services(calendar: pl.DataFrame, dates: pl.DataFrame, day: date) -> set[str]:
    """GTFS calendar + calendar_dates → service_ids running on `day`."""
    ymd = day.strftime("%Y%m%d")
    wd = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")[
        day.weekday()
    ]
    base = calendar.filter(
        (pl.col(wd) == "1") & (pl.col("start_date") <= ymd) & (pl.col("end_date") >= ymd)
    )
    on = set(base["service_id"])
    ex = dates.filter(pl.col("date") == ymd)
    on |= set(ex.filter(pl.col("exception_type") == "1")["service_id"])
    on -= set(ex.filter(pl.col("exception_type") == "2")["service_id"])
    return on


def gtfs_seconds(t: pl.Expr) -> pl.Expr:
    """'HH:MM:SS' (HH may exceed 23) → service-day seconds."""
    parts = t.str.split(":")
    return (
        parts.list.get(0).cast(pl.Int32) * 3600
        + parts.list.get(1).cast(pl.Int32) * 60
        + parts.list.get(2).cast(pl.Int32)
    )


# --- geometry ------------------------------------------------------------------------------------


def densify(xy: np.ndarray, max_seg: float = MAX_SEGMENT) -> tuple[np.ndarray, np.ndarray]:
    """Split segments longer than `max_seg`. Returns (points, is_original)."""
    out, orig = [xy[:1]], [np.array([True])]
    for a, b in itertools.pairwise(xy):
        n = max(1, int(np.ceil(np.linalg.norm(b - a) / max_seg)))
        t = np.linspace(0, 1, n + 1)[1:, None]
        out.append(a + (b - a) * t)
        orig.append(np.arange(1, n + 1) == n)
    return np.concatenate(out), np.concatenate(orig)


def sparsify(z: np.ndarray, orig: np.ndarray, depth: float) -> np.ndarray:
    """Keep mask after depth assignment: original vertices, plus densified ones on ramps or next
    to a depth change (elsewhere the extra vertices are collinear)."""
    ramp = (z != 0) & (z != depth)
    change = np.zeros(len(z), bool)
    dz = np.diff(z) != 0
    change[:-1] |= dz
    change[1:] |= dz
    keep = orig | ramp | change
    keep[0] = keep[-1] = True
    return keep


def cumlen(p: np.ndarray) -> np.ndarray:
    return np.concatenate([[0.0], np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))])


def project_monotonic(
    xy: np.ndarray, pts: np.ndarray, slack: float = 5.0
) -> tuple[np.ndarray, np.ndarray]:
    """Distance along polyline `xy` of each point, non-decreasing: each stop is projected on the
    part of the line at or after the previous stop (minus `slack` metres). Returns (distance along,
    distance from the line)."""
    d = cumlen(xy)
    a, b = xy[:-1], xy[1:]
    ab = b - a
    l2 = np.maximum((ab**2).sum(1), 1e-12)
    out = np.zeros(len(pts))
    off = np.zeros(len(pts))
    prev = 0.0
    for k, p in enumerate(pts):
        t = np.clip(((p - a) * ab).sum(1) / l2, 0, 1)
        proj = a + ab * t[:, None]
        dist_along = d[:-1] + t * np.sqrt(l2)
        err = np.linalg.norm(proj - p, axis=1)
        err[dist_along < prev - slack] = np.inf
        i = int(np.argmin(err))
        prev = max(prev, float(dist_along[i]))
        out[k] = prev
        off[k] = err[i]
    return out, off


def depth_profile(
    d: np.ndarray, tunnel: np.ndarray, depth: float, ramp: float = RAMP
) -> np.ndarray:
    """z per vertex: 0 on the surface, `depth` in tunnels, linear ramps of `ramp` metres just
    inside each portal (and at a shape end that starts underground, no ramp)."""
    z = np.zeros(len(d))
    if not tunnel.any():
        return z
    if tunnel.all():
        return np.full(len(d), depth)
    surf = d[~tunnel]
    # Distance from each tunnel vertex to the nearest surface vertex along the shape.
    idx = np.searchsorted(surf, d)
    lo = surf[np.clip(idx - 1, 0, len(surf) - 1)]
    hi = surf[np.clip(idx, 0, len(surf) - 1)]
    gap = np.minimum(np.abs(d - lo), np.abs(hi - d))
    z[tunnel] = depth * np.clip(gap[tunnel] / ramp, 0, 1)
    return z


def tunnel_mask(
    xy_l93: np.ndarray,
    tunnels: gpd.GeoSeries,
    covered: np.ndarray | None = None,
    snap: float = TUNNEL_SNAP,
) -> np.ndarray:
    """Vertices within `snap` of a tunnel way. `covered` marks the vertices inside the OSM extract;
    outside it the state of the nearest covered vertex along the shape carries over (a line that
    leaves the bbox underground stays underground)."""
    m = np.zeros(len(xy_l93), bool)
    if len(tunnels):
        tree = shapely.STRtree(tunnels.values)
        hit, _ = tree.query(shapely.points(xy_l93), predicate="dwithin", distance=snap)
        m[hit] = True
    if covered is not None and covered.any() and not covered.all():
        idx = np.flatnonzero(covered)
        nearest = idx[np.clip(np.searchsorted(idx, np.arange(len(m))), 0, len(idx) - 1)]
        prev = idx[np.clip(np.searchsorted(idx, np.arange(len(m))) - 1, 0, len(idx) - 1)]
        pick = np.where(
            np.abs(prev - np.arange(len(m))) < np.abs(nearest - np.arange(len(m))), prev, nearest
        )
        m = np.where(covered, m, m[pick])
    return m


def alignment(xy_l93: np.ndarray, rail: gpd.GeoSeries) -> np.ndarray:
    """Distance from each shape vertex to the nearest OSM rail way."""
    tree = shapely.STRtree(rail.values)
    pts = shapely.points(xy_l93)
    _, dist = tree.query_nearest(pts, return_distance=True, all_matches=False)
    return dist


def read_tram_ways(pbf: Path) -> gpd.GeoDataFrame:
    """OSM `railway=tram` ways of the area's OSM clip (Lambert-93), with the track-bed tags. Two
    pyosmium passes (the ways, then only their nodes), so no node-location index is built."""
    cols = ["osm_id", *(k.replace(":", "_") for k in TRAM_TAGS)]
    if not pbf.exists():
        return gpd.GeoDataFrame({c: [] for c in cols}, geometry=[], crs="EPSG:2154")
    ways: list[tuple[dict, list[int]]] = []
    fp = osmium.FileProcessor(str(pbf), osmium.osm.WAY).with_filter(
        osmium.filter.TagFilter(("railway", "tram"))
    )
    for w in fp:
        refs = [n.ref for n in w.nodes]
        if len(refs) >= 2:
            row = {"osm_id": w.id}
            row.update({k.replace(":", "_"): w.tags.get(k) for k in TRAM_TAGS})
            ways.append((row, refs))
    need = {n for _, refs in ways for n in refs}
    loc: dict[int, tuple[float, float]] = {}
    if need:
        fp = osmium.FileProcessor(str(pbf), osmium.osm.NODE).with_filter(
            osmium.filter.IdFilter(need)
        )
        loc = {n.id: (n.location.lon, n.location.lat) for n in fp}
    rows, geoms = [], []
    for row, refs in ways:
        pts = [loc[n] for n in refs if n in loc]
        if len(pts) >= 2:
            rows.append(row)
            geoms.append(shapely.LineString(pts))
    df = gpd.GeoDataFrame(rows, columns=cols, geometry=geoms, crs="EPSG:4326")
    return df.to_crs("EPSG:2154")


def _grass_tagged(ways: gpd.GeoDataFrame) -> np.ndarray:
    return np.asarray(
        (ways["embedded"] == "grass")
        | (ways["surface"] == "grass")
        | (ways["railway_track_ballast"] == "grass"),
        bool,
    )


def track_bed(
    xy_l93: np.ndarray, grass_ways: shapely.STRtree | None, green: shapely.STRtree | None
) -> np.ndarray:
    """Bed of each segment from a vertex (u8 per vertex, `BED_GRASS` or `BED_PAVED`, the last
    repeats the previous): grass when the segment's midpoint is within `TUNNEL_SNAP` of an OSM tram
    way tagged as grass (`grass_ways`), or inside an OSM green area (formats.md §4.3)."""
    bed = np.zeros(len(xy_l93), np.uint8)
    if len(xy_l93) < 2:
        return bed
    mid = shapely.points((xy_l93[:-1] + xy_l93[1:]) / 2)
    grass = np.zeros(len(mid), bool)
    if grass_ways is not None:
        hit, _ = grass_ways.query(mid, predicate="dwithin", distance=TUNNEL_SNAP)
        grass[hit] = True
    if green is not None:
        hit, _ = green.query(mid, predicate="within")
        grass[hit] = True
    bed[:-1] = np.where(grass, fmt.BED_GRASS, fmt.BED_PAVED)
    bed[-1] = bed[-2]
    return bed


def in_tiles(xy: np.ndarray, tiles: set[tuple[int, int]]) -> np.ndarray:
    """Points (Lambert-93) inside one of the tiles (i, j)."""
    ij = np.floor(np.asarray(xy, float) / TILE_SIZE).astype(np.int64)
    return np.array([(int(i), int(j)) in tiles for i, j in ij], bool)


def timetable_error(
    stop_xy: np.ndarray,
    pos_xy: np.ndarray,
    lateral: np.ndarray,
    dist: np.ndarray,
    arr: np.ndarray,
    dep: np.ndarray,
    gtfs_arr: np.ndarray,
    gtfs_dep: np.ndarray,
) -> np.ndarray:
    """M1 timetable test for one trip, in seconds per stop time: how far the train, played back
    from the baked trip, is from where GTFS says it is. Two parts, the larger wins:

    - time: baked `arr`/`dep` vs the GTFS stop times (sanitizing may move them);
    - space: the train's position at `stopDist` vs the stop (`stop_xy`) along the line (the
      platform's `lateral` offset from the shape is not a timing error), divided by the speed on the
      slower adjacent leg, i.e. how long the train takes to cover the gap.
    """
    t_err = np.maximum(np.abs(arr - gtfs_arr), np.abs(dep - gtfs_dep)).astype(float)
    gap2 = ((pos_xy - stop_xy) ** 2).sum(1) - lateral**2
    gap = np.sqrt(np.maximum(gap2, 0))
    leg = np.diff(dist) / np.maximum(arr[1:] - dep[:-1], 1)
    v = np.full(len(dist), np.inf)
    v[:-1] = np.minimum(v[:-1], leg)
    v[1:] = np.minimum(v[1:], leg)
    v = np.where(np.isfinite(v) & (v > 0.5), v, 0.5)  # a stopped leg: count gaps at walking pace
    return np.maximum(t_err, gap / v)


# --- bake ----------------------------------------------------------------------------------------


def _natural(s: str) -> tuple:
    return tuple(int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s))


@dataclass
class TransitResult:
    service_days: list[str]
    trip_hours: dict[str, list[int]]
    alignment: dict[str, float]  # route short name → median shape ↔ OSM distance (m)
    stop_snap_p99: float  # m, platform → its projection on the shape
    timetable: dict[str, float]  # route short name → worst M1 timetable error (s), every day
    trips: dict[str, int]  # route short name → trips baked, summed over the days
    seconds: float = 0.0


def bake_transit(ctx: BakeContext, days: list[date]) -> TransitResult:
    t_start = time.monotonic()
    w = ctx.work
    routes_df = pl.read_parquet(w / "gtfs_routes.parquet")
    trips = pl.read_parquet(w / "gtfs_trips.parquet")
    st = pl.read_parquet(w / "gtfs_stop_times.parquet").with_columns(
        gtfs_seconds(pl.col("arrival_time")).alias("arr"),
        gtfs_seconds(pl.col("departure_time")).alias("dep"),
    )
    stops = pl.read_parquet(w / "gtfs_stops.parquet")
    shapes_df = pl.read_parquet(w / "gtfs_shapes.parquet")
    calendar = pl.read_parquet(w / "gtfs_calendar.parquet")
    cal_dates = pl.read_parquet(w / "gtfs_calendar_dates.parquet")
    rail = gpd.read_parquet(w / "osm_rail.parquet")
    tunnels = rail[rail["tunnel"].isin(["yes", "building_passage"])].geometry
    tram_ways = read_tram_ways(w / "osm.pbf")
    track = {"metro": rail.geometry, "rer": rail.geometry, "tram": tram_ways.geometry}
    tagged = tram_ways[_grass_tagged(tram_ways)].geometry
    grass_ways = shapely.STRtree(tagged.values) if len(tagged) else None
    green_path = w / "osm_green.parquet"
    green_df = gpd.read_parquet(green_path) if green_path.exists() else None
    green = shapely.STRtree(green_df.geometry.values) if green_df is not None else None

    x0, y0, x1, y1 = ctx.area.bake_bbox_l93
    stop_xy = {r["stop_id"]: (r["x"], r["y"]) for r in stops.iter_rows(named=True)}
    stop_parent = {r["stop_id"]: r["parent_station"] for r in stops.iter_rows(named=True)}
    in_bbox = {s for s, (x, y) in stop_xy.items() if x0 <= x <= x1 and y0 <= y <= y1}

    # Trips running on the baked days.
    by_day: dict[str, set[str]] = {}
    for day in days:
        svc = active_services(calendar, cal_dates, day)
        by_day[day.isoformat()] = set(trips.filter(pl.col("service_id").is_in(svc))["trip_id"])
    running = set().union(*by_day.values())
    trips = trips.filter(pl.col("trip_id").is_in(running))
    st = st.filter(pl.col("trip_id").is_in(running)).sort("trip_id", "stop_sequence")

    # Trams: only the lines with a stop inside the area (the bbox margin would pull in suburbs).
    tiles = {(t.i, t.j) for t in ctx.area.tiles}
    sids = list(stop_xy)
    mask = in_tiles(np.array([stop_xy[s] for s in sids]).reshape(-1, 2), tiles)
    in_area = {s for s, m in zip(sids, mask, strict=True) if m}
    tram_ids = set(routes_df.filter(pl.col("route_type") == 0)["route_id"])
    tram_trips = trips.filter(pl.col("route_id").is_in(tram_ids))
    tram_in = set(
        st.join(tram_trips.select("trip_id", "route_id"), on="trip_id").filter(
            pl.col("stop_id").is_in(in_area)
        )["route_id"]
    )
    dropped = tram_ids - tram_in
    if dropped:
        keep_trips = trips.filter(~pl.col("route_id").is_in(dropped))
        st = st.join(keep_trips.select("trip_id"), on="trip_id", how="semi")
        trips = keep_trips
        by_day = {d: ids & set(trips["trip_id"]) for d, ids in by_day.items()}

    # Routes: metro by number, then RER A–E, then tram.
    routes_df = routes_df.filter(pl.col("route_id").is_in(set(trips["route_id"])))
    rows = sorted(
        routes_df.iter_rows(named=True),
        key=lambda r: (
            fmt.TRANSIT_MODES.index(MODE_OF_TYPE[r["route_type"]]),
            _natural(r["route_short_name"] or ""),
        ),
    )
    routes: list[fmt.Route] = [
        {
            "id": r["route_id"],
            "short": r["route_short_name"] or "",
            "long": r["route_long_name"] or "",
            "mode": MODE_OF_TYPE[r["route_type"]],
            "color": f"#{(r['route_color'] or '888888').lower()}",
            "textColor": f"#{(r['route_text_color'] or 'ffffff').lower()}",
        }
        for r in rows
    ]
    route_index = {r["id"]: k for k, r in enumerate(routes)}
    route_mode = {r["id"]: r["mode"] for r in routes}

    # Clip every trip's stop list: stops in the bbox ± 1 neighbour.
    trip_rows = {r["trip_id"]: r for r in trips.iter_rows(named=True)}
    clipped: dict[str, dict] = {}
    for (tid,), g in st.group_by(["trip_id"], maintain_order=True):
        sids = g["stop_id"].to_list()
        inside = [k for k, s in enumerate(sids) if s in in_bbox]
        if not inside:
            continue
        a, b = max(inside[0] - 1, 0), min(inside[-1] + 1, len(sids) - 1)
        if b - a < 1:
            continue
        clipped[tid] = {
            "stops": sids[a : b + 1],
            "arr": g["arr"].to_list()[a : b + 1],
            "dep": g["dep"].to_list()[a : b + 1],
        }

    # Shapes: project each stop pattern once, then cut each shape to the span its trips use.
    shape_pts: dict[str, np.ndarray] = {}
    for (sid,), g in shapes_df.group_by(["shape_id"], maintain_order=True):
        shape_pts[sid] = g.select("x", "y").to_numpy()
    pattern_dist: dict[tuple, np.ndarray] = {}
    snap_err: list[np.ndarray] = []
    span: dict[str, list[float]] = defaultdict(lambda: [np.inf, -np.inf])
    for tid, c in clipped.items():
        shp = trip_rows[tid]["shape_id"]
        if shp not in shape_pts:
            continue
        key = (shp, tuple(c["stops"]))
        if key not in pattern_dist:
            pts = np.array([stop_xy[s] for s in c["stops"]])
            pattern_dist[key], err = project_monotonic(shape_pts[shp], pts)
            snap_err.append(err)
        d = pattern_dist[key]
        sp = span[shp]
        sp[0], sp[1] = min(sp[0], d[0]), max(sp[1], d[-1])

    shape_route = dict(trips.select("shape_id", "route_id").unique("shape_id").iter_rows())
    shape_ids = sorted(span, key=lambda s: (route_index[shape_route[s]], s))
    shape_index = {s: k for k, s in enumerate(shape_ids)}
    shape_offset: dict[str, float] = {}
    shape_3d: dict[str, tuple[np.ndarray, np.ndarray]] = {}  # (d2 along cut shape, d3)
    xyz_list, routes_of_shape, align_by_route = [], [], defaultdict(list)
    beds: list[np.ndarray] = []
    grass_len: dict[str, list[float]] = defaultdict(list)  # tram short → grass share per shape
    for s in shape_ids:
        xy = shape_pts[s]
        d = cumlen(xy)
        lo, hi = span[s]
        keep = (d >= lo - 1e-6) & (d <= hi + 1e-6)
        # Include exact cut points so the shape spans the first and last stop.
        cut = np.concatenate([[_interp_xy(xy, d, lo)], xy[keep], [_interp_xy(xy, d, hi)]])
        cut = cut[np.concatenate([[True], np.linalg.norm(np.diff(cut, axis=0), axis=1) > 1e-6])]
        cut, orig = densify(cut)
        r = shape_route[s]
        covered = (cut[:, 0] >= x0) & (cut[:, 0] <= x1) & (cut[:, 1] >= y0) & (cut[:, 1] <= y1)
        mode = route_mode[r]
        tun = tunnel_mask(cut, tunnels, covered) if mode != "tram" else np.zeros(len(cut), bool)
        d2 = cumlen(cut)
        z = depth_profile(d2, tun, DEPTH[mode])
        keep = sparsify(z, orig, DEPTH[mode])
        bed = track_bed(cut, grass_ways, green) if mode == "tram" else np.zeros(len(cut), np.uint8)
        change = np.flatnonzero(np.diff(bed) != 0) + 1
        keep[change] = keep[change - 1] = True  # every bed change starts at a kept vertex
        cut, z, covered, d2, bed = cut[keep], z[keep], covered[keep], d2[keep], bed[keep]
        bed[-1] = bed[-2]
        beds.append(bed)
        if mode == "tram":
            grass_len[routes[route_index[r]]["short"]].append(
                (np.diff(d2) * (bed[:-1] == fmt.BED_GRASS)).sum() / max(d2[-1], 1)
            )
        local = np.column_stack([cut[:, 0] - CITY_ORIGIN[0], cut[:, 1] - CITY_ORIGIN[1], z])
        xyz_list.append(local)
        routes_of_shape.append(route_index[r])
        shape_offset[s] = lo
        shape_3d[s] = (d2, cumlen(local))
        if len(track[mode]) and covered.any():
            align_by_route[routes[route_index[r]]["short"]].extend(
                alignment(cut[covered], track[mode])
            )
    shapes = fmt.Shapes.from_lists(shape_ids, routes_of_shape, xyz_list, bed=beds)
    for r, v in sorted(grass_len.items(), key=lambda kv: _natural(kv[0])):
        log.info("tram %s: %.0f %% on grass", r, 100 * float(np.mean(v)))

    # Stations: parent stations of clipped stops inside the bake bbox.
    parent_routes: dict[str, set[int]] = defaultdict(set)
    for tid, c in clipped.items():
        for s in c["stops"]:
            p = stop_parent.get(s) or s
            if s in in_bbox:
                parent_routes[p].add(route_index[trip_rows[tid]["route_id"]])
    stop_rows = {r["stop_id"]: r for r in stops.iter_rows(named=True)}
    station_ids = sorted(parent_routes, key=lambda p: (stop_rows[p]["stop_name"], p))
    station_index = {p: k for k, p in enumerate(station_ids)}
    stations: list[fmt.Station] = [
        {
            "id": p,
            "name": stop_rows[p]["stop_name"],
            "x": round(stop_rows[p]["x"] - CITY_ORIGIN[0], 2),
            "y": round(stop_rows[p]["y"] - CITY_ORIGIN[1], 2),
            "routes": sorted(parent_routes[p]),
        }
        for p in station_ids
    ]
    for s in stations:
        s["modes"] = fmt.station_modes(routes, s)

    ctx.write("transit/routes.json", fmt.dump_routes(routes))
    ctx.write("transit/stations.json", fmt.dump_stations(stations))
    ctx.write("transit/shapes.bin", fmt.write_shapes(shapes))

    # Hour files per service day.
    trip_hours: dict[str, list[int]] = {}
    tt_err: dict[str, float] = defaultdict(float)
    tt_at: dict[str, str] = {}
    trip_count: dict[str, int] = defaultdict(int)
    # Train position at each stopDist (Lambert-93) and each stop's distance from the shape.
    pattern_xy: dict[tuple, tuple[np.ndarray, np.ndarray]] = {}
    for day_str, ids in by_day.items():
        day_trips = sorted(
            t for t in ids if t in clipped and trip_rows[t]["shape_id"] in shape_index
        )
        hours: dict[int, list[dict]] = defaultdict(list)
        for key, tid in enumerate(day_trips, start=1):
            c, row = clipped[tid], trip_rows[tid]
            shp = row["shape_id"]
            d2, d3 = shape_3d[shp]
            d_cut = pattern_dist[(shp, tuple(c["stops"]))] - shape_offset[shp]
            dist = np.interp(np.clip(d_cut, 0, d2[-1]), d2, d3)
            dist = np.maximum.accumulate(dist)
            pkey = (shp, tuple(c["stops"]))
            if pkey not in pattern_xy:
                xyz = xyz_list[shape_index[shp]]
                pos = np.column_stack(
                    [
                        np.interp(dist, d3, xyz[:, 0]) + CITY_ORIGIN[0],
                        np.interp(dist, d3, xyz[:, 1]) + CITY_ORIGIN[1],
                    ]
                )
                line = shapely.LineString(xyz[:, :2] + np.asarray(CITY_ORIGIN))
                pts = shapely.points(np.array([stop_xy[s] for s in c["stops"]]))
                pattern_xy[pkey] = (pos, shapely.distance(line, pts))
            # Sanitize: arrivals non-decreasing, arr ≤ dep ≤ next arr (formats.md §4.4).
            arr = np.maximum.accumulate(np.asarray(c["arr"], np.int64))
            nxt = np.append(arr[1:], np.iinfo(np.int64).max)
            dep = np.minimum(np.maximum(np.asarray(c["dep"], np.int64), arr), nxt)
            short = routes[route_index[row["route_id"]]]["short"]
            err = timetable_error(
                np.array([stop_xy[s] for s in c["stops"]]),
                *pattern_xy[pkey],
                dist,
                arr,
                dep,
                np.asarray(c["arr"], np.int64),
                np.asarray(c["dep"], np.int64),
            )
            k_worst = int(np.argmax(err))
            if err[k_worst] > tt_err[short]:
                tt_err[short] = float(err[k_worst])
                tt_at[short] = f"{tid} at {c['stops'][k_worst]}"
            trip_count[short] += 1
            stops_ = [
                (
                    float(dist[k]),
                    int(arr[k]),
                    int(dep[k]),
                    station_index.get(stop_parent.get(s) or s),
                )
                for k, s in enumerate(c["stops"])
            ]
            trip = {
                "tripKey": key,
                "route": route_index[row["route_id"]],
                "shape": shape_index[shp],
                "headsign": row["trip_headsign"] or "",
                "direction": int(row["direction_id"])
                if row["direction_id"] not in (None, "")
                else None,
                "stops": stops_,
            }
            for h in range(stops_[0][2] // 3600, stops_[-1][1] // 3600 + 1):
                hours[h].append(trip)
        trip_hours[day_str] = sorted(hours)
        for h, ts in hours.items():
            ctx.write(
                f"transit/{day_str}/{h:02d}.bin",
                fmt.write_trips(fmt.Trips.from_trips(day_str, h, ts)),
            )
        log.info("transit %s: %d trips, hours %s", day_str, len(day_trips), trip_hours[day_str])

    snap = np.concatenate(snap_err) if snap_err else np.zeros(1)
    log.info("stop → shape distance: median %.1f m, p99 %.1f m, max %.1f m",
             *np.percentile(snap, [50, 99, 100]))  # fmt: skip
    align = {r: float(np.median(v)) for r, v in sorted(align_by_route.items())}
    for r, m in align.items():
        (log.warning if m >= ALIGN_MAX_MEDIAN else log.info)("shape↔OSM median %s: %.1f m", r, m)
    for r, e in sorted(tt_err.items(), key=lambda kv: _natural(kv[0])):
        (log.warning if e > TIMETABLE_MAX_S else log.info)(
            "timetable %s: %d trips, worst %.1f s (%s)", r, trip_count[r], e, tt_at.get(r, "")
        )
    size = sum(f.stat().st_size for f in (ctx.out / "transit").rglob("*") if f.is_file())
    secs = time.monotonic() - t_start
    log.info(
        "transit: %d routes, %d shapes, %d stations, %d trips, %.1f MB, %.0f s",
        len(routes), shapes.count, len(stations), sum(trip_count.values()), size / 1e6, secs,
    )  # fmt: skip
    return TransitResult(
        sorted(by_day),
        trip_hours,
        align,
        float(np.percentile(snap, 99)),
        dict(tt_err),
        dict(trip_count),
        secs,
    )


def _interp_xy(xy: np.ndarray, d: np.ndarray, at: float) -> np.ndarray:
    return np.array([np.interp(at, d, xy[:, 0]), np.interp(at, d, xy[:, 1])])


def service_days(start: date, before: int = 1, after: int = 7) -> list[date]:
    return [start + timedelta(days=k) for k in range(-before, after + 1)]
