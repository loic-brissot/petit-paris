"""Vélib' dock pad placement → `velib/placement.bin` (docs/formats.md §8).

GBFS points are often in the parking lane or mid-street. Each station is snapped to the nearest
drivable or cycleway edge, the pad is aligned with the edge's bearing and moved to the sidewalk:
half the street's width (`STREET_WIDTH`) + `KERB_GAP` from the centre line, on the side the GBFS
point is on. If the pad then overlaps a building it slides along the edge (then tries the other
side)."""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely import STRtree
from shapely.geometry import Polygon

from ..formats import velib as fmt
from ..geo import CITY_ORIGIN
from . import BakeContext
from .ground import STREET_WIDTH

log = logging.getLogger(__name__)

CYCLEWAY_WIDTH = 3.0  # m, `cycleway` is not in STREET_WIDTH (it has no ground polygon)
KERB_GAP = 1.5  # m from the street's edge to the pad's axis (half the pad width)
PAD_WIDTH = 3.0  # m; keep in sync with web/src/render/velib.ts
SNAP_MAX = 40.0  # m: farther from any street, the station is left to the client's fallback
SLIDE_MAX = 20.0  # m along the edge
SLIDE_STEP = 1.0


def pad_length(capacity: int) -> float:
    """Keep in sync with `padLength` in web/src/render/velib.ts."""
    return 4.0 + min(60, capacity) * 0.35


@dataclass(frozen=True)
class Placement:
    x: float
    y: float
    yaw: float  # [0, π)
    clear: bool  # False: every candidate overlapped a building


def _streets(roads: gpd.GeoDataFrame) -> tuple[np.ndarray, np.ndarray]:
    """Street centre lines (world metres) and their widths."""
    widths = {**STREET_WIDTH, "cycleway": CYCLEWAY_WIDTH}
    r = roads[roads["highway"].isin(widths)]
    if "tunnel" in r:
        r = r[r["tunnel"].fillna("no") == "no"]
    r = r[r.geom_type == "LineString"]
    origin = np.array(CITY_ORIGIN)
    lines = shapely.transform(r.geometry.values, lambda c: c - origin)
    return np.asarray(lines), r["highway"].map(widths).astype(float).to_numpy()


def _pad(cx: float, cy: float, yaw: float, length: float) -> Polygon:
    ux, uy = math.cos(yaw), math.sin(yaw)
    a, b = length / 2, PAD_WIDTH / 2
    return Polygon(
        [
            (cx + sx * a * ux - sy * b * uy, cy + sx * a * uy + sy * b * ux)
            for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1))
        ]
    )


def _frame(line: shapely.LineString, s: float) -> tuple[float, float, float, float] | None:
    """Point at arc length `s` and the unit tangent there."""
    q = line.interpolate(s)
    a, b = line.interpolate(max(0.0, s - 1.0)), line.interpolate(min(line.length, s + 1.0))
    tx, ty = b.x - a.x, b.y - a.y
    n = math.hypot(tx, ty)
    return None if n < 1e-9 else (q.x, q.y, tx / n, ty / n)


def place_station(
    x: float,
    y: float,
    capacity: int,
    line: shapely.LineString,
    width: float,
    buildings: np.ndarray,
    tree: STRtree | None,
) -> Placement | None:
    """Pad pose for the station at world `(x, y)` snapped to `line`. None for a degenerate line."""
    length = pad_length(capacity)
    s0 = line.project(shapely.Point(x, y))
    base = _frame(line, s0)
    if base is None:
        return None
    qx, qy, tx, ty = base
    side = 1 if (-ty) * (x - qx) + tx * (y - qy) >= 0 else -1  # left of travel direction
    offset = width / 2 + KERB_GAP
    deltas = [0.0]
    for k in range(1, int(SLIDE_MAX / SLIDE_STEP) + 1):
        deltas += [k * SLIDE_STEP, -k * SLIDE_STEP]
    best: tuple[float, Placement] | None = None
    for sd in (side, -side):
        for d in deltas:
            s = s0 + d
            if s < 0 or s > line.length:
                continue
            f = _frame(line, s)
            if f is None:
                continue
            px, py, ux, uy = f
            cx, cy = px - uy * offset * sd, py + ux * offset * sd
            yaw = math.atan2(uy, ux) % math.pi
            if np.float32(yaw) >= np.float32(math.pi):
                yaw = 0.0
            hit = 0.0
            if tree is not None:
                pad = _pad(cx, cy, yaw, length)
                idx = tree.query(pad, predicate="intersects")
                if len(idx):
                    hit = float(shapely.area(shapely.intersection(buildings[idx], pad)).sum())
            if hit == 0.0:
                return Placement(cx, cy, yaw, True)
            if best is None or hit < best[0]:
                best = (hit, Placement(cx, cy, yaw, False))
    # Nowhere free: the least-overlapping pose, else nothing (the client falls back to the point).
    return best[1] if best else None


def place_stations(
    stations: pd.DataFrame, roads: gpd.GeoDataFrame, buildings: gpd.GeoSeries | None
) -> fmt.VelibPlacement:
    """`stations`: `station_id`, world `x`, `y`, `capacity`. Stations farther than `SNAP_MAX` from a
    street are left out."""
    lines, widths = _streets(roads)
    bld = np.asarray(buildings.values) if buildings is not None else np.empty(0, object)
    if len(bld):
        origin = np.array(CITY_ORIGIN)
        bld = np.asarray(shapely.transform(bld, lambda c: c - origin))
    btree = STRtree(bld) if len(bld) else None
    ids: list[str] = []
    xy: list[tuple[float, float]] = []
    yaw: list[float] = []
    if len(lines):
        st = stations.sort_values("station_id").reset_index(drop=True)
        pts = shapely.points(st["x"].to_numpy(), st["y"].to_numpy())
        near = STRtree(lines).query_nearest(pts, max_distance=SNAP_MAX, all_matches=False)
        for i, j in zip(*near, strict=True):
            row = st.iloc[int(i)]
            p = place_station(
                float(row["x"]),
                float(row["y"]),
                int(row["capacity"]),
                lines[int(j)],
                float(widths[int(j)]),
                bld,
                btree,
            )
            if p is not None:
                ids.append(str(row["station_id"]))
                xy.append((p.x, p.y))
                yaw.append(p.yaw)
    return fmt.VelibPlacement(
        ids, np.asarray(xy, np.float32).reshape(-1, 2), np.asarray(yaw, np.float32)
    )


def bake_velib(ctx: BakeContext, roads: gpd.GeoDataFrame) -> dict:
    src = ctx.work / "velib_stations.parquet"
    if not src.exists():
        log.warning("velib: no %s (run `ingest --only velib-gbfs`); no placement table", src.name)
        return {"stations": 0}
    stations = pd.read_parquet(src)
    x0, y0, x1, y1 = ctx.area.bake_bbox_l93
    stations = stations.assign(x=stations["x"] - CITY_ORIGIN[0], y=stations["y"] - CITY_ORIGIN[1])
    stations = stations[
        stations["x"].between(x0 - CITY_ORIGIN[0], x1 - CITY_ORIGIN[0])
        & stations["y"].between(y0 - CITY_ORIGIN[1], y1 - CITY_ORIGIN[1])
    ]
    buildings = gpd.read_parquet(ctx.work / "buildings.parquet").geometry
    placement = place_stations(stations, roads, buildings)
    ctx.write(fmt.PLACEMENT_PATH, fmt.write_placement(placement))
    log.info("velib: %d of %d stations placed", placement.count, len(stations))
    return {"stations": placement.count, "candidates": len(stations)}
