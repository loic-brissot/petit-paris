// The per-tile mover store and the active ring (docs/M2-PLAN.md §6 C14): fetch order, eviction,
// and two browsers with different camera histories drawing the same movers.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { localToEpoch } from "../core/time";
import {
  type Manifest,
  mergeManifests,
  parseTransitManifest,
  parseWorldManifest,
} from "../data/formats";
import { TILE_SIZE, CITY_ORIGIN } from "../geo";
import { AmbientModel, AmbientSource, RING, ringRadius } from "./ambient";
import { allocate, countOf, LAYERS, views } from "./layout";
import { MoverStore, ringTiles } from "./moverdata";
import type { BuildInfo } from "./protocol";
import { Sim } from "./sim";

const F = new URL("../../../fixtures/", import.meta.url);
const read = (p: string) => readFileSync(new URL(p, F));
const bin = (p: string) => {
  const b = read(p);
  return b.buffer.slice(
    b.byteOffset,
    b.byteOffset + b.byteLength,
  ) as ArrayBuffer;
};
const base = mergeManifests(
  parseWorldManifest(JSON.parse(read("manifest.json").toString("utf8"))),
  parseTransitManifest(
    JSON.parse(read("transit/manifest.json").toString("utf8")),
  ),
);
const demand0 = JSON.parse(read("movers/demand.json").toString("utf8"));

/** An n × n area starting at the fixture tile; every tile serves the fixture's files. */
function gridBuild(n: number): {
  build: BuildInfo;
  fetchJson: (u: string) => Promise<unknown>;
  fetchBin: (u: string) => Promise<ArrayBuffer>;
  fetched: string[];
} {
  const tiles: string[] = [];
  for (let i = 0; i < n; i++)
    for (let j = 0; j < n; j++) tiles.push(`${1301 + i}_${13722 + j}`);
  const manifest: Manifest = { ...base, area: { ...base.area, tiles } };
  const rates: Record<string, Record<string, number[][]>> = {};
  for (const [mode, byDay] of Object.entries(
    demand0.rates as Record<string, Record<string, number[][]>>,
  )) {
    rates[mode] = {};
    for (const [dt, rows] of Object.entries(byDay))
      rates[mode][dt] = tiles.map(() => rows[0]!);
  }
  const demand = { ...demand0, tiles, rates };
  const fetched: string[] = [];
  const root = "mem://build/";
  return {
    build: { root, transitRoot: root, liveRoot: root, manifest },
    fetched,
    fetchJson: async () => demand,
    fetchBin: async (url: string) => {
      const p = url.slice(root.length);
      fetched.push(p);
      await new Promise((r) => setTimeout(r, 0));
      const m = /^(movers\/\w+|peds)\/\d+_\d+\.bin$/.exec(p);
      if (!m) throw new Error(`404 ${p}`);
      return bin(`${m[1]}/1301_13722.bin`);
    },
  };
}

/** World x and three.js z of a tile's centre. */
const centre = (i: number, j: number): { cx: number; cz: number } => ({
  cx: (i + 0.5) * TILE_SIZE - CITY_ORIGIN[0],
  cz: -((j + 0.5) * TILE_SIZE - CITY_ORIGIN[1]),
});

describe("ringTiles", () => {
  it("returns the tiles within the radius, nearest first, ties on index", () => {
    const c = new Float64Array([0, 0, 500, 0, -500, 0, 0, 2000]);
    expect(ringTiles(c, 0, 0, 600).map((r) => r.k)).toEqual([0, 1, 2]);
    expect(ringTiles(c, 0, 0, 600, 2).map((r) => r.k)).toEqual([0, 1]);
    expect(ringTiles(c, 0, 1900, 200).map((r) => r.k)).toEqual([3]);
  });
  it("grows with the view width, then stops", () => {
    expect(ringRadius(150)).toBe(RING.min);
    expect(ringRadius(1800)).toBe(1900);
    expect(ringRadius(12_000)).toBe(RING.max);
  });
});

