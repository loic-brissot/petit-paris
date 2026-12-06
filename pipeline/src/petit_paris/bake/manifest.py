"""`out/v{build}/manifest.json` from what the stages wrote (docs/formats.md §2.2).

Built from the output directory rather than from the stage results, so a bake split over several
`--only` runs into the same `--build` still gets a complete manifest. Fails if a file the manifest
promises is missing."""

from __future__ import annotations

import json
import logging
from datetime import date

from ..calendar import day_type
from ..formats.manifest import MODES, Manifest, dump_manifest
from . import BakeContext
from .ground import WATER_Z

log = logging.getLogger(__name__)

TRIPS = "transit/{serviceDay}/{HH}.bin"


def build_manifest(ctx: BakeContext) -> Manifest:
    out = ctx.out
    tiles = {}
    for tile in ctx.area.tile_ids:
        d = out / "tiles" / tile
        lods = [f"lod{k}.glb" for k in range(2) if (d / f"lod{k}.glb").exists()]
        ground = "ground.glb" if (d / "ground.glb").exists() else None
        size = sum((d / f).stat().st_size for f in [*lods, *([ground] if ground else [])])
        tiles[tile] = {"buildings": lods, "ground": ground, "bytes": size}

    days = sorted(p.name for p in (out / "transit").iterdir() if p.is_dir())
    hours = {d: sorted(int(f.stem) for f in (out / "transit" / d).glob("*.bin")) for d in days}

    missing = [
        rel
        for rel in (
            "transit/routes.json",
            "transit/shapes.bin",
            "transit/stations.json",
            "movers/demand.json",
            *(f"movers/{m}/{t}.bin" for m in MODES for t in ctx.area.tile_ids),
            *(f"peds/{t}.bin" for t in ctx.area.tile_ids),
        )
        if not (out / rel).exists()
    ]
    if missing:
        raise SystemExit(f"manifest: {len(missing)} files missing, e.g. {missing[:5]}")

    sources_path = ctx.work / "sources.json"
    sources = json.loads(sources_path.read_text()) if sources_path.exists() else {}
    return {
        "schema": 1,
        "build": ctx.build,
        "area": {"name": ctx.area.name, "tiles": ctx.area.tile_ids},
        "waterZ": WATER_Z,
        "sources": [
            {"id": s["id"], "fetched": s["fetched"], "licence": s["licence"]}
            for s in sources.values()
        ],
        "calendar": {d: day_type(date.fromisoformat(d)) for d in days},  # type: ignore[misc]
        "tiles": tiles,  # type: ignore[typeddict-item]
        "transit": {
            "serviceDays": days,
            "routes": "transit/routes.json",
            "shapes": "transit/shapes.bin",
            "stations": "transit/stations.json",
            "trips": TRIPS,
            "tripHours": hours,
        },
        "movers": {
            "modes": list(MODES),
            "routes": "movers/{mode}/{tile}.bin",
            "demand": "movers/demand.json",
            "peds": "peds/{tile}.bin",
        },
    }


def write_manifest(ctx: BakeContext) -> Manifest:
    m = build_manifest(ctx)
    ctx.write("manifest.json", dump_manifest(m))
    log.info(
        "manifest: %d tiles, %d service days, %d sources",
        len(m["tiles"]),
        len(m["transit"]["serviceDays"]),
        len(m["sources"]),
    )
    return m
