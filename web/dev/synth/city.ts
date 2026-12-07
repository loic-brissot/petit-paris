// Synthetic 30-tile build for development (`?data=synth`), in the exact docs/formats.md layout.
// A toy Paris-like layout: a rotated street grid, a Seine with an island, metro/RER lines, movers.
// It is NOT real geography and is never deployed: it only lets the client be developed and measured
// at the scale of the real slice before the pipeline publishes.

import { hashSeed, mulberry32, type Rng } from "../../src/rng";
import { ERA, GROUND, ROOF } from "../../src/render/palette";
import { type MeshData, ragged, writeBin, writeGlb } from "./writers";

export const TILES_I = [1301, 1302, 1303, 1304, 1305, 1306];
export const TILES_J = [13722, 13723, 13724, 13725, 13726];
const ORIGIN = [652_000, 6_862_000];
export const BBOX = { x0: -1500, x1: 1500, y0: -1000, y1: 1500 };
const MARGIN = 1000;

// --- geometry of the toy city --------------------------------------------------------------------

const TH = 0.21; // street grid rotation
const C = Math.cos(TH);
const S = Math.sin(TH);
const toUV = (x: number, y: number): [number, number] => [
  x * C + y * S,
  -x * S + y * C,
];
const toXY = (u: number, v: number): [number, number] => [
  u * C - v * S,
  u * S + v * C,
];

function lines(seed: string, from: number, to: number): number[] {
  const r = mulberry32(hashSeed(seed));
  const out: number[] = [];
  for (let p = from; p < to; p += 62 + r() * 48) out.push(p);
  return out;
}
const U_LINES = lines("u", -3200, 3200);
const V_LINES = lines("v", -3200, 3200);
const streetWidth = (k: number): number => (k % 5 === 0 ? 26 : 13);

export function riverCenter(x: number): number {
  return 110 + 150 * Math.sin((x + 400) / 650);
}
const ISLAND = [-720, 160];
function waterDist(x: number, y: number): number {
  const c = riverCenter(x);
  if (x > ISLAND[0]! && x < ISLAND[1]!) {
    const t = Math.sin(
      ((x - ISLAND[0]!) / (ISLAND[1]! - ISLAND[0]!)) * Math.PI,
    );
    const split = 78 * t;
    const half = 55 - 22 * t;
    return Math.min(
      Math.abs(y - (c + split)) - half,
      Math.abs(y - (c - split)) - half,
    );
  }
  return Math.abs(y - c) - 55;
}
export const isWater = (x: number, y: number): boolean => waterDist(x, y) < 0;

// --- colour helpers ------------------------------------------------------------------------------

function lin(hex: string, ao = 1): [number, number, number] {
  const n = parseInt(hex.slice(1), 16);
  const f = (c: number) => {
    const s = c / 255;
    return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  };
  return [
    Math.round(f((n >> 16) & 255) * ao * 255),
    Math.round(f((n >> 8) & 255) * ao * 255),
    Math.round(f(n & 255) * ao * 255),
  ];
}

class Builder {
  position: number[] = [];
  normal: number[] = [];
  color: number[] = [];
  index: number[] = [];
  constructor(readonly name: MeshData["name"]) {}

  /** A planar polygon (convex, ordered); world (x, y, up) points; per-vertex AO. */
  face(pts: [number, number, number][], hex: string, a = 255, ao?: number[]) {
    const p0 = pts[0]!;
    const p1 = pts[1]!;
    const p2 = pts[2]!;
    // three space: (x, up, -y)
    const A = [p0[0], p0[2], -p0[1]];
    const B = [p1[0], p1[2], -p1[1]];
    const Cc = [p2[0], p2[2], -p2[1]];
    const e1 = [B[0]! - A[0]!, B[1]! - A[1]!, B[2]! - A[2]!];
    const e2 = [Cc[0]! - A[0]!, Cc[1]! - A[1]!, Cc[2]! - A[2]!];
    let n = [
      e1[1]! * e2[2]! - e1[2]! * e2[1]!,
      e1[2]! * e2[0]! - e1[0]! * e2[2]!,
      e1[0]! * e2[1]! - e1[1]! * e2[0]!,
    ];
    const l = Math.hypot(n[0]!, n[1]!, n[2]!) || 1;
    n = n.map((v) => v / l);
    const base = this.position.length / 3;
    pts.forEach((p, k) => {
      this.position.push(p[0], p[2], -p[1]);
      this.normal.push(n[0]!, n[1]!, n[2]!);
      const c = lin(hex, ao?.[k] ?? 1);
      this.color.push(c[0], c[1], c[2], a);
    });
    for (let k = 1; k + 1 < pts.length; k++)
      this.index.push(base, base + k, base + k + 1);
  }

  mesh(): MeshData {
    return {
      name: this.name,
      position: this.position,
      normal: this.normal,
      color: this.color,
      index: this.index,
    };
  }
}

/** Counter-clockwise (seen from above) footprint `q` extruded from z0 to z1. */
function walls(
  b: Builder,
  q: [number, number][],
  z0: number,
  z1: number,
  hex: string,
  a: number,
  aoBase = 0.72,
) {
  for (let k = 0; k < q.length; k++) {
    const p = q[k]!;
    const r = q[(k + 1) % q.length]!;
    b.face(
      [
        [p[0], p[1], z0],
        [r[0], r[1], z0],
        [r[0], r[1], z1],
        [p[0], p[1], z1],
      ],
      hex,
      a,
      [aoBase, aoBase, 1, 1],
    );
  }
}

function inset(q: [number, number][], d: number): [number, number][] {
  const cx = q.reduce((s, p) => s + p[0], 0) / q.length;
  const cy = q.reduce((s, p) => s + p[1], 0) / q.length;
  return q.map(([x, y]) => {
    const l = Math.hypot(x - cx, y - cy);
    return [x - ((x - cx) / l) * d, y - ((y - cy) / l) * d];
  });
}

