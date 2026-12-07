"""`assets/current.json` and the layer manifests (docs/formats.md §2). Stdlib only.

Schema 2 (M2) splits a build into two layers, each with its own manifest and prefix:
`assets/world/v{build}/manifest.json` and `assets/transit/v{build}/manifest.json`. Schema 1 (one
combined `assets/v{build}/manifest.json`) is still read, as both layers, until the first schema-2
build is live (formats.md §2.5)."""

from __future__ import annotations

import math
import re
from typing import Any, Literal, NotRequired, TypedDict

from ._json import (
    BUILD_RE,
    DATE_RE,
    DAY_TYPES,
    TILE_RE,
    dumps,
    enum,
    fail,
    int_,
    list_,
    loads,
    num,
    obj_,
    str_,
)

DayType = Literal["weekday", "saturday", "sunday_holiday"]
MODES = ("car", "bike", "walk")
LAYERS = ("world", "transit")
LANDMARK_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
SUPERTILE = 4  # tiles per supertile side


# --- build pointer -------------------------------------------------------------------------------


class Current(TypedDict):
    """Schema 1 pointer (legacy, one combined build)."""

    schema: int
    build: str
    manifest: str


class Pointer(TypedDict):
    """Schema 2 pointer. `paused` set: the site is paused (kill switch), layers may be absent."""

    schema: int
    world: NotRequired[str]
    transit: NotRequired[str]
    paused: NotRequired[bool]


def world_manifest_path(build: str) -> str:
    """Path of a world build's manifest, relative to `assets/`."""
    return f"world/v{build}/manifest.json"


def transit_manifest_path(build: str) -> str:
    """Path of a transit build's manifest, relative to `assets/`."""
    return f"transit/v{build}/manifest.json"


def dump_current(c: Current) -> bytes:
    """Schema 1 pointer. Kept for `publish` until it writes layered builds (M2 P7)."""
    return dumps(validate_current(dict(c)))


def dump_pointer(p: Pointer) -> bytes:
    return dumps(validate_current(dict(p)))


def load_current(data: bytes | str) -> Current | Pointer:
    return validate_current(loads(data, (1, 2)))


def validate_current(o: dict[str, Any]) -> Any:
    schema = o.get("schema")
    if schema == 1:
        build = str_(o.get("build"), "$.build", BUILD_RE)
        if str_(o.get("manifest"), "$.manifest") != f"v{build}/manifest.json":
            raise fail("$.manifest", "must be v{build}/manifest.json")
        return o
    if schema != 2:
        raise fail("$.schema", f"unsupported {schema!r}")
    paused = o.get("paused", False)
    if not isinstance(paused, bool):
        raise fail("$.paused", "expected boolean")
    for layer in LAYERS:
        if layer in o or not paused:
            str_(o.get(layer), f"$.{layer}", BUILD_RE)
    return o


def manifest_paths(c: Current | Pointer) -> dict[str, str] | None:
    """`{layer: manifest path relative to assets/}`, or None when paused."""
    if c["schema"] == 1:
        return {layer: c["manifest"] for layer in LAYERS}  # type: ignore[typeddict-item]
    if c.get("paused"):
        return None
    return {
        "world": world_manifest_path(c["world"]),  # type: ignore[typeddict-item]
        "transit": transit_manifest_path(c["transit"]),  # type: ignore[typeddict-item]
    }


# --- manifests -----------------------------------------------------------------------------------


class Area(TypedDict):
    name: str
    tiles: list[str]
    bounds: NotRequired[list[float]]


class Source(TypedDict):
    id: str
    fetched: str
    licence: str


class TileEntry(TypedDict):
    buildings: list[str]
    ground: str | None
    bytes: int


class SupertileEntry(TypedDict):
    lod2: str | None
    bytes: int


class Landmark(TypedDict):
    id: str
    name: str
    glb: str
    footprint: str | None
    x: float
    y: float
    z: float
    yaw: float
    scale: float


class TerrainEntry(TypedDict):
    path: str
    x0: float
    y0: float
    step: float
    nx: int
    ny: int
    scale: float
    datum: float


class Transit(TypedDict):
    serviceDays: list[str]
    routes: str
    shapes: str
    stations: str
    trips: str
    tripHours: dict[str, list[int]]


class Movers(TypedDict):
    modes: list[str]
    routes: str
    demand: str
    peds: str


class WorldManifest(TypedDict):
    schema: int
    layer: Literal["world"]
    build: str
    area: Area
    waterZ: NotRequired[float]
    terrain: NotRequired[TerrainEntry]
    sources: list[Source]
    tiles: dict[str, TileEntry]
    supertiles: NotRequired[dict[str, SupertileEntry]]
    landmarks: NotRequired[list[Landmark]]
    search: NotRequired[str]
    movers: Movers


