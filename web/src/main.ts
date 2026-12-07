// Petit Paris client entry point: wires the clock, data, renderer and UI together.

import type { Fog, MeshLambertMaterial } from "three";
import { config } from "./config";
import { SimClock } from "./core/clock";
import {
  DEFAULT_WATER_Z,
  moverRoutesPath,
  parseWeather,
  readMoverRoutes,
} from "./data/formats";
import {
  type Build,
  fetchBin,
  fetchJson,
  isPaused,
  loadBuild,
  PausedError,
} from "./data/source";
import { loadTerrain } from "./data/terrain";
import { tileBox, TileStreamer } from "./data/tiles";
import { t } from "./i18n";
import {
  FrameProbe,
  gpuInfo,
  guessTier,
  type QualityChoice,
  storedChoice,
  TIERS,
  type Tier,
} from "./render/quality";
import { BUDGETS, BudgetGovernor, mark } from "./render/budget";
import { WIDTH_MAX } from "./render/camera";
import { LandmarkLayer } from "./render/landmarks";
import { EIFFEL_ID, eiffelSpot, NightLandmarks } from "./render/sparkle";
import { setXray } from "./render/materials";
import { TransitLayer } from "./render/transit";
import { OVERRIDES, Sky, weatherLook } from "./render/sky";
import { VelibLayer } from "./render/velib";
import { Movers } from "./render/movers";
import { World } from "./render/world";
import { SimHost } from "./sim/host";
import { PerfOverlay, transferredBytes } from "./ui/perf";
import { initialLang, UI } from "./ui/ui";
import { showPoster } from "./ui/poster";
import { ViewHash } from "./ui/viewhash";

const lang = initialLang();
document.documentElement.lang = lang;
const status = document.getElementById("status")!;
status.textContent = t(lang, "loading");

const canvas = document.getElementById("scene") as HTMLCanvasElement;
const world = new World(canvas);
const clock = new SimClock(Date.now, config.startTime);

// Quality: explicit choice (URL, then stored), else a guess refined by a frame-time probe.
const gpu = gpuInfo(world.renderer);
const choice = config.quality ?? storedChoice();
let auto = choice === "auto" || !TIERS.includes(choice as Tier);
world.setTier(auto ? guessTier(gpu) : (choice as Tier));

