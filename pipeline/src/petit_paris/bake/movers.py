"""Ambient movers (M1-PLAN §5.4, formats.md §5): route libraries per mode and tile, calibrated
demand (`movers/demand.json`) and pedestrian spawns (`peds/{tile}.bin`).

Car / bike
  1. Route library: from random graph vertices in each area tile to random destinations in the bake
     bbox (`MIN_TRIP`–`MAX_TRIP` crow-fly), shortest path by cost.
  2. Counters are matched to graph edges (road segments by overlap, bike counters by proximity).
  3. Calibration (IPF-style multiplicative updates): each route carries a flow x_k (departures /
     hour, average weekday hour). Model edge flow = Σ x_k over routes using the edge. Each step
     multiplies x_k by the geometric mean of target/model over the counted edges it crosses; routes
     crossing no counter follow the global median ratio. Tile rate R_t = Σ x_k, weight w_k ∝ x_k.

Density (M1.1 §1.1)
  Cars, bikes and pedestrians on screen follow one display density D[dayType][tile][h]: cars = D,
  bikes = 2 D (private bikes + the client's live Vélib' layer, see `VELIB_SHARE`), walkers = 10 D.
  D's tile pattern is the mean of the car and bike calibrated flows, its hourly shape the mean of
  the car and bike counter profiles, and its scale puts `CAR_PEAK` cars on screen across the area at
  the busiest hour. Departure rates are then D × ratio / mean trip duration, so the ratio holds in
  every tile at every hour wherever the mode has routes. D is handed to `bake_pedestrians` through
  `work/movers_density.npy`.

Walk
  Spawns are station entrances (ridership × hourly profile, split among the station's entrances,
  scaled so the busiest tile peaks at `PED_PEAK_PER_TILE` walkers) and POIs (a generic curve at
  `POI_RATE` display walkers / hour). That fixes the mix between spawns; each tile's rates are then
  rescaled hour by hour to 10 D. Each spawn gets `WALK_ROUTES` short routes.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from ..areas import ztl_paris_centre
from ..calendar import DAY_TYPES
from ..formats import movers as fmt
from ..geo import CITY_ORIGIN, Tile, tile_of
from . import BakeContext
from .graph import Graph, build_graph

log = logging.getLogger(__name__)

HOUR_PERIOD = [0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 2, 2, 3, 3, 3, 3, 2, 2, 0, 0]
SPEED_FACTOR = {  # night, amPeak, midday, pmPeak
    "car": [1.25, 0.7, 0.9, 0.65],
    "bike": [1.05, 1.0, 1.0, 0.97],
    "walk": [1.0, 1.05, 1.0, 1.0],
}
ROUTES_PER_TILE = {"car": 90, "bike": 60}  # sized for §3 of M2-PLAN (35–45 MB city-wide)
# Counters give real flows; the client shows a fraction of them. One display density D (cars on
# screen per tile and hour) drives all modes: cars D, bikes 2 D, walkers 10 D. At the busiest hour
# `CAR_PEAK` cars are on screen across the area (client caps: cars 800, bikes 1 600, pedestrians
# 8 000 — web/src/sim/layout.ts).
CAR_PEAK = 700
# ... over the slice's 30 tiles (M1.1). City-wide the peak is held by the 30 busiest tiles, so the
# density per tile stays the slice's and the client's caps (served nearest first) bound the rest.
REF_TILES = 30
DENSITY_RATIO = {"car": 1.0, "bike": 2.0, "walk": 10.0}
# Share of the bike target the client's live Vélib' layer supplies; the baked private bikes make up
# the rest, so private + Vélib' together match 2 D.
VELIB_SHARE = 0.2
# Relative mix of spawns: the busiest tile's station walkers at its busiest hour, before the tile
# is rescaled to 10 D.
PED_PEAK_PER_TILE = 250
SIMPLIFY = 1.5  # m, route polylines
MIN_TRIP, MAX_TRIP = (
    {"car": 600, "bike": 500, "walk": 120},
    {"car": 4500, "bike": 3500, "walk": 700},
)
WALK_ROUTES = 4
PRIOR_RATE = {"car": 300.0, "bike": 60.0}  # departures / hour / tile before calibration
POI_RATE = 3.0  # display walkers / hour / POI at the curve's mean
MAX_POIS_PER_TILE = 60
# Generic hourly walking curve (weekday), used for POIs and when a station has no profile.
WALK_CURVE = np.array(
    [0.2, 0.1, 0.05, 0.05, 0.1, 0.3, 0.8, 1.4, 1.8, 1.3, 1.1, 1.3, 1.6, 1.5, 1.3, 1.3, 1.5, 1.9,
     2.0, 1.6, 1.2, 0.9, 0.6, 0.4]
)  # fmt: skip
FALLBACK_PROFILE = {  # generic counter shape when counters are missing or broken
    "car": np.array([0.4, 0.25, 0.2, 0.2, 0.3, 0.6, 1.1, 1.5, 1.6, 1.4, 1.2, 1.2, 1.2, 1.2, 1.25,
                     1.3, 1.4, 1.5, 1.5, 1.3, 1.0, 0.8, 0.7, 0.55]),
    "bike": np.array([0.15, 0.08, 0.05, 0.05, 0.1, 0.3, 0.9, 2.0, 2.6, 1.5, 0.9, 0.9, 1.0, 1.0, 1.0,
                      1.1, 1.4, 2.2, 2.6, 1.7, 1.0, 0.7, 0.5, 0.3]),
}  # fmt: skip
DAY_FACTOR = {"weekday": 1.0, "saturday": 0.85, "sunday_holiday": 0.7}


@dataclass
class Route:
    tile: str
    edges: list[int]
    xy: np.ndarray
    length: float
    duration: float  # free-flow seconds
    origin: int | None = None  # walk: spawn index


def _seeded(*keys: object) -> np.random.Generator:
    import zlib

    return np.random.default_rng(zlib.crc32(":".join(map(str, keys)).encode()))


def _tile_of_xy(x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """World xy → tile ids."""
    return np.array(
        [tile_of(a + CITY_ORIGIN[0], b + CITY_ORIGIN[1]).id for a, b in zip(x, y, strict=True)]
    )


def through_restricted(restricted) -> bool:
    """True when a restricted edge (local access / ZTL) lies strictly inside the route, i.e. is not
    in the run of restricted edges that starts or ends it: the car would be driving through."""
    restricted = list(map(bool, restricted))
    n = len(restricted)
    lo = 0
    while lo < n and restricted[lo]:
        lo += 1
    hi = n
    while hi > lo and restricted[hi - 1]:
        hi -= 1
    return any(restricted[lo:hi])


DEST_TRIES = 8  # destinations tried per origin before the origin is dropped


def _annulus(
    vx: np.ndarray, vy: np.ndarray, tree: shapely.STRtree | None, o: int, lo: float, hi: float
) -> np.ndarray:
    """Sorted vertex indices at crow-fly distance [lo, hi] from vertex `o` (`tree` narrows the
    search for short trips; the result is the same set either way)."""
    if tree is not None:
        cand = np.sort(tree.query(shapely.Point(vx[o], vy[o]), predicate="dwithin", distance=hi))
        d = np.hypot(vx[cand] - vx[o], vy[cand] - vy[o])
        return cand[(d >= lo) & (d <= hi)]
    d = np.hypot(vx - vx[o], vy - vy[o])
    return np.flatnonzero((d >= lo) & (d <= hi))


def route_library(gr: Graph, tiles: list[str], n_per_tile: int, mode: str) -> list[Route]:
    g = gr.g
    restricted = np.asarray(g.es["restricted"], bool)
    vx, vy = np.array(g.vs["x"]), np.array(g.vs["y"])
    vtile = _tile_of_xy(vx, vy)
    by_tile = pd.Series(np.arange(len(vtile))).groupby(vtile).indices if len(vtile) else {}
    cost = g.es["cost"]
    cost_a = np.asarray(cost, float)
    lengths = np.array(g.es["length"])
    out: list[Route] = []
    for tile in tiles:
        rng = _seeded(mode, tile)
        cand = np.sort(by_tile.get(tile, np.zeros(0, int)))
        if len(cand) == 0:
            continue
        # Small tiles have few graph vertices: reuse origins (destinations differ).
        origins = rng.choice(cand, size=n_per_tile, replace=len(cand) < n_per_tile)
        for o in origins:
            ok = _annulus(vx, vy, None, int(o), MIN_TRIP[mode], MAX_TRIP[mode])
            if len(ok) == 0:
                continue
            dests = rng.choice(ok, size=min(DEST_TRIES, len(ok)), replace=False)
            # One Dijkstra per origin; take the first destination whose path is acceptable.
            paths_ = g.get_shortest_paths(
                int(o), [int(d) for d in dests], weights=cost, output="epath"
            )
            path = next((p for p in paths_ if p and not through_restricted(restricted[p])), None)
            if not path:
                continue
            xy = gr.path_polyline(path)
            ln = float(lengths[path].sum())
            out.append(Route(tile, path, xy, ln, float(cost_a[path].sum())))
    return out


def _edge_dirs(gr: Graph) -> tuple[np.ndarray, np.ndarray]:
    """Per edge: midpoint (Lambert-93) and unit direction (first → last vertex)."""
    a = np.array([e[0] for e in gr.geom])
    b = np.array([e[-1] for e in gr.geom])
    mids = np.array([e[len(e) // 2] if len(e) > 2 else e.mean(axis=0) for e in gr.geom])
    d = b - a
    d /= np.maximum(np.linalg.norm(d, axis=1, keepdims=True), 1e-9)
    return mids + CITY_ORIGIN, d


def match_road_counters(
    gr: Graph, segments: gpd.GeoDataFrame, tol: float = 8.0, min_cos: float = 0.85
) -> dict[str, list[int]]:
    """Counter segment id → graph edges lying along it: edge midpoint within `tol` of the
    segment and edge roughly parallel to it (either direction: counters on two-way streets count
    both)."""
    mids, dirs = _edge_dirs(gr)
    tree = shapely.STRtree(shapely.points(mids))
    out: dict[str, list[int]] = {}
    for sid, geom in zip(segments["iu_ac"], segments.geometry, strict=True):
        if geom is None or geom.is_empty:
            continue
        hits = tree.query(geom, predicate="dwithin", distance=tol)
        if not len(hits):
            continue
        keep = []
        for h in hits:
            # Local segment direction at the projection of the edge midpoint.
            t = geom.project(shapely.Point(mids[h]))
            p0 = np.asarray(geom.interpolate(max(t - 5, 0)).coords[0])[:2]
            p1 = np.asarray(geom.interpolate(min(t + 5, geom.length)).coords[0])[:2]
            sd = p1 - p0
            n = np.linalg.norm(sd)
            if n > 0 and abs(float(np.dot(sd / n, dirs[h]))) >= min_cos:
                keep.append(int(h))
        if keep:
            out[str(sid)] = keep
    return out


def match_bike_counters(
    gr: Graph, sites: gpd.GeoDataFrame, tol: float = 20.0
) -> dict[str, list[int]]:
    """Bike counter (one per direction) → bike edges within `tol` of it."""
    mids, _ = _edge_dirs(gr)
    tree = shapely.STRtree(shapely.points(mids))
    out = {}
    for sid, p in zip(sites["id_compteur"], sites.geometry, strict=True):
        hits = tree.query(p, predicate="dwithin", distance=tol)
        if len(hits):
            out[str(sid)] = [int(h) for h in hits]
    return out


def _incidence(
    route_edges: list[set[int]], counters: dict[str, list[int]], ids: list[str]
) -> tuple[np.ndarray, np.ndarray]:
    """Sparse (counter index, route index) pairs: route k crosses an edge of counter c (once per
    pair, however many of c's edges it uses)."""
    ce = [(e, c) for c, cid in enumerate(ids) for e in set(counters[cid])]
    if not ce or not route_edges:
        return np.zeros(0, np.int64), np.zeros(0, np.int64)
    ce_a = np.array(ce, np.int64)
    sizes = np.fromiter((len(es) for es in route_edges), np.int64, len(route_edges))
    re_e = np.fromiter((e for es in route_edges for e in es), np.int64, int(sizes.sum()))
    re_k = np.repeat(np.arange(len(route_edges)), sizes)
    m = pd.DataFrame({"e": re_e, "k": re_k}).merge(
        pd.DataFrame({"e": ce_a[:, 0], "c": ce_a[:, 1]}), on="e"
    )
    m = m.drop_duplicates(["c", "k"]).sort_values(["c", "k"])
    return m["c"].to_numpy(np.int64), m["k"].to_numpy(np.int64)


def _misfit(model: np.ndarray, tgt: np.ndarray) -> tuple[float, dict[str, float]]:
    a = np.abs(np.log(np.maximum(model, 1e-12) / tgt))
    return float(np.median(a)), {
        "median_abs_log": round(float(np.median(a)), 3),
        "p90_abs_log": round(float(np.quantile(a, 0.9)), 3),
        "within_50pct": round(float(np.mean(a <= np.log(1.5))), 3),
    }


@dataclass
class Fit:
    x: np.ndarray  # route flows
    err: float  # median |log(model / target)| over the counters used
    stats: dict  # misfit stats, counters used, method


def calibrate_fit(
    route_edges: list[set[int]],
    counters: dict[str, list[int]],
    targets: dict[str, float],
    prior: np.ndarray,
    iterations: int = 100,
    damping: float = 0.7,
) -> Fit:
    """Multiplicative (IPF-style) fit of route flows `x` (prior as start) so that, for every
    counter c, Σ_{k uses an edge of c} x_k ≈ targets[c]. Sparse: cost ∝ (counter, route) pairs."""
    ids = [c for c in counters if c in targets and targets[c] > 0]
    ci, rk = _incidence(route_edges, counters, ids)
    used = np.unique(ci)
    x = prior.astype(float).copy()
    if not len(used):
        return Fit(x, float("nan"), {"counters_used": 0, "method": "none"})
    # Re-index to the counters some route crosses.
    remap = np.full(len(ids), -1, np.int64)
    remap[used] = np.arange(len(used))
    ci = remap[ci]
    tgt = np.array([targets[ids[c]] for c in used])
    nc, nr = len(used), len(x)
    cnt = np.bincount(rk, minlength=nr)
    for _ in range(iterations):
        model = np.bincount(ci, weights=x[rk], minlength=nc)
        lr = np.log(tgt / np.maximum(model, 1e-9))
        logr = np.bincount(rk, weights=lr[ci], minlength=nr)
        step = np.where(cnt > 0, logr / np.maximum(cnt, 1), np.median(lr))
        x *= np.exp(damping * step)
    model = np.bincount(ci, weights=x[rk], minlength=nc)
    err, st = _misfit(model, tgt)
    return Fit(x, err, {**st, "counters_used": nc, "method": "ipf"})


def calibrate(
    route_edges: list[set[int]],
    counters: dict[str, list[int]],
    targets: dict[str, float],
    prior: np.ndarray,
    iterations: int = 100,
    damping: float = 0.7,
) -> tuple[np.ndarray, float]:
    """`calibrate_fit` → (x, misfit), misfit = median |log(model / target)| (0 = perfect)."""
    f = calibrate_fit(route_edges, counters, targets, prior, iterations, damping)
    return f.x, f.err


def district_scaling(
    route_edges: list[set[int]],
    counters: dict[str, list[int]],
    targets: dict[str, float],
    prior: np.ndarray,
    route_district: np.ndarray,
) -> Fit:
    """Fallback when IPF converges badly (M2-PLAN §10): one factor per district (the origin tile's
    2 km supertile, about an arrondissement), the median target / model ratio of the counters the
    district's routes cross; districts with no counter take the global median."""
    ids = [c for c in counters if c in targets and targets[c] > 0]
    ci, rk = _incidence(route_edges, counters, ids)
    x = prior.astype(float).copy()
    if not len(ci):
        return Fit(x, float("nan"), {"counters_used": 0, "method": "none"})
    tgt = np.array([targets[c] for c in ids])
    model = np.bincount(ci, weights=x[rk], minlength=len(ids))
    used = model > 0
    ratio = np.where(used, tgt / np.maximum(model, 1e-12), np.nan)
    glob = float(np.nanmedian(ratio))
    pairs = pd.DataFrame({"d": route_district[rk], "r": ratio[ci]}).dropna()
    per = pairs.groupby("d")["r"].median()
    f = pd.Series(route_district).map(per).fillna(glob).to_numpy(float)
    x *= f
    model = np.bincount(ci, weights=x[rk], minlength=len(ids))[used]
    err, st = _misfit(model, tgt[used])
    return Fit(x, err, {**st, "counters_used": int(used.sum()), "method": "district"})


# IPF is kept when its median misfit is at most this (|log| 0.35 ≈ ±42 %) and no worse than the
# district fallback; else the fallback wins (M2-PLAN §10).
IPF_MAX_MISFIT = 0.35


def _district(tile: str) -> str:
    t = Tile.from_id(tile)
    return f"{t.i // 4}_{t.j // 4}"


def hourly_profile(prof: pd.DataFrame, key: str, mode: str) -> np.ndarray:
    """Mean counter profile → P[dayType][hour], normalized so weekday hours average to 1. Falls
    back to a generic curve when counters look broken (too few, or a flat/empty profile)."""
    p = np.zeros((3, 24))
    ok = False
    if len(prof) and prof[key].nunique() >= 2:
        norm = prof.copy()
        wk = norm[norm["day_type"] == "weekday"].groupby(key)["mean"].mean()
        norm = norm[norm[key].isin(wk[wk > 0].index)]
        norm["rel"] = norm["mean"] / norm[key].map(wk)
        g = norm.groupby(["day_type", "hour"])["rel"].mean()
        for d, dt in enumerate(DAY_TYPES):
            for h in range(24):
                p[d, h] = g.get((dt, h), np.nan)
        ok = bool(np.isfinite(p).all() and p[0].std() > 0.1 and (p > 0).all())
    if not ok:
        log.warning("%s counters unusable, using the generic hourly curve", mode)
        base = FALLBACK_PROFILE[mode]
        p = np.stack([base * DAY_FACTOR[dt] for dt in DAY_TYPES])
    return p / p[0].mean()


def _mode_factor(mode: str) -> float:
    """Mean speed factor over the day, to turn free-flow durations into typical ones."""
    f = np.array(SPEED_FACTOR[mode])[HOUR_PERIOD]
    return float(f.mean())


def _speed(mode: str, r: Route) -> float:
    return max(r.length / max(r.duration, 1e-6), 0.5)


def _write_routes(
    ctx: BakeContext, mode: str, tile: str, routes: list[Route], weights: np.ndarray
) -> None:
    m = fmt.MoverRoutes.from_lists(
        mode,
        tile,
        [r.xy for r in routes],
        [_speed(mode, r) for r in routes],
        [SPEED_FACTOR[mode]] * len(routes),
        list(weights),
        [r.origin for r in routes] if mode == "walk" else None,
    )
    ctx.write(f"movers/{mode}/{tile}.bin", fmt.write_mover_routes(m))


def _dedupe(xy: np.ndarray) -> np.ndarray:
    """Drop repeated vertices and simplify (`SIMPLIFY` m)."""
    keep = np.concatenate([[True], np.linalg.norm(np.diff(xy, axis=0), axis=1) > 1e-3])
    xy = xy[keep]
    if len(xy) > 2:
        xy = np.asarray(shapely.simplify(shapely.linestrings(xy), SIMPLIFY).coords)
    return xy


def display_density(
    shares: dict[str, np.ndarray],
    profiles: dict[str, np.ndarray],
    peak: float = CAR_PEAK,
    ref_tiles: int = REF_TILES,
) -> np.ndarray:
    """The display density D[dayType][tile][hour] = cars on screen: tile pattern = mean of the
    modes' flow shares (a tile with no routes in some mode gets 0, so every ratio holds where it is
    shown), hourly shape = mean of the modes' counter profiles, scaled so that at the busiest hour
    the `ref_tiles` busiest tiles hold `peak` cars (on the 30-tile slice: all of them)."""
    w = np.mean([shares[m] for m in shares], axis=0)
    w = np.where(np.all([shares[m] > 0 for m in shares], axis=0), w, 0.0)
    shape = np.mean([profiles[m] for m in profiles], axis=0)  # (3, 24)
    d = shape[:, None, :] * (w / max(w.sum(), 1e-12))[None, :, None]
    top = np.sort(d, axis=1)[:, ::-1][:, :ref_tiles].sum(axis=1)  # (3, 24)
    return d * (peak / max(float(top.max()), 1e-12))


def bake_vehicles(ctx: BakeContext, roads: gpd.GeoDataFrame) -> dict:
    tiles = ctx.area.tile_ids
    tindex = {t: i for i, t in enumerate(tiles)}
    report = {}
    fit = {}
    for mode in ("car", "bike"):
        t0 = time.perf_counter()
        gr = build_graph(roads, mode, ztl_paris_centre() if mode == "car" else None)
        t1 = time.perf_counter()
        routes = route_library(gr, tiles, ROUTES_PER_TILE[mode], mode)
        for r in routes:
            r.xy = _dedupe(r.xy)
        routes = [r for r in routes if len(r.xy) >= 2]
        t2 = time.perf_counter()
        if mode == "car":
            prof = pd.read_parquet(ctx.work / "road_profile.parquet")
            seg = gpd.read_parquet(ctx.work / "road_segments.parquet")
            counters, key, n_src = match_road_counters(gr, seg), "iu_ac", len(seg)
        else:
            prof = pd.read_parquet(ctx.work / "bike_profile.parquet")
            sites = gpd.read_parquet(ctx.work / "bike_sites.parquet")
            counters, key, n_src = match_bike_counters(gr, sites), "id_compteur", len(sites)
        prof[key] = prof[key].astype(str)
        wk = prof[prof["day_type"] == "weekday"].groupby(key)["mean"].mean()
        targets = {c: float(v) for c, v in wk.items()}
        rt = np.array([tindex[r.tile] for r in routes], np.int64)
        n_tile = np.bincount(rt, minlength=len(tiles))
        prior = PRIOR_RATE[mode] / n_tile[rt]
        edges = [set(r.edges) for r in routes]
        res = calibrate_fit(edges, counters, targets, prior)
        if not res.err <= IPF_MAX_MISFIT:
            alt = district_scaling(
                edges, counters, targets, prior, np.array([_district(r.tile) for r in routes])
            )
            log.warning(
                "movers %s: IPF misfit %.3f > %.2f, district scaling gives %.3f",
                mode,
                res.err,
                IPF_MAX_MISFIT,
                alt.err,
            )
            if not alt.err >= res.err:
                res = alt
        x = res.x
        t3 = time.perf_counter()
        P = hourly_profile(prof, key, mode)
        dur_h = np.array([r.duration / _mode_factor(mode) for r in routes]) / 3600
        rate_t = np.bincount(rt, weights=x, minlength=len(tiles))
        conc_t = np.bincount(rt, weights=x * dur_h, minlength=len(tiles))
        fit[mode] = {"routes": routes, "rt": rt, "x": x, "P": P, "rate_t": rate_t, "conc_t": conc_t}
        report[mode] = {
            "graph_edges": gr.g.ecount(),
            "routes": len(routes),
            "counters": n_src,
            "counters_matched": len(counters),
            "calibration_median_abs_log": round(res.err, 3),
            "calibration": res.stats,
            "seconds": {
                "graph": round(t1 - t0, 1),
                "routes": round(t2 - t1, 1),
                "calibration": round(t3 - t2, 1),
            },
        }

    # One display density for all modes (module docstring).
    shares = {m: f["conc_t"] / max(f["conc_t"].sum(), 1e-12) for m, f in fit.items()}
    density = display_density(shares, {m: f["P"] for m, f in fit.items()})
    np.save(ctx.work / "movers_density.npy", density)
    rates: dict[str, dict[str, list[list[float]]]] = {}
    for mode, f in fit.items():
        routes, x, rt = f["routes"], f["x"], f["rt"]
        # Mean trip time in the tile (h): departures/h × this = movers on screen.
        trip_h = np.where(f["rate_t"] > 0, f["conc_t"] / np.maximum(f["rate_t"], 1e-12), 1.0)
        ratio = DENSITY_RATIO[mode] * (1 - VELIB_SHARE if mode == "bike" else 1.0)
        rate = ratio * density / trip_h[None, :, None]  # (3, T, 24) departures per hour
        rate[:, f["rate_t"] <= 0, :] = 0.0
        rates[mode] = {
            dt: [[round(float(v), 3) for v in rate[d, i]] for i in range(len(tiles))]
            for d, dt in enumerate(DAY_TYPES)
        }
        by_tile = pd.Series(np.arange(len(routes))).groupby(rt).indices
        for i, t in enumerate(tiles):
            idx = list(by_tile.get(i, []))
            tot = float(x[idx].sum()) if idx else 0.0
            w = x[idx] / tot if tot > 0 else np.ones(len(idx))
            _write_routes(ctx, mode, t, [routes[k] for k in idx], w)
        report[mode]["departures_per_hour_weekday_mean"] = round(
            float(rate[0].sum(axis=0).mean()), 1
        )
        report[mode]["peak_on_screen"] = round(
            float((rate * trip_h[None, :, None]).sum(axis=1).max()), 1
        )
        log.info("movers %s: %s", mode, report[mode])
    demand = {"schema": 1, "hourPeriod": HOUR_PERIOD, "tiles": tiles, "rates": rates}
    ctx.write("movers/demand.json", fmt.dump_demand(demand))
    return report


def _station_hourly(daily: pd.DataFrame, prof: pd.DataFrame, zdc: int) -> np.ndarray:
    """(3, 24) entries/hour for one stop area; generic curve where the profile is missing."""
    out = np.zeros((3, 24))
    for d, dt in enumerate(DAY_TYPES):
        n = daily[(daily["id_zdc"] == zdc) & (daily["day_type"] == dt)]["daily"]
        if n.empty:
            continue
        frac = np.zeros(24)
        p = prof[(prof["id_zdc"] == zdc) & (prof["day_type"] == dt)]
        if len(p):
            frac[p["hour"].to_numpy()] = p["frac"].to_numpy()
        else:
            frac = WALK_CURVE / WALK_CURVE.sum()
        out[d] = float(n.iloc[0]) * frac
    return out


def bake_pedestrians(ctx: BakeContext, roads: gpd.GeoDataFrame, stations_l93: pd.DataFrame) -> dict:
    """`stations_l93`: GTFS parent stations (stop_id 'IDFM:<zdc>', x, y in Lambert-93)."""
    gr = build_graph(roads, "walk")
    g = gr.g
    vx, vy = np.array(g.vs["x"]), np.array(g.vs["y"])
    vtree = shapely.STRtree(shapely.points(np.column_stack([vx, vy])))
    cost = g.es["cost"]
    ent = pd.read_parquet(ctx.work / "entrances.parquet")
    ent = ent[ent["entry"] | ent["exit"]]
    daily = pd.read_parquet(ctx.work / "ridership_daily.parquet")
    prof = pd.read_parquet(ctx.work / "ridership_profile.parquet")
    pois = gpd.read_parquet(ctx.work / "osm_pois.parquet")

    # Entrance → nearest station (within 400 m); a station's flow is split among its entrances.
    st = stations_l93.copy()
    st["zdc"] = st["stop_id"].str.extract(r"(\d+)$")[0].astype(np.int64)
    st_tree = shapely.STRtree(shapely.points(st[["x", "y"]].to_numpy()))
    e_pts = shapely.points(ent[["x", "y"]].to_numpy())
    ent_idx, st_idx = st_tree.query_nearest(e_pts, max_distance=400, all_matches=False)
    ent = ent.iloc[ent_idx].assign(zdc=st["zdc"].to_numpy()[st_idx])
    per_station = ent.groupby("zdc").size()
    hourly = {z: _station_hourly(daily, prof, z) for z in per_station.index}

    curve = WALK_CURVE / WALK_CURVE.mean()
    tiles = ctx.area.tile_ids
    report: dict = {"spawns": 0, "routes": 0}
    built = []
    for tile in tiles:
        t = Tile.from_id(tile)
        x0, y0, x1, y1 = t.bounds_l93
        e = ent[(ent["x"] >= x0) & (ent["x"] < x1) & (ent["y"] >= y0) & (ent["y"] < y1)]
        xy, rate, kind = [], [], []
        for row in e.itertuples():
            xy.append((row.x, row.y))
            rate.append(hourly[row.zdc] / per_station[row.zdc] * 2)  # entries + exits, real
            kind.append(0)
        p = pois.cx[x0:x1, y0:y1]
        if len(p) > MAX_POIS_PER_TILE:
            p = p.iloc[
                np.sort(_seeded("pois", tile).choice(len(p), MAX_POIS_PER_TILE, replace=False))
            ]
        for geom in p.geometry:
            xy.append((geom.x, geom.y))
            rate.append(np.stack([curve * POI_RATE * DAY_FACTOR[dt] for dt in DAY_TYPES]))
            kind.append(1)
        routes: list[Route] = []
        rng = _seeded("walk", tile)
        keep_xy, keep_rate, keep_kind = [], [], []
        for (px, py), r, k in zip(xy, rate, kind, strict=True):
            o = int(vtree.query_nearest(shapely.Point(px - CITY_ORIGIN[0], py - CITY_ORIGIN[1]))[0])
            ok = _annulus(vx, vy, vtree, o, MIN_TRIP["walk"], MAX_TRIP["walk"])
            if len(ok) == 0:
                continue
            spawn = len(keep_xy)
            made = 0
            dests = rng.choice(ok, size=min(WALK_ROUTES, len(ok)), replace=False)
            for path in g.get_shortest_paths(
                o, [int(d) for d in dests], weights=cost, output="epath"
            ):
                if not path:
                    continue
                line = _dedupe(
                    np.concatenate(
                        [[[px - CITY_ORIGIN[0], py - CITY_ORIGIN[1]]], gr.path_polyline(path)]
                    )
                )
                ln = float(np.linalg.norm(np.diff(line, axis=0), axis=1).sum())
                if len(line) < 2:
                    continue
                routes.append(Route(tile, path, line, ln, ln / 1.3, origin=spawn))
                made += 1
            if made:
                keep_xy.append((px - CITY_ORIGIN[0], py - CITY_ORIGIN[1]))
                keep_rate.append(r)
                keep_kind.append(k)
        built.append((t, keep_xy, keep_rate, keep_kind, routes))

    # Scale station flows (real people) to display walkers: concurrency = rate × walk duration.
    def spawn_dur(kind_: list, routes_: list[Route]) -> np.ndarray:
        dur = np.zeros(len(kind_))
        n = np.zeros(len(kind_))
        for r in routes_:
            dur[r.origin] += r.duration / 3600
            n[r.origin] += 1
        return dur / np.maximum(n, 1)

    peak = 0.0
    for _t, _xy, rate_, kind_, routes_ in built:
        if not routes_:
            continue
        dur = spawn_dur(kind_, routes_)
        k0 = np.asarray(kind_) == 0
        if k0.any():
            conc = (np.asarray(rate_)[k0] * dur[k0, None, None]).sum(axis=0)
            peak = max(peak, float(conc.max()))
    scale = PED_PEAK_PER_TILE / peak if peak > 0 else 1.0
    # Then fit each tile to the shared display density: walkers on screen = 10 D, hour by hour.
    density = np.load(ctx.work / "movers_density.npy")  # (3, tiles, 24), from bake_vehicles
    fits = []
    for t, xy_, rate_, kind_, routes_ in built:
        r = np.asarray(rate_, np.float32).reshape(-1, 3, 24).copy()
        r[np.asarray(kind_, np.uint8) == 0] *= scale
        if routes_ and len(r):
            dur = spawn_dur(kind_, routes_)[:, None, None]
            conc = (r * dur).sum(axis=0)  # (3, 24)
            # Hours where no spawn has a profile (a station's ridership is zero then): fall back
            # to the tile's mean spawn mix so walkers still follow the density.
            gap = conc <= 1e-9
            if gap.any() and not gap.all():
                mix = r.mean(axis=(1, 2), keepdims=True)
                r = np.where(gap[None], mix, r)
                conc = (r * dur).sum(axis=0)
            target = DENSITY_RATIO["walk"] * density[:, tiles.index(t.id), :]
            r *= np.where(conc > 1e-9, target / np.maximum(conc, 1e-9), 0.0)[None].astype(
                np.float32
            )
        fits.append(r)
        peds = fmt.PedSpawns(
            t.i, t.j, np.asarray(xy_, np.float32).reshape(-1, 2), r, np.asarray(kind_, np.uint8)
        )
        ctx.write(f"peds/{t.id}.bin", fmt.write_peds(peds))
        _write_routes(ctx, "walk", t.id, routes_, np.ones(len(routes_)))
        report["spawns"] += peds.count
        report["routes"] += len(routes_)
    report["station_scale"] = round(scale, 5)
    log.info("movers walk: %s", report)
    return report
