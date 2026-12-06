# Client performance (C9)

Budgets (docs/M1-PLAN.md §8, medium tier, iPhone 12 / Pixel 6a) live in `src/render/budget.ts`. Check
them with `?perf`: the overlay shows fps, draw calls, triangles, instances, MB transferred, first frame,
the near-LOD distance and a ✓/✗ per budget.

| Budget               | Limit                                                            | How it is held                                                                                  |
| -------------------- | ---------------------------------------------------------------- | ----------------------------------------------------------------------------------------------- |
| First frame          | ≤ 4 s on fast 4G                                                 | Tiles start loading as soon as the manifest arrives and chain on completion (not one per frame) |
| Transfer, full slice | ≤ 15 MB                                                          | Pipeline per-tile budgets (meshopt GLB); JS bundle 0.2 MB gzip                                  |
| Visible triangles    | ≤ 400 k                                                          | `BudgetGovernor` pulls the near-LOD distance in (×0.85/s, floor 350 m) while over 92 %          |
| Draw calls           | ≤ 120                                                            | Shared materials per group, instanced movers / stations / lights; same governor                 |
| Instances            | cars 1 500, bikes 800, Vélib' 600, pedestrians 2 500, trains all | Worker layer caps (`sim/layout.ts`), nearest tiles first                                        |

## Figure LOD (pedestrians, bikes, Vélib')

Figure layers draw three levels, split every sim frame by distance to the view target (`render/movers.ts`):

| Level | Where                                              | Mesh                                    | Cap                |
| ----- | -------------------------------------------------- | --------------------------------------- | ------------------ |
| Near  | within 250 m × (governor `lodNear` / tier setting) | toy figure, 185–300 triangles, animated | 1 200 (all layers) |
| Low   | out to 0.6 × `lodNear`                             | one 12-triangle box                     | 4 000 per layer    |
| Far   | beyond                                             | point sprite, 1.5–7 px                  | none               |

The walk and pedal cycles are in the vertex shader (limb weight and pivot per vertex, phase from the
instance id), with no skinning. When the nearest 1 200 are crowded, the radius shrinks to the nearest
ones. `?perf` shows "figures n/low/far" and "figure radius". Worst case 1 200 × 300 + 6 000 × 12 ≈ 430 k
triangles; the governor keeps it in budget by pulling `lodNear`, and with it the figure radius, in.

## Measured on the real build (`2026-12-06T06-43Z-7a92f37`, medium tier, desktop)

Deployed site: first frame 1.58 s (tiles ready 1.17 s), 1.87 MB transferred for the initial view, worker SAB.

| View                | Draw calls | Triangles | Instances (07:48, Sunday)                |
| ------------------- | ---------- | --------- | ---------------------------------------- |
| Overview            | 93         | 131 k     | 94 trains, 505 cars, 38 bikes, 46 Vélib' |
| Mid, width 1 200 m  | 73         | 290 k     |                                          |
| Street, width 300 m | 37         | 209 k     | + 86 pedestrians                         |

Before the overview fix the overview drew 470 k triangles / 122 calls (trees 211 k in 30 calls, street-light
discs 129 k): trees now hide beyond 1.25 × the near-LOD distance and lamps are point sprites.

## Measured (dev server, synthetic 30-tile slice, medium tier, desktop)

| View                    | Draw calls | Triangles | Instances        |
| ----------------------- | ---------- | --------- | ---------------- |
| Overview, width 3 000 m | 109–110    | 200 k     | ~300 movers      |
| Mid, width 1 200 m      | 63         | 169 k     | ~290             |
| Street, width 300 m     | 28         | 157 k     | +270 pedestrians |
| X-ray, width 2 000 m    | 99         | 276 k     |                  |

All 60 initial tile files arrive within 0.23 s of the page (local). Synthetic tiles are plain-float GLB
(~11 MB for every LOD), so transfer must be re-measured on real pipeline tiles. The frame rate could not
be measured in the agent's browser (a hidden pane runs about 1 fps); the real-device checks below
cover it.

## City scale (C10)

