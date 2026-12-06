// Transit layers: tram beds from shapes.bin `bed`, station markers by mode, x-ray vs surface.
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import {
  type Shapes,
  parseRoutes,
  parseStations,
  readShapes,
} from "../data/formats";
import { Vector3 } from "three";
import {
  TransitLayer,
  TRAIN_LENGTH,
  addRibbon,
  markerModes,
  tramBeds,
} from "./transit";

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

const routes = parseRoutes(json("transit/routes.json"));
const stations = parseStations(json("transit/stations.json"));
const shapes = readShapes(bin("transit/shapes.bin"));

/** Shapes from plain polylines (world x, y, z) and per-vertex beds. */
function makeShapes(
  list: { route: number; xyz: number[][]; bed?: number[] }[],
): Shapes {
  const off = [0];
  const xyz: number[] = [];
  const dist: number[] = [];
  const bed: number[] = [];
  for (const s of list) {
    let d = 0;
    s.xyz.forEach((p, k) => {
      if (k) {
        const q = s.xyz[k - 1]!;
        d += Math.hypot(p[0]! - q[0]!, p[1]! - q[1]!, p[2]! - q[2]!);
      }
      xyz.push(...p);
      dist.push(d);
      bed.push(s.bed?.[k] ?? 0);
    });
    off.push(off[off.length - 1]! + s.xyz.length);
  }
  return {
    count: list.length,
    vertexOffset: new Uint32Array(off),
    route: new Uint16Array(list.map((s) => s.route)),
    xyz: new Float32Array(xyz),
    dist: new Float32Array(dist),
    bed: new Uint8Array(bed),
    ids: list.map((_, k) => `s${k}`),
  };
}

describe("tramBeds", () => {
  it("splits the fixture tram shape where the bed changes", () => {
    const runs = tramBeds(shapes, routes);
    expect(runs.map((r) => r.grass)).toEqual([false, true, false]);
    expect(new Set(runs.map((r) => r.route))).toEqual(new Set([2]));
    // The grass run spans the shape's second segment, x −4810.5 … −4700.
    const g = runs[1]!;
    expect(g.pts[0]![0]).toBeCloseTo(-4810.5, 1);
    expect(g.pts[g.pts.length - 1]![0]).toBeCloseTo(-4700, 1);
  });

  it("lays one bed for both directions of a line, but not for another line", () => {
    const line = [
      [0, 0, 0],
      [400, 0, 0],
    ];
    const back = [
      [400, 3, 0],
      [0, 3, 0],
    ];
    const sh = makeShapes([
      { route: 2, xyz: line },
      { route: 2, xyz: back }, // other direction, 3 m away
      {
        route: 2,
        xyz: [
          [0, 60, 0],
          [400, 60, 0],
        ],
      }, // a branch 60 m away
      { route: 0, xyz: line }, // a metro shape: no bed
    ]);
    const runs = tramBeds(sh, routes);
    expect(runs.length).toBe(2);
    expect(runs.every((r) => r.route === 2)).toBe(true);
    expect(runs[1]!.pts[0]![1]).toBe(60);
  });

  it("draws everything paved when the build has no bed section", () => {
    const runs = tramBeds({ ...shapes, bed: null }, routes);
    expect(runs.length).toBe(1);
    expect(runs[0]!.grass).toBe(false);
  });
});

describe("TransitLayer", () => {
  const layer = new TransitLayer();
  layer.build(routes, shapes, stations);

  it("puts one marker per station and mode, underground ones in the x-ray layer", () => {
    expect(layer.markerStations).toEqual({
      metro: [0],
      rer: [0, 1],
      tram: [2],
    });
    expect(layer.markers.metro!.parent).toBe(layer.xray);
    expect(layer.markers.rer!.parent).toBe(layer.xray);
    expect(layer.markers.tram!.parent).toBe(layer.surface);
    // Châtelet: a metro pill at −12 and an RER pill at −25 (+1.6 m above the track).
    const y = (mode: "metro" | "rer", i: number) =>
      layer.markers[mode]!.instanceMatrix.array[13 + 16 * i];
    expect(y("metro", 0)).toBeCloseTo(-10.4);
    expect(y("rer", 0)).toBeCloseTo(-23.4);
  });

  it("derives modes for stations of M1 builds", () => {
    const { modes, ...plain } = stations[0]!;
    expect(modes).toEqual(["metro", "rer"]);
    expect(markerModes(plain, routes)).toEqual(["metro", "rer"]);
  });

  it("builds tunnels for metro and RER only, tracks for trams", () => {
    const names = (g: { children: { name: string }[] }) =>
      g.children.map((c) => c.name).sort();
    expect(names(layer.xray)).toEqual([
      "stations-metro",
      "stations-rer",
      "tunnels",
    ]);
    expect(names(layer.surface)).toEqual([
      "stations-tram",
      "tram-beds",
      "tram-rails",
    ]);
  });

  it("toggles only the x-ray layer", () => {
    layer.setVisible(true);
    expect(layer.xray.visible).toBe(true);
    layer.setVisible(false);
    expect(layer.xray.visible).toBe(false);
    expect(layer.surface.visible).toBe(true);
    expect(layer.group.visible).toBe(true);
  });

  it("gives trams a shorter, lower train", () => {
    const v = layer.trainVariants();
    expect(v[2]).toMatchObject({ sz: TRAIN_LENGTH.tram, sy: 0.75 });
    expect(v[0]!.sy).toBeUndefined();
  });
});

describe("addRibbon", () => {
  it("faces up, so the bed isn't culled from above", () => {
    const s = { pos: [], off: [], half: [], col: [], index: [] } as {
      pos: number[];
      off: number[];
      half: number[];
      col: number[];
      index: number[];
    };
    const pts = [new Vector3(0, 0, 0), new Vector3(10, 0, -5)];
    addRibbon(s, pts, 2, { r: 1, g: 1, b: 1 } as never);
    const v = (i: number) =>
      new Vector3(
        s.pos[3 * i]! + s.off[3 * i]! * 2,
        0,
        s.pos[3 * i + 2]! + s.off[3 * i + 2]! * 2,
      );
    for (let t = 0; t < s.index.length; t += 3) {
      const [a, b, c] = [
        v(s.index[t]!),
        v(s.index[t + 1]!),
        v(s.index[t + 2]!),
      ];
      const n = b.clone().sub(a).cross(c.clone().sub(a));
      expect(n.y).toBeGreaterThan(0);
    }
  });
});
