# Pipeline

Python data pipeline (uv). Ingests open data, bakes tiles and timelines into `out/`
(design: [M1-PLAN §6](../docs/M1-PLAN.md#6-pipeline-python-pipeline); formats: [formats.md](../docs/formats.md)).

```bash
uv sync
uv run pytest
uv run petit-paris ingest --area m1-slice            # download (HTTP-cached) + normalize
uv run petit-paris ingest --area m1-slice --only osm # one source
```

System tools: [`osmium-tool`](https://osmcode.org/osmium-tool/) (`brew install osmium-tool`,
`apt install osmium-tool`).

| Path | What |
|---|---|
| `data/raw/` | Downloads, each with a `.meta.json` (URL, ETag, fetch date, SHA-256). Shared by all areas |
| `data/work/{area}/` | Normalized (Geo)Parquet, Lambert-93, plus `sources.json` (fetch dates for the manifest) |
| `out/v{build}/` | Baked build, uploaded as is to `assets/v{build}/` |

`PETIT_PARIS_DATA` and `PETIT_PARIS_OUT` override `data/` and `out/`. Neither is ever committed.

Areas are defined in `src/petit_paris/areas.py` (`m1-slice`: the 30 tiles of M1; `dev-tile`: one
tile for quick runs). Conventions (CRS, world origin, tile grid) live in `src/petit_paris/geo.py`.

## Sources (`src/petit_paris/ingest/sources.py`)

| id | What | Normalized to |
|---|---|---|
| `apur-emprise-batie` | Apur building footprints, heights, period, roofs (ArcGIS REST, area tiles) | `buildings.parquet` |
| `ign-bdtopo` | IGN BD TOPO heights, used where Apur has none (WFS) | (into `buildings`) |
| `osm` | Geofabrik Île-de-France PBF → `osmium extract -b` bake bbox | `osm_{roads,rail,water,green,plazas,trees,pois}.parquet` |
| `idfm-gtfs` | IDFM GTFS, metro + RER A–E trips with a stop in the bake bbox | `gtfs_*.parquet` |
| `idfm-acces` | Station entrances | `entrances.parquet` |
| `idfm-validations` | Daily validations + hourly profiles, latest quarter | `ridership_{daily,profile}.parquet` |
| `paris-comptages-routiers` | Road counters, last 8 weeks, bake bbox | `road_{profile,segments}.parquet` |
| `paris-comptages-velo` | Bike counters, last 8 weeks, bake bbox | `bike_{profile,sites}.parquet` |
