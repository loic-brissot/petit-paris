# Pipeline

Python data pipeline (uv). Ingests open data, bakes tiles and timelines into `out/`
(design: [M1-PLAN §6](../docs/M1-PLAN.md#6-pipeline-python-pipeline); formats: [formats.md](../docs/formats.md)).

```bash
uv sync
uv run pytest
uv run petit-paris ingest --area m1-slice            # download (HTTP-cached) + normalize
uv run petit-paris ingest --area m1-slice --only osm # one source
uv run petit-paris bake --area m1-slice              # → out/v{build}/
uv run petit-paris bake --only buildings             # one stage
uv run petit-paris publish --dry-run                 # latest out/v{build}: plan + compress only
uv run petit-paris publish --bucket NAME             # → s3://NAME/assets/v{build}/ + assets/current.json
```

System tools: [`osmium-tool`](https://osmcode.org/osmium-tool/) (`brew install osmium-tool`,
`apt install osmium-tool`) and Node.js (`npx gltfpack@1.3.0` is fetched on first use; set
`GLTFPACK=/path/to/gltfpack` to use a native binary).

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

## Bake stages (`src/petit_paris/bake/`)

| Stage | Writes | Notes |
|---|---|---|
| `buildings` | `tiles/{tile}/lod0.glb`, `lod1.glb` | Roofs by `c_forme_toit` (mansard, hip/gable, flat), walls by period, AO at wall bases, party walls hidden up to the neighbour's height. lod1 = blocks merged and simplified. Budgets checked per tile |
| `ground` | `tiles/{tile}/ground.glb` | OSM paper, streets (width by class), parks, plazas; the Seine 4 m below street level with quay walls; bridge decks; up to 400 lollipop trees per tile (`natural=tree`, not in water or buildings) |
| `transit` | `transit/routes.json`, `stations.json`, `shapes.bin`, `{serviceDay}/{HH}.bin` | Service days `--day − 1 … + 7`. Trips clipped to the bake-bbox stops ± 1; stops projected monotonically on the shapes; tunnels = within 15 m of an OSM `tunnel=yes` track (metro −12 m, RER −25 m, 80 m ramps). Logs the shape ↔ OSM median per line (warns ≥ 10 m) |
| `movers` | `movers/{car,bike,walk}/{tile}.bin`, `movers/demand.json`, `peds/{tile}.bin` | OSM drive/bike/walk graphs (igraph). Car/bike route libraries from each tile, flows fitted to the road/bike counters (IPF-style), scaled to ~1 200 cars / 600 bikes on screen at peak. Pedestrians spawn at station entrances (ridership × hourly profile) and POIs |

`bake` ends with `manifest.json`, built from what is in `out/v{build}/` (fails if a promised file is
missing). `publish` uploads every file with `Cache-Control: public, max-age=31536000, immutable`
(`.bin`/`.glb` brotli-compressed with `Content-Encoding: br`, since CloudFront only compresses the JSON),
the manifest after every file it lists, then `assets/current.json` (`max-age=30`), and deletes all but
the newest `--keep 7` builds. `.github/workflows/pipeline.yml` runs ingest → bake → publish daily at
05:00 Paris (and on dispatch) with the `petit-paris-ci-publish-assets` role; the raw downloads are cached.
