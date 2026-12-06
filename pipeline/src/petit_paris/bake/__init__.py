"""`petit-paris bake`: `data/work/{area}/` → `out/v{build}/` (docs/formats.md)."""

from __future__ import annotations

import logging
import os
import subprocess
from dataclasses import dataclass
from datetime import UTC, datetime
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


STAGES = ("buildings", "ground")


def run(area: Area, build: str | None = None, only: list[str] | None = None) -> BakeContext:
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
    return ctx
