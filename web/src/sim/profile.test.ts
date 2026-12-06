// Worker CPU profile of the ambient sim on a real build (C14). Opt-in, it needs a baked build:
//
//   PP_BUILD=/path/to/out/v{build} pnpm vitest run src/sim/profile.test.ts
//
// Runs the same code as the worker (store + ambient source) at street, mid and overview widths
// over the whole area and over a 30-tile cut of it, and prints ms per frame. The cost should not
// depend on the area size.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { localToEpoch } from "../core/time";
import {
  type Manifest,
  mergeManifests,
  parseTransitManifest,
  parseWorldManifest,
} from "../data/formats";
import { tileFromId, TILE_SIZE, CITY_ORIGIN } from "../geo";
import { AmbientModel, AmbientSource } from "./ambient";
import { allocate, countOf, views } from "./layout";
import { MoverStore } from "./moverdata";
import { Sim } from "./sim";

const DIR = process.env.PP_BUILD;
const F = new URL("../../../fixtures/", import.meta.url);

describe.skipIf(!DIR)("worker CPU on a real build", () => {
  const root = `file://${DIR}/`;
  const readBin = async (url: string) => {
    const b = readFileSync(new URL(url));
    return b.buffer.slice(
      b.byteOffset,
      b.byteOffset + b.byteLength,
    ) as ArrayBuffer;
  };
  const readJson = async (url: string) =>
    JSON.parse(readFileSync(new URL(url)).toString("utf8"));

  const run = async (manifest: Manifest, label: string) => {
    const build = { root, transitRoot: root, liveRoot: root, manifest };
    const store = await MoverStore.open(build, readJson, readBin);
    const sim = new Sim();
    sim.add({ name: "store", write: () => store.nextFrame() });
    const src = new AmbientSource(new AmbientModel(manifest, store));
    sim.add(src);
    // Châtelet, then the view target used by every width.
    const cx = 0;
    const cz = 0;
    const T = localToEpoch("2026-12-08", 18, 0);
    const out: string[] = [];
    for (const [width, ped] of [
      [300, 700],
      [1200, 0],
      [12_000, 0],
    ] as const) {
      const v = views(allocate(false));
      const req = { t: T, cx, cz, width, pedRadius: ped };
      for (let k = 0; k < 6; k++) {
        sim.frame(req, v);
        await store.idle();
      }
      const N = 120;
      const t0 = performance.now();
      for (let k = 0; k < N; k++) sim.frame({ ...req, t: T + k / 30 }, v);
      const ms = (performance.now() - t0) / N;
      out.push(
        `${label} width ${width}: ${ms.toFixed(2)} ms/frame, ring ${src.ringSize} tiles, ` +
          `${store.stats().files} files ${(store.stats().bytes / 1e6).toFixed(1)} MB, ` +
          `cars ${countOf(v, "car")} bikes ${countOf(v, "bike")} peds ${countOf(v, "ped")}`,
      );
    }
    console.log(out.join("\n"));
    return out;
  };

  it("costs the same on the whole area and on a 30-tile cut", async () => {
    const demand = (await readJson(`${root}movers/demand.json`)) as {
      tiles: string[];
    };
    const base = mergeManifests(
      parseWorldManifest(
        JSON.parse(readFileSync(new URL("manifest.json", F)).toString("utf8")),
      ),
      parseTransitManifest(
        JSON.parse(
          readFileSync(new URL("transit/manifest.json", F)).toString("utf8"),
        ),
      ),
    );
    const all: Manifest = {
      ...base,
      area: { ...base.area, tiles: demand.tiles },
    };
    // The 30 tiles nearest the view target (the M1 slice is about that).
    const near = [...demand.tiles]
      .map((id) => {
        const { i, j } = tileFromId(id);
        const x = (i + 0.5) * TILE_SIZE - CITY_ORIGIN[0];
        const y = (j + 0.5) * TILE_SIZE - CITY_ORIGIN[1];
        return [id, x * x + y * y] as const;
      })
      .sort((a, b) => a[1] - b[1])
      .slice(0, 30)
      .map(([id]) => id);
    const cut: Manifest = { ...base, area: { ...base.area, tiles: near } };
    const a = await run(all, `all (${demand.tiles.length} tiles)`);
    const b = await run(cut, "cut (30 tiles)");
    expect(a.length).toBe(b.length);
  }, 120_000);
});
