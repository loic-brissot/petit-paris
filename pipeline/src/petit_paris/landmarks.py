"""Curated landmarks (M1.1 §1.6): the buildings OSM `building:part` can't carry on its own."""

from __future__ import annotations

import geopandas as gpd


def curated_ids(buildings: gpd.GeoDataFrame) -> set[int]:
    """Apur ids of footprints that are landmarks although `c_tissu` is not Édifice remarquable."""
    return set()
