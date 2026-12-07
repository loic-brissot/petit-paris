"""RGE ALTI blocks → one DTM mosaic in `data/work/{area}/`: `dtm.npy` (float32 altitudes in metres
above sea level, `(ny, nx)`, row 0 the southern row) and `dtm.json` (its Lambert-93 grid)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from ..areas import Area
from .sources import DTM_STEP, dtm_block_path, dtm_blocks, dtm_bounds

NODATA = -99_000.0  # the service answers -99999 outside its coverage


def read_block(path: Path, w: int, h: int) -> np.ndarray:
    """One BIL block as `(h, w)` float32, south row first. Missing values are NaN."""
    a = np.frombuffer(path.read_bytes(), dtype="<f4").reshape(h, w)[::-1].astype(np.float32)
    a[a < NODATA] = np.nan
    return a


def mosaic(area: Area) -> tuple[np.ndarray, dict]:
    """The DTM of `dtm_bounds(area)`: `(altitudes, grid)` with `grid = {x0, y0, step, nx, ny}`
    where `(x0, y0)` is the south-west corner of the south-west pixel."""
    x0, y0, x1, y1 = dtm_bounds(area)
    nx, ny = round((x1 - x0) / DTM_STEP), round((y1 - y0) / DTM_STEP)
    out = np.full((ny, nx), np.nan, np.float32)
    for block in dtm_blocks(area):
        x, y, w, h = block
        i, j = round((x - x0) / DTM_STEP), round((y - y0) / DTM_STEP)
        out[j : j + h, i : i + w] = read_block(dtm_block_path(area, block), w, h)
    grid = {"x0": x0, "y0": y0, "step": DTM_STEP, "nx": nx, "ny": ny}
    return out, grid


def normalize_dtm(area: Area, work: Path) -> dict:
    """Write `dtm.npy` and `dtm.json` into `work`; returns the stats the log reports."""
    alt, grid = mosaic(area)
    missing = float(np.isnan(alt).mean())
    if missing > 0.001:
        raise RuntimeError(f"RGE ALTI: {missing:.1%} of the area has no data")
    # Odd holes (the service's own gaps) take the mean of their neighbours' rows.
    if missing:
        alt = _fill_holes(alt)
    np.save(work / "dtm.npy", alt)
    (work / "dtm.json").write_text(json.dumps(grid) + "\n")
    return {"min": float(alt.min()), "max": float(alt.max()), "missing": missing, **grid}


def _fill_holes(a: np.ndarray) -> np.ndarray:
    a = a.copy()
    for _ in range(8):
        bad = np.isnan(a)
        if not bad.any():
            break
        p = np.pad(a, 1, constant_values=np.nan)
        nb = np.stack([p[:-2, 1:-1], p[2:, 1:-1], p[1:-1, :-2], p[1:-1, 2:]])
        with np.errstate(all="ignore"):
            m = np.nanmean(nb, axis=0)
        a[bad] = m[bad]
    return a