class TransitManifest(TypedDict):
    schema: int
    layer: Literal["transit"]
    build: str
    sources: list[Source]
    calendar: dict[str, DayType]
    transit: Transit


class Manifest(TypedDict):
    """Schema 1: one combined manifest (legacy)."""

    schema: int
    build: str
    area: Area
    waterZ: float
    sources: list[Source]
    calendar: dict[str, DayType]
    tiles: dict[str, TileEntry]
    transit: Transit
    movers: Movers


def supertile_of(tile: str) -> str:
    """Supertile id `{⌊i/4⌋}_{⌊j/4⌋}` of a tile id (floor division, also for negatives)."""
    i, j = (int(v) for v in tile.split("_"))
    return f"{i // SUPERTILE}_{j // SUPERTILE}"


def dump_manifest(m: Manifest) -> bytes:
    return dumps(validate_manifest(dict(m)))


def load_manifest(data: bytes | str) -> Manifest:
    return validate_manifest(loads(data))


def dump_world_manifest(m: WorldManifest) -> bytes:
    return dumps(validate_world_manifest(dict(m)))


def load_world_manifest(data: bytes | str) -> WorldManifest:
    """A schema-2 world manifest, or a schema-1 combined one (read as its world part)."""
    return validate_world_manifest(loads(data, (1, 2)))


def dump_transit_manifest(m: TransitManifest) -> bytes:
    return dumps(validate_transit_manifest(dict(m)))


def load_transit_manifest(data: bytes | str) -> TransitManifest:
    """A schema-2 transit manifest, or a schema-1 combined one (read as its transit part)."""
    return validate_transit_manifest(loads(data, (1, 2)))


def _layer(o: dict[str, Any], layer: str) -> None:
    schema = o.get("schema")
    if schema == 2:
        if o.get("layer") != layer:
            raise fail("$.layer", f"expected {layer!r}, got {o.get('layer')!r}")
    elif schema != 1:
        raise fail("$.schema", f"unsupported {schema!r}")
    str_(o.get("build"), "$.build", BUILD_RE)


def _sources(o: dict[str, Any]) -> None:
    for k, s in enumerate(list_(o.get("sources"), "$.sources")):
        s = obj_(s, f"$.sources[{k}]")
        str_(s.get("id"), f"$.sources[{k}].id")
        str_(s.get("fetched"), f"$.sources[{k}].fetched", DATE_RE)
        str_(s.get("licence"), f"$.sources[{k}].licence")


def validate_manifest(o: dict[str, Any]) -> Manifest:
    if o.get("schema") != 1:
        raise fail("$.schema", f"unsupported {o.get('schema')!r}")
    validate_world_manifest(o)
    validate_transit_manifest(o)
    return o  # type: ignore[return-value]


def validate_terrain_entry(e: Any) -> TerrainEntry:
    """The optional world-manifest `terrain` object (formats.md §2.2, §10)."""
    e = obj_(e, "$.terrain")
    str_(e.get("path"), "$.terrain.path")
    for key in ("x0", "y0", "datum"):
        num(e.get(key), f"$.terrain.{key}")
    if num(e.get("step"), "$.terrain.step") <= 0:
        raise fail("$.terrain.step", "must be > 0")
    if num(e.get("scale"), "$.terrain.scale") <= 0:
        raise fail("$.terrain.scale", "must be > 0")
    int_(e.get("nx"), "$.terrain.nx", min_=2)
    int_(e.get("ny"), "$.terrain.ny", min_=2)
    return e  # type: ignore[return-value]


