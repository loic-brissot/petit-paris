// Petit Paris client entry point: wires the clock, data, renderer and UI together.

import { config } from "./config";
import { SimClock } from "./core/clock";
import { loadBuild } from "./data/source";
import { TileStreamer } from "./data/tiles";
import { pickLang, t } from "./i18n";
import {
  FrameProbe,
  gpuInfo,
  guessTier,
  storedChoice,
  TIERS,
  type Tier,
} from "./render/quality";
import { tileMaterial } from "./render/materials";
import { World } from "./render/world";
import { PerfOverlay } from "./ui/perf";

const lang =
  config.lang === "fr" || config.lang === "en"
    ? config.lang
    : pickLang(navigator.languages);
document.documentElement.lang = lang;
const status = document.getElementById("status")!;
status.textContent = t(lang, "loading");

const canvas = document.getElementById("scene") as HTMLCanvasElement;
const world = new World(canvas);
const clock = new SimClock(Date.now, config.startTime);

// Quality: explicit choice (URL, then stored), else a guess refined by a frame-time probe.
const gpu = gpuInfo(world.renderer);
const choice = config.quality ?? storedChoice();
const auto = choice === "auto" || !TIERS.includes(choice as Tier);
world.setTier(auto ? guessTier(gpu) : (choice as Tier));

async function boot(): Promise<void> {
  const build = await loadBuild(config.data);
  const tiles = new TileStreamer(build, tileMaterial);
  tiles.lodNear = world.settings.lodNear;
  world.scene.add(tiles.group);
  const area = tiles.areaBox();
  const margin = 300;
  world.rig.bounds = {
    minX: area.min.x - margin,
    maxX: area.max.x + margin,
    minZ: area.min.z - margin,
    maxZ: area.max.z + margin,
  };
  const c = area.getCenter(area.min.clone());
  const size = area.getSize(area.max.clone());
  world.rig.set({
    x: c.x,
    z: c.z,
    width: Math.min(3000, Math.max(size.x, size.z) * 0.9),
  });
  world.onFrame.add(() => tiles.update(world.rig.camera));
  status.textContent = build.demo ? t(lang, "demoData") : "";
  status.hidden = !build.demo;

  if (config.perf) {
    const perf = new PerfOverlay({
      renderer: world.renderer,
      tier: () => `${world.tier}${auto ? " (auto)" : ""}`,
      dpr: () => world.renderer.getPixelRatio(),
      extra: () => {
        const s = tiles.getStats();
        return {
          tiles: `${s.loaded} files, ${s.pending} pending`,
          "tile MB": (s.bytes / 1e6).toFixed(2),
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
      probe.sample(dt * 1000);
      if (!probe.done) return;
      world.onFrame.delete(sample);
      const down = probe.verdict(world.tier);
      if (down) {
        console.info(
          `[quality] probe median ${probe.median().toFixed(1)} ms → ${down}`,
        );
        world.setTier(down);
        tiles.lodNear = world.settings.lodNear;
      }
    };
    world.onFrame.add(sample);
  }
}

world.start();
boot().catch((e) => {
  console.error(e);
  status.hidden = false;
  status.textContent = t(lang, "loadError");
});

// Debug handle for the console and perf measurements.
Object.assign(window, { petitParis: { world, clock } });
