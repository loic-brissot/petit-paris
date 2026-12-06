"""GTFS (metro + RER subset) → `transit/routes.json`, `stations.json`, `shapes.bin` and
`transit/{serviceDay}/{HH}.bin` (docs/formats.md §4).

- Trips are clipped to the stops inside the bake bbox plus one stop on each side, so trains enter
  and leave the scene between real stations. Shapes are cut to the span their trips use.
- Stops are placed on the shape by monotonic projection (GTFS has no shape_dist_traveled here).
- Depth: a shape vertex is underground when within `TUNNEL_SNAP` of an OSM `tunnel=yes` rail way;
  depth is per mode with `RAMP` metre ramps inside the tunnel at each portal.
"""

from __future__ import annotations

import itertools
import logging
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

import geopandas as gpd
import numpy as np
import polars as pl
import shapely

from ..formats import transit as fmt
from ..geo import CITY_ORIGIN
from . import BakeContext

log = logging.getLogger(__name__)

DEPTH = {"metro": -12.0, "rer": -25.0}
RAMP = 80.0
TUNNEL_SNAP = 15.0
MAX_SEGMENT = 20.0  # densify shapes so ramps and depth changes are smooth
ALIGN_MAX_MEDIAN = 10.0  # m, GTFS shape ↔ OSM track (per route)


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


# --- bake ----------------------------------------------------------------------------------------


def _natural(s: str) -> tuple:
    return tuple(int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s))


@dataclass
class TransitResult:
    service_days: list[str]
    trip_hours: dict[str, list[int]]
    alignment: dict[str, float]  # route short name → median shape ↔ OSM distance (m)
    stop_snap_p99: float  # m, platform → its projection on the shape


def bake_transit(ctx: BakeContext, days: list[date]) -> TransitResult:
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

    # Routes: metro by number, then RER A–E.
    routes_df = routes_df.filter(pl.col("route_id").is_in(set(trips["route_id"])))
    rows = sorted(
        routes_df.iter_rows(named=True),
        key=lambda r: (r["route_type"] != 1, _natural(r["route_short_name"] or "")),
    )
    routes: list[fmt.Route] = [
        {
            "id": r["route_id"],
            "short": r["route_short_name"] or "",
            "long": r["route_long_name"] or "",
            "mode": "metro" if r["route_type"] == 1 else "rer",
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
        tun = tunnel_mask(cut, tunnels, covered)
        d2 = cumlen(cut)
        z = depth_profile(d2, tun, DEPTH[route_mode[r]])
        keep = sparsify(z, orig, DEPTH[route_mode[r]])
        cut, z, covered, d2 = cut[keep], z[keep], covered[keep], d2[keep]
        local = np.column_stack([cut[:, 0] - CITY_ORIGIN[0], cut[:, 1] - CITY_ORIGIN[1], z])
        xyz_list.append(local)
        routes_of_shape.append(route_index[r])
        shape_offset[s] = lo
        shape_3d[s] = (d2, cumlen(local))
        if len(rail) and covered.any():
            align_by_route[routes[route_index[r]]["short"]].extend(
                alignment(cut[covered], rail.geometry)
            )
    shapes = fmt.Shapes.from_lists(shape_ids, routes_of_shape, xyz_list)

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

    ctx.write("transit/routes.json", fmt.dump_routes(routes))
    ctx.write("transit/stations.json", fmt.dump_stations(stations))
    ctx.write("transit/shapes.bin", fmt.write_shapes(shapes))

    # Hour files per service day.
    trip_hours: dict[str, list[int]] = {}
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
            # Sanitize: arrivals non-decreasing, arr ≤ dep ≤ next arr (formats.md §4.4).
            arr = np.maximum.accumulate(np.asarray(c["arr"], np.int64))
            nxt = np.append(arr[1:], np.iinfo(np.int64).max)
            dep = np.minimum(np.maximum(np.asarray(c["dep"], np.int64), arr), nxt)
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
    log.info("transit: %d routes, %d shapes, %d stations", len(routes), shapes.count, len(stations))
    return TransitResult(sorted(by_day), trip_hours, align, float(np.percentile(snap, 99)))


def _interp_xy(xy: np.ndarray, d: np.ndarray, at: float) -> np.ndarray:
    return np.array([np.interp(at, d, xy[:, 0]), np.interp(at, d, xy[:, 1])])


def service_days(start: date, before: int = 1, after: int = 7) -> list[date]:
    return [start + timedelta(days=k) for k in range(-before, after + 1)]