async function boot(): Promise<void> {
  const build = await loadBuild(config.data);
  world.setWaterZ(build.manifest.waterZ ?? DEFAULT_WATER_Z);
  // The ground's height, before anything is placed on it (flat when the build has no terrain).
  const terrain = await loadTerrain(build.manifest, build.root, fetchBin);
  world.rig.terrain = terrain;
  const tiles = new TileStreamer(build);
  tiles.lodNear = world.settings.lodNear;
  // GPU memory for meshes: about 150 MB on phones (M2-PLAN §3), more on desktops.
  tiles.memoryCap = gpu.mobile ? 150e6 : 400e6;
  world.scene.add(tiles.group);
  // Panning: the area (Paris without the bake margin) + 1 km.
  const area = tiles.areaBox();
  const b = build.manifest.area.bounds;
  const margin = 1000;
  world.rig.bounds = b
    ? {
        minX: b[0] - margin,
        maxX: b[2] + margin,
        minZ: -b[3] - margin,
        maxZ: -b[1] + margin,
      }
    : {
        minX: area.min.x - margin,
        maxX: area.max.x + margin,
        minZ: area.min.z - margin,
        maxZ: area.max.z + margin,
      };
  // Start on the shared view in the URL, else on the whole area.
  const c = area.getCenter(area.min.clone());
  const size = area.getSize(area.max.clone());
  world.rig.set(
    ViewHash.initial() ?? {
      x: c.x,
      z: c.z,
      width: Math.min(WIDTH_MAX, Math.max(size.x, size.z) * 0.9),
    },
  );
  const hash = new ViewHash(
    () => world.rig.state(),
    (s) => world.rig.flyTo(s),
  );
  world.onFrame.add((_, now) => hash.tick(now));
  const landmarks = new LandmarkLayer();
  world.scene.add(landmarks.group);
  const landmarksReady = landmarks
    .load(build)
    .catch((e) => console.error("[landmarks]", e));
  world.onFrame.add((dt) => landmarks.update(dt));
  // Start fetching tiles now, not at the first animation frame (which a background tab delays).
  world.rig.update(0);
  world.rig.camera.updateMatrixWorld();
  tiles.update(world.rig.camera);

  // Budgets: the governor pulls the near-LOD distance in while triangles / draw calls run over.
  const governor = new BudgetGovernor(world.settings.lodNear);
  world.onFrame.add((dt) => {
    const info = world.renderer.info.render; // last frame's stats
    tiles.lodNear = governor.sample(info.triangles, info.calls, dt);
    tiles.viewFar = (world.scene.fog as Fog).far;
    tiles.update(world.rig.camera);
    movers.setFocus(world.rig.target, governor.lodNear, world.settings.lodNear);
  });
  // First frame with the initial tiles on screen (budget: ≤ 4 s on fast 4G).
  let firstFrame: number | null = null;
  let tilesReady: number | null = null;
  void tiles.ready.then(() => {
    tilesReady = performance.now();
    performance.mark("pp:tiles-ready");
  });
  void tiles.ready.then(() =>
    requestAnimationFrame(() => {
      firstFrame = performance.now();
      performance.mark("pp:first-frame");
      console.info(`[perf] first frame ${(firstFrame / 1000).toFixed(2)} s`);
    }),
  );

  // Movers: the worker computes every transform for the sim time; we copy them into instances.
  const sim = new SimHost(build, config.debug, terrain);
  const movers = new Movers();
  movers.terrain = terrain;
  world.scene.add(movers.group);
  // Vélib' stations: the worker sends the stations in view once, then their fill every frame.
  const velib = new VelibLayer();
  velib.terrain = terrain;
  world.scene.add(velib.group);
  sim.onVelibStations = (st) => velib.setStations(st);
  sim.onFrame = (v) => {
    movers.copy(v);
    velib.update(v.stations, world.rig.width);
  };
  world.onFrame.add(() => {
    const r = world.rig;
    movers.setWidth(r.width);
    sim.request({
      t: clock.now() / 1000,
      cx: r.target.x,
      cz: r.target.z,
      width: r.width,
      pedRadius: r.width < 600 ? world.settings.pedRadius : 0,
    });
  });

  // Metro / RER: x-ray layer (tunnels, stations) + train palette from the routes.
  const transit = new TransitLayer();
  transit.terrain = terrain;
  world.scene.add(transit.group);
  transit
    .load(build)
    .then(() => movers.setVariants("train", transit.trainVariants()))
    .catch((e) => console.error("[transit]", e));
  const xrayButton = document.getElementById("xray") as HTMLButtonElement;
  const toggleXray = (on: boolean) => {
    transit.setVisible(on);
    setXray(on, [world.underlay.material as MeshLambertMaterial]);
    // Trains join the transparent pass after the ground, so they read through it.
    const trains = movers.layers.train.mesh;
    trains.renderOrder = on ? 12 : 0;
    (trains.material as MeshLambertMaterial).transparent = on;
    (trains.material as MeshLambertMaterial).needsUpdate = true;
    xrayButton.setAttribute("aria-pressed", String(on));
  };
  if (config.debug.has("xray")) toggleXray(true);

  // Day / night from the sun at the sim time; weather from the live feed (or ?weather=).
  const sky = new Sky(world);
  world.onFrame.add(() => sky.update(clock.now()));
  // Night landmarks: floodlights, and the Eiffel Tower sparkle on its hero model, or on its spot
  // when that is inside the area (OSM parts in the tiles); `?debug=sparkle` puts it on any landmark.
  const night = new NightLandmarks(world);
  const mb = build.manifest.area.bounds;
  const [ex, ey] = eiffelSpot();
  night.enabled = mb
    ? ex >= mb[0] && ex <= mb[2] && ey >= mb[1] && ey <= mb[3]
    : false;
  void landmarksReady.then(() => {
    const lm =
      landmarks.placed.find((l) => EIFFEL_ID.test(l.id)) ??
      (config.debug.has("sparkle") ? landmarks.placed[0] : undefined);
    if (lm) {
      night.place(lm);
      night.enabled = true;
    }
  });
  world.onFrame.add(() => night.update(clock.now() / 1000, sky.night));
  const forced = config.weather ? OVERRIDES[config.weather] : undefined;
  if (forced) sky.weather = forced;
  else {
    const poll = () =>
      liveJson(build, "live/weather/latest.json")
        .then((j) => (sky.weather = weatherLook(parseWeather(j))))
        .catch((e) => console.warn("[weather]", e));
    void poll();
    setInterval(poll, 5 * 60_000);
  }
  const lights = new StreetLights(build, (p) => sky.setLamps(p));
  world.onFrame.add(() =>
    lights.follow(world.rig.target.x, -world.rig.target.z),
  );

  Object.assign(window, {
    petitParis: {
      world,
      clock,
      tiles,
      landmarks,
      sim,
      movers,
      transit,
      velib,
      sky,
      night,
      toggleXray,
    },
  });

  // UI: time bar, inspect + follow, tools, info panel, notices.
  const setQuality = (c: QualityChoice) => {
    auto = c === "auto";
    world.setTier(auto ? guessTier(gpu) : (c as Tier));
    governor.setTier(world.settings.lodNear);
  };
  const ui = new UI(lang, {
    build,
    world,
    clock,
    sim,
    movers,
    velib,
    demo: build.demo,
    quality: auto ? "auto" : (choice as QualityChoice),
    setQuality,
    setXray: toggleXray,
  });
  Object.assign((window as unknown as { petitParis: object }).petitParis, {
    ui,
  });

  if (config.perf) {
    const perf = new PerfOverlay({
      renderer: world.renderer,
      tier: () => `${world.tier}${auto ? " (auto)" : ""}`,
      dpr: () => world.renderer.getPixelRatio(),
      extra: () => {
        const s = tiles.getStats();
        const info = world.renderer.info.render;
        const mb = transferredBytes() / 1e6;
        return {
          budgets: [
            `tris ${mark(info.triangles, BUDGETS.triangles)}`,
            `calls ${mark(info.calls, BUDGETS.drawCalls)}`,
            `MB ${mark(mb, BUDGETS.transferMB)}`,
            firstFrame === null
              ? "first …"
              : `first ${mark(firstFrame, BUDGETS.firstFrameMs)}`,
          ].join(" "),
          "first frame":
            firstFrame === null
              ? "…"
              : `${(firstFrame / 1000).toFixed(2)} s (tiles ${((tilesReady ?? 0) / 1000).toFixed(2)} s)`,
          "lod near": `${Math.round(governor.lodNear)} m`,
          tiles: `${s.loaded} files, ${s.pending} pending, ${s.evicted} evicted`,
          levels: (({ lod2, tiles: t }) => `lod2 ${lod2} / tiles ${t}`)(
            tiles.levels(),
          ),
          "tile MB": `${(s.bytes / 1e6).toFixed(2)} in, ${(s.gpuBytes / 1e6).toFixed(0)} held`,
          instances: Object.entries(movers.counts())
            .map(([k, n]) => `${k} ${n}`)
            .join(" "),
          "figures n/low/far": movers.levelCounts(),
          "figure radius": `${Math.round(movers.nearRadius)} m`,
          worker: `${sim.shared ? "SAB" : "transfer"}`,
          "vélib age": velibAge(sim.status.get("velibFetched")),
          "sim time": new Date(clock.now()).toISOString().slice(11, 19) + "Z",
        };
      },
    });
    world.onFrame.add((_, now) => perf.frame(now));
  }

  if (auto) {
    await tiles.ready;
    const probe = new FrameProbe();
    const sample = (dt: number) => {
      // A manual choice in the meantime wins over the probe.
      if (!auto) return void world.onFrame.delete(sample);
      probe.sample(dt * 1000);
      if (!probe.done) return;
      world.onFrame.delete(sample);
      const down = probe.verdict(world.tier);
      if (down) {
        console.info(
          `[quality] probe median ${probe.median().toFixed(1)} ms → ${down}`,
        );
        world.setTier(down);
        governor.setTier(world.settings.lodNear);
      }
    };
    world.onFrame.add(sample);
  }
}

