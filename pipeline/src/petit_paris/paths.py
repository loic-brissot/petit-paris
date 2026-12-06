"""Where the pipeline reads and writes. Override the root with PETIT_PARIS_DATA (CI caches it)."""

from __future__ import annotations

import os
from pathlib import Path

PIPELINE_DIR = Path(__file__).resolve().parents[2]
DATA = Path(os.environ.get("PETIT_PARIS_DATA", PIPELINE_DIR / "data"))
RAW = DATA / "raw"  # downloads, shared by every area
OUT = Path(os.environ.get("PETIT_PARIS_OUT", PIPELINE_DIR / "out"))


def work(area: str) -> Path:
    """Normalized GeoParquet for one area."""
    p = DATA / "work" / area
    p.mkdir(parents=True, exist_ok=True)
    return p