const ERAS: [keyof typeof ERA, number][] = [
  ["pre1800", 0.1],
  ["y1801_1850", 0.12],
  ["y1851_1914", 0.5],
  ["y1915_1939", 0.08],
  ["y1940_1975", 0.12],
  ["y1976", 0.08],
];
function pickEra(r: Rng): keyof typeof ERA {
  let x = r();
  for (const [e, w] of ERAS) if ((x -= w) < 0) return e;
  return "y1851_1914";
}

// --- blocks and buildings ------------------------------------------------------------------------

interface Block {
  q: [number, number][]; // world xy, CCW
  cx: number;
  cy: number;
  park: boolean;
  tile: string;
  seed: number;
}

const tileOf = (x: number, y: number): string =>
  `${Math.floor((x + ORIGIN[0]!) / 500)}_${Math.floor((y + ORIGIN[1]!) / 500)}`;

const inSlice = (x: number, y: number, m = 0): boolean =>
  x >= BBOX.x0 - m && x < BBOX.x1 + m && y >= BBOX.y0 - m && y < BBOX.y1 + m;

function blocks(): Block[] {
  const out: Block[] = [];
  for (let a = 0; a + 1 < U_LINES.length; a++) {
    for (let c = 0; c + 1 < V_LINES.length; c++) {
      const u0 = U_LINES[a]! + streetWidth(a) / 2;
      const u1 = U_LINES[a + 1]! - streetWidth(a + 1) / 2;
      const v0 = V_LINES[c]! + streetWidth(c) / 2;
      const v1 = V_LINES[c + 1]! - streetWidth(c + 1) / 2;
      const q = [toXY(u0, v0), toXY(u1, v0), toXY(u1, v1), toXY(u0, v1)];
      const [cx, cy] = toXY((u0 + u1) / 2, (v0 + v1) / 2);
      if (!inSlice(cx, cy)) continue;
      const samples = [...q, [cx, cy] as [number, number]];
      if (samples.some(([x, y]) => waterDist(x, y) < 22)) continue;
      const seed = hashSeed(`block:${a}:${c}`);
      out.push({
        q,
        cx,
        cy,
        park: mulberry32(seed)() < 0.07,
        tile: tileOf(cx, cy),
        seed,
      });
    }
  }
  return out;
}

function buildingsFor(block: Block, lod: 0 | 1, b: Builder) {
  const r = mulberry32(block.seed);
  r();
  const [p0, p1, , p3] = block.q;
  const du = [p1![0] - p0![0], p1![1] - p0![1]];
  const dv = [p3![0] - p0![0], p3![1] - p0![1]];
  const at = (s: number, t: number): [number, number] => [
    p0![0] + du[0]! * s + dv[0]! * t,
    p0![1] + du[1]! * s + dv[1]! * t,
  ];
  if (lod === 1) {
    const h = 17 + r() * 8;
    const q = block.q;
    walls(b, q, 0, h, ERA[pickEra(r)], 128, 0.8);
    b.face(
      q.map(([x, y]) => [x, y, h]),
      r() < 0.6 ? "#b9c0c7" : ROOF.gable,
      128,
    );
    return;
  }
  const nu = 2 + Math.floor(r() * 3);
  const nv = 2;
  for (let i = 0; i < nu; i++) {
    for (let j = 0; j < nv; j++) {
      const s0 = i / nu;
      const s1 = (i + 1) / nu;
      const t0 = j / nv;
      const t1 = (j + 1) / nv;
      const q = [at(s0, t0), at(s1, t0), at(s1, t1), at(s0, t1)];
      const seed = hashSeed(`bldg:${block.seed}:${i}:${j}`) % 256;
      const rr = mulberry32(seed * 7919 + block.seed);
      const monument = rr() < 0.025;
      const era = monument ? "monument" : pickEra(rr);
      const h = monument ? 30 + rr() * 15 : 13 + rr() * 12;
      const roofKind = monument
        ? "flat"
        : era === "y1851_1914" || rr() < 0.4
          ? "mansard"
          : rr() < 0.5
            ? "gable"
            : "flat";
      const wallH = roofKind === "flat" ? h : h - 3.2;
      walls(b, q, 0, wallH, ERA[era], seed);
      if (roofKind === "mansard") {
        const top = inset(q, 2.4);
        for (let k = 0; k < 4; k++) {
          const a0 = q[k]!;
          const a1 = q[(k + 1) % 4]!;
          const t0 = top[k]!;
          const t1 = top[(k + 1) % 4]!;
          b.face(
            [
              [a0[0], a0[1], wallH],
              [a1[0], a1[1], wallH],
              [t1[0], t1[1], h],
              [t0[0], t0[1], h],
            ],
            ROOF.mansard,
            seed,
          );
        }
        b.face(
          top.map(([x, y]) => [x, y, h]),
          ROOF.flat,
          seed,
        );
      } else if (roofKind === "gable") {
        // Ridge along the parcel's u axis.
        const m0: [number, number] = [
          (q[0]![0] + q[3]![0]) / 2,
          (q[0]![1] + q[3]![1]) / 2,
        ];
        const m1: [number, number] = [
          (q[1]![0] + q[2]![0]) / 2,
          (q[1]![1] + q[2]![1]) / 2,
        ];
        const H = wallH + 4;
        b.face(
          [
            [q[0]![0], q[0]![1], wallH],
            [q[1]![0], q[1]![1], wallH],
            [m1[0], m1[1], H],
            [m0[0], m0[1], H],
          ],
          ROOF.gable,
          seed,
        );
        b.face(
          [
            [q[2]![0], q[2]![1], wallH],
            [q[3]![0], q[3]![1], wallH],
            [m0[0], m0[1], H],
            [m1[0], m1[1], H],
          ],
          ROOF.gable,
          seed,
        );
        b.face(
          [
            [q[1]![0], q[1]![1], wallH],
            [q[2]![0], q[2]![1], wallH],
            [m1[0], m1[1], H],
          ],
          ERA[era],
          seed,
        );
        b.face(
          [
            [q[3]![0], q[3]![1], wallH],
            [q[0]![0], q[0]![1], wallH],
            [m0[0], m0[1], H],
          ],
          ERA[era],
          seed,
        );
      } else {
        const green = !monument && rr() < 0.15;
        b.face(
          q.map(([x, y]) => [x, y, h]),
          green ? ROOF.green : ROOF.flat,
          seed,
        );
      }
    }
  }
}