/** A live file from the live root, else the demo samples. */
async function liveJson(build: Build, path: string): Promise<unknown> {
  try {
    return await fetchJson(build.liveRoot + path, "no-cache");
  } catch (e) {
    if (!build.liveFallback) throw e;
    return fetchJson(build.liveFallback + path, "no-cache");
  }
}

/** Street lights within this radius (m) of the view target, refreshed after moving `LIGHTS_STEP`. */
const LIGHTS_RADIUS = 3000;
const LIGHTS_STEP = 1000;

/**
 * Street lights around the view target (city-wide would mean fetching every car-route file): car-route
 * vertices resampled every ~32 m, one per 24 m cell, per tile, cached.
 */
class StreetLights {
  private byTile = new Map<string, Promise<Float32Array>>();
  private at: [number, number] | null = null;
  private gen = 0;

  constructor(
    private readonly build: Build,
    private readonly set: (points: Float32Array) => void,
  ) {}

  /** World x / y of the view target; cheap unless the target moved far. */
  follow(x: number, y: number): void {
    const m = this.build.manifest;
    if (!m.movers.modes.includes("car")) return;
    if (this.at && Math.hypot(x - this.at[0], y - this.at[1]) < LIGHTS_STEP)
      return;
    this.at = [x, y];
    const near = m.area.tiles.filter((id) => {
      const b = tileBox(id);
      const cx = (b.min.x + b.max.x) / 2;
      const cy = -(b.min.z + b.max.z) / 2;
      return Math.hypot(cx - x, cy - y) < LIGHTS_RADIUS;
    });
    const gen = ++this.gen;
    void Promise.all(near.map((t) => this.tile(t))).then((parts) => {
      if (gen !== this.gen) return;
      const out = new Float32Array(parts.reduce((n, p) => n + p.length, 0));
      let o = 0;
      for (const p of parts) {
        out.set(p, o);
        o += p.length;
      }
      this.set(out);
    });
  }

