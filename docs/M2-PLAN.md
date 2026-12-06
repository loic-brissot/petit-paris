# M2 — All of Paris (public launch): implementation plan

Status: ready to implement, 2026-12-06 (all decisions confirmed). Starts once M1.1 ([plan](M1.1-PLAN.md)) is merged. Read it with
[SCOPE.md](SCOPE.md) (the why), [M1-PLAN.md](M1-PLAN.md) (what exists) and
[CONTRIBUTING.md](../CONTRIBUTING.md) (the how).

## 1. Goal

All of Paris intra-muros, on every layer M1 built for the slice, plus tram, search and fly-to, and the
Eiffel Tower sparkle. It must be hardened enough to share publicly: it has to survive a traffic spike
without breaking the €10/month budget.

## 2. Decisions

| Topic | Decision |
|---|---|
| Area | Paris intra-muros, **Bois de Boulogne and Bois de Vincennes included** (they are Paris and mostly park, so cheap). Tiles = 500 m grid cells that intersect the commune polygon (IGN ADMIN EXPRESS, Etalab 2.0). 490 tiles (bbox: 777), counted in P7 |
| Bake margin | 1 km around Paris for transit, graphs and routes, so movers enter and leave at the périphérique. Buildings only inside Paris |
| Transit | All metro lines, RER A–E, and **every tram line with a stop inside Paris**, chosen from the data, with no fixed list (today T2, T3a, T3b, T9, and any extension in the feed). Tram is surface-only and uses the same trip format as metro/RER |
| Ambient | City-wide route libraries and calibration on every Paris road and bike counter. The 1 : 2 : 10 rule from M1.1 holds everywhere. Simulation stays near the camera: the worker runs only the tiles in the active ring |
| Landmarks | M1.1's method applied to Paris. Hero list (confirmed): Eiffel Tower, Arc de Triomphe, Sacré-Cœur, Invalides dome, Panthéon, Tour Montparnasse, Opéra Garnier, Grand Palais (glass roof), Centre Pompidou, Bibliothèque François-Mitterrand towers, Philharmonie, Tours Duo, plus the six from M1.1. Every `Édifice remarquable` gets OSM parts or `h_max` |
| Search | Local index (metro/RER/tram stations, Vélib' stations, landmarks, street names) baked by the pipeline. **Addresses through the Géoplateforme geocoder** (`data.geopf.fr/geocodage`, no key, called from the browser) (confirmed for M2) |
| Fly-to | Camera eases to the result: a 1–2 s arc that zooms out, then in. The URL keeps the view (`#x,y,width,yaw,pitch`: world metres east/north, view width in metres, compass heading and pitch in degrees, integers) so a view can be shared |
| Eiffel sparkle | The Eiffel Tower sparkles for 5 minutes on the hour from nightfall. Point sprites, deterministic from the clock. The current schedule is checked before C13 |
| Camera | View width 150 m – **12 km**, so all of Paris fits on a phone. Panning is clamped to Paris + 1 km |
| Builds | **Split into two layers**. The *world* build (buildings, ground, graphs, route libraries, Vélib' placement, landmarks, search) is baked weekly or when a source changes. The *transit* build is baked daily. Browsers keep the world tiles across days, so a repeat visit downloads only transit |
| Kill switch | A Lambda checks CloudFront egress for the month every hour. Above the threshold it replaces `assets/current.json` with `{"paused": true}` and invalidates it, and the client shows a poster. To resume, run one command. Threshold (confirmed): **900 GB/month**, inside the 1 TB free tier, so egress never costs money |
| Domain | **None for launch**: stay on the CloudFront URL (confirmed). A domain can be added later |
| Analytics | None. CloudFront metrics only (request and byte counts). No cookies, so no consent banner |
| Perf devices | Same as M1: iPhone 12 and Pixel 6a. **Launch is gated on the real-device checks in `web/PERF.md` passing**, on M1.1 first and then city-wide |

## 3. Sizing (from the M1 build `2026-12-06T06-43Z-7a92f37`)

| Item | M1 slice (30 tiles) | All of Paris (490 tiles), estimate |
|---|---|---|
| Buildings LOD0 + LOD1 + ground | 4.3 MB | 40–60 MB (centre tiles are the densest; the Bois are almost empty) |
| Route libraries (car/bike/walk) | 2.3 MB | 35–45 MB |
| Transit, 9 service days | 6.0 MB | 15–20 MB (about 3× the trips; the slice already holds the busiest lines) |
| One world build in S3 | 6.9 MB | about 100 MB, × 7 kept = 0.7 GB, about €0.02/month |
| Pipeline run | 7.5 min (ingest 5.3, bake 1.3) | ingest about 10 min (full Apur pages), bake 25–40 min. One job is fine (limit 6 h; runners have 16 GB RAM, 14 GB disk). Shard by supertile only if bake passes 60 min |
| Initial load, overview | 1.9 MB | ≤ 8 MB: supertiles (below) + transit hour + JS |

**Overview draw calls are the hard problem.** At 30 tiles the overview already costs 93 draw calls.
490 tiles at two calls each (buildings, ground) would be about 1 000. Hence:

- **LOD2 supertiles:** 2 km × 2 km (4 × 4 tiles). Blocks are merged and simplified, landmarks keep
  their shapes, and the ground is one flat mesh. Paris needs 43 supertiles, so about
  90 draw calls at the overview.
- The client picks a level per area: LOD0 under about 1.4 km (the governor adjusts this), LOD1 to
  about 4 km, LOD2 beyond. Each level fades over the one below as it loads, so nothing pops.
- **GPU memory:** cap the meshes held on mobile at about 150 MB and evict the least recently used
  tiles.

## 4. Data contracts (PR A2, first)

Landed in `docs/formats.md` (the spec), with fixtures and Python + TS readers:

1. `assets/current.json` → `{schema: 2, world: "{build}", transit: "{build}", paused?: true}`
   (§2.1). Manifests at `assets/world/v{build}/manifest.json` and
   `assets/transit/v{build}/manifest.json`; each layer's paths are relative to its own directory.
   Readers still accept schema 1 (one combined build) until the first layered build is live (§2.5).
2. World manifest (§2.2): `supertiles` (`supertiles/{I}_{J}/lod2.glb`, I = ⌊i/4⌋, J = ⌊j/4⌋),
   `landmarks`, `search`, `area.bounds`, and `waterZ` (already from M1.1 F1). GLB kinds `lod2` and
   `landmark`, and an optional `landmarks` group in every building GLB (§3).
3. Transit: route `mode` gains `tram`, with no tunnel sections. `stations.json` carries `modes`.
4. `search/index.json`: `[{name, kind, x, y, width?, ref?}]` (§9). Keys are not stored: both sides
   share a normative `fold` (accents, ligatures, punctuation), so the file stays small.
5. `landmarks/{id}.glb` + manifest entries (footprint id, transform) (§2.3), for M1.1 F7 tier 2.
6. Vélib' `placement.bin` (from M1.1 F6): unchanged, in the world layer, baked city-wide.

## 5. Pipeline

- **P7 Area "paris":** commune polygon (ADMIN EXPRESS), tile set, 1 km margin. A paginated Apur
  download of all 128 k footprints, with a resumable cache. `pipeline.yml` is split in two:
  - `world.yml`: weekly, on manual dispatch, or when a source checksum changes.
  - `transit.yml`: daily at 05:00.
  - The publish step prunes each layer on its own, never the live one.
- **P8 Supertiles:** the LOD2 bake (§3), with a per-supertile budget test (≤ 400 kB, ≤ 60 k triangles).
- **P9 Transit city-wide + tram:** `route_type 0` with a stop in Paris (a stop inside one of the
  area's tiles). The tunnel/portal detection and the shape/OSM alignment check run on every line
  (trams against OSM `railway=tram` ways, read from the area's OSM clip). Line colours come from
  GTFS `route_color`. The bake logs the M1 timetable test per line (worst error, seconds).
  Measured on the 2026-12-06 feed over the Paris bbox (777 tiles, which also pull in T1 at Noisy;
  the commune tile set should drop it): 26 routes, 131 k trips over 9 days, 69 MB
  decoded (14 MB brotli as published), 19 s bake; every line within 0.1 m alignment median and 0 s
  timetable error.
- **P10 Movers city-wide:** the city graph, every counter, IPF calibration at scale, ZTL and access
  rules (M1.1 F4), the 1 : 2 : 10 rule, and Vélib' placement for all 1 525 stations. Check that
  calibration error stays as good as the slice's.
  - As built: IPF is sparse (counter × route pairs). If its median misfit is over |log| 0.35 it
    falls back to per-district scaling (district = the origin tile's 2 km supertile, about an
    arrondissement), whichever fits better. The M1.1 peak of 700 cars is held by the 30 busiest
    tiles (the slice's size), so the per-tile density stays the slice's and the client's caps bound
    the rest. 90 car and 60 bike routes per tile (was 120 / 80), simplified at 1.5 m, to fit §3.
  - Vélib' placement covers the stations inside the bake bbox (Paris + 1 km), the only area with
    streets; the client shows the same set.
- **P11 Landmarks city-wide:** the hero list (§2) and OSM parts for all `Édifice remarquable`.
  Any heroes that need hand-modelled GLBs are listed in the PR.
- **P12 Search index:** stations, Vélib', landmarks, OSM street names (one point per street, plus
  its length so the camera can frame it).

## 6. Client

- **C10 City scale:** a three-level LOD, a tile and supertile priority queue by screen size, GPU
  memory eviction, zoom out to 12 km, pan clamped to Paris, and the URL keeping the view.
- **C11 Tram and full network:** surface tracks (grass bed where OSM tags `embedded=grass`/
  `railway:track_ballast` or `surface=grass`), trams on shapes, station markers by mode, x-ray across
  the whole metro. No Paris tram way carries those tags (2026-12 extract), so the bake also marks a
  segment grass when it lies inside an OSM green area: T3a/T3b/T9 come out about 60 % grass, T2
  15 %. Beds travel in the optional `bed` section of `shapes.bin` (formats.md §4.3). Tunnels and
  beds keep a minimum on-screen width so the network reads at 12 km. Cost: +2 draw calls (+3 with
  x-ray); 733 trains at the weekday peak take 0.3 ms per sim frame (desktop).
- **C12 Search / fly-to:** a search box with keyboard and touch support. Local results come
  instantly, address results after 250 ms debounce. Fly-to, then inspect the result if it is a
  station.
- **C13 Night landmarks:** Eiffel sparkle, floodlit monuments after dusk (emissive tint on landmark
  meshes).
- **C14 City-wide sim:** the active ring of tiles around the camera, nearest tiles first. All trains
  are always simulated (about 1 000 at peak, cheap). Ambient caps come from M1.1, and the worker CPU
  is profiled on the Pixel 6a.
  - As built: ring radius `width / 2 + 1 km`, clamped to 1.5–2 km, at most 50 tiles. Mover files
    are fetched per tile and kind, nearest first, and evicted least recently wanted beyond 400.
    Vélib' rides near the view follow the bike libraries of the tiles within 600 m of their
    straight line (rides over about 7 km are drawn straight), so every browser draws the same path.
- **C15 Launch polish:** the poster for paused mode, about/attribution panel, an Open Graph image
  and meta tags, a 404 page, `?perf` hidden from the UI.
- **C16 Real-device perf pass (you):** `web/PERF.md` checks, city-wide, at the overview and the
  busiest street level (Châtelet, République, Gare du Nord).

## 7. Infra

- **L4 Kill switch:**
  - `petit-paris-guard` Lambda, run hourly by EventBridge Scheduler.
  - It reads month-to-date CloudFront `BytesDownloaded` from CloudWatch in us-east-1.
  - Above the threshold it writes the paused `current.json` and invalidates it, then sends an SNS
    email.
  - `make resume` (or `bash infra/resume.sh`) restores the live pointer.
  - Bootstrap widening: `cloudwatch:GetMetricData`, and CloudFront invalidation for this function's
    role only.
- Cache headers: world tiles are immutable for 1 year (already), and `current.json` stays no-cache.
  Nothing new is needed.

## 8. PRs and sessions

`A2` first. After it, five sessions run in parallel, with no two writing to the same files:

| Session | PRs, in order | Main files |
|---|---|---|
| world | P7 → P8 → P11 → P12 | `areas.py`, `ingest/`, `bake/buildings.py`, `bake/tiles.py`, workflows |
| transit | P9 → C11 | `bake/transit.py`, `web/src/sim/transit.ts`, `render/transit.ts` |
| movers | P10 → C14 | `bake/graph.py`, `bake/movers.py`, `bake/velib.py`, `web/src/sim/ambient.ts`, `sim/layout.ts` |
| client | C10 → C12 → C13 → C15 | `data/tiles.ts`, `render/camera.ts`, `render/world.ts`, `ui/` |
| infra | L4 | `lambdas/guard`, `infra/` |

The workflow split in P7 touches `pipeline.yml`, which nobody else touches. P11 depends on M1.1 F7.
C16 runs last, and it's yours.

## 9. Done when

- The deployed site shows all of Paris, and the overview fits on a phone at ≥ 30 fps (iPhone 12,
  Pixel 6a) with the `?perf` budgets green.
- All metro, RER and tram lines in Paris run to the timetable, with the M1 test applied to every
  line.
- Ambient movers follow the 1 : 2 : 10 rule and the access rules everywhere. Two browsers agree.
- Search finds any station, Vélib' station, landmark, street, and any address, then
  flies there. A shared URL reopens the same view.
- The hero landmarks are recognisable from the overview, and the Eiffel Tower sparkles on the hour
  at night.
- A repeat visit on a later day downloads only transit and live data.
- The kill switch has been tested end to end (forced threshold → poster → resume).
- Licence Mobilité is confirmed with IDFM, DATA_LICENSE.md and the attribution panel are complete,
  and README has screenshots.
- No infra drift. Costs stay inside the budget.

## 10. Risks

- **GTFS licence:** if "Licence Mobilité" turns out to apply instead of ODbL, its terms (attribution,
  share-alike on derived data) may change what we may publish. Ask IDFM now. Launch is blocked until
  they answer.
- **Calibration at scale:** IPF on about 3 000 road segments with 60 k routes may converge badly
  where counters disagree. Fallback: per-arrondissement scaling.
- **Mobile GPU memory** at mid zoom over the centre. Eviction plus the governor, measured in C16.
- **OSM 3D coverage** varies by monument. Hero GLBs are hand work, so the list is capped.
- **Pipeline time on GitHub runners.** Measure in P7. Supertile sharding is the fallback.
- **The traffic spike itself.** The kill switch caps cost, not interest. The poster should say "back
  soon". Moving `assets/` to Cloudflare R2 stays the fallback (SCOPE §7).