function tree(b: Builder, x: number, y: number, s: number) {
  const t = 0.35 * s;
  walls(
    b,
    [
      [x - t, y - t],
      [x + t, y - t],
      [x + t, y + t],
      [x - t, y + t],
    ],
    0,
    3 * s,
    GROUND.treeTrunk,
    255,
    0.8,
  );
  const r = 2.6 * s;
  const z = 3 * s + r;
  const ring: [number, number, number][] = [];
  for (let k = 0; k < 6; k++) {
    const a = (k / 6) * Math.PI * 2;
    ring.push([x + Math.cos(a) * r, y + Math.sin(a) * r, z]);
  }
  for (let k = 0; k < 6; k++) {
    const a = ring[k]!;
    const c = ring[(k + 1) % 6]!;
    b.face([a, c, [x, y, z + r * 0.9]], GROUND.treeCrown);
    b.face([c, a, [x, y, z - r * 0.9]], GROUND.treeCrown, 255, [0.8, 0.8, 0.6]);
  }
}

function groundTile(ti: number, tj: number, all: Block[]): MeshData[] {
  const g = new Builder("ground");
  const w = new Builder("water");
  const tr = new Builder("trees");
  const x0 = ti * 500 - ORIGIN[0]!;
  const y0 = tj * 500 - ORIGIN[1]!;
  const cell = 5;
  for (let row = 0; row < 500 / cell; row++) {
    const ya = y0 + row * cell;
    let start = 0;
    let water = isWater(x0 + cell / 2, ya + cell / 2);
    for (let col = 1; col <= 500 / cell; col++) {
      const wNow =
        col < 500 / cell
          ? isWater(x0 + col * cell + cell / 2, ya + cell / 2)
          : !water;
      if (wNow !== water) {
        const xa = x0 + start * cell;
        const xb = x0 + col * cell;
        const quad: [number, number, number][] = [
          [xa, ya, 0],
          [xb, ya, 0],
          [xb, ya + cell, 0],
          [xa, ya + cell, 0],
        ];
        if (water)
          w.face(
            quad.map(([x, y]) => [x, y, -0.8]),
            GROUND.water,
          );
        else g.face(quad, GROUND.street);
        start = col;
        water = wNow;
      }
    }
  }
  const tile = `${ti}_${tj}`;
  for (const bl of all) {
    if (bl.tile !== tile) continue;
    g.face(
      bl.q.map(([x, y]) => [x, y, 0.15]),
      bl.park ? GROUND.park : GROUND.paper,
    );
    if (bl.park) {
      const r = mulberry32(bl.seed ^ 0x55);
      const n = 6 + Math.floor(r() * 10);
      const [p0, p1, , p3] = bl.q;
      for (let k = 0; k < n; k++) {
        const s = 0.1 + r() * 0.8;
        const t = 0.1 + r() * 0.8;
        tree(
          tr,
          p0![0] + (p1![0] - p0![0]) * s + (p3![0] - p0![0]) * t,
          p0![1] + (p1![1] - p0![1]) * s + (p3![1] - p0![1]) * t,
          0.8 + r() * 0.5,
        );
      }
    }
  }
  // Boulevard trees: along every 5th u line.
  for (let a = 0; a < U_LINES.length; a += 5) {
    for (let v = -3200; v < 3200; v += 14) {
      for (const side of [-1, 1]) {
        const [x, y] = toXY(U_LINES[a]! + side * 9, v);
        if (x < x0 || x >= x0 + 500 || y < y0 || y >= y0 + 500) continue;
        if (waterDist(x, y) < 18) continue;
        tree(tr, x, y, 0.9);
      }
    }
  }
  return [g.mesh(), w.mesh(), tr.mesh()];
}

// --- transit -------------------------------------------------------------------------------------

interface Line {
  id: string;
  short: string;
  long: string;
  mode: "metro" | "rer" | "tram";
  color: string;
  textColor: string;
  pts: [number, number][];
}

const LINES: Line[] = [
  {
    id: "SYN:1",
    short: "1",
    long: "Ouest - Est",
    mode: "metro",
    color: "#ffcd00",
    textColor: "#000000",
    pts: [
      [-2600, 520],
      [-1200, 430],
      [-200, 350],
      [600, 300],
      [1500, 120],
      [2600, 60],
    ],
  },
  {
    id: "SYN:4",
    short: "4",
    long: "Nord - Sud",
    mode: "metro",
    color: "#be418d",
    textColor: "#ffffff",
    pts: [
      [-60, 2600],
      [-120, 1300],
      [-180, 245],
      [-260, -400],
      [-150, -2100],
    ],
  },
  {
    id: "SYN:7",
    short: "7",
    long: "Nord-Est - Sud",
    mode: "metro",
    color: "#fa9aba",
    textColor: "#000000",
    pts: [
      [1800, 2400],
      [900, 1100],
      [200, 420],
      [-500, -300],
      [-900, -2100],
    ],
  },
  {
    id: "SYN:11",
    short: "11",
    long: "Centre - Est",
    mode: "metro",
    color: "#8d5e2a",
    textColor: "#ffffff",
    pts: [
      [-240, 300],
      [400, 700],
      [1200, 900],
      [2600, 1300],
    ],
  },
  {
    id: "SYN:A",
    short: "A",
    long: "Ouest - Est (RER)",
    mode: "rer",
    color: "#e2231a",
    textColor: "#ffffff",
    pts: [
      [-3200, 900],
      [-1500, 650],
      [-180, 245],
      [1100, 520],
      [3200, 300],
    ],
  },
  {
    id: "SYN:B",
    short: "B",
    long: "Nord - Sud (RER)",
    mode: "rer",
    color: "#5291ce",
    textColor: "#ffffff",
    pts: [
      [600, 3200],
      [200, 1400],
      [-180, 245],
      [-310, -105],
      [-500, -3200],
    ],
  },
  {
    // Surface only, south of the river: alternating grass and paved stretches (shapes.bin `bed`).
    id: "SYN:T3a",
    short: "T3a",
    long: "Boulevards du Sud",
    mode: "tram",
    color: "#ff7e2e",
    textColor: "#000000",
    pts: [
      [-2600, -1300],
      [-1400, -1150],
      [-300, -1250],
      [900, -1100],
      [2600, -1250],
    ],
  },
];

