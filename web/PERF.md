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