  private tile(tile: string): Promise<Float32Array> {
    let p = this.byTile.get(tile);
    if (!p) {
      const m = this.build.manifest;
      p = fetchBin(this.build.root + moverRoutesPath(m, "car", tile))
        .then((buf) => lampPoints(readMoverRoutes(buf)))
        .catch((e) => {
          console.warn("[lights]", tile, e);
          return new Float32Array(0);
        });
      this.byTile.set(tile, p);
    }
    return p;
  }
}

function lampPoints(r: ReturnType<typeof readMoverRoutes>): Float32Array {
  const seen = new Set<string>();
  const out: number[] = [];
  const add = (x: number, y: number) => {
    const key = `${Math.round(x / 24)},${Math.round(y / 24)}`;
    if (seen.has(key)) return;
    seen.add(key);
    out.push(x, y);
  };
  for (let k = 0; k < r.count; k++) {
    for (let v = r.vertexOffset[k]!; v + 1 < r.vertexOffset[k + 1]!; v++) {
      const x0 = r.xy[2 * v]!;
      const y0 = r.xy[2 * v + 1]!;
      const dx = r.xy[2 * v + 2]! - x0;
      const dy = r.xy[2 * v + 3]! - y0;
      const n = Math.max(1, Math.round(Math.hypot(dx, dy) / 32));
      for (let s = 0; s < n; s++) add(x0 + (dx * s) / n, y0 + (dy * s) / n);
    }
  }
  return new Float32Array(out);
}

function velibAge(fetched: unknown): string {
  if (typeof fetched !== "number") return "–";
  return `${Math.round((Date.now() / 1000 - fetched) / 60)} min`;
}

world.start();
boot().catch((e) => {
  if (e instanceof PausedError) {
    console.info("[data] paused: showing the poster");
    showPoster(lang, () => isPaused(config.data));
    return;
  }
  console.error(e);
  status.hidden = false;
  status.textContent = t(lang, "loadError");
});

// Debug handle for the console and perf measurements.
Object.assign(window, { petitParis: { world, clock } });