/** Synthetic tram bed: grass on alternate 300 m stretches. */
const synthBed = (d: number): number => (Math.floor(d / 300) % 2 ? 1 : 0);

function densify(pts: [number, number][], step: number): [number, number][] {
  const out: [number, number][] = [];
  for (let k = 0; k + 1 < pts.length; k++) {
    const a = pts[k]!;
    const b = pts[k + 1]!;
    const n = Math.max(
      1,
      Math.ceil(Math.hypot(b[0] - a[0], b[1] - a[1]) / step),
    );
    for (let s = 0; s < n; s++)
      out.push([
        a[0] + ((b[0] - a[0]) * s) / n,
        a[1] + ((b[1] - a[1]) * s) / n,
      ]);
  }
  out.push(pts[pts.length - 1]!);
  // Chaikin smoothing, keeps ends.
  let p = out;
  for (let it = 0; it < 2; it++) {
    const q: [number, number][] = [p[0]!];
    for (let k = 0; k + 1 < p.length; k++) {
      const a = p[k]!;
      const b = p[k + 1]!;
      q.push([0.75 * a[0] + 0.25 * b[0], 0.75 * a[1] + 0.25 * b[1]]);
      q.push([0.25 * a[0] + 0.75 * b[0], 0.25 * a[1] + 0.75 * b[1]]);
    }
    q.push(p[p.length - 1]!);
    p = q;
  }
  return p;
}

interface TransitData {
  files: Map<string, Uint8Array | string>;
  tripHours: Record<string, number[]>;
}

