"""The layer manifests, from what the stages wrote (docs/formats.md §2.2, §2.4):
`out/world/v{build}/manifest.json` and `out/transit/v{build}/manifest.json`.

Built from the output directories rather than from the stage results, so a bake split over several
`--only` runs into the same `--build` still gets complete manifests. Fails if a file a manifest
promises is missing."""

from __future__ import annotations

import json
import logging
from datetime import date

from ..calendar import day_type
from ..formats.manifest import (
    MODES,
    TransitManifest,
    WorldManifest,
    dump_transit_manifest,
    dump_world_manifest,
    supertile_of,
)
from ..formats.search import SEARCH_PATH
from ..ingest.sources import LAYER_SOURCES
from . import LAYER_STAGES, BakeContext
from .terrain import load_water_z, terrain_entry

log = logging.getLogger(__name__)

TRIPS = "{serviceDay}/{HH}.bin"


def _sources(ctx: BakeContext, layer: str) -> list:
    p = ctx.work / "sources.json"
    reg = json.loads(p.read_text()) if p.exists() else {}
    return [
        {"id": s["id"], "fetched": s["fetched"], "licence": s["licence"]}
        for sid, s in reg.items()
        if sid in LAYER_SOURCES[layer]
    ]


def _require(root, rels) -> None:
    missing = [rel for rel in rels if not (root / rel).exists()]
    if missing:
        raise SystemExit(f"manifest: {len(missing)} files missing in {root}, e.g. {missing[:5]}")


def build_world_manifest(ctx: BakeContext) -> WorldManifest:
    out = ctx.out
    tile_ids = ctx.area.tile_ids
    tiles = {}
    for tile in tile_ids:
        d = out / "tiles" / tile
        lods = [f"lod{k}.glb" for k in range(2) if (d / f"lod{k}.glb").exists()]
        ground = "ground.glb" if (d / "ground.glb").exists() else None
        size = sum((d / f).stat().st_size for f in [*lods, *([ground] if ground else [])])
        tiles[tile] = {"buildings": lods, "ground": ground, "bytes": size}
    _require(
        out,
        (
            "movers/demand.json",
            *(f"movers/{m}/{t}.bin" for m in MODES for t in tile_ids),
            *(f"peds/{t}.bin" for t in tile_ids),
        ),
    )
    # The supertiles stage always makes `supertiles/` (formats.md §2.2: absent = no LOD2).
    supertiles = {}
    for sid in sorted({supertile_of(t) for t in tile_ids}) if (out / "supertiles").is_dir() else []:
        f = out / "supertiles" / sid / "lod2.glb"
        supertiles[sid] = (
            {"lod2": "lod2.glb", "bytes": f.stat().st_size}
            if f.exists()
            else {"lod2": None, "bytes": 0}
        )
    area: dict = {"name": ctx.area.name, "tiles": tile_ids}
    if ctx.area.bounds_world is not None:
        area["bounds"] = ctx.area.bounds_world
    m: WorldManifest = {
        "schema": 2,
        "layer": "world",
        "build": ctx.build,
        "area": area,  # type: ignore[typeddict-item]
        "waterZ": load_water_z(ctx),
        "sources": _sources(ctx, "world"),
        "tiles": tiles,  # type: ignore[typeddict-item]
        "movers": {
            "modes": list(MODES),
            "routes": "movers/{mode}/{tile}.bin",
            "demand": "movers/demand.json",
            "peds": "peds/{tile}.bin",
        },
    }
    terrain = terrain_entry(ctx)
    if terrain is not None:
        m["terrain"] = terrain
    if supertiles:
        m["supertiles"] = supertiles  # type: ignore[typeddict-item]
    if (out / SEARCH_PATH).exists():
        m["search"] = SEARCH_PATH
    return m


def build_transit_manifest(ctx: BakeContext) -> TransitManifest:
    out = ctx.transit_out
    _require(out, ("routes.json", "shapes.bin", "stations.json"))
    days = sorted(p.name for p in out.iterdir() if p.is_dir())
    hours = {d: sorted(int(f.stem) for f in (out / d).glob("*.bin")) for d in days}
    return {
        "schema": 2,
        "layer": "transit",
        "build": ctx.build,
        "sources": _sources(ctx, "transit"),
        "calendar": {d: day_type(date.fromisoformat(d)) for d in days},  # type: ignore[misc]
        "transit": {
            "serviceDays": days,
            "routes": "routes.json",
            "shapes": "shapes.bin",
            "stations": "stations.json",
            "trips": TRIPS,
            "tripHours": hours,
        },
    }


def write_world_manifest(ctx: BakeContext) -> WorldManifest:
    m = build_world_manifest(ctx)
    ctx.write("manifest.json", dump_world_manifest(m))
    log.info("world manifest: %d tiles, %d sources", len(m["tiles"]), len(m["sources"]))
    return m


def write_transit_manifest(ctx: BakeContext) -> TransitManifest:
    m = build_transit_manifest(ctx)
    ctx.write("transit/manifest.json", dump_transit_manifest(m))
    log.info("transit manifest: %d service days, %d sources", len(m["transit"]["serviceDays"]),
             len(m["sources"]))  # fmt: skip
    return m


WRITERS = {"world": write_world_manifest, "transit": write_transit_manifest}


def write_manifests(ctx: BakeContext, stages: list[str]) -> list[str]:
    """Write the manifest of every layer this bake touched. A layer whose stages did not all run in
    this call may still be complete from earlier `--only` runs into the same build; if not, its
    manifest is skipped with a warning. Returns the layers written."""
    done = []
    for layer, layer_stages in LAYER_STAGES.items():
        touched = set(stages) & set(layer_stages)
        if not touched:
            continue
        try:
            WRITERS[layer](ctx)
            done.append(layer)
        except (SystemExit, FileNotFoundError) as e:
            if touched == set(layer_stages):
                raise
            log.warning("no %s manifest yet (partial bake): %s", layer, e)
    return done
