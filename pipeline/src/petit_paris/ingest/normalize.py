"""Raw downloads → GeoParquet / Parquet in `data/work/{area}/` (Lambert-93)."""

from __future__ import annotations

import json
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import polars as pl
import shapely

from ..areas import Area
from ..calendar import PARIS, day_type
from ..geo import tile_of
from .gtfs import lonlat_to_l93

DEFAULT_HEIGHT = 12.0  # m, when neither Apur nor BD TOPO has a height
CHURCH_NATURES = {"Eglise", "Chapelle"}  # BD TOPO `batiment.nature`
ROOF_FORMS = {1: "flat", 2: "gable", 3: "gable", 4: "mansard"}
PROFILE_DAY = {"JOHV": "weekday", "SAHV": "saturday", "DIJFP": "sunday_holiday"}


def _read_geojson_pages(pages: list[Path]) -> gpd.GeoDataFrame:
    frames = []
    for p in pages:
        fc = json.loads(p.read_bytes())
        if fc["features"]:
            frames.append(gpd.GeoDataFrame.from_features(fc["features"], crs="EPSG:2154"))
    if not frames:
        return gpd.GeoDataFrame(geometry=[], crs="EPSG:2154")
    return gpd.GeoDataFrame(pd.concat(frames, ignore_index=True), crs="EPSG:2154")


def normalize_buildings(
    area: Area, apur_pages: list[Path], bdtopo_pages: list[Path]
) -> gpd.GeoDataFrame:
    """Apur footprints with a height (Apur `h_med`, else BD TOPO `hauteur`, else a default), the
    period, roof form/material, whether BD TOPO calls it a church, and the tile (by representative
    point). Only area tiles are kept."""
    b = _read_geojson_pages(apur_pages).drop_duplicates("OBJECTID")
    b = b[b.geometry.notna() & ~b.geometry.is_empty].copy()
    b["geometry"] = shapely.make_valid(b.geometry.values)
    b = b.explode(index_parts=False).reset_index(drop=True)
    b = b[b.geom_type == "Polygon"].copy()
    b = b[b.area >= 4.0]  # slivers
    rep = b.geometry.representative_point()
    b["tile"] = [tile_of(p.x, p.y).id for p in rep]
    b = b[b["tile"].isin(set(area.tile_ids))].copy()

    height = b["h_med"].astype(float)
    b["height_source"] = np.where(height.notna() & (height > 0), "apur", None)
    bd = _read_geojson_pages(bdtopo_pages) if bdtopo_pages else None
    b["church"] = False
    if bd is not None and "nature" in bd:
        ch = bd[bd["nature"].isin(CHURCH_NATURES)][["geometry"]]
        pts = gpd.GeoDataFrame(geometry=rep[b.index].values, index=b.index, crs=b.crs)
        hit = gpd.sjoin(pts, ch, predicate="within", how="inner")
        b.loc[hit.index.unique(), "church"] = True
    missing = b["height_source"].isna()
    if missing.any() and bd is not None:
        bd = bd[bd["hauteur"].notna()][["hauteur", "geometry"]]
        pts = gpd.GeoDataFrame(
            geometry=rep[b.index[missing]].values, index=b.index[missing], crs=b.crs
        )
        hit = gpd.sjoin(pts, bd, predicate="within", how="left")
        hit = hit[~hit.index.duplicated()]["hauteur"]
        height.loc[hit.index] = hit.astype(float)
        b.loc[hit.index[hit.notna()], "height_source"] = "bdtopo"
    still = b["height_source"].isna()
    height.loc[still] = DEFAULT_HEIGHT
    b.loc[still, "height_source"] = "default"

    out = gpd.GeoDataFrame(
        {
            "id": b["OBJECTID"].astype(np.int64).values,
            "tile": b["tile"].values,
            "height": height.clip(lower=2.5).values,
            "h_max": b["h_max"].astype(float).values,
            "height_source": b["height_source"].values,
            "year": b["an_const"].astype("Int32").values,
            "period": b["c_perconst"].astype("Int32").values,
            "roof": b["c_forme_toit"].map(ROOF_FORMS).fillna("flat").values,
            "roof_mat": b["c_toiture_mat"].values,
            "tissu": b["c_tissu"].values,
            "church": b["church"].values,
            "morpho": b["c_morpho"].astype("Int32").values,
            "igh": (b["b_igh"] == "O").values,
            "ground_alt": b["al_med_mnt"].astype(float).values,
        },
        geometry=b.geometry.values,
        crs="EPSG:2154",
    )
    # One id per polygon: exploded multipolygons get a part suffix in a stable order.
    out["part"] = out.groupby("id").cumcount().astype(np.int32)
    return out.sort_values(["tile", "id", "part"]).reset_index(drop=True)