function transit(days: string[], dayStart: (d: string) => number): TransitData {
  void dayStart;
  const files = new Map<string, Uint8Array | string>();
  // Stations: every ~550 m along each line, merged across lines within 120 m.
  const stations: {
    id: string;
    name: string;
    x: number;
    y: number;
    routes: number[];
  }[] = [];
  const NAMES = [
    "Châtelet",
    "Cité",
    "Pont Neuf",
    "Louvre",
    "Hôtel de Ville",
    "Saint-Paul",
    "Bastille",
    "Les Halles",
    "Réaumur",
    "Arts et Métiers",
    "Temple",
    "Sully",
    "Odéon",
    "Saint-Michel",
    "Maubert",
    "Cardinal",
    "Tuileries",
    "Palais Royal",
    "Pyramides",
    "Sentier",
    "Bourse",
    "Rambuteau",
    "Filles du Calvaire",
    "Chemin Vert",
    "Pont Marie",
    "Saint-Germain",
    "Mabillon",
    "Cluny",
    "Jussieu",
    "Quai de la Rapée",
  ];
  const shapes: { route: number; xyz: number[][] }[] = [];
  const stops: { line: number; dist: number; station: number }[][] = [];
  LINES.forEach((line, li) => {
    const pts = densify(line.pts, 40);
    const depth = { metro: -12, rer: -25, tram: 0 }[line.mode];
    const xyz: number[][] = [];
    let d = 0;
    const dist: number[] = [];
    pts.forEach((p, k) => {
      if (k > 0) d += Math.hypot(p[0] - pts[k - 1]![0], p[1] - pts[k - 1]![1]);
      dist.push(d);
    });
    // Surface beyond 1.2 km outside the slice, 80 m ramps.
    const surf = (x: number, y: number) =>
      Math.max(
        0,
        Math.min(
          1,
          (Math.max(BBOX.x0 - x, x - BBOX.x1, BBOX.y0 - y, y - BBOX.y1) -
            1200) /
            80,
        ),
      );
    pts.forEach((p) => xyz.push([p[0], p[1], depth * (1 - surf(p[0], p[1]))]));
    shapes.push({ route: li, xyz });
    const total = d;
    const st: { line: number; dist: number; station: number }[] = [];
    const n = Math.max(2, Math.round(total / 560));
    for (let k = 0; k <= n; k++) {
      const sd = (total * k) / n;
      let idx = dist.findIndex((v) => v >= sd);
      if (idx < 0) idx = pts.length - 1;
      const [x, y] = pts[idx]!;
      let si = stations.findIndex((s) => Math.hypot(s.x - x, s.y - y) < 140);
      if (si < 0 && inSlice(x, y, MARGIN)) {
        stations.push({
          id: `SYN:S${stations.length}`,
          name: NAMES[stations.length % NAMES.length]!,
          x: Math.round(x * 100) / 100,
          y: Math.round(y * 100) / 100,
          routes: [],
        });
        si = stations.length - 1;
      }
      if (si >= 0 && !stations[si]!.routes.includes(li))
        stations[si]!.routes.push(li);
      st.push({ line: li, dist: Math.round(dist[idx]! * 4) / 4, station: si });
    }
    stops.push(st);
  });
  stations.forEach((s) => s.routes.sort((a, b) => a - b));
  files.set(
    "transit/routes.json",
    JSON.stringify({
      schema: 1,
      routes: LINES.map(({ pts, ...r }) => (void pts, r)),
    }) + "\n",
  );
  files.set(
    "transit/stations.json",
    JSON.stringify({ schema: 1, stations }) + "\n",
  );
  // Shapes: one per line and direction (reverse).
  const allShapes: { route: number; xyz: number[][] }[] = [];
  for (const s of shapes) {
    allShapes.push(s);
    allShapes.push({ route: s.route, xyz: [...s.xyz].reverse() });
  }
  const shapeDist = allShapes.map((s) => {
    const out = [0];
    for (let k = 1; k < s.xyz.length; k++) {
      const a = s.xyz[k - 1]!;
      const b = s.xyz[k]!;
      out.push(
        out[k - 1]! + Math.hypot(b[0]! - a[0]!, b[1]! - a[1]!, b[2]! - a[2]!),
      );
    }
    return out;
  });
  files.set(
    "transit/shapes.bin",
    writeBin(
      "PPSH",
      [
        { u32: allShapes.length },
        { u32: allShapes.reduce((n, s) => n + s.xyz.length, 0) },
      ],
      [
        ragged(allShapes.map((s) => s.xyz.length)),
        new Uint16Array(allShapes.map((s) => s.route)),
        new Float32Array(allShapes.flatMap((s) => s.xyz.flat())),
        new Float32Array(shapeDist.flat()),
        new Uint8Array(
          allShapes.flatMap((s, si) =>
            shapeDist[si]!.map((d) => {
              if (LINES[s.route]!.mode !== "tram") return 0;
              // Reverse shapes run from the other end: bed by distance from the forward start.
              const total = shapeDist[si]![shapeDist[si]!.length - 1]!;
              const at = si % 2 === 0 ? d : total - d;
              return synthBed(at);
            }),
          ),
        ),
        allShapes.map((_, k) => `SYN:shape-${k}`),
      ],
      1, // flag bit 0: the bed section is present
    ),
  );
  // Trips: headway by hour, 40 km/h between stops, 25 s dwell.
  const headway = (h: number) =>
    h < 6
      ? 600
      : h < 7
        ? 300
        : h < 10
          ? 150
          : h < 16
            ? 240
            : h < 20
              ? 150
              : h < 22
                ? 300
                : 540;
  const tripHours: Record<string, number[]> = {};
  for (const day of days) {
    interface Trip {
      key: number;
      route: number;
      shape: number;
      head: string;
      dir: number;
      st: [number, number, number, number][];
    }
    const trips: Trip[] = [];
    let key = 0;
    allShapes.forEach((sh, si) => {
      const line = LINES[sh.route]!;
      const fwd = si % 2 === 0;
      const total = shapeDist[si]![shapeDist[si]!.length - 1]!;
      const base = stops[sh.route]!;
      const st = (fwd ? base : [...base].reverse()).map((s) => ({
        ...s,
        dist: fwd ? s.dist : Math.max(0, total - s.dist),
      }));
      const speed = { metro: 10.5, rer: 15, tram: 6.5 }[line.mode];
      const phase = hashSeed(`${line.id}:${si}`) % 120;
      for (let t = 5.5 * 3600 + phase; t < 25 * 3600;) {
        const h = Math.floor(t / 3600);
        let tt = t;
        const rows: [number, number, number, number][] = [];
        st.forEach((s, k) => {
          if (k > 0) tt += (s.dist - st[k - 1]!.dist) / speed;
          const arr = Math.round(tt);
          const dep = k === st.length - 1 ? arr : arr + 25;
          tt = dep;
          rows.push([s.dist, arr, dep, s.station < 0 ? 0xffff : s.station]);
        });
        const term = st[st.length - 1]!.station;
        trips.push({
          key: key++,
          route: sh.route,
          shape: si,
          head: term >= 0 ? stations[term]!.name : line.long,
          dir: fwd ? 0 : 1,
          st: rows,
        });
        t += headway(h % 24);
      }
    });
    const hours = new Set<number>();
    for (const tr of trips) {
      const a = tr.st[0]![2];
      const b = tr.st[tr.st.length - 1]![1];
      for (let h = Math.floor(a / 3600); h <= Math.floor((b - 1) / 3600); h++)
        hours.add(h);
    }
    const hs = [...hours].sort((a, b) => a - b);
    tripHours[day] = hs;
    for (const h of hs) {
      const active = trips.filter(
        (tr) =>
          tr.st[0]![2] < (h + 1) * 3600 &&
          tr.st[tr.st.length - 1]![1] >= h * 3600,
      );
      const heads = [...new Set(active.map((t) => t.head))];
      const n = active.reduce((s, t) => s + t.st.length, 0);
      files.set(
        `transit/${day}/${String(h).padStart(2, "0")}.bin`,
        writeBin(
          "PPTR",
          [
            { u32: active.length },
            { u32: n },
            { u32: Number(day.replaceAll("-", "")) },
            { u32: h },
          ],
          [
            new Uint32Array(active.map((t) => t.key)),
            ragged(active.map((t) => t.st.length)),
            new Uint16Array(active.map((t) => t.route)),
            new Uint16Array(active.map((t) => t.shape)),
            new Uint16Array(active.map((t) => heads.indexOf(t.head))),
            new Uint8Array(active.map((t) => t.dir)),
            new Float32Array(active.flatMap((t) => t.st.map((s) => s[0]))),
            new Int32Array(active.flatMap((t) => t.st.map((s) => s[1]))),
            new Int32Array(active.flatMap((t) => t.st.map((s) => s[2]))),
            new Uint16Array(active.flatMap((t) => t.st.map((s) => s[3]))),
            heads,
          ],
        ),
      );
    }
  }
  return { files, tripHours };
}

// --- movers --------------------------------------------------------------------------------------

/** A walk along street-grid lines from (u, v) indices, `n` legs. */
function gridWalk(
  r: Rng,
  a0: number,
  c0: number,
  length: number,
): [number, number][] {
  let a = a0;
  let c = c0;
  const pts: [number, number][] = [toXY(U_LINES[a]!, V_LINES[c]!)];
  let len = 0;
  let alongU = r() < 0.5;
  let dir = r() < 0.5 ? -1 : 1;
  for (let guard = 0; len < length && guard < 40; guard++) {
    const steps = 1 + Math.floor(r() * 4);
    for (let s = 0; s < steps && len < length; s++) {
      const na = alongU ? a + dir : a;
      const nc = alongU ? c : c + dir;
      if (na < 0 || nc < 0 || na >= U_LINES.length || nc >= V_LINES.length)
        break;
      const p = toXY(U_LINES[na]!, V_LINES[nc]!);
      const prev = pts[pts.length - 1]!;
      const mid: [number, number] = [
        (p[0] + prev[0]) / 2,
        (p[1] + prev[1]) / 2,
      ];
      // Only every 3rd v line bridges the river.
      if (
        isWater(mid[0], mid[1]) &&
        (alongU || nc % 3 !== 0) &&
        (!alongU || c % 3 !== 0)
      )
        break;
      if (!inSlice(p[0], p[1], 600)) break;
      len += Math.hypot(p[0] - prev[0], p[1] - prev[1]);
      pts.push(p);
      a = na;
      c = nc;
    }
    alongU = !alongU;
    dir = r() < 0.5 ? -1 : 1;
  }
  return pts;
}

