"""`petit-paris bake`: `data/work/{area}/` → `out/world/v{build}/` and `out/transit/v{build}/`
(docs/formats.md §1.6: two layers, each with its own manifest).

Stages write paths as `ctx.write("transit/routes.json", …)`: anything under `transit/` goes to the
transit layer (with the prefix dropped, so its manifest paths are relative to that layer), the rest
to the world layer."""

from __future__ import annotations

import logging
import os
import subprocess
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from .. import paths
from ..areas import Area

log = logging.getLogger(__name__)


def git_sha7() -> str:
    sha = os.environ.get("GITHUB_SHA")
    if not sha:
        try:
            sha = subprocess.run(
                ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
            ).stdout.strip()
        except (OSError, subprocess.CalledProcessError):
            sha = "0000000"
    return sha[:7]


def build_id(now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    return f"{now:%Y-%m-%dT%H-%MZ}-{git_sha7()}"


TRANSIT_PREFIX = "transit/"


def layer_dir(layer: str, build: str) -> Path:
    return paths.OUT / layer / f"v{build}"


@dataclass(frozen=True)
class BakeContext:
    area: Area
    build: str
    work: Path  # data/work/{area}
    out: Path  # out/world/v{build}
    transit_out: Path  # out/transit/v{build}

    @classmethod
    def create(cls, area: Area, build: str | None = None) -> BakeContext:
        build = build or build_id()
        return cls(
            area,
            build,
            paths.work(area.name),
            layer_dir("world", build),
            layer_dir("transit", build),
        )

    def path(self, rel: str) -> Path:
        """Where a stage's `rel` lives: `transit/…` in the transit layer, the rest in the world."""
        if rel.startswith(TRANSIT_PREFIX):
            return self.transit_out / rel[len(TRANSIT_PREFIX) :]
        return self.out / rel

    def write(self, rel: str, data: bytes) -> Path:
        p = self.path(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return p


STAGES = ("terrain", "buildings", "ground", "supertiles", "transit", "movers", "velib", "search")
LAYER_STAGES = {
    "world": ("terrain", "buildings", "ground", "supertiles", "movers", "velib", "search"),
    "transit": ("transit",),
}


def today_paris() -> date:
    from ..calendar import PARIS

    return datetime.now(PARIS).date()


def _terrain(ctx: BakeContext, day: date | None) -> None:
    from .terrain import bake_terrain

    bake_terrain(ctx)


def _buildings(ctx: BakeContext, day: date | None) -> None:
    from .tiles import bake_buildings

    bake_buildings(ctx)


def _ground(ctx: BakeContext, day: date | None) -> None:
    from .tiles import bake_ground

    bake_ground(ctx)


def _supertiles(ctx: BakeContext, day: date | None) -> None:
    from .supertiles import bake_supertiles

    bake_supertiles(ctx)


def _transit(ctx: BakeContext, day: date | None) -> None:
    from .transit import bake_transit, service_days

    bake_transit(ctx, service_days(day or today_paris()))


def _movers(ctx: BakeContext, day: date | None) -> None:
    import geopandas as gpd
    import polars as pl

    from .movers import bake_pedestrians, bake_vehicles

    roads = gpd.read_parquet(ctx.work / "osm_roads.parquet")
    bake_vehicles(ctx, roads)
    stations = (
        pl.read_parquet(ctx.work / "gtfs_stops.parquet")
        .filter(pl.col("location_type") == "1")
        .select("stop_id", "x", "y")
        .to_pandas()
    )
    bake_pedestrians(ctx, roads, stations)


def _velib(ctx: BakeContext, day: date | None) -> None:
    import geopandas as gpd

    from .velib import bake_velib

    bake_velib(ctx, gpd.read_parquet(ctx.work / "osm_roads.parquet"))


def _search(ctx: BakeContext, day: date | None) -> None:
    from .search import bake_search

    bake_search(ctx)


_STAGE_FNS = {
    "terrain": _terrain,
    "buildings": _buildings,
    "ground": _ground,
    "supertiles": _supertiles,
    "search": _search,
    "transit": _transit,
    "movers": _movers,
    "velib": _velib,
}


def run(
    area: Area,
    build: str | None = None,
    only: list[str] | None = None,
    day: date | None = None,
    layer: str | None = None,
) -> BakeContext:
    """Bake `only` (stages), else the stages of `layer`, else every stage. Transit covers service
    days `day − 1 … day + 7`. Ends with the manifest of each layer whose stages all ran."""
    if only:
        stages = list(only)
    elif layer:
        stages = list(LAYER_STAGES[layer])
    else:
        stages = list(STAGES)
    unknown = set(stages) - set(STAGES)
    if unknown:
        raise SystemExit(f"unknown stages {sorted(unknown)}; known: {', '.join(STAGES)}")
    ctx = BakeContext.create(area, build)
    log.info("bake %s %s: %s", area.name, ctx.build, ", ".join(stages))
    for stage in STAGES:
        if stage in stages:
            t = time.monotonic()
            _STAGE_FNS[stage](ctx, day)
            log.info("stage %s done in %.0f s", stage, time.monotonic() - t)
    from .manifest import write_manifests

    write_manifests(ctx, stages)
    return ctx
