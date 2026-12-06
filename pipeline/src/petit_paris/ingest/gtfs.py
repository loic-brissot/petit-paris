"""IDFM GTFS → metro / RER / tram subset touching the bake bbox, as Parquet tables (polars, lazy).

Kept: `route_type` 1 (metro), `route_type` 2 with `route_short_name` A–E (RER; Transilien and TER
are dropped) and `route_type` 0 (tram; the bake keeps the lines with a stop inside the area). A
trip is kept if one of its stops lies in the bake bbox; its full stop list is kept (the bake clips
it)."""

from __future__ import annotations

import zipfile
from pathlib import Path

import numpy as np
import polars as pl

from ..geo import _to_l93

RER_LINES = ("A", "B", "C", "D", "E")
TABLES = ("routes", "trips", "stops", "stop_times", "shapes", "calendar", "calendar_dates")


def unzip(zip_path: Path, dest: Path, names: tuple[str, ...] = TABLES) -> Path:
    """Extract the tables once per zip (keyed on its mtime)."""
    stamp = dest / ".stamp"
    key = str(zip_path.stat().st_mtime_ns)
    if stamp.exists() and stamp.read_text() == key:
        return dest
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        for n in names:
            z.extract(f"{n}.txt", dest)
    stamp.write_text(key)
    return dest


def _scan(d: Path, name: str) -> pl.LazyFrame:
    return pl.scan_csv(d / f"{name}.txt", infer_schema=False)  # all Utf8, cast explicitly


def lonlat_to_l93(lon: np.ndarray, lat: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    x, y = _to_l93().transform(np.asarray(lon, float), np.asarray(lat, float))
    return np.asarray(x), np.asarray(y)


def _with_l93(df: pl.DataFrame, lon: str, lat: str) -> pl.DataFrame:
    x, y = lonlat_to_l93(df[lon].cast(pl.Float64).to_numpy(), df[lat].cast(pl.Float64).to_numpy())
    return df.with_columns(pl.Series("x", x), pl.Series("y", y))


def normalize_gtfs(
    src: Path, bbox_l93: tuple[float, float, float, float], out: Path
) -> dict[str, int]:
    """Write `gtfs_{table}.parquet` into `out`. `src` is a directory of GTFS .txt files."""
    x0, y0, x1, y1 = bbox_l93
    routes = (
        _scan(src, "routes")
        .with_columns(pl.col("route_type").cast(pl.Int32))
        .filter(
            pl.col("route_type").is_in([0, 1])
            | ((pl.col("route_type") == 2) & pl.col("route_short_name").is_in(RER_LINES))
        )
        .collect()
    )
    stops = _with_l93(_scan(src, "stops").collect(), "stop_lon", "stop_lat")
    in_bbox = stops.filter(pl.col("x").is_between(x0, x1) & pl.col("y").is_between(y0, y1))
    trips = _scan(src, "trips").join(routes.lazy().select("route_id"), on="route_id").collect()

    st = _scan(src, "stop_times").select(
        "trip_id", "arrival_time", "departure_time", "stop_id", "stop_sequence", "pickup_type",
        "drop_off_type",
    )  # fmt: skip
    st = st.join(trips.lazy().select("trip_id"), on="trip_id").collect()
    touching = st.join(in_bbox.select("stop_id"), on="stop_id").select("trip_id").unique()
    st = st.join(touching, on="trip_id").with_columns(pl.col("stop_sequence").cast(pl.Int32))
    trips = trips.join(touching, on="trip_id")
    routes = routes.join(trips.select("route_id").unique(), on="route_id")

    used = st.select("stop_id").unique()
    stops_used = stops.join(used, on="stop_id")
    parents = stops.join(
        stops_used.select(pl.col("parent_station").alias("stop_id")).unique(), on="stop_id"
    )
    stops_out = pl.concat([stops_used, parents]).unique("stop_id", keep="first").sort("stop_id")

    shapes = (
        _scan(src, "shapes")
        .join(trips.lazy().select("shape_id").unique(), on="shape_id")
        .with_columns(pl.col("shape_pt_sequence").cast(pl.Int32))
        .collect()
        .sort("shape_id", "shape_pt_sequence")
    )
    shapes = _with_l93(shapes, "shape_pt_lon", "shape_pt_lat")
    services = trips.select("service_id").unique()
    calendar = _scan(src, "calendar").collect().join(services, on="service_id")
    cal_dates = _scan(src, "calendar_dates").collect().join(services, on="service_id")

    tables = {
        "routes": routes,
        "trips": trips,
        "stops": stops_out,
        "stop_times": st.sort("trip_id", "stop_sequence"),
        "shapes": shapes,
        "calendar": calendar,
        "calendar_dates": cal_dates,
    }
    for name, df in tables.items():
        df.write_parquet(out / f"gtfs_{name}.parquet")
    return {name: df.height for name, df in tables.items()}