function nearestNode(x: number, y: number): [number, number] {
  const [u, v] = toUV(x, y);
  let a = 0;
  let c = 0;
  U_LINES.forEach(
    (l, k) => Math.abs(l - u) < Math.abs(U_LINES[a]! - u) && (a = k),
  );
  V_LINES.forEach(
    (l, k) => Math.abs(l - v) < Math.abs(V_LINES[c]! - v) && (c = k),
  );
  return [a, c];
}

const profile = (h: number): number =>
  [
    0.15, 0.1, 0.07, 0.06, 0.08, 0.2, 0.5, 0.9, 1, 0.85, 0.7, 0.72, 0.8, 0.78,
    0.72, 0.75, 0.85, 0.98, 1, 0.85, 0.65, 0.5, 0.38, 0.25,
  ][h]!;

function moverFiles(
  tiles: string[],
  stationsXY: [number, number][],
): Map<string, Uint8Array | string> {
  const files = new Map<string, Uint8Array | string>();
  const MODE = { car: 0, bike: 1, walk: 2 } as const;
  const rates = {
    car: {} as Record<string, number[][]>,
    bike: {} as Record<string, number[][]>,
  };
  for (const dt of ["weekday", "saturday", "sunday_holiday"] as const) {
    const k = dt === "weekday" ? 1 : dt === "saturday" ? 0.8 : 0.6;
    rates.car[dt] = tiles.map((t) => {
      const m = 0.6 + (hashSeed(`car:${t}`) % 100) / 100;
      return Array.from(
        { length: 24 },
        (_, h) => Math.round(110 * k * m * profile(h) * 100) / 100,
      );
    });
    rates.bike[dt] = tiles.map((t) => {
      const m = 0.6 + (hashSeed(`bike:${t}`) % 100) / 100;
      return Array.from(
        { length: 24 },
        (_, h) => Math.round(60 * k * m * profile(h) * 100) / 100,
      );
    });
  }
  files.set(
    "movers/demand.json",
    JSON.stringify({
      schema: 1,
      hourPeriod: [
        0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 2, 2, 3, 3, 3, 3, 2, 2, 0, 0,
      ],
      tiles,
      rates,
    }) + "\n",
  );
  for (const tile of tiles) {
    const [ti, tj] = tile.split("_").map(Number) as [number, number];
    const x0 = ti * 500 - ORIGIN[0]!;
    const y0 = tj * 500 - ORIGIN[1]!;
    const r = mulberry32(hashSeed(`movers:${tile}`));
    // Pedestrian spawns: station entrances in the tile, plus POIs.
    const spawns: { x: number; y: number; kind: number }[] = [];
    for (const [sx, sy] of stationsXY) {
      if (sx < x0 || sx >= x0 + 500 || sy < y0 || sy >= y0 + 500) continue;
      for (let k = 0; k < 3; k++)
        spawns.push({
          x: sx + (r() - 0.5) * 70,
          y: sy + (r() - 0.5) * 70,
          kind: 0,
        });
    }
    for (let k = 0; k < 6; k++) {
      const x = x0 + r() * 500;
      const y = y0 + r() * 500;
      if (!isWater(x, y)) spawns.push({ x, y, kind: 1 });
    }
    const rate = new Float32Array(72 * spawns.length);
    spawns.forEach((s, p) => {
      for (let d = 0; d < 3; d++)
        for (let h = 0; h < 24; h++)
          rate[p * 72 + d * 24 + h] =
            (s.kind === 0 ? 220 : 50) * profile(h) * (d === 0 ? 1 : 0.8);
    });
    files.set(
      `peds/${tile}.bin`,
      writeBin(
        "PPPS",
        [{ i32: ti }, { i32: tj }, { u32: spawns.length }],
        [
          new Float32Array(spawns.flatMap((s) => [s.x, s.y])),
          rate,
          new Uint8Array(spawns.map((s) => s.kind)),
        ],
      ),
    );
    for (const mode of ["car", "bike", "walk"] as const) {
      const polys: [number, number][][] = [];
      const origin: number[] = [];
      if (mode === "walk") {
        spawns.forEach((s, p) => {
          for (let k = 0; k < 4; k++) {
            const [a, c] = nearestNode(s.x, s.y);
            const w = gridWalk(r, a, c, 120 + r() * 380);
            polys.push([[s.x, s.y], ...w]);
            origin.push(p);
          }
        });
      } else {
        for (let k = 0; k < 40; k++) {
          const [a, c] = nearestNode(x0 + r() * 500, y0 + r() * 500);
          const w = gridWalk(
            r,
            a,
            c,
            (mode === "car" ? 700 : 500) + r() * 1500,
          );
          if (w.length >= 2) {
            polys.push(w);
            origin.push(0xffffffff);
          }
        }
      }
      const keep = polys
        .map((p, k) => [p, origin[k]!] as const)
        .filter(([p]) => p.length >= 2);
      const dist = keep.map(([p]) => {
        const out = [0];
        for (let k = 1; k < p.length; k++)
          out.push(
            out[k - 1]! +
              Math.hypot(p[k]![0] - p[k - 1]![0], p[k]![1] - p[k - 1]![1]),
          );
        return out;
      });
      const base = mode === "car" ? 9 : mode === "bike" ? 4.8 : 1.35;
      const sf =
        mode === "car"
          ? [1.3, 0.6, 0.85, 0.6]
          : mode === "bike"
            ? [1.1, 0.95, 1, 0.95]
            : [1, 1.1, 1, 1.1];
      files.set(
        `movers/${mode}/${tile}.bin`,
        writeBin(
          "PPMR",
          [
            { u32: MODE[mode] },
            { i32: ti },
            { i32: tj },
            { u32: keep.length },
            { u32: keep.reduce((n, [p]) => n + p.length, 0) },
          ],
          [
            ragged(keep.map(([p]) => p.length)),
            new Float32Array(keep.flatMap(([p]) => p.flat())),
            new Float32Array(dist.flat()),
            new Float32Array(keep.map(() => base * (0.85 + r() * 0.3))),
            new Float32Array(keep.flatMap(() => sf)),
            new Float32Array(keep.map(() => 0.5 + r() * 1.5)),
            new Uint32Array(keep.map(([, o]) => o)),
          ],
        ),
      );
    }
  }
  return files;
}

