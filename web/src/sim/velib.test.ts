import { describe, expect, it } from "vitest";
import { PolylineGraph, along, cumulative } from "./graph";
import {
  segDist2,
  DETOUR,
  MAX_KMH,
  expandEvents,
  fillAt,
  gravityDestination,
  inferRides,
  type StationPos,
} from "./velib";

// Four stations on a line, 1 km apart (2 km for the last gap).
const S: StationPos[] = [
  { x: 0, y: 0, capacity: 20 },
  { x: 1000, y: 0, capacity: 20 },
  { x: 2000, y: 0, capacity: 30 },
  { x: 4000, y: 0, capacity: 10 },
];
const T = 1_780_000_000;

describe("expandEvents", () => {
  it("splits deltas into unit departures and arrivals per type", () => {
    const { dep, arr } = expandEvents([
      [T, 0, -2, 1],
      [T + 60, 1, 0, -1],
    ]);
    expect(dep.map((d) => [d.station, d.ebike, d.unit])).toEqual([
      [0, false, 0],
      [0, false, 1],
      [1, true, 0],
    ]);
    expect(arr.map((d) => [d.station, d.ebike])).toEqual([[0, true]]);
  });
});

describe("inferRides", () => {
  it("pairs a departure with the earliest plausible arrival of the same type", () => {
    const rides = inferRides(
      [
        [T, 0, -1, 0],
        [T + 60, 1, 1, 0], // 1.3 km in 1 min: 78 km/h, too fast
        [T + 200, 2, 0, 1], // wrong type
        [T + 400, 1, 1, 0], // 1.3 km in 400 s: 11.7 km/h ✓
        [T + 500, 2, 1, 0],
      ],
      S,
      T + 3600,
    );
    expect(rides).toHaveLength(1);
    expect(rides[0]).toMatchObject({
      from: 0,
      to: 1,
      t0: T,
      t1: T + 400,
      paired: true,
      ebike: false,
    });
  });

  it("never pairs an arrival twice and never at the same station", () => {
    const rides = inferRides(
      [
        [T, 0, -2, 0],
        [T + 30, 0, 1, 0],
        [T + 400, 1, 1, 0],
      ],
      S,
      T + 600,
    );
    const paired = rides.filter((r) => r.paired);
    expect(paired).toHaveLength(1);
    expect(paired[0]!.to).toBe(1);
    // The other departure gets a gravity destination, never its own station.
    const guess = rides.filter((r) => !r.paired);
    expect(guess).toHaveLength(1);
    expect(guess[0]!.to).not.toBe(0);
  });

  it("respects the speed bounds with the detour factor", () => {
    const d = 1000 * DETOUR;
    const fastest = Math.ceil((d / MAX_KMH) * 3.6);
    const ok = inferRides(
      [
        [T, 0, -1, 0],
        [T + fastest, 1, 1, 0],
      ],
      S,
      T + 3600,
    );
    expect(ok[0]!.paired).toBe(true);
    const tooFast = inferRides(
      [
        [T, 0, -1, 0],
        [T + fastest - 5, 1, 1, 0],
      ],
      S,
      T + 3600,
    );
    expect(tooFast[0]!.paired).toBe(false);
  });

  it("drops unpaired departures older than an hour", () => {
    expect(inferRides([[T, 0, -1, 0]], S, T + 3000)).toHaveLength(1);
    expect(inferRides([[T, 0, -1, 0]], S, T + 4000)).toHaveLength(0);
  });

  it("is deterministic: same events, same rides and ids", () => {
    const ev: [number, number, number, number][] = [];
    for (let k = 0; k < 200; k++)
      ev.push([T + k * 37, k % 4, k % 3 === 0 ? 1 : -1, k % 5 === 0 ? -1 : 0]);
    ev.sort((a, b) => a[0] - b[0] || a[1] - b[1]);
    const a = inferRides(ev, S, T + 9000);
    const b = inferRides(
      ev.map((e) => [...e] as [number, number, number, number]),
      S.map((s) => ({ ...s })),
      T + 9000,
    );
    expect(a).toEqual(b);
    expect(new Set(a.map((r) => r.id)).size).toBe(a.length);
    for (const r of a) expect(r.t1).toBeGreaterThan(r.t0);
  });
});

describe("gravityDestination", () => {
  it("is seeded, skips the origin and too-close or too-far stations", () => {
    const st: StationPos[] = [
      ...S,
      { x: 100, y: 0, capacity: 50 },
      { x: 9000, y: 0, capacity: 50 },
    ];
    const seen = new Set<number>();
    for (let seed = 1; seed < 300; seed++) {
      const d = gravityDestination(st, 0, seed);
      expect(d).toBe(gravityDestination(st, 0, seed));
      seen.add(d);
    }
    expect([...seen].sort()).toEqual([1, 2, 3]);
  });

  it("returns -1 when nothing is reachable", () => {
    expect(gravityDestination([S[0]!], 0, 1)).toBe(-1);
  });
});