Three levels (`src/data/tiles.ts`): `lod0` within the governor's `lodNear` (camera distance, 1.4 km on
medium), `lod1` beyond, and per 2 km supertile `lod2` beyond `lodFar` = 2.86 × `lodNear` (4 km on
medium). A supertile switches as a whole, once its new level has loaded, with a 0.6 s dithered
cross-fade (no transparency). Nothing past the fog's far plane is drawn or loaded. Decoded meshes are
capped at 150 MB on phones, 400 MB elsewhere; past it the least recently used hidden files are dropped.
`?perf` rows: "levels" (supertiles on LOD2 / on tiles), "tile MB" (downloaded, held), "tiles" (evicted).

Synthetic build (4 supertiles, desktop, high tier): width 12 km → 30 draw calls, 39 k triangles, all
four supertiles on LOD2. The city-wide numbers wait for the first Paris world build.

## Real-device checks (to do by hand)

On **iPhone 12 (Safari)** and **Pixel 6a (Chrome)**, at the deployed URL with `?perf`:

1. Cold load on 4G: "first frame" ≤ 4 s and "MB in" ≤ 15 after panning over the whole slice.
2. Auto tier settles on **medium** (overlay "tier"); no step-down to low in the first 10 s.
3. fps ≥ 30 sustained at the overview, at street level with pedestrians, in x-ray, and at night in rain
   (`?t=…T21:00&weather=rain`).
4. Draw calls ≤ 120 and triangles ≤ 400 k at the overview ("budgets" all ✓; "lod near" stays near 1 400 m).
5. Pinch zoom, two-finger twist / tilt, tap to inspect a train / car / Vélib' station, Follow, the time bar
   at ×60, the info panel: all usable with the thumb, nothing hidden by the notch or home bar.
6. No thermal throttling after 5 min (fps unchanged), and memory stable (Safari Web Inspector).
7. "worker" row: SAB on both (crossOriginIsolated); `?debug=nosab` still runs.

## City-wide sim (C14)

The worker simulates only the tiles of the active ring around the view target, nearest first, and
fetches their mover files on demand (`sim/moverdata.ts`, `sim/ambient.ts`): radius
`width / 2 + 1 km`, clamped to 1.5–2 km, at most 50 tiles. Files are evicted least recently wanted
beyond 400. Vélib' rides near the view are routed on the bike libraries of the tiles along them.
The worker posts `simMs` (CPU per frame, mean and max over a second) and `moverFiles` (files held,
loading, queued, MB) as status.

Measured with `src/sim/profile.test.ts` on a city-wide bake (777-tile bbox, desktop Apple silicon, Node),
view on Châtelet at 18:00 on a weekday:

| Area                 | Width 300 m (walkers on) | Width 1 200 m | Width 12 km      | Files held at 12 km |
| -------------------- | ------------------------ | ------------- | ---------------- | ------------------- |
| All Paris, 777 tiles | 2.5 ms, 32 tiles         | 1.7 ms        | 2.5 ms, 50 tiles | 164 (6.0 MB)        |
| 30-tile cut          | 2.3 ms, 30 tiles         | 1.5 ms        | 1.5 ms           | 120 (4.5 MB)        |

The cost depends on the ring, not on the area. Expect a Pixel 6a to be 4–6× slower than the desktop.

### Real-device checks, city-wide (C16, by hand)

On the Pixel 6a (Chrome, remote DevTools) and iPhone 12 (Safari Web Inspector), with `?perf`:

1. Worker CPU: in the DevTools Performance panel, record 10 s with the "sim" worker track, at
   Châtelet width 300 m (walkers on), at width 1 200 m, and at the 12 km overview. Note the mean and
   max sim task length. Target: mean ≤ 8 ms, max ≤ 16 ms, so the worker keeps up at 30 fps or better.
2. The same at République and Gare du Nord at 08:30 on a weekday (`?t=…T08:30`), the busiest hour.
3. Pan across the city at width 1 200 m for 60 s: movers appear in the new area within about 2 s,
   no long tasks over 50 ms on the main thread, and worker memory stays under about 60 MB
   (Memory panel, "sim" worker).
4. Zoom from 300 m to 12 km and back: mover data transferred ("MB in") grows by at most about 5 MB.
5. Two devices on the same shared URL and the same `?t=`: the same cars, bikes and pedestrians in
   the same places.