// --- build ---------------------------------------------------------------------------------------

// --- relief (opt-in: `SYNTH_TERRAIN=1 pnpm dev`) ------------------------------------------------

/** A 100 m Gaussian hill (a stand-in for Montmartre) for checking what follows the terrain. */
export const HILL = { x: 0, y: 400, sigma: 450, height: 100 };
export const hillAt = (x: number, y: number): number =>
  HILL.height *
  Math.exp(-((x - HILL.x) ** 2 + (y - HILL.y) ** 2) / (2 * HILL.sigma ** 2));

const TERRAIN = { x0: -1600, y0: -1100, step: 20, nx: 161, ny: 141 };

/** `terrain/heights.bin` of the hill, and its manifest entry (docs/formats.md §10). */
function terrainFiles(): { bin: Uint8Array; entry: object } {
  const { x0, y0, step, nx, ny } = TERRAIN;
  const delta = new Int16Array(nx * ny);
  for (let j = 0; j < ny; j++) {
    let prev = 0;
    for (let i = 0; i < nx; i++) {
      const cm = Math.round(hillAt(x0 + i * step, y0 + j * step) * 100);
      delta[j * nx + i] = cm - prev;
      prev = cm;
    }
  }
  return {
    bin: writeBin("PPTH", [{ u32: nx }, { u32: ny }], [delta]),
    entry: { path: "terrain/heights.bin", ...TERRAIN, scale: 0.01, datum: 0 },
  };
}

/** A baked mesh raised onto the hill (the real bake does this per tile; water stays level). */
function lift(m: MeshData): MeshData {
  if (m.name === "water") return m;
  const position = m.position.slice();
  for (let k = 0; k < position.length; k += 3)
    position[k + 1]! += hillAt(position[k]!, -position[k + 2]!);
  return { ...m, position };
}

export interface SynthBuild {
  build: string;
  files: Map<string, Uint8Array | string>;
  velibStations: {
    id: string;
    code: string;
    name: string;
    x: number;
    y: number;
    capacity: number;
  }[];
}

/** Concatenate meshes of one group (LOD2: a supertile's tiles in one draw call). */
function mergeMeshes(name: MeshData["name"], parts: MeshData[]): MeshData {
  const out: MeshData = {
    name,
    position: [],
    normal: [],
    color: [],
    index: [],
  };
  for (const m of parts) {
    const base = out.position.length / 3;
    out.position.push(...m.position);
    out.normal.push(...m.normal);
    out.color.push(...m.color);
    for (const i of m.index) out.index.push(base + i);
  }
  return out;
}

const supertileOf = (tile: string): string => {
  const [i, j] = tile.split("_").map(Number) as [number, number];
  return `${Math.floor(i / 4)}_${Math.floor(j / 4)}`;
};