def normalize_entrances(acces: Path, bbox_l93: tuple[float, float, float, float]) -> pd.DataFrame:
    x0, y0, x1, y1 = bbox_l93
    a = pl.read_parquet(acces).select(
        pl.col("accid").alias("id"),
        pl.col("accname").alias("name"),
        pl.col("accxespg2154").cast(pl.Float64).alias("x"),
        pl.col("accyespg2154").cast(pl.Float64).alias("y"),
        (pl.col("accisentry") == "true").alias("entry"),
        (pl.col("accisexit") == "true").alias("exit"),
    )
    a = a.filter(pl.col("x").is_between(x0, x1) & pl.col("y").is_between(y0, y1))
    return a.sort("id").to_pandas()


def normalize_ridership(validations: Path, profils: Path) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Mean daily validations per stop area (`id_zdc`) and day type, and the hourly profile
    (fraction per local hour, sums to 1) per stop area and day type."""
    v = (
        pl.read_parquet(validations)
        .filter(pl.col("id_zdc").is_not_null())
        .group_by("id_zdc", "jour")
        .agg(pl.col("nb_vald").sum())
        .to_pandas()
    )
    v["day_type"] = [day_type(d) for d in pd.to_datetime(v["jour"]).dt.date]
    daily = (
        v.groupby(["id_zdc", "day_type"], as_index=False)["nb_vald"]
        .mean()
        .rename(columns={"nb_vald": "daily"})
    )
    daily["id_zdc"] = daily["id_zdc"].astype(np.int64)

    p = pl.read_parquet(profils).filter(
        pl.col("id_zdc").is_not_null() & pl.col("cat_jour").is_in(list(PROFILE_DAY))
    )
    p = p.with_columns(
        pl.col("trnc_horr_60").str.extract(r"^(\d+)H", 1).cast(pl.Int32).alias("hour"),
        pl.col("cat_jour").replace_strict(PROFILE_DAY).alias("day_type"),
    ).filter(pl.col("hour").is_not_null())
    p = (
        p.group_by("id_zdc", "day_type", "hour")
        .agg(pl.col("pourcentage_validations").mean().alias("pct"))
        .with_columns(pl.col("hour") % 24)
        .to_pandas()
    )
    p = p.groupby(["id_zdc", "day_type", "hour"], as_index=False)["pct"].sum()
    p["frac"] = p["pct"] / p.groupby(["id_zdc", "day_type"])["pct"].transform("sum")
    p["id_zdc"] = p["id_zdc"].astype(np.int64)
    return daily, p.drop(columns="pct")


def _local_profile(df: pd.DataFrame, time_col: str, key: str, value: str) -> pd.DataFrame:
    """Hourly counts → mean count per (key, day type, local hour)."""
    t = pd.to_datetime(df[time_col], utc=True).dt.tz_convert(PARIS)
    out = pd.DataFrame(
        {
            key: df[key].values,
            "day_type": [day_type(d) for d in t.dt.date],
            "hour": t.dt.hour.values,
            "value": df[value].astype(float).values,
        }
    )
    out = out[out["value"].notna() & (out["value"] >= 0)]
    return out.groupby([key, "day_type", "hour"], as_index=False)["value"].agg(["mean", "count"])


def normalize_road_counters(counts: Path, segments: Path) -> tuple[pd.DataFrame, gpd.GeoDataFrame]:
    c = pd.read_parquet(counts)
    c = c[c["etat_barre"].fillna("") != "Invalide"]
    prof = _local_profile(c, "t_1h", "iu_ac", "q")
    s = pd.read_parquet(segments).drop_duplicates("iu_ac")
    geom = shapely.from_wkb(s["geo_shape"].values)
    seg = gpd.GeoDataFrame(s[["iu_ac", "libelle"]], geometry=geom, crs="EPSG:4326").to_crs(
        "EPSG:2154"
    )
    return prof, seg.reset_index(drop=True)


def normalize_bike_counters(counts: Path) -> tuple[pd.DataFrame, gpd.GeoDataFrame]:
    c = pd.read_parquet(counts)
    prof = _local_profile(c, "date", "id_compteur", "sum_counts")
    first = c.drop_duplicates("id_compteur")
    pts = shapely.from_wkb(first["coordinates"].values)
    x, y = lonlat_to_l93(shapely.get_x(pts), shapely.get_y(pts))
    sites = gpd.GeoDataFrame(
        first[["id_compteur", "nom_compteur"]].reset_index(drop=True),
        geometry=gpd.points_from_xy(x, y),
        crs="EPSG:2154",
    )
    return prof, sites


def normalize_velib_stations(path: Path) -> pd.DataFrame:
    """GBFS `station_information` → `station_id` (str, as the live feed writes it), `name`,
    Lambert-93 `x, y` and `capacity`. Sorted by id."""
    stations = json.loads(path.read_bytes())["data"]["stations"]
    lon = np.array([float(s["lon"]) for s in stations])
    lat = np.array([float(s["lat"]) for s in stations])
    x, y = lonlat_to_l93(lon, lat)
    df = pd.DataFrame(
        {
            "station_id": [str(s["station_id"]) for s in stations],
            "name": [(s.get("name") or "").strip() or None for s in stations],
            "x": x,
            "y": y,
            "capacity": [int(s.get("capacity") or 0) for s in stations],
        }
    )
    return df.drop_duplicates("station_id").sort_values("station_id").reset_index(drop=True)
