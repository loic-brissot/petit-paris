// Ambient movers are a pure function of (t, data): checks on the fixture build and the RNG helpers.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { localToEpoch } from "../core/time";
import {
  mergeManifests,
  parseTransitManifest,
  parseWorldManifest,
} from "../data/formats";
import { mulberry32 } from "../rng";
import {
  AmbientModel,
  AmbientSource,
  Picker,
  carVariant,
  dayTypeOf,
  detExp,
  poisson,
} from "./ambient";
import { allocate, countOf, views } from "./layout";
import { MoverStore } from "./moverdata";
import { Sim } from "./sim";

const F = new URL("../../../fixtures/", import.meta.url);
const read = (url: string) => readFileSync(new URL(url));
const fetchJson = async (url: string) => JSON.parse(read(url).toString("utf8"));
const fetchBin = async (url: string) => {
  const b = read(url);
  return b.buffer.slice(
    b.byteOffset,
    b.byteOffset + b.byteLength,
  ) as ArrayBuffer;
};
const manifest = mergeManifests(
  parseWorldManifest(await fetchJson(new URL("manifest.json", F).href)),
  parseTransitManifest(
    await fetchJson(new URL("transit/manifest.json", F).href),
  ),
);
const build = {
  root: F.href,
  transitRoot: new URL("transit/", F).href,
  liveRoot: F.href,
  manifest,
};

describe("detExp", () => {
  it("matches Math.exp to 1e-12 relative", () => {
    for (const x of [0, -1e-9, -0.01, -0.5, -1, -2.5, -7, -13.3, -20]) {
      expect(Math.abs(detExp(x) / Math.exp(x) - 1)).toBeLessThan(1e-12);
    }
  });
});

describe("poisson", () => {
  it("has the right mean, small and large λ", () => {
    for (const lambda of [0.3, 4, 55]) {
      const r = mulberry32(42);
      let s = 0;
      const N = 20000;
      for (let k = 0; k < N; k++) s += poisson(lambda, r);
      expect(s / N).toBeCloseTo(lambda, lambda < 1 ? 1 : 0);
    }
  });
  it("is 0 for λ = 0", () => expect(poisson(0, mulberry32(1))).toBe(0));
});

describe("Picker / variants / day types", () => {
  it("picks by weight, skipping zero weights", () => {
    const p = new Picker([1, 0, 3]);
    expect(p.pick(0)).toBe(0);
    expect(p.pick(0.24)).toBe(0);
    expect(p.pick(0.26)).toBe(2);
    expect(p.pick(0.999)).toBe(2);
    expect(new Picker([0, 0]).pick(0.5)).toBe(-1);
    expect(new Picker([5, 1, 2], [2, 1]).pick(0.9)).toBe(1);
  });
  it("maps car looks: taxi, van, colours", () => {
    expect(carVariant(0.01)).toBe(8);
    expect(carVariant(0.1)).toBe(9);
    expect(carVariant(0.15)).toBe(0);
    expect(carVariant(0.9999)).toBe(7);
  });
  it("uses the calendar, else the weekday rule", () => {
    expect(dayTypeOf("2026-12-08", { "2026-12-08": "sunday_holiday" })).toBe(
      "sunday_holiday",
    );
    expect(dayTypeOf("2026-12-12", {})).toBe("saturday");
    expect(dayTypeOf("2026-12-13", {})).toBe("sunday_holiday");
    expect(dayTypeOf("2026-12-14", {})).toBe("weekday");
  });
});

/** A store with every fixture file loaded. */
async function loadedStore(): Promise<MoverStore> {
  const store = await MoverStore.open(build, fetchJson, fetchBin);
  const all = store.tiles.map((_, k) => k);
  for (const kind of ["car", "bike", "walk", "peds"] as const)
    store.want(kind, all);
  await store.idle();
  return store;
}

describe("AmbientModel on the fixtures", async () => {
  const store = await loadedStore();
  const model = new AmbientModel(manifest, store);
  const T = localToEpoch("2026-12-08", 8, 30);

  it("draws about rate × 5 min departures per slot", () => {
    // Fixture: 20 cars / h from the tile at 08:00 on weekdays.
    let n = 0;
    const slots = 12;
    for (let s = 0; s < slots; s++)
      n += model.departures(
        localToEpoch("2026-12-08", 8) + s * 300,
        "car",
        0,
      ).length;
    expect(n).toBeGreaterThan(5);
    expect(n).toBeLessThan(45);
  });

  it("is deterministic across model instances", async () => {
    const other = new AmbientModel(manifest, await loadedStore());
    for (const mode of ["car", "bike", "walk"] as const) {
      expect(other.departures(T - 300, mode, 0)).toEqual(
        model.departures(T - 300, mode, 0),
      );
    }
  });

  it("keeps departures inside their slot and on known routes", () => {
    const s = localToEpoch("2026-12-08", 8, 15);
    for (const mode of ["car", "bike", "walk"] as const) {
      const lib = model.lib(mode, 0);
      for (const d of model.departures(s, mode, 0)) {
        expect(d.t0).toBeGreaterThanOrEqual(s);
        expect(d.t0).toBeLessThan(s + 300);
        expect(d.route).toBeGreaterThanOrEqual(0);
        expect(d.route).toBeLessThan(lib!.routes.count);
        expect(d.speed).toBeGreaterThan(0);
      }
    }
  });

  it("writes the same buffer for the same time, in any request order", () => {
    const run = (times: number[]) => {
      const sim = new Sim();
      sim.add(new AmbientSource(new AmbientModel(manifest, store)));
      const v = views(allocate(false));
      for (const t of times)
        sim.frame({ t, cx: 0, cz: 0, width: 400, pedRadius: 700 }, v);
      return {
        car: countOf(v, "car"),
        ped: countOf(v, "ped"),
        xf: [...v.layers.car.xf.slice(0, 4 * countOf(v, "car"))],
        ids: [...v.layers.ped.id.slice(0, countOf(v, "ped"))],
      };
    };
    const a = run([T]);
    const b = run([T + 4000, T - 900, T]);
    expect(b).toEqual(a);
    expect(a.car + a.ped).toBeGreaterThan(0);
  });
});