export function synthBuild(
  days: string[],
  fetched: string,
  dayStart: (d: string) => number,
  /** A hero landmark GLB (the fixture's), placed on a park block. */
  landmarkGlb?: Uint8Array,
): SynthBuild {
  const build = `${fetched}T05-00Z-5e7d000`;
  const files = new Map<string, Uint8Array | string>();
  const tiles: string[] = [];
  for (const i of TILES_I) for (const j of TILES_J) tiles.push(`${i}_${j}`);
  const relief = Boolean(process.env.SYNTH_TERRAIN);
  const up = (m: MeshData): MeshData => (relief ? lift(m) : m);
  const all = blocks();
  const tileEntries: Record<
    string,
    { buildings: string[]; ground: string; bytes: number }
  > = {};
  // LOD2 inputs per supertile: the tiles' LOD1 buildings, ground and water (no trees).
  const lod2In = new Map<string, MeshData[]>();
  for (const tile of tiles) {
    const [ti, tj] = tile.split("_").map(Number) as [number, number];
    const mine = all.filter((b) => b.tile === tile && !b.park);
    const l0 = new Builder("buildings");
    const l1 = new Builder("buildings");
    for (const b of mine) {
      buildingsFor(b, 0, l0);
      buildingsFor(b, 1, l1);
    }
    const lod0 = writeGlb([up(l0.mesh())], tile, "lod0");
    const lod1 = writeGlb([up(l1.mesh())], tile, "lod1");
    const groundMeshes = groundTile(ti, tj, all).map(up);
    const ground = writeGlb(groundMeshes, tile, "ground");
    const sid = supertileOf(tile);
    if (!lod2In.has(sid)) lod2In.set(sid, []);
    lod2In
      .get(sid)!
      .push(up(l1.mesh()), ...groundMeshes.filter((m) => m.name !== "trees"));
    files.set(`tiles/${tile}/lod0.glb`, lod0);
    files.set(`tiles/${tile}/lod1.glb`, lod1);
    files.set(`tiles/${tile}/ground.glb`, ground);
    tileEntries[tile] = {
      buildings: mine.length ? ["lod0.glb", "lod1.glb"] : [],
      ground: "ground.glb",
      bytes: lod0.length + lod1.length + ground.length,
    };
    if (!mine.length) {
      files.delete(`tiles/${tile}/lod0.glb`);
      files.delete(`tiles/${tile}/lod1.glb`);
      tileEntries[tile]!.bytes = ground.length;
    }
  }
  const supertiles: Record<string, { lod2: string; bytes: number }> = {};
  for (const [sid, meshes] of lod2In) {
    const glb = writeGlb(
      (["buildings", "ground", "water"] as const).map((n) =>
        mergeMeshes(
          n,
          meshes.filter((m) => m.name === n),
        ),
      ),
      sid,
      "lod2",
    );
    files.set(`supertiles/${sid}/lod2.glb`, glb);
    supertiles[sid] = { lod2: "lod2.glb", bytes: glb.length };
  }
  const landmarks: object[] = [];
  if (landmarkGlb) {
    const park = all
      .filter((b) => b.park)
      .sort((a, b) => Math.hypot(a.cx, a.cy) - Math.hypot(b.cx, b.cy))[0];
    if (park) {
      files.set("landmarks/tour-saint-jacques.glb", landmarkGlb);
      landmarks.push({
        id: "tour-saint-jacques",
        name: "Tour Saint-Jacques",
        glb: "landmarks/tour-saint-jacques.glb",
        footprint: null,
        x: Math.round(park.cx * 100) / 100,
        y: Math.round(park.cy * 100) / 100,
        z: relief ? Math.round(hillAt(park.cx, park.cy) * 100) / 100 : 0,
        yaw: 0.25,
        scale: 1,
      });
    }
  }
  const tr = transit(days, dayStart);
  for (const [k, v] of tr.files) files.set(k, v);
  const st = JSON.parse(tr.files.get("transit/stations.json") as string)
    .stations as { x: number; y: number }[];
  for (const [k, v] of moverFiles(
    tiles,
    st.map((s) => [s.x, s.y]),
  ))
    files.set(k, v);
  const calendar: Record<string, string> = {};
  for (const d of days) {
    const dow = new Date(`${d}T12:00:00Z`).getUTCDay();
    calendar[d] =
      dow === 0 ? "sunday_holiday" : dow === 6 ? "saturday" : "weekday";
  }
  const sources = [{ id: "synthetic-dev-data", fetched, licence: "MIT" }];
  // Two layers (docs/formats.md §2): world files at the top, transit files under `transit/`.
  const manifest = {
    schema: 2,
    layer: "world",
    build,
    area: {
      name: "synth",
      tiles,
      bounds: [BBOX.x0, BBOX.y0, BBOX.x1, BBOX.y1],
    },
    sources,
    ...(relief ? { terrain: terrainFiles().entry } : {}),
    tiles: tileEntries,
    supertiles,
    landmarks,
    movers: {
      modes: ["car", "bike", "walk"],
      routes: "movers/{mode}/{tile}.bin",
      demand: "movers/demand.json",
      peds: "peds/{tile}.bin",
    },
  };
  const transitManifest = {
    schema: 2,
    layer: "transit",
    build,
    sources,
    calendar,
    transit: {
      serviceDays: days,
      routes: "routes.json",
      shapes: "shapes.bin",
      stations: "stations.json",
      trips: "{serviceDay}/{HH}.bin",
      tripHours: tr.tripHours,
    },
  };
  if (relief) files.set("terrain/heights.bin", terrainFiles().bin);
  files.set("transit/manifest.json", JSON.stringify(transitManifest) + "\n");
  files.set("manifest.json", JSON.stringify(manifest) + "\n");
  // Vélib' stations: at street intersections, slice + margin.
  const r = mulberry32(hashSeed("velib"));
  const velibStations: SynthBuild["velibStations"] = [];
  for (let a = 0; a < U_LINES.length; a += 3) {
    for (let c = 0; c < V_LINES.length; c += 3) {
      const [x, y] = toXY(U_LINES[a]! + 8, V_LINES[c]! + 8);
      if (!inSlice(x, y, 800) || isWater(x, y) || r() < 0.3) continue;
      const n = velibStations.length;
      velibStations.push({
        id: String(100000 + n),
        code: String(4000 + n),
        name: `Station ${n}`,
        x: Math.round(x * 100) / 100,
        y: Math.round(y * 100) / 100,
        capacity: 18 + Math.floor(r() * 40),
      });
    }
  }
  // Search index (docs/formats.md §9): stations, Vélib', the landmark, and named streets.
  const STREETS = [
    "Rue de la Paix",
    "Boulevard Saint-Michel",
    "Rue du Faubourg-Saint-Honoré",
    "Avenue de l'Opéra",
    "Rue de Rivoli",
    "Quai des Grands-Augustins",
    "Rue Mouffetard",
    "Boulevard Haussmann",
  ];
  const r2 = (v: number) => Math.round(v * 100) / 100;
  const entries: object[] = [];
  const stations = JSON.parse(tr.files.get("transit/stations.json") as string)
    .stations as { id: string; name: string; x: number; y: number }[];
  for (const st of stations)
    entries.push({
      name: st.name,
      kind: "station",
      x: st.x,
      y: st.y,
      ref: st.id,
    });
  for (const v of velibStations)
    entries.push({ name: v.name, kind: "velib", x: v.x, y: v.y, ref: v.id });
  for (const lm of landmarks as {
    id: string;
    name: string;
    x: number;
    y: number;
  }[])
    entries.push({
      name: lm.name,
      kind: "landmark",
      x: lm.x,
      y: lm.y,
      ref: lm.id,
    });
  let n = 0;
  for (const [axis, ls] of [
    ["u", U_LINES],
    ["v", V_LINES],
  ] as const) {
    for (let a = 2; a < ls.length && n < STREETS.length; a += 5) {
      const [x, y] = axis === "u" ? toXY(ls[a]!, 0) : toXY(0, ls[a]!);
      if (!inSlice(x, y) || isWater(x, y)) continue;
      entries.push({
        name: STREETS[n++],
        kind: "street",
        x: r2(x),
        y: r2(y),
        width: 1200,
      });
    }
  }
  files.set("search/index.json", JSON.stringify({ schema: 1, entries }) + "\n");
  files.set(
    "manifest.json",
    JSON.stringify({ ...manifest, search: "search/index.json" }) + "\n",
  );
  return { build, files, velibStations };
}
