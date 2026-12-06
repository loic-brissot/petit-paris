# M1 — Vertical slice: implementation plan

Status: ready to implement (2026-12-06). Read with [SCOPE.md](SCOPE.md) (the why) and
[CONTRIBUTING.md](../CONTRIBUTING.md) (the how). This document is the *what*: decisions, data contracts,
PR breakdown and definition of done. If something here turns out wrong, fix this file in the same PR.

## 1. Goal

One end-to-end, deployed slice of Paris around Châtelet and the islands that proves the art direction and
every layer of the architecture: baked static data, live feeds, deterministic client simulation, scrubbing.

## 2. Decisions

| Topic | Decision |
|---|---|
| Slice | 1er + 4e: tiles `i = 1301…1306`, `j = 13722…13726` → **30 tiles**, Lambert-93 `x 650 500–653 500`, `y 6 861 000–6 863 500` (3 × 2.5 km) |
| Bake margin | Transit trips, routes and graph are baked from a 1 km buffer around the slice so movers enter/leave naturally. Only slice tiles get buildings |
| Layers | Buildings, ground (Seine, parks, streets), metro + RER x-ray, Vélib', cars/taxis/vans, private bikes, **pedestrians** |
| Not in M1 | Tram (M2: no tram in the slice), search/fly-to (M2), PRIM (M3), Eiffel Tower sparkle (not in the slice → M2) |
| Features | Time: live / scrub within today / ×1 ×10 ×60. Inspect + follow (trains, Vélib', cars, bikes). Day/night + live weather. FR/EN. Attribution panel |
| Camera | Constrained orbit: free rotation around the vertical axis, pitch 25–60°, zoom bounded (≈ 150 m to 3 km view width), pan clamped to the slice + margin. Inertia on touch and mouse |
| Perf devices | **iPhone 12** (Safari) and **Pixel 6a** (Chrome) define the budget: 60 fps target, never below a stable 30 fps |
| Secrets | PRIM key in SSM Parameter Store (not needed before M3) |

## 3. Data sources as verified (2026-12-06)

| Data | Source / access | Notes |
|---|---|---|
| Building footprints, heights, era, roofs | **Apur `EMPRISE_BATIE_PARIS`** (ODbL), ArcGIS REST `https://carto2.apur.org/apur/rest/services/OPENDATA/EMPRISE_BATIE_PARIS/MapServer/0`, Lambert-93, 128 210 features, 3 000 per page | Fields used: `h_med`, `h_max`, `an_const`, `c_perconst` (period), `c_forme_toit` (Plate / À deux pentes / Brisis-terrasson = mansard), `c_toiture_mat` (Tuile / Minéral / Végétal / Autre, zinc is in "Autre"), `c_tissu`, `c_morpho`, `b_igh`, `al_med_mnt` (ground altitude) |
| Height fallback | IGN BD TOPO V3 via Géoplateforme WFS `https://data.geopf.fr/wfs/ows`, layer `BDTOPO_V3:batiment` (Licence Ouverte 2.0) | `hauteur` present. Used only where Apur heights are null |
| Streets, water, parks, rail tunnels, POIs | OpenStreetMap (ODbL). Geofabrik `ile-de-france-latest.osm.pbf`, clipped with `osmium extract -s smart` to the bake bbox | 341 MB (2026-12-06), 12.5 MB once clipped; extract + parse ≈ 2 min, 3.6 GB RSS. Cache it in CI |
| Metro / RER timetable + shapes | IDFM GTFS zip (~154 MB, `stop_times.txt` 1 GB unzipped), see SCOPE §3 | Keep `route_type` 1 and `route_type` 2 with `route_short_name` A–E (Transilien/TER dropped) with a stop in the bake bbox: 19 routes, ~73 k trips |
| Station entrances | IDFM `acces` dataset (2 526 records): `accxespg2154`, `accyespg2154`, `accisentry`, `accisexit` | Pedestrian spawn points |
| Station ridership | IDFM `validations-reseau-ferre-nombre-validations-par-jour-{q}-trimestre` (daily counts) × `…-profils-horaires-par-jour-type-{q}-trimestre` (`cat_jour`, `trnc_horr_60`, `pourcentage_validations`) | Pedestrian volumes by hour and day type. Quarter = the one with the latest `max(jour)` (portal dates are unreliable). `id_zdc` = the number in the GTFS parent `stop_id` (`IDFM:71264`) |
| Vélib' | GBFS `station_information` / `station_status`, 1-min poll, custom User-Agent | See SCOPE §3 |
| Road / bike flows | Paris `comptages-routiers-permanents`, `comptage-velo-donnees-compteurs` (D-1, hourly) | Hour-of-week profiles from the last 8 weeks in the bake bbox (838 road segments, 36 bike counters) |
| Weather | Open-Meteo `/v1/forecast?current=temperature_2m,precipitation,cloud_cover,visibility,weather_code,is_day` | No key, CC BY 4.0, works |

## 4. Art direction v0 — "Townscaper × Tiny SFO"

Readable real geography (Tiny SFO) rendered as soft, toy-like, rounded blocks (Townscaper). C2 produces a
mood board (`docs/art/`) and these become tunable constants in `web/src/render/palette.ts`.

- **Buildings**: walls coloured by construction period, all pastel, warm cast:
  pre-1800 warm ochre · 1801–1850 sand · **1851–1914 (Haussmann) cream/limestone** · 1915–1939 brick rose ·
  1940–1975 pale grey-blue · 1976+ mint/white. ±4 % deterministic lightness jitter per building
  (`hash(building id)`) so blocks don't look flat.
- **Roofs**: `Brisis-terrasson` → mansard: a steep brisis (≈ 70°, 1 floor high) topped by a flat terrasson,
  zinc blue-grey `#8c9bab`. `À deux pentes` → gable, terracotta. `Plate` → flat, light grey, green if
  `Végétal`. Monuments (`c_tissu = Edifice remarquable`) keep their footprint/height but get a cooler stone
  tone; hand-made hero meshes (Notre-Dame, Hôtel de Ville) are out of scope for M1.
- **Forms**: slightly rounded/bevelled top edges (baked normals), no windows, soft vertex AO baked by the
  pipeline at wall bases.
- **Ground**: warm paper `#efe4d2`, streets a shade darker, Seine `#8fc1cf` with gentle normal ripple,
  parks `#cfe3c8` with low-poly lollipop trees (OSM `natural=tree`, capped per tile).
- **Light & post-FX**: hemisphere + sun (suncalc), soft shadows (high tier only), tilt-shift depth blur and
  thin ink outlines (depth/normal edge) on high/medium tier, fog to the sky colour.
- **Night**: sky and fog shift to deep blue, emissive warm windows randomly lit per building (seeded,
  fraction follows the hour), street-light glow points along major streets.
- **X-ray underground layer**: toggle. Ground goes 35 % transparent with a paper-grain overlay; tunnels drawn
  as soft glowing tubes in the line colour, stations as rounded pills, trains as bright capsules.
- **Movers**: chunky toy shapes, readable at zoom-out: cars as rounded boxes (palette of 8 colours; taxis
  white with a light, vans taller), bikes as tiny cyclists, Vélib' with green/blue frame (mechanical/e-bike),
  pedestrians as capsule "pawns" visible below ≈ 600 m view width.

## 5. Data contracts

All baked outputs go to `s3://…/assets/v{build}/`, which is immutable. `assets/current.json` points at the live build.
Binary files are little-endian; positions are float32 **world metres** (Lambert-93 minus `CITY_ORIGIN`, see
`geo.py` / `geo.ts`). Every format has: a Python writer in `pipeline/src/petit_paris/formats/`, a TS reader
in `web/src/data/formats/`, and a small golden fixture in `fixtures/` that **both** test suites read, so the
pre-commit hooks catch any drift between writer and reader. The byte-level spec is
[formats.md](formats.md), which is normative; this section is the summary.

### 5.1 Manifest — `assets/v{build}/manifest.json`

```json
{
  "build": "2026-12-08T05-00Z-1a2b3c4",
  "schema": 1,
  "area": { "name": "m1-slice", "tiles": ["1301_13722", "…"] },
  "sources": [{ "id": "apur-emprise-batie", "fetched": "2026-12-08", "licence": "ODbL-1.0" }],
  "tiles": { "1301_13722": { "buildings": ["lod0.glb", "lod1.glb"], "ground": "ground.glb", "bytes": 412345 } },
  "calendar": { "2026-12-08": "weekday" },
  "transit": { "serviceDays": ["2026-12-08", "…"], "routes": "transit/routes.json", "shapes": "transit/shapes.bin",
               "stations": "transit/stations.json", "trips": "transit/{serviceDay}/{HH}.bin",
               "tripHours": { "2026-12-08": [5, 6, "…", 25] } },
  "movers": { "modes": ["car", "bike", "walk"], "routes": "movers/{mode}/{tile}.bin", "demand": "movers/demand.json",
              "peds": "peds/{tile}.bin" }
}
```

`calendar` gives each service day's day type (holidays included). `tripHours` lists the hours that have a
trips file. `assets/current.json` is `{ "schema": 1, "build", "manifest": "v{build}/manifest.json" }`.

### 5.2 Tiles — `tiles/{tile}/lod0.glb`, `lod1.glb`, `ground.glb`

- glTF 2.0 binary, one merged mesh per material group (`buildings`, `ground`, `water`, `trees`),
  `EXT_meshopt_compression` + `KHR_mesh_quantization` (gltfpack). Vertex colours (`COLOR_0` RGBA8, linear;
  alpha = per-building seed) carry the palette, so materials stay shared and draw calls minimal.
- `lod0`: full roofs and bevels. `lod1`: flat extrusions merged per city block, simplified footprints
  (≈ 1/8 of the triangles). Client switches by camera distance.
- Budgets per tile: lod0 ≤ 60 k triangles, ≤ 400 kB transferred. lod1 ≤ 8 k triangles.

### 5.3 Transit

- `transit/routes.json`: `{ "schema": 1, "routes": [{ "id", "short", "long", "mode": "metro|rer", "color", "textColor" }] }`.
- `transit/shapes.bin`: for each shape, vertices `(x, y, z)` with `z` the depth (0 surface, negative
  underground), and cumulative distance per vertex. Underground detection: a shape segment counts as tunnel if it
  lies within 15 m of an OSM `railway=subway|rail` way with `tunnel=yes`. Depth is a per-mode constant
  (metro −12 m, RER −25 m) with 80 m ramps at portals. A pipeline test checks that the median GTFS-shape ↔ OSM
  distance is < 10 m per line and flags outliers.
- `transit/{serviceDay}/{HH}.bin`: trips **active** during hour `HH` (a trip can appear in two
  files, with the same `tripKey`: the client deduplicates). Per trip: trip key, route index, shape index,
  direction, headsign index, then stop arrays `(distAlongShape f32, arr i32, dep i32, station u16)` in seconds
  **since GTFS service-day noon − 12 h** (the GTFS definition, DST-safe; values can exceed 86 400, and `HH`
  can be ≥ 24). The client loads the current hour ± 1, including yesterday's service day past midnight.
- `transit/stations.json`: parent stations in the bake bbox with world position and the route indices they serve.
- Trips are clipped to their stops inside the bake bbox plus one stop on each side (shapes are cut to match),
  so trains enter and leave between real stations. GTFS has no `shape_dist_traveled`: stops are projected
  monotonically on the shape (median 6 m from the platform). Yesterday is baked too, for the hours past midnight.

### 5.4 Ambient movers (cars, bikes, pedestrians)

- **Route library** `movers/{car|bike|walk}/{tile}.bin`: routes whose origin is in `{tile}`. Per route: polyline
  (world x, y), cumulative distance, a base speed (m/s), 4 speed factors (night, AM peak, midday, PM peak),
  a pick weight, and for walk routes the index of their start point in `peds/{tile}.bin`.
- **Demand** `movers/demand.json`: for car and bike, each day type (`weekday|saturday|sunday_holiday`), tile and
  local hour, departures per hour from the tile (float), plus the hour → speed-period map. The pipeline fits
  tile rates and route weights so edge loads match the counter profiles (§6, P5).
- **Pedestrian spawns** `peds/{tile}.bin`: points (station entrances and POIs) with departures per hour per
  day type. Walk routes start at these points; walk demand lives here, not in `demand.json`.
- **Display scale**: counters and ridership give real flows (≈ 100 k car departures/hour in the bake bbox),
  far more than the instance caps. The pipeline fits the *relative* flows to the counters, then scales
  rates so that at the busiest hour about 1 200 cars and 600 bikes are on screen across the slice, and the
  busiest tile has about 250 pedestrians from station entrances (POIs add a few per hour each). The scale
  factors are logged by the bake.
- **Client generation (deterministic)**: for each 5-minute slot `s`, mode `m`, tile `k`: the RNG is seeded
  with `hashSeed("{serviceDay}:{m}:{k}:{s}")`. The departure count is Poisson(rate × 5 min) (car/bike: the
  tile rate; walk: each spawn point's rate). Each departure picks a route (by weight; walk: among the routes
  starting at that point) and a start offset within the slot. Position at time `t` is the route sampled at
  `(t − t0) × speed`. No agent interaction (SCOPE §4). Same inputs → same city for every visitor.

### 5.5 Live feeds (written by Lambdas, CloudFront TTL 30 s)

- `live/velib/stations.json` (refreshed hourly): `{ "schema", "fetched", "stations": [[id, code, name, x, y, capacity], …] }`.
  The order is append-only (stations that leave the feed stay with capacity 0), so indices never change meaning.
- `live/velib/latest.json`: `{ "schema", "t": epoch_s, "fetched": epoch_s, "s": [[mech, ebike, docks] | null, …] }` in
  `stations.json` order.
- `live/velib/history/{YYYY-MM-DD}/{HH}.json` (UTC date and hour): `{ "schema", "fetched", "e": [[t, stationIdx, dMech, dEbike], …] }`
  (from snapshot diffs). Rewritten each minute for the current hour. Expired after 3 days (lifecycle rule).
- **Ride inference (client, deterministic)**: a departure (negative delta) is paired with the earliest
  later arrival (positive delta, same bike type) whose distance/time ratio fits 8–25 km/h, using greedy
  matching in event order. Unpaired departures (e.g. "now") head to a destination drawn by a gravity
  model seeded by the event, and are re-paired when the arrival shows up. Rides follow the `bike` route graph.
- `live/weather/latest.json`: the Open-Meteo `current` block (requested with `timeformat=unixtime`) plus `fetched`.
- Every live file carries `fetched`. The client shows "data N min old" past 5 min and falls back to
  schedule/ambient only.

## 6. Pipeline (Python, `pipeline/`)

CLI: `uv run petit-paris {ingest,bake,publish} --area m1-slice [--day YYYY-MM-DD]`.

1. **ingest**: download with an HTTP cache (ETag/Last-Modified) into `pipeline/data/raw/`, record
   fetch date and checksum per source. Apur: paginated REST query on the bake bbox (`geometry` + `outSR=2154`).
   OSM: Geofabrik PBF → `osmium extract -b`. GTFS: full zip, filtered with polars (lazy) to metro/RER trips in the bbox.
2. **normalize**: GeoParquet in `pipeline/data/work/` (geopandas / shapely 2 / pyogrio).
3. **bake**: produce `pipeline/out/v{build}/` per the §5 contracts. Meshes: earcut triangulation + roof
   generators → glTF via `pygltflib` → `gltfpack -cc` (npm `gltfpack`).
   Graphs: OSM → `igraph` (drive / bike / walk profiles).
   Calibration: IPF-style scaling of route demand so that baked edge flows match the hourly counter profiles
   (Paris counters for cars/bikes; ridership × profiles for walk).
4. **publish**: upload `out/v{build}` to `assets/v{build}` (boto3, `.bin`/`.glb` brotli, immutable), then write
   `assets/current.json` last; prune all but the newest 7 builds (never the live one).

Runs in GitHub Actions (`pipeline.yml`): daily at 05:00 Europe/Paris + manual dispatch. It bakes yesterday, today + 7 service
days, caches raw downloads, and assumes `petit-paris-ci-publish-assets` (OIDC, main only, write `assets/*`).
Tests (pytest, pre-commit): geometry unit tests, format golden fixtures, the shape/OSM alignment check on a
committed mini-extract, and calibration converging on a toy graph.

## 7. Live feeds (`lambdas/`, Python 3.13, arm64, 128 MB, stdlib + boto3 only)

| Function | Schedule | Writes | Notes |
|---|---|---|---|
| `petit-paris-velib` | every 1 min | `live/velib/*` | Reads its previous `latest.json` to diff. Custom User-Agent. Writes hourly `stations.json` |
| `petit-paris-weather` | every 15 min | `live/weather/latest.json` | |

Terraform (`infra/prod/feeds.tf`): function, bounded role (`s3:GetObject/PutObject` on `live/<feed>/*`
only), EventBridge Scheduler schedule, log group (14 days), alarm on `Errors ≥ 3 in 10 min` → SNS
email. Packaging: `uv` builds a zip per function. Unit tests with recorded responses (pre-commit).

## 8. Client (`web/`)

- `core/clock.ts`: sim time (live / scrub / ×N), service-day resolution (Europe/Paris, DST-safe), "now" snapping.
- `data/`: manifest loading, tile streaming by camera distance and priority, LOD switching, format readers, live
  polling (30 s Vélib', 5 min weather).
- `sim/worker.ts`: a Web Worker computes all mover transforms for `t` into a `SharedArrayBuffer`
  (`[x, y, z, heading]` per instance, per mode). The main thread copies them into `InstancedMesh` buffers. If
  `crossOriginIsolated` is false, it falls back to transferable buffers.
- `render/`: scene, palette, materials, post-FX, x-ray layer, day/night (suncalc), weather (rain particles,
  fog density, cloud dimming), quality tiers.
- `ui/`: time bar (live button, scrub, speed), inspect card (line, headsign, next stop + ETA, delay = "schedule"
  in M1), follow camera, x-ray toggle, quality toggle, attribution panel, FR/EN strings.
- **Quality tiers**: chosen from GPU caps + DPR + a 2-second frame-time probe, overridable. Low: no shadows,
  no post-FX, DPR ≤ 1.5, peds radius 300 m. High: shadows 2048, tilt-shift + outlines, DPR ≤ 2.
- **Budgets (iPhone 12 / Pixel 6a, medium tier)**: first frame ≤ 4 s on fast 4G, ≤ 15 MB transferred
  for the full slice, ≤ 400 k visible triangles, ≤ 120 draw calls, instance caps: cars 800, bikes 1 600 (M1.1:
  cars : bikes : pedestrians = 1 : 2 : 10), Vélib' 600, pedestrians 8 000, trains: all.

## 9. Infra changes

- **Bootstrap (admin apply)**: widen `petit-paris` for `lambda:*` on `function:petit-paris-*`,
  `scheduler:*` on `schedule/*/petit-paris-*`, `logs:*` on `/aws/lambda/petit-paris-*`, `cloudwatch` alarms
  `petit-paris-*`, `sns` topic `petit-paris-*`. The boundary already covers the
  Lambdas' S3 and log writes; it gains only `lambda:InvokeFunction` on `function:petit-paris-*`, for the
  EventBridge Scheduler roles.
- **Prod**: feeds (above), `petit-paris-ci-publish-assets` role (write `assets/*`), CloudFront unchanged.
- **Verified in P6**: CloudFront compresses `application/json` (br) but not `model/gltf-binary` nor
  `application/octet-stream`. `publish` uploads `.bin` and `.glb` brotli-compressed (`Content-Encoding: br`):
  meshopt output is built to be entropy-coded on top (m1-slice GLBs 10.1 → 4.3 MB, trips 22.9 → 6.0 MB).

## 10. PR breakdown

`A` first. After it, the three tracks are independent and can run in parallel sessions, each in its own
worktree. Within a track, PRs land in order. Client PRs develop against `fixtures/` until real outputs exist.

| # | Branch | Content | Depends on |
|---|---|---|---|
| **A** | `feat/data-contracts` | `docs/formats.md` (from §5), Python writers + TS readers + golden fixtures for every format | — |
| **P1** | `feat/pipeline-ingest` | CLI, HTTP cache, source registry, Apur/OSM/GTFS/IDFM/counters ingest, normalize | A |
| **P2** | `feat/pipeline-buildings` | Roof generators, LOD0/LOD1, AO, gltfpack, per-tile budgets test | P1 |
| **P3** | `feat/pipeline-ground` | Seine, parks, streets, trees → `ground.glb` | P1 |
| **P4** | `feat/pipeline-transit` | GTFS → routes/shapes/stations/hourly trips, tunnel detection + alignment check | P1 |
| **P5** | `feat/pipeline-movers` | Graphs, route libraries, demand calibration, pedestrian spawns | P1 |
| **P6** | `feat/pipeline-publish` | publish step, `pipeline.yml`, publish-assets role, CloudFront compression check | P2–P5 |
| **L1** | `infra/feeds-iam` | Bootstrap widening (admin apply) + reusable Lambda module | — |
| **L2** | `feat/feed-velib` | Vélib' Lambda + history + tests + schedule | A, L1 |
| **L3** | `feat/feed-weather` | Weather Lambda + schedule | L1 |
| **C1** | `feat/web-shell` | Clock, manifest/tile streaming, LOD, constrained-orbit camera, quality tiers | A |
| **C2** | `feat/web-art` | Mood board, palette, materials, buildings/ground render, post-FX | C1 |
| **C3** | `feat/web-sim-worker` | Worker + SharedArrayBuffer + instancing, fallback | C1 |
| **C4** | `feat/web-transit` | Trains on shapes, stations, x-ray layer | C3 |
| **C5** | `feat/web-velib` | Station fill, ride inference + rendering | C3, L2 (fixture OK before) |
| **C6** | `feat/web-ambient` | Cars, bikes, pedestrians playback | C3 |
| **C7** | `feat/web-sky` | Day/night, weather, night windows/lights | C2, L3 (fixture OK before) |
| **C8** | `feat/web-ui` | Time bar, inspect + follow, x-ray/quality toggles, attribution, i18n | C4–C6 |
| **C9** | `feat/web-perf` | Device pass on iPhone 12 / Pixel 6a, budgets enforced | all |

## 11. Definition of done

- The deployed URL shows the 30-tile slice in the Townscaper × Tiny SFO style, refreshed daily by the pipeline.
- Metro and RER trains move on schedule through the x-ray layer. At any moment their positions match the GTFS
  timetable within 10 s, and spot checks against stop times are covered by a test.
- Vélib' station fill matches `station_status` within 2 min. Rides appear between stations.
- Cars, bikes and pedestrians follow hour-of-week profiles. Two browsers open at the same time show the same movers.
- Scrubbing across today and ×60 work without visible jumps. "Live" snaps back to now.
- Inspect + follow works on trains, Vélib', cars and bikes. Day/night follows the real sun, and the weather matches Open-Meteo.
- FR/EN, attribution panel listing every source in DATA_LICENSE.md.
- iPhone 12 and Pixel 6a: ≥ 30 fps stable on the medium tier while orbiting at full slice zoom-out. Budgets in §8 hold.
- AWS cost stays within the budget, Lambda error alarm wired, no infra drift.

## 12. Risks and open points

- **Real-device testing**: needs an iPhone 12 and a Pixel 6a, physical or on a device cloud. Who provides them?
- Apur and OSM footprints can disagree (courtyards, recent works). Apur is the reference for buildings and OSM for
  everything else; small overlaps are acceptable.
- No open tunnel-depth data: constants per mode, tuned visually.
- GTFS stop_times is large: filter lazily with polars and keep CI memory under 7 GB.
- Vélib' ride inference is heuristic. In the "now" view, rides begin with about a 1–2 min delay.
- The Geofabrik extract size and CloudFront binary compression are unverified (see P1 and P6).
- Bike-counter data has a quality warning (SCOPE §3). Sanity-check it before calibrating, and fall back to
  generic hourly curves if it's broken.
