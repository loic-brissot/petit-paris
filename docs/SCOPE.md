# Petit Paris — Scope & Architecture (draft v0.1, 2026-12-06)

A stylised, miniature, "live-ish" 3D Paris in the spirit of Tiny SFO. Transit is interpolated from
public timetables (and later real-time); everything else is a deterministic simulation calibrated
on open data.

## 1. Decisions so far

| Topic | Decision |
|---|---|
| Purpose | Public side project, must survive a traffic spike, near-zero idle cost |
| Devices | Desktop **and** mobile web, equally first-class |
| Look | Stylised miniature (low-poly, warm palette, tilt-shift), custom renderer |
| Art direction | Between Townscaper (soft pastel blocks, rounded forms, toy-like charm) and Tiny SFO (legible real geography, live-diorama detail) |
| Area | Paris intra-muros first, uniform procedural detail. Petite couronne = phase 2 |
| Transit v1 | Metro + RER (x-ray "ghost" underground layer) + Tram. Bus/Transilien/mainline later |
| Simulated v1 | Vélib', cars/taxis/vans, private bikes, pedestrians: "calibrated ambient" |
| Time | Opens on *now*; scrub within the day and speed up (×10, ×60) |
| Real-time | GTFS timetable at launch; PRIM corrections + disruptions in v1.x |
| Shared world | Deterministic client simulation: same seed → every visitor sees the same city |
| Features v1 | Inspect + follow, day/night + live weather (+ Eiffel sparkle), search / fly-to |
| UI language | FR + EN (i18n), browser language picks the default |
| Budget | €0–10 / month on an **existing AWS account**, dedicated least-privilege roles |
| Stack | Three.js + TypeScript (Vite) frontend · Python data pipeline · OpenTofu/Terraform |
| Repo | Public OSS (code MIT, data ODbL attribution). You + Claude |
| Domain | None yet. Start on the CloudFront URL |
| Density | On screen, per tile and hour: cars : bikes (private + Vélib') : pedestrians = **1 : 2 : 10** (decided 2026-12-06) |
| Landmarks | Monuments keep their real height and silhouette (OSM `building:part` + a few hand-made hero models), never flattened or averaged |
| Car access | Cars only on roads open to them: no cycleways, busways, destination-only roads in transit, or through traffic in the Paris Centre ZTL |
| Keyboard | Physical keys (`KeyboardEvent.code`): WASD on QWERTY = ZQSD on AZERTY. A QWERTY/AZERTY toggle sets only the help labels |
| Milestone 1 | Vertical slice: Châtelet / Île de la Cité (~1er/4e), end to end, deployed. Tram moves to M2 |

## 2. Core architectural idea

**Almost everything is static or a pure function of time.**

```
                 ┌──────────────── offline (GitHub Actions, free for public repos) ───────────────┐
 open data ───►  │ Python pipeline: buildings → GLB tiles · street graph · GTFS → trip timelines │ ──► S3 /assets (immutable, hashed)
                 │ · precomputed route libraries for cars / bikes / pedestrians                   │
                 └────────────────────────────────────────────────────────────────────────────────┘
                 ┌──────────────── live (AWS, a few tiny Lambdas on a schedule) ───────────────────┐
 Vélib GBFS ──►  │ every 1 min: fetch → diff → write compact snapshot + 24h ring buffer           │ ──► S3 /live (short TTL)
 weather ─────► │ every 15 min · (v1.x) PRIM global next-passages every ~90 s (1,000 req/day)    │
                 └────────────────────────────────────────────────────────────────────────────────┘
                                                   │
                                 CloudFront (OAC, gzip/brotli, cache) ◄── browsers
                                                   │
             browser: Three.js renderer + Web Worker sim — position = f(trip, t, seed)
```

- **Visitors never hit compute**: only CloudFront → S3. Cost doesn't grow with visitors, apart from
  egress (see §7).
- **Determinism**: every moving thing is a *trip* with a departure time and a precomputed path.
  Position at time `t` is a pure function, so scrubbing, speed-up and "everyone sees the same
  tram" come free, with no stepping and no server. Seeds = `hash(service_date, tile, slot)`.
- **The client never does routing.** The pipeline precomputes route libraries offline. The client
  only samples from them and interpolates. That keeps mobile CPU low.

## 3. Data sources (Paris v1)

| Layer | Source | Notes / to verify |
|---|---|---|
| Building footprints + era/roof type | Apur "emprise bâtie" (ODbL) | Drives colour + roof style (Haussmann mansard vs modern flat) |
| Building heights | Apur `h_med` (median), else IGN BD TOPO (Licence Ouverte 2.0), else 12 m | `h_med` flattens monuments: landmarks use `h_max` and OSM `building:part` heights (M1.1) |
| Terrain (relief) | IGN RGE ALTI 1 m DTM (Licence Ouverte 2.0), Géoplateforme WMS-R, fetched at 5 m ([details](#verified-2026-12-07)) | ✅ Smoothed and exaggerated 2× into one 20 m heightfield (M2.1, formats.md §10). Fallback if the service goes away: BD ALTI 25 m |
| Streets, water, parks, rail | OpenStreetMap (ODbL) via pyrosm/osmnx | Also `tunnel=*`/`layer=*` to split underground vs surface track |
| Metro/RER/Tram timetable | IDFM GTFS ([details](#verified-2026-12-06)) | ✅ Shapes are on 99.99% of trips and follow real track curves. ODbL (IDFM offer data), see licence note |
| Underground depth | none open | Stylised constant depth per line + ramps at portals |
| Vélib' | GBFS `station_information` / `station_status` (ODbL, Ville de Paris) | ✅ Live, 1,525 stations, e-bike vs mechanical split. Blocks Python's default User-Agent, so send a custom one |
| Car flows | Paris "comptages routiers permanents" (ODbL) | ⚠️ **Not live**: hourly counts published the next day (D-1), 13 months rolling, ~3,000 road segments → hour-of-week profiles |
| Bike flows | Paris "comptage vélo" counters (ODbL) | ⚠️ **Not live**: D-1 hourly. The dataset carries a data-quality warning dated 2023-09-08 → profiles only, sanity-check before use |
| Pedestrian density | IDFM "validations réseau ferré : profils horaires par jour type" (quarterly) + OSM POI density | ✅ Hourly ridership profile per station and day type. Pedestrians come out of metro exits in proportion |
| Weather | Open-Meteo (CC BY 4.0, no key) | Rain, fog, cloud → shader/particles |
| Sun / night | computed client-side (suncalc) | Street lights, window glow, Eiffel sparkle on the hour after dark |
| Search | Local index (stations, monuments) + BAN/Géoplateforme geocoder for addresses | Geocoder called from the client, no proxy needed |
| (v1.x) Real-time | PRIM (IDFM), free account (✅ created) | ⚠️ Quotas from a secondary source (global request 1,000/day). No GTFS-RT feed. API key storage: see §6 |

**Licences (decided 2026-12-06):** code is **MIT**. Data keeps its source licence, and every source is
credited in the UI's attribution panel and in `DATA_LICENSE.md`:

- **ODbL**: OpenStreetMap, Apur, Ville de Paris datasets (road and bike counters, Vélib'), IDFM offer
  data (timetables, accessibility, validations) and PRIM real-time data. Baked tiles derived from
  these are a derivative database and are published under ODbL.
- **Licence Ouverte (Etalab) 2.0**: IGN BD TOPO, IGN RGE ALTI, IDFM reference data (stops, lines).
- **CC BY-NC-ND 3.0 FR**: IDFM maps and plans. Not used: no derivatives allowed.
- **CC BY 4.0**: Open-Meteo weather.

One discrepancy: on 2026-12-06 the GTFS dataset's own metadata on IDFM's portal read "Licence Mobilité",
linking to a text hosted by La Fabrique des Mobilités, and transport.data.gouv.fr tags it `mobility-licence`.
If that label is current, its terms apply to the timetable instead of ODbL. Confirm with
contact-prim@iledefrance-mobilites.fr before the public launch (M2).

### Verified 2026-12-07

- **IGN RGE ALTI (terrain)**:
  - Endpoint: `https://data.geopf.fr/wms-r/wms` (WMS 1.3.0 `GetMap`), layer
    `ELEVATION.ELEVATIONGRIDCOVERAGE.HIGHRES`, `CRS=EPSG:2154`, `FORMAT=image/x-bil;bits=32`: raw
    little-endian float32 metres above sea level, rows north to south, `-99999` where there is no
    data. No key needed. Licence Ouverte (Etalab) 2.0, credit "© IGN".
  - The service resamples the 1 m RGE ALTI grid to the requested pixel size. A 1 000 × 1 000 px request
    (5 km at 5 m) answers in about a second. The gateway allows one request per second, so the ingest
    sleeps 1.1 s between uncached ones. The whole bake bbox (Paris + 1 km, plus 100 m of padding) is
    4 043 × 2 362 px: 12 requests, 38 MB.
  - Altitudes over the bbox run from 11 to 173 m (Mont-Valérien, at the western edge). Montmartre is
    about 130 m and the Seine about 26 m.
  - BD ALTI 25 m was not needed and stays the fallback.

### Verified 2026-12-06

- **IDFM GTFS**:
  - Download: `https://eu.ftp.opendatasoft.com/stif/GTFS/IDFM-gtfs.zip`, about 154 MB. Covers the next
    30 days, updated 3× a day (8:00, 13:00, 17:00).
  - Metadata from the national portal (transport.data.gouv.fr): 2,030 routes, 563,996 trips, 563,920 of
    them with a shape. Validator issues are minor: 98 unusable trips, 76 trips whose stop times can't be
    interpolated.
  - Metro shapes, sampled through IDFM's `traces-des-lignes-de-transport-en-commun-idfm` dataset: 11–21
    points per km, i.e. real track curves, not straight stop-to-stop segments. That dataset gives each
    line's geometry as GeoJSON, handy for prototyping without the full zip.
  - Planned metro works and replacement buses are in the timetable, but RATP bus and tram works aren't.
- **Vélib' GBFS**:
  - Old-style GBFS: no `version` field, and `ttl` is 3600 even though counts change minute by minute.
  - Each station gives `num_bikes_available_types` (mechanical vs e-bike) and its own `last_reported`.
  - Returns HTTP 403 to Python's default `urllib` User-Agent, so the Lambda must send its own.
  - Freshness, polled at 04:45 Paris time: the feed was regenerated about 40 s before each of 4 reads, and
    29–41 stations changed count each minute, so a 1-minute poll is the right cadence. A station's
    `last_reported` only moves when its count changes (median 40 min old at night).
- **Paris road and bike counters**: both are published at D-1 with hourly resolution. The road dataset
  has `q` (flow), `k` (occupancy rate) and `etat_trafic` per segment. Open real-time road data
  (*Circulation en temps réel*) exists only for the national road network, which isn't useful inside Paris.
- **PRIM**:
  - The portal pages refuse automated reading, so these figures come from the national portal's page
    for the IDFM dataset. Confirm them once logged in.
  - A PRIM account is required.
  - Quotas per day: unit "prochains passages" (one stop) 1,000,000; global "prochains passages" (whole
    network) 1,000, i.e. at most one request every ~87 s; traffic messages (Info Trafic, and messages
    shown on station screens) 20,000.
  - Real-time coverage doesn't yet include every line; IDFM publishes a dataset listing what's covered.

## 4. Simulation design ("calibrated ambient")

| Mover | Generation | Calibration |
|---|---|---|
| Metro / RER / Tram | One instance per GTFS trip; interpolate along shape between stop times (dwell at stations) | v1.x: shift by PRIM predicted delays; disruptions remove or hold trains |
| Cars / taxis / vans | Offline: route library of OD paths on the drive graph, weighted so edge loads ≈ sensor flows by hour-of-week | Hour-of-week × day type (weekday, Saturday, Sunday/holiday) from 13 months of D-1 counts. No live input |
| Private bikes | Same approach on the bike graph (cycle lanes preferred) | Counter-derived hour-of-week profiles |
| Vélib' | Live departures (count drops) → bike leaves station toward a sampled destination; arrivals observed. Past hours: departures paired with arrivals for more plausible trips | Station counts are exact; colour mechanical vs e-bike |
| Pedestrians | Short trips from metro exits and POIs; only simulated in tiles near the camera | Ridership + POI density, time of day |

Deliberate simplification: **no interaction between agents** (no queues, no collisions) because it breaks
pure-function determinism. Deterministic traffic-light cycles plus lane offsets give enough of the effect.

## 5. Client

- **Vite + TypeScript + Three.js**. Sim in a Web Worker writes transforms into a shared buffer
  (SharedArrayBuffer needs COOP/COEP headers on CloudFront) → `InstancedMesh` per vehicle class.
- **Coordinates**: Lambert-93 (EPSG:2154) metres minus a city origin. float32 is precise enough
  across 18 km.
- **Tiling**: fixed 500 m grid (~700 tiles over Paris's bbox). Per tile: merged building GLB
  (Meshopt-compressed, 2–3 LODs, far LOD = merged city blocks), street/rail lines, route-library chunk.
- **Mobile budget** (medium tier, iPhone 12 / Pixel 6a; source of truth `web/src/render/budget.ts`):
  first frame ≤ 4 s on 4G, ≤ 15 MB, ≤ 400 k triangles visible, ≤ 120 draw calls, instance caps per
  mover class, full-detail pedestrians only near the camera. Tilt-shift and outlines as cheap post-FX
  with a quality toggle.
- **Time**: global sim clock (live / scrub / ×N). Scrubbing loads hour chunks of trip timelines and
  the Vélib ring buffer.
- **i18n**: FR/EN string catalogues; station and line names stay in their native form.

## 6. AWS infrastructure (OpenTofu/Terraform)

- **Region** `eu-west-3` (Paris). ACM certificate in `us-east-1` once there's a domain.
- **State**: S3 backend with native lockfile (no DynamoDB). Bootstrapped once by an admin.
- **Storage**: one private bucket with prefixes `site/`, `assets/v{build}/` (immutable, 1-year cache),
  `live/` (30–60 s TTL), behind **CloudFront + OAC**. Response-headers policy for COOP/COEP + CORS.
- **Live feeds**: EventBridge Scheduler → small Lambdas (Python, sharing code with the pipeline). 1 per
  feed: `velib` (1 min), `weather` (15 min), later `prim` (~90 s, held under the 1,000/day quota).
  Road and bike counts are D-1, so the weekly pipeline in GitHub Actions refreshes them, not a Lambda.
- **IAM (least privilege)**:
  - Operators use the `petit-paris-operator` IAM user, which can only assume the project roles, and
    only with MFA (M2.1 I1).
  - `infra/bootstrap` (`petit-paris-admin` role since M2.1, once): state bucket, GitHub OIDC provider, permissions boundary, and the
    `petit-paris` role. That role applies `infra/prod` from a laptop and can only create roles named
    `petit-paris-*` that carry the boundary. It can't modify itself.
  - CI gets one OIDC role per job, trusted only for `repo:<owner>/petit-paris:ref:refs/heads/main` (immutable form, set in the git-ignored `terraform.tfvars`).
    M0 has `petit-paris-ci-deploy` (write `site/*`, invalidate CloudFront). A `petit-paris-ci-publish-assets`
    role (write `assets/*`) comes with the pipeline in M1. Terraform runs locally, not in CI.
  - One execution role per Lambda: `s3:PutObject` on `live/<feed>/*` only, `ssm:GetParameter` on its
    own key only, its own log group.
  - A **permissions boundary** applied to every project role, and project tag on all resources.
- **Secrets**: the PRIM API key lives in SSM Parameter Store as a `SecureString` at
  `/petit-paris/prod/prim/api-key` (`eu-west-3`, standard tier = free, encrypted with the AWS-managed
  `aws/ssm` key). Terraform does **not** manage it (it would store the value in tfstate): it is created
  once by hand with `aws ssm put-parameter` (see `infra/prod/README.md`). Only the `prim` Lambda role may
  `ssm:GetParameter` it. For local development, keep it in the macOS Keychain or a git-ignored `.env.local`.
  `gitleaks` runs in pre-commit to catch accidental commits.
- **Ops**: log retention 14 days, Lambda error alarm, **AWS Budgets alerts at €5 and €10**.
- **Heavy compute runs in GitHub Actions** (public repo = free minutes): weekly GTFS rebuild, on-demand
  building/graph rebuilds. AWS only stores and serves.

## 7. Cost estimate (steady state)

| Item | Estimate |
|---|---|
| Lambda (~50k invocations/month) | free tier |
| S3 storage (a few GB) + PUTs (~100k/month) | ~€0.50–1 |
| CloudFront | free tier covers 1 TB egress + 10 M requests / month |
| SSM Parameter Store (standard) | free |
| Route 53 zone + domain (later) | ~€0.50/month + ~€10–15/year |
| **Total** | **≈ €1–3 / month** |

**Main risk: a viral spike.** If a full Paris visit downloads ~30 MB, the 1 TB free tier covers
~30k visits a month. Past that, egress is ~€0.08/GB (e.g. 100k extra visits ≈ €250). Mitigations: aggressive
compression and lazy tile loading, budget alarm wired to an SNS → Lambda "kill switch" that serves a
static poster instead, and a fallback plan to move `assets/` to Cloudflare R2 (zero egress).

## 8. Repo layout

```
petit-paris/
  web/        Vite + TS + Three.js app (renderer, sim worker, UI, i18n)
  pipeline/   Python (uv): ingest → clean → bake tiles/timelines/route libraries
  lambdas/    Python live-feed functions (shared lib with pipeline)
  infra/      Terraform/OpenTofu: bootstrap/ (admin, once), prod/ (petit-paris role)
  docs/       this file, ADRs, data-licence notes
  .github/    CI, weekly pipeline, deploy workflows (OIDC)
```

## 9. Milestones

- **M0, Foundations** ✅ (2026-12-06): repo, CI, Terraform bootstrap + IAM, CloudFront hello-world, pipeline
  skeleton, coordinate/tile conventions.
- **M1, Vertical slice** ✅ (2026-12-06, PRs #10–#30; measurements in `web/PERF.md`) ([implementation plan](M1-PLAN.md)) (~1er/4e: Châtelet, Île de la Cité, Seine): stylised buildings, Seine,
  streets, metro/RER x-ray, Vélib' live, cars/bikes/pedestrians, time scrub, inspect/follow,
  day/night + weather, FR/EN, deployed.
- **M1.1, Feedback pass** ([plan](M1.1-PLAN.md)): density ratio, car access + ZTL, water colour,
  mover meshes, Vélib' placement, landmark shapes, AZERTY. Lands before M2.
- **M2, All of Paris (public launch)** ([plan](M2-PLAN.md)): all tiles, all metro/RER, tram (T2, T3a, T3b), city-wide sims, search/fly-to,
  mobile perf pass, attribution.
- **M2.1, M2 feedback** ([plan](M2.1-PLAN.md)): relief from IGN RGE ALTI (2× exaggeration), trees
  throughout the Bois, the whole Eiffel Tower sparkling, project-only AWS access behind MFA.
- **M3, v1.x Real-time**: PRIM delay corrections + disruption ticker.
- **Phase 2**: petite couronne, buses + Noctilien, Transilien + mainline (hero stations), then
  flights, Seine boats, stats overlays.

## 10. Open questions

1. ~~Tram isn't in the Châtelet slice.~~ **Decided (2026-12-06):** M1 slice is Châtelet; tram ships
   in M2. It uses the same GTFS path as metro/RER and runs only on the surface.
2. ~~Art direction.~~ **Decided:** between Townscaper and Tiny SFO (see §1). Mood board and palette
   come at the start of M1.
3. ~~Verify data sources.~~ Done 2026-12-06, see §3. Still to do: confirm PRIM quotas once logged in.
   In M0, check how well GTFS shapes line up with OSM rail geometry, so underground track and portals
   match the surface map.
4. ~~PRIM account.~~ Done. Key goes into SSM once M0's infra exists (§6).
5. ~~Licensing.~~ **Decided:** MIT code, source licences + attribution for data (§3). Confirm the
   timetable's "Licence Mobilité" label with IDFM before M2.
6. **M2**: answered in [M2-PLAN.md](M2-PLAN.md) (2026-12-06): kill switch at 900 GB/month, no domain for launch, address search in M2, 12 hero
   landmarks. Original list:
   - Real-device results from `web/PERF.md`. They set how much of M2's perf work is needed.
   - Pipeline scale: about 700 tiles plus all metro/RER/tram trips. Check the run time and disk
     against GitHub Actions limits (6 h a job, ~14 GB disk). Can the bake shard by tile?
   - Search: the local index (stations, monuments) is decided. Is the BAN/Géoplateforme address
     geocoder in M2, or later?
   - Landmark list for all of Paris (Eiffel Tower, Sacré-Cœur, Invalides, Panthéon, Arc de Triomphe,
     Montparnasse, …). M1.1 sets the method.
   - Licence Mobilité confirmation (item 5).

## 11. How a milestone runs

1. Write `docs/M<n>-PLAN.md`: decisions, data contracts, PR list, definition of done.
2. Land one **contracts PR** first: formats.md, fixtures, and Python + TS readers.
3. Run the remaining PRs as parallel sessions, one session per set of files and never two writers on
   one file. Each session works quietly and reports only at the end.
4. Verify on the deployed site: PRs merged, `current.json` build, feed freshness, `terraform plan`
   with no drift (after `bash lambdas/build.sh`), and a browser check with `?perf`.