def validate_world_manifest(o: dict[str, Any]) -> WorldManifest:
    _layer(o, "world")
    area = obj_(o.get("area"), "$.area")
    str_(area.get("name"), "$.area.name")
    if "bounds" in area:
        b = [num(v, "$.area.bounds[]") for v in list_(area["bounds"], "$.area.bounds", 4)]
        if not (b[0] < b[2] and b[1] < b[3]):
            raise fail("$.area.bounds", "must be [xmin, ymin, xmax, ymax] with min < max")
    if "waterZ" in o and num(o["waterZ"], "$.waterZ") > 0:
        raise fail("$.waterZ", "must be <= 0")
    if "terrain" in o:
        validate_terrain_entry(o["terrain"])
    area_tiles = [
        str_(t, f"$.area.tiles[{k}]", TILE_RE)
        for k, t in enumerate(list_(area.get("tiles"), "$.area.tiles"))
    ]
    _sources(o)
    tiles = obj_(o.get("tiles"), "$.tiles")
    if sorted(tiles) != sorted(area_tiles):
        raise fail("$.tiles", "keys must equal area.tiles")
    for tid, e in tiles.items():
        p = f"$.tiles.{tid}"
        e = obj_(e, p)
        for k, b in enumerate(list_(e.get("buildings"), f"{p}.buildings")):
            str_(b, f"{p}.buildings[{k}]")
        if e.get("ground") is not None:
            str_(e.get("ground"), f"{p}.ground")
        elif "ground" not in e:
            raise fail(f"{p}.ground", "missing")
        int_(e.get("bytes"), f"{p}.bytes", min_=0)
    if "supertiles" in o:
        sts = obj_(o["supertiles"], "$.supertiles")
        if sorted(sts) != sorted({supertile_of(t) for t in area_tiles}):
            raise fail("$.supertiles", "keys must be the supertiles of area.tiles")
        for sid, e in sts.items():
            p = f"$.supertiles.{sid}"
            e = obj_(e, p)
            if "lod2" not in e:
                raise fail(f"{p}.lod2", "missing")
            if e["lod2"] is not None:
                str_(e["lod2"], f"{p}.lod2")
            int_(e.get("bytes"), f"{p}.bytes", min_=0)
    if "landmarks" in o:
        seen: set[str] = set()
        for k, lm in enumerate(list_(o["landmarks"], "$.landmarks")):
            p = f"$.landmarks[{k}]"
            lm = obj_(lm, p)
            lid = str_(lm.get("id"), f"{p}.id", LANDMARK_RE)
            if lid in seen:
                raise fail(f"{p}.id", f"duplicate {lid!r}")
            seen.add(lid)
            str_(lm.get("name"), f"{p}.name")
            str_(lm.get("glb"), f"{p}.glb")
            if lm.get("footprint") is not None:
                str_(lm.get("footprint"), f"{p}.footprint")
            elif "footprint" not in lm:
                raise fail(f"{p}.footprint", "missing")
            for key in ("x", "y", "z"):
                num(lm.get(key), f"{p}.{key}")
            yaw = num(lm.get("yaw"), f"{p}.yaw")
            if not 0 <= yaw < 2 * math.pi:
                raise fail(f"{p}.yaw", "must be in [0, 2π)")
            if num(lm.get("scale"), f"{p}.scale") <= 0:
                raise fail(f"{p}.scale", "must be > 0")
    if "search" in o:
        str_(o["search"], "$.search")
    mv = obj_(o.get("movers"), "$.movers")
    for k, m in enumerate(list_(mv.get("modes"), "$.movers.modes")):
        enum(m, f"$.movers.modes[{k}]", MODES)
    for key in ("routes", "demand", "peds"):
        str_(mv.get(key), f"$.movers.{key}")
    return o  # type: ignore[return-value]


def validate_transit_manifest(o: dict[str, Any]) -> TransitManifest:
    _layer(o, "transit")
    _sources(o)
    calendar = obj_(o.get("calendar"), "$.calendar")
    for day, dt in calendar.items():
        str_(day, "$.calendar key", DATE_RE)
        enum(dt, f"$.calendar.{day}", DAY_TYPES)
    tr = obj_(o.get("transit"), "$.transit")
    days = [
        str_(d, f"$.transit.serviceDays[{k}]", DATE_RE)
        for k, d in enumerate(list_(tr.get("serviceDays"), "$.transit.serviceDays"))
    ]
    if days != sorted(set(days)):
        raise fail("$.transit.serviceDays", "must be strictly ascending")
    for d in days:
        if d not in calendar:
            raise fail("$.calendar", f"missing service day {d}")
    for key in ("routes", "shapes", "stations", "trips"):
        str_(tr.get(key), f"$.transit.{key}")
    hours = obj_(tr.get("tripHours"), "$.transit.tripHours")
    for d, hs in hours.items():
        if d not in days:
            raise fail(f"$.transit.tripHours.{d}", "not a service day")
        hs = [
            int_(h, f"$.transit.tripHours.{d}[]", min_=0)
            for h in list_(hs, f"$.transit.tripHours.{d}")
        ]
        if hs != sorted(set(hs)):
            raise fail(f"$.transit.tripHours.{d}", "must be strictly ascending")
    return o  # type: ignore[return-value]


def trips_path(m: TransitManifest | Manifest, service_day: str, hour: int) -> str:
    return m["transit"]["trips"].replace("{serviceDay}", service_day).replace("{HH}", f"{hour:02d}")


def mover_routes_path(m: WorldManifest | Manifest, mode: str, tile: str) -> str:
    return m["movers"]["routes"].replace("{mode}", mode).replace("{tile}", tile)


def peds_path(m: WorldManifest | Manifest, tile: str) -> str:
    return m["movers"]["peds"].replace("{tile}", tile)