describe("MoverStore", () => {
  it("fetches nothing up front, then only what is wanted, nearest first", async () => {
    const g = gridBuild(4);
    const store = await MoverStore.open(g.build, g.fetchJson, g.fetchBin, {
      maxFiles: 100,
      concurrency: 1,
    });
    expect(g.fetched).toEqual([]);
    store.nextFrame();
    store.want("car", [5, 1, 9]);
    await store.idle();
    expect(g.fetched).toEqual([
      "movers/car/1302_13723.bin",
      "movers/car/1301_13723.bin",
      "movers/car/1303_13723.bin",
    ]);
    expect(store.get("car", 5)?.count).toBeGreaterThan(0);
    expect(store.get("bike", 5)).toBeNull();
  });

  it("serves normal requests before low-priority ones", async () => {
    const g = gridBuild(4);
    const store = await MoverStore.open(g.build, g.fetchJson, g.fetchBin, {
      maxFiles: 100,
      concurrency: 1,
    });
    store.nextFrame();
    store.want("bike", [3, 4], true);
    store.want("car", [7]);
    await store.idle();
    // The first low request was already in flight when the normal one came.
    expect(g.fetched).toEqual([
      "movers/bike/1301_13725.bin",
      "movers/car/1302_13725.bin",
      "movers/bike/1302_13722.bin",
    ]);
  });

  it("evicts the least recently wanted files, never this frame's", async () => {
    const g = gridBuild(4);
    const store = await MoverStore.open(g.build, g.fetchJson, g.fetchBin, {
      maxFiles: 3,
      concurrency: 2,
    });
    const evicted: number[] = [];
    store.onEvict.add((_, k) => evicted.push(k));
    store.nextFrame();
    store.want("car", [0, 1, 2]);
    await store.idle();
    store.nextFrame();
    store.want("car", [2, 0]);
    store.nextFrame();
    store.want("car", [3]);
    await store.idle();
    expect(evicted).toEqual([1]);
    expect(store.stats().files).toBe(3);
    expect(store.get("car", 3)).not.toBeNull();
  });
});

describe("AmbientSource over the active ring", () => {
  const T = localToEpoch("2026-12-08", 8, 30);
  const frame = (sim: Sim, at: { cx: number; cz: number }, t = T) => {
    const v = views(allocate(false));
    sim.frame({ t, ...at, width: 400, pedRadius: 700 }, v);
    return v;
  };
  const snapshot = (v: ReturnType<typeof views>) =>
    Object.fromEntries(
      LAYERS.map((l) => [
        l,
        {
          n: countOf(v, l),
          ids: [...v.layers[l].id.slice(0, countOf(v, l))],
          xf: [...v.layers[l].xf.slice(0, 4 * countOf(v, l))],
        },
      ]),
    );
  const browser = async (n: number, maxFiles: number) => {
    const g = gridBuild(n);
    const store = await MoverStore.open(g.build, g.fetchJson, g.fetchBin, {
      maxFiles,
      concurrency: 4,
    });
    const src = new AmbientSource(new AmbientModel(g.build.manifest, store));
    const sim = new Sim();
    sim.add({ name: "store", write: () => store.nextFrame() });
    sim.add(src);
    const settle = async (at: { cx: number; cz: number }, t = T) => {
      for (let k = 0; k < 4; k++) {
        frame(sim, at, t);
        await store.idle();
      }
      return frame(sim, at, t);
    };
    return { g, store, src, sim, settle };
  };

  it("two browsers with different histories draw the same movers", async () => {
    const here = centre(1303, 13724);
    const a = await browser(10, 400);
    const b = await browser(10, 60); // small store: forced to evict on the way
    const va = await a.settle(here);
    await b.settle(centre(1306, 13727), T - 3000);
    await b.settle(centre(1310, 13731), T - 1000);
    const vb = await b.settle(here);
    expect(countOf(va, "car")).toBeGreaterThan(0);
    expect(snapshot(vb)).toEqual(snapshot(va));
  });

  it("holds the same number of tiles whatever the area size", async () => {
    const small = await browser(12, 400);
    const big = await browser(30, 400);
    const at = centre(1305, 13726);
    await small.settle(at);
    await big.settle(at);
    expect(big.src.ringSize).toBe(small.src.ringSize);
    expect(big.src.ringSize).toBeLessThanOrEqual(RING.maxTiles);
    expect(big.store.stats().files).toBe(small.store.stats().files);
    // Only files near the view were ever fetched.
    expect(big.g.fetched.length).toBe(small.g.fetched.length);
  });
});
