"""OSM roads → routable graphs per mode (drive / bike / walk) with igraph.

Ways are split at every node shared with another way (OSM node ids, from `osm_roads.nodes`), so
the graph topology is exact. Each directed edge carries its polyline (world xy), length and a cost
(seconds, with per-mode preferences)."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

import geopandas as gpd
import igraph as ig
import numpy as np
import shapely

from ..geo import CITY_ORIGIN

DRIVE_SPEED = {  # m/s, free flow
    "motorway": 16.0, "trunk": 14.0, "primary": 11.0, "secondary": 10.0, "tertiary": 8.5,
    "motorway_link": 11.0, "trunk_link": 10.0, "primary_link": 9.0, "secondary_link": 8.0,
    "tertiary_link": 7.5, "unclassified": 7.0, "residential": 6.5, "living_street": 3.0,
    "service": 4.0,
}  # fmt: skip
BIKE_ROADS = {
    "primary", "secondary", "tertiary", "primary_link", "secondary_link", "tertiary_link",
    "unclassified", "residential", "living_street", "service", "cycleway", "track",
}  # fmt: skip
BIKE_SHARED = {"path", "footway", "pedestrian", "bridleway"}  # only with bicycle=yes|designated
WALK_ROADS = {
    "primary", "secondary", "tertiary", "primary_link", "secondary_link", "tertiary_link",
    "unclassified", "residential", "living_street", "service", "pedestrian", "footway", "path",
    "steps", "cycleway", "track",
}  # fmt: skip
MODES = ("car", "bike", "walk")
# Car ways open only to local traffic (destination / delivery, "Paris Centre" ZTL streets) or lying
# in the ZTL: a car may use them only at the start and end of its trip, so routing makes them
# expensive and `bake.movers` rejects routes that cross them in the middle.
RESTRICTED_FACTOR = 6.0
CAR_ACCESS_KEYS = ("motorcar", "motor_vehicle", "vehicle", "access")  # most specific first
_OPEN = {"yes", "designated", "permissive", "official"}
_LOCAL = {"destination", "delivery"}
BIKE_SPEED = 4.5
WALK_SPEED = 1.3


def _yes(v) -> bool:
    return v in ("yes", "designated", "permissive", "official")


def _bike_factor(r) -> float:
    """Cost multiplier (lower = preferred) for cyclists."""
    hw = r["highway"]
    if hw == "cycleway" or any(
        (r.get(k) or "").startswith(("track", "lane", "separate"))
        for k in ("cycleway", "cycleway:left", "cycleway:right", "cycleway:both")
    ):
        return 0.7
    if hw in ("primary", "primary_link", "trunk"):
        return 1.6
    if hw in ("secondary", "secondary_link"):
        return 1.3
    if hw in BIKE_SHARED:
        return 1.2
    return 1.0


def _tokens(v) -> set[str]:
    return {t.strip() for t in str(v).split(";")} if v else set()


def _conditionally_closed(r) -> bool:
    """`<key>:conditional = no @ (...)` on a car key: the way is closed at some hour (the sim runs
    all day, so it is dropped: school streets, Paris Respire)."""
    for k in CAR_ACCESS_KEYS:
        v = r.get(f"{k}:conditional")
        if v and any(c.strip().startswith(("no @", "private @")) for c in str(v).split(";")):
            return True
    return False


def car_access(r) -> str:
    """ "open", "local" (destination / delivery only) or "closed" for cars. The most specific key
    present decides (motorcar > motor_vehicle > vehicle > access); a way is open to cars when it
    carries a `yes`-like token, local for `destination` / `delivery`, else closed."""
    hw = r["highway"]
    if hw not in DRIVE_SPEED or r.get("service") in (
        "parking_aisle",
        "driveway",
        "emergency_access",
    ):
        return "closed"
    if _conditionally_closed(r):
        return "closed"
    for k in CAR_ACCESS_KEYS:
        tok = _tokens(r.get(k))
        if not tok:
            continue
        if tok & _OPEN:
            return "open"
        return "local" if tok & _LOCAL else "closed"
    return "open"


def _access(r, mode: str) -> tuple[bool, bool]:
    """(forward, backward) allowed for `mode`."""
    hw, acc = r["highway"], r.get("access")
    oneway = r.get("oneway")
    if r.get("junction") in ("roundabout", "circular") and oneway is None:
        oneway = "yes"
    fwd_only = oneway in ("yes", "true", "1")
    bwd_only = oneway == "-1"
    if mode == "car":
        if car_access(r) == "closed":
            return False, False
    elif mode == "bike":
        ok = hw in BIKE_ROADS or (hw in BIKE_SHARED and _yes(r.get("bicycle")))
        if (
            not ok
            or r.get("bicycle") in ("no", "dismount")
            or (acc in ("no", "private") and not _yes(r.get("bicycle")))
        ):
            return False, False
        if r.get("oneway:bicycle") == "no" or (r.get("cycleway") or "").startswith("opposite"):
            fwd_only = bwd_only = False
    else:
        if (
            hw not in WALK_ROADS
            or r.get("foot") in ("no",)
            or (acc in ("no", "private") and not _yes(r.get("foot")))
        ):
            return False, False
        return True, True
    if fwd_only:
        return True, False
    if bwd_only:
        return False, True
    return True, True


@dataclass
class Graph:
    mode: str
    g: ig.Graph  # directed; edge attrs: way, length, cost, highway, restricted; vertex: osm, x, y
    geom: list[np.ndarray]  # per edge polyline, world xy, oriented source → target

    def path_polyline(self, edges: list[int]) -> np.ndarray:
        if not edges:
            return np.zeros((0, 2))
        parts = [self.geom[edges[0]]] + [self.geom[e][1:] for e in edges[1:]]
        return np.concatenate(parts)


def build_graph(roads: gpd.GeoDataFrame, mode: str, ztl: shapely.Polygon | None = None) -> Graph:
    """Directed graph for `mode`, largest strongly connected component only. For cars, edges are
    `restricted` when local-access only or inside `ztl` (Lambert-93, bridges and tunnels excepted).
    """
    df = roads.drop(columns="geometry").astype(object)
    recs = df.where(df.notna(), None).to_dict("records")
    coords = [np.asarray(g.coords)[:, :2] for g in roads.geometry.values]
    allowed = [(_access(r, mode), r, c) for r, c in zip(recs, coords, strict=True)]
    allowed = [(a, r, c) for a, r, c in allowed if a[0] or a[1]]
    use = Counter()
    for _, r, _ in allowed:
        nodes = list(r["nodes"])
        use.update(nodes)
        use[nodes[0]] += 1
        use[nodes[-1]] += 1
    vid: dict[int, int] = {}
    vx, vy = [], []
    edges, geoms = [], []
    attrs = {"way": [], "length": [], "cost": [], "highway": [], "restricted": []}

    def vertex(osm: int, xy: np.ndarray) -> int:
        if osm not in vid:
            vid[osm] = len(vx)
            vx.append(xy[0] - CITY_ORIGIN[0])
            vy.append(xy[1] - CITY_ORIGIN[1])
        return vid[osm]

    for (fwd, bwd), r, c in allowed:
        nodes = list(r["nodes"])
        if len(nodes) != len(c):
            continue
        hw = r["highway"]
        local = False
        if mode == "car":
            speed = DRIVE_SPEED[hw]
            factor = 1.0
            local = car_access(r) == "local"
            in_ztl_way = (
                ztl is not None
                and not (_tokens(r.get("motorcar")) | _tokens(r.get("motor_vehicle"))) & _OPEN
                and r.get("bridge") in (None, "no")
                and r.get("tunnel") in (None, "no")
            )
        elif mode == "bike":
            speed, factor = BIKE_SPEED, _bike_factor(r)
        else:
            speed, factor = WALK_SPEED, 1.0
        start = 0
        for k in range(1, len(nodes)):
            if k < len(nodes) - 1 and use[nodes[k]] < 2:
                continue
            seg = c[start : k + 1] - np.array(CITY_ORIGIN)
            length = float(np.linalg.norm(np.diff(seg, axis=0), axis=1).sum())
            if length > 0:
                restricted = local
                if mode == "car" and in_ztl_way and not restricted:
                    mid = shapely.LineString(seg).interpolate(0.5, normalized=True)
                    restricted = bool(
                        ztl.contains(shapely.Point(mid.x + CITY_ORIGIN[0], mid.y + CITY_ORIGIN[1]))
                    )
                a, b = vertex(nodes[start], c[start]), vertex(nodes[k], c[k])
                for ok, (s, t, gg) in ((fwd, (a, b, seg)), (bwd, (b, a, seg[::-1]))):
                    if ok:
                        edges.append((s, t))
                        geoms.append(gg.astype(np.float64))
                        attrs["way"].append(int(r["osm_id"]))
                        attrs["length"].append(length)
                        attrs["cost"].append(
                            length / speed * factor * (RESTRICTED_FACTOR if restricted else 1.0)
                        )
                        attrs["restricted"].append(restricted)
                        attrs["highway"].append(hw)
            start = k
    g = ig.Graph(n=len(vx), edges=edges, directed=True, edge_attrs=attrs)
    g.vs["x"], g.vs["y"] = vx, vy
    g.vs["osm"] = list(vid)
    # Keep the largest strongly connected component so every origin reaches every destination.
    comp = g.connected_components(mode="strong")
    keep = comp.giant()
    if keep.vcount() < g.vcount():
        old = np.array(comp.membership) == int(np.argmax(comp.sizes()))
        eids = [e.index for e in g.es if old[e.source] and old[e.target]]
        geoms = [geoms[e] for e in eids]
        g = g.subgraph_edges(eids, delete_vertices=True)
    return Graph(mode, g, geoms)
