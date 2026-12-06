"""`petit-paris bake`: `data/work/{area}/` → `out/v{build}/` (docs/formats.md)."""

from __future__ import annotations

import logging
import os
import subprocess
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


@dataclass(frozen=True)
class BakeContext:
    area: Area
    build: str
    work: Path  # data/work/{area}
    out: Path  # out/v{build}

    @classmethod
    def create(cls, area: Area, build: str | None = None) -> BakeContext:
        build = build or build_id()
        out = paths.OUT / f"v{build}"
        out.mkdir(parents=True, exist_ok=True)
        return cls(area, build, paths.work(area.name), out)

    def write(self, rel: str, data: bytes) -> Path:
        p = self.out / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return p


STAGES = ("buildings", "ground", "transit", "movers", "velib")


def today_paris() -> date:
    from ..calendar import PARIS

    return datetime.now(PARIS).date()


def run(
    area: Area,
    build: str | None = None,
    only: list[str] | None = None,
    day: date | None = None,
) -> BakeContext:
    """Bake every stage (or `only`). Transit covers service days `day − 1 … day + 7`."""
    stages = list(only) if only else list(STAGES)
    unknown = set(stages) - set(STAGES)
    if unknown:
        raise SystemExit(f"unknown stages {sorted(unknown)}; known: {', '.join(STAGES)}")
    ctx = BakeContext.create(area, build)
    log.info("bake %s → %s", area.name, ctx.out)
    if "buildings" in stages:
        from .tiles import bake_buildings

        bake_buildings(ctx)
    if "ground" in stages:
        from .tiles import bake_ground

        bake_ground(ctx)
    if "transit" in stages:
        from .transit import bake_transit, service_days

        bake_transit(ctx, service_days(day or today_paris()))
    if "movers" in stages:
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
    if "velib" in stages:
        import geopandas as gpd

        from .velib import bake_velib

        bake_velib(ctx, gpd.read_parquet(ctx.work / "osm_roads.parquet"))
    from .manifest import write_manifest

    try:
        write_manifest(ctx)
    except (SystemExit, FileNotFoundError) as e:
        if set(stages) >= set(STAGES):
            raise
        log.warning("no manifest yet (partial bake): %s", e)
    return ctx
