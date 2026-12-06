// Trains follow the timetable: spot checks against the golden fixture's stop times.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { localToEpoch, sds } from "../core/time";
import {
  mergeManifests,
  parseTransitManifest,
  parseWorldManifest,
  readShapes,
  readTrips,
} from "../data/formats";
import { allocate, countOf, views } from "./layout";
import { Sim } from "./sim";
import { shapePointAt, TransitSource, tripStateAt } from "./transit";

const F = new URL("../../../fixtures/", import.meta.url);
const bin = (p: string): ArrayBuffer => {
  const b = readFileSync(new URL(p, F));
  return b.buffer.slice(
    b.byteOffset,
    b.byteOffset + b.byteLength,
  ) as ArrayBuffer;
};
const json = (p: string): unknown =>
  JSON.parse(readFileSync(new URL(p, F), "utf8"));

const trips = readTrips(bin("transit/2026-12-08/08.bin"));
const shapes = readShapes(bin("transit/shapes.bin"));

describe("tripStateAt", () => {
  // Trip key 3 (index 0): stops at 0 / 250.25 / 550.25 m, arr 28800, 28920, 29040; dep 28830, 28950.
  it("sits at each stop between its arrival and departure", () => {
    for (const T of [28800, 28815, 28830])
      expect(tripStateAt(trips, 0, T)).toMatchObject({ dist: 0, atStop: true });
    for (const T of [28920, 28950])
      expect(tripStateAt(trips, 0, T)).toMatchObject({
        dist: 250.25,
        atStop: true,
        next: 1,
      });
    expect(tripStateAt(trips, 0, 29040)).toMatchObject({
      dist: 550.25,
      atStop: true,
    });
  });

  it("moves monotonically between stops and isn't shown outside the trip", () => {
    let prev = -1;
    for (let T = 28830; T <= 28920; T += 5) {
      const d = tripStateAt(trips, 0, T)!.dist;
      expect(d).toBeGreaterThanOrEqual(prev);
      prev = d;
    }
    expect(tripStateAt(trips, 0, 28875)!.dist).toBeCloseTo(125.125, 3); // half way at mid-time
    expect(tripStateAt(trips, 0, 28799)).toBeNull();
    expect(tripStateAt(trips, 0, 29041)).toBeNull();
  });

  it("is never more than 10 s of travel away from the timetable", () => {
    // For any T, the position lies between the stops scheduled around T ± 10 s.
    for (let T = 28800; T <= 29040; T++) {
      const d = tripStateAt(trips, 0, T)!.dist;
      const lo = tripStateAt(trips, 0, Math.max(28800, T - 10))!.dist;
      const hi = tripStateAt(trips, 0, Math.min(29040, T + 10))!.dist;
      expect(d).toBeGreaterThanOrEqual(lo);
      expect(d).toBeLessThanOrEqual(hi);
    }
  });
});

describe("shapePointAt", () => {
  const p = { x: 0, y: 0, z: 0, dx: 0, dy: 0 };
  it("interpolates along the shape in 3D", () => {
    expect(shapePointAt(shapes, 0, 0, p)).toMatchObject({
      x: -200,
      y: 100,
      z: 0,
    });
    shapePointAt(shapes, 0, shapes.dist[1]!, p);
    expect([p.x, p.y, p.z]).toEqual([-200, 350, -12]);
    shapePointAt(shapes, 0, 9999, p);
    expect([p.x, p.y]).toEqual([100, 350]);
    expect([p.dx, p.dy]).toEqual([300, 0]);
  });
});

describe("TransitSource", () => {
  const manifest = mergeManifests(
    parseWorldManifest(json("manifest.json")),
    parseTransitManifest(json("transit/manifest.json")),
  );
  const build = {
    root: "fx/",
    transitRoot: "fx/transit/",
    liveRoot: "fx/",
    manifest,
  };
  const load = (u: string) => Promise.resolve(bin(u.replace(/^fx\//, "")));

  async function frameAt(epochS: number) {
    const src = await TransitSource.load(
      build,
      (u) => Promise.resolve(json(u.replace(/^fx\//, ""))),
      load,
    );
    const sim = new Sim();
    sim.add(src);
    const v = views(allocate(false));
    sim.frame({ t: epochS, cx: 0, cz: 0, width: 1000, pedRadius: 0 }, v); // starts the loads
    await new Promise((r) => setTimeout(r, 0));
    sim.frame({ t: epochS, cx: 0, cz: 0, width: 1000, pedRadius: 0 }, v);
    return { v, src };
  }

  it("places the morning trains of the fixture day, deduplicated", async () => {
    const t = localToEpoch("2026-12-08", 8, 14) + 35; // sds 29675: both trips running
    expect(sds(t, "2026-12-08")).toBe(29675);
    const { v, src } = await frameAt(t);
    expect(countOf(v, "train")).toBe(1); // trip 3 ended at 29040; trip 7 runs 29500–29700
    const info = src.inspect("train", v.layers.train.id[0]!, t)!;
    expect(info).toMatchObject({ kind: "rer", title: "B" });
    expect(info.fields).toMatchObject({
      headsign: "Saint-Rémy-lès-Chevreuse",
      nextStop: "Châtelet",
      eta: 25,
    });
  });

  it("runs yesterday's service day past midnight (hour 25)", async () => {
    // 2026-12-09 00:58:30 local = sds 89910 of 2026-12-08: trip 12 departs.
    const t = localToEpoch("2026-12-09", 0, 58) + 30 + 60;
    const { v } = await frameAt(t);
    expect(countOf(v, "train")).toBe(1);
    expect(v.layers.train.xf[1]).toBeLessThanOrEqual(0); // underground or at the portal
  });
});