describe("fillAt", () => {
  const latest = {
    schema: 1 as const,
    t: T + 600,
    fetched: T + 610,
    s: [[5, 2, 13], null, [0, 0, 30]] as ([number, number, number] | null)[],
  };
  it("is the latest snapshot at or after its time", () => {
    expect(fillAt(latest, [], T + 600)).toEqual(latest.s);
  });
  it("rewinds the events after t", () => {
    const ev: [number, number, number, number][] = [
      [T + 100, 0, -1, 0], // before t: ignored
      [T + 300, 0, 2, -1], // undone: mech 5−2, ebike 2+1
      [T + 400, 1, 1, 0], // unknown station: ignored
    ];
    expect(fillAt(latest, ev, T + 200)).toEqual([[3, 3, 14], null, [0, 0, 30]]);
    // The latest snapshot isn't mutated.
    expect(latest.s[0]).toEqual([5, 2, 13]);
  });
});

describe("segDist2", () => {
  it("measures to the segment, clamped at its ends", () => {
    expect(segDist2(50, 10, 0, 0, 100, 0)).toBeCloseTo(100);
    expect(segDist2(-30, 40, 0, 0, 100, 0)).toBeCloseTo(2500);
    expect(segDist2(3, 4, 0, 0, 0, 0)).toBeCloseTo(25);
  });
});

describe("PolylineGraph", () => {
  // A 3×3 grid of 100 m streets.
  const g = new PolylineGraph();
  for (let k = 0; k < 3; k++) {
    g.addPolyline(
      new Float32Array([0, k * 100, 100, k * 100, 200, k * 100]),
      0,
      3,
    );
    g.addPolyline(
      new Float32Array([k * 100, 0, k * 100, 100, k * 100, 200]),
      0,
      3,
    );
  }
  it("merges shared vertices", () => expect(g.size).toBe(9));
  it("finds a shortest path that starts and ends at the given points", () => {
    const p = g.path(-10, -5, 205, 190)!;
    expect([p[0], p[1]]).toEqual([-10, -5]);
    expect([p[p.length - 2], p[p.length - 1]]).toEqual([205, 190]);
    const d = cumulative(p);
    // Manhattan 400 m between the nodes plus the two end stubs.
    expect(d[d.length - 1]).toBeCloseTo(
      400 + Math.hypot(10, 5) + Math.hypot(5, 10),
      3,
    );
    // Deterministic, cached and stable.
    expect([...g.path(-10, -5, 205, 190)!]).toEqual([...p]);
  });
  it("returns null far from the network", () =>
    expect(g.path(5000, 5000, 0, 0)).toBeNull());
  it("routes only on the allowed tags, whatever order they were added in", () => {
    // Two parallel routes from (0,0) to (200,0): straight along y=0 (tag 1), or via y=100 (tag 2).
    const add = (h: PolylineGraph, tag: number) =>
      tag === 1
        ? h.addPolyline(new Float32Array([0, 0, 100, 0, 200, 0]), 0, 3, 1)
        : h.addPolyline(
            new Float32Array([0, 0, 0, 100, 100, 100, 200, 100, 200, 0]),
            0,
            5,
            2,
          );
    const a = new PolylineGraph();
    add(a, 1);
    add(a, 2);
    const b = new PolylineGraph();
    add(b, 2);
    add(b, 1);
    for (const h of [a, b]) {
      expect(cumulative(h.path(0, 0, 200, 0)!).at(-1)).toBeCloseTo(200);
      expect(
        cumulative(h.path(0, 0, 200, 0, new Set([2]))!).at(-1),
      ).toBeCloseTo(400);
    }
    expect([...a.path(0, 0, 200, 0, new Set([1, 2]))!]).toEqual([
      ...b.path(0, 0, 200, 0, new Set([1, 2]))!,
    ]);
    a.removeTag(1);
    expect(cumulative(a.path(0, 0, 200, 0)!).at(-1)).toBeCloseTo(400);
    expect(a.path(0, 0, 200, 0, new Set([1]))).toBeNull();
  });
  it("breaks equal-cost ties the same way in any insertion order", () => {
    // A square: two equal paths from (0,0) to (100,100).
    const lines = [
      [0, 0, 100, 0, 100, 100],
      [0, 0, 0, 100, 100, 100],
    ];
    const run = (order: number[]) => {
      const h = new PolylineGraph();
      for (const k of order)
        h.addPolyline(new Float32Array(lines[k]!), 0, 3, k);
      return [...h.path(0, 0, 100, 100)!];
    };
    expect(run([0, 1])).toEqual(run([1, 0]));
  });
  it("walks along a polyline", () => {
    const xy = new Float32Array([0, 0, 100, 0, 100, 100]);
    const d = cumulative(xy);
    const o = { x: 0, y: 0, dx: 0, dy: 0 };
    expect(along(xy, d, 0, 3, 150, o)).toMatchObject({
      x: 100,
      y: 50,
      dx: 0,
      dy: 100,
    });
    expect(along(xy, d, 0, 3, -5, o)).toMatchObject({ x: 0, y: 0 });
    expect(along(xy, d, 0, 3, 999, o)).toMatchObject({ x: 100, y: 100 });
  });
});
