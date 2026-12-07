// Transit layers (docs/M1-PLAN.md §4, M2-PLAN.md C11).
//
// - X-ray (shown with the x-ray toggle): glowing tunnels in the line colour across the whole metro
//   and RER, and the underground stations as pills at their line's depth.
// - Surface (always shown): tram tracks on their shapes, on a grass or paved bed (shapes.bin `bed`),
//   and the tram stops as low platforms.
//
// Tunnels and track beds keep a minimum on-screen width (`MIN_PX`), so the network still reads at
// the 12 km overview. Trains themselves are a mover layer (sim/transit.ts).

import {
  BufferAttribute,
  BufferGeometry,
  CapsuleGeometry,
  Color,
  Group,
  InstancedMesh,
  Material,
  Matrix4,
  Mesh,
  MeshBasicMaterial,
  MeshLambertMaterial,
  PerspectiveCamera,
  Quaternion,
  Vector3,
  type Camera,
  type WebGLRenderer,
} from "three";
import {
  BED_GRASS,
  type Route,
  type Shapes,
  type Station,
  type Terrain,
  heightAt,
  TRANSIT_MODES,
  type TransitMode,
  parseRoutes,
  parseStations,
  readShapes,
  stationModes,
} from "../data/formats";
import type { Build } from "../data/source";
import { fetchBin, fetchJson } from "../data/source";
import type { Variant } from "./movers";

export const TRAIN_LENGTH = { metro: 75, rer: 140, tram: 45 } as const;

/** Depth of each mode's stations (formats.md §4.3); trams are on the surface. */
export const MODE_DEPTH: Record<TransitMode, number> = {
  metro: -12,
  rer: -25,
  tram: 0,
};
/** Minimum on-screen half-width of tunnels and track beds, CSS pixels. */
export const MIN_PX = 1.2;
/** Tram bed: double track, 7 m wide, laid just above the streets (ground street z = 0.08). */
const BED_HALF = 3.5;
const BED_Y = 0.14;
const RAIL_Y = 0.18;
const PLATFORM_OFFSET = BED_HALF + 2; // m from the line's centre to a tram platform's
const TRACK_SPACING = 3.5; // m between the two track centrelines
const RAIL_GAUGE = 1.435;
/** Rails only show near the camera (below this distance they are wider than a pixel). */
const RAILS_MAX_DIST = 900;
/** Two directions of a tram line closer than this share one bed. */
const SAME_TRACK = 7;
const SAMPLE = 8; // m, resolution of the bed and of the dedupe

export const BED_COLORS = {
  grass: "#a8cf8e",
  // A shade darker than the streets (GROUND.street) they're laid in.
  paved: "#c9baa2",
  rail: "#8c8579",
};

/** Modes of a station: `.modes` when baked, else derived from its routes (M1 builds). */
export const markerModes = (s: Station, routes: Route[]): TransitMode[] =>
  s.modes ?? stationModes(routes, s);

// --- screen-space width ---------------------------------------------------------------------------

/** World metres per CSS pixel at unit distance, set before each frame from the camera. */
const uPx = { value: 0.001 };

/**
 * Geometries here store each vertex as a centre (`position`), a unit offset direction (`aOff`)
 * and a half-width (`aHalf`). The vertex shader widens the offset so it never drops under
 * `MIN_PX` on screen.
 */
function screenSpace<M extends Material>(m: M): M {
  m.onBeforeCompile = (shader) => {
    shader.uniforms.uPx = uPx;
    shader.vertexShader = shader.vertexShader
      .replace(
        "#include <common>",
        "#include <common>\nuniform float uPx;\nattribute vec3 aOff;\nattribute float aHalf;",
      )
      .replace(
        "#include <begin_vertex>",
        `vec3 transformed = position;
        float camDist = distance((modelMatrix * vec4(position, 1.0)).xyz, cameraPosition);
        transformed += aOff * max(aHalf, camDist * uPx * ${MIN_PX.toFixed(2)});`,
      );
  };
  m.customProgramCacheKey = () => "transit-screen-space";
  return m;
}

function trackPixelSize(renderer: WebGLRenderer, camera: Camera): void {
  if (!(camera instanceof PerspectiveCamera)) return;
  const h = renderer.domElement.clientHeight || 1;
  uPx.value = (2 * Math.tan((camera.fov * Math.PI) / 360)) / (h * camera.zoom);
}

interface Strip {
  pos: number[];
  off: number[];
  half: number[];
  col: number[];
  index: number[];
}

const newStrip = (): Strip => ({
  pos: [],
  off: [],
  half: [],
  col: [],
  index: [],
});

function stripGeometry(s: Strip, normals: boolean): BufferGeometry {
  const g = new BufferGeometry();
  g.setAttribute("position", new BufferAttribute(new Float32Array(s.pos), 3));
  g.setAttribute("aOff", new BufferAttribute(new Float32Array(s.off), 3));
  g.setAttribute("aHalf", new BufferAttribute(new Float32Array(s.half), 1));
  g.setAttribute("color", new BufferAttribute(new Float32Array(s.col), 3));
  if (normals) {
    const n = new Float32Array(s.pos.length);
    for (let i = 1; i < n.length; i += 3) n[i] = 1;
    g.setAttribute("normal", new BufferAttribute(n, 3));
  }
  const v = s.pos.length / 3;
  g.setIndex(
    v > 65535 ? new BufferAttribute(new Uint32Array(s.index), 1) : s.index,
  );
  // Bounds from the centres, padded for the widening.
  g.computeBoundingSphere();
  if (g.boundingSphere) g.boundingSphere.radius += 50;
  return g;
}

/** Horizontal unit normal (three.js x, z) of the polyline at each point (averaged at joints). */
function sides(pts: Vector3[]): [number, number][] {
  const out: [number, number][] = [];
  for (let k = 0; k < pts.length; k++) {
    const a = pts[Math.max(0, k - 1)]!;
    const b = pts[Math.min(pts.length - 1, k + 1)]!;
    const dx = b.x - a.x;
    const dz = b.z - a.z;
    const l = Math.hypot(dx, dz) || 1;
    out.push([-dz / l, dx / l]);
  }
  return out;
}

/** A tube of 6 sides around a polyline (centres + radial offsets), into `s`. */
export function addTube(
  s: Strip,
  pts: Vector3[],
  radius: number,
  color: Color,
): void {
  const RING = 6;
  const base = s.pos.length / 3;
  const sd = sides(pts);
  pts.forEach((p, k) => {
    const [sx, sz] = sd[k]!;
    for (let r = 0; r < RING; r++) {
      const a = (2 * Math.PI * r) / RING;
      s.pos.push(p.x, p.y, p.z);
      s.off.push(Math.cos(a) * sx, Math.sin(a), Math.cos(a) * sz);
      s.half.push(radius);
      s.col.push(color.r, color.g, color.b);
    }
  });
  for (let k = 0; k + 1 < pts.length; k++) {
    for (let r = 0; r < RING; r++) {
      const a = base + k * RING + r;
      const b = base + k * RING + ((r + 1) % RING);
      const c = a + RING;
      const d = b + RING;
      s.index.push(a, c, b, b, c, d);
    }
  }
}

/** A flat ribbon along a polyline, `half` metres each side of the centre offset by `shift`. */
export function addRibbon(
  s: Strip,
  pts: Vector3[],
  half: number,
  color: Color,
  shift = 0,
): void {
  const base = s.pos.length / 3;
  const sd = sides(pts);
  pts.forEach((p, k) => {
    const [sx, sz] = sd[k]!;
    for (const side of [-1, 1]) {
      s.pos.push(p.x + sx * shift, p.y, p.z + sz * shift);
      s.off.push(side * sx, 0, side * sz);
      s.half.push(half);
      s.col.push(color.r, color.g, color.b);
    }
  });
  for (let k = 0; k + 1 < pts.length; k++) {
    const a = base + 2 * k;
    // Counter-clockwise seen from above (the side vector points left of travel).
    s.index.push(a, a + 1, a + 2, a + 1, a + 3, a + 2);
  }
}

// --- shapes → runs -------------------------------------------------------------------------------

/**
 * Underground runs of a shape (z < 0), as three.js points 1.6 m above the track. Shape `z` is
 * relative to the surface (formats.md §1.1), so a run keeps its depth under the terrain.
 */
export function undergroundRuns(
  sh: Shapes,
  k: number,
  terrain: Terrain | null = null,
): Vector3[][] {
  const runs: Vector3[][] = [];
  let cur: Vector3[] = [];
  for (let v = sh.vertexOffset[k]!; v < sh.vertexOffset[k + 1]!; v++) {
    const x = sh.xyz[3 * v]!;
    const y = sh.xyz[3 * v + 1]!;
    const z = sh.xyz[3 * v + 2]!;
    const up = z + 1.6 + heightAt(terrain, x, y);
    if (z < -0.5) cur.push(new Vector3(x, up, -y));
    else if (cur.length) {
      // Close the run at the portal.
      cur.push(new Vector3(x, up, -y));
      runs.push(cur);
      cur = [];
    }
  }
  if (cur.length > 1) runs.push(cur);
  return runs.filter((r) => r.length > 1);
}

export interface BedRun {
  route: number;
  grass: boolean;
  /** World x, y points (formats.md space), ≥ 2. */
  pts: [number, number][];
}

/**
 * Tram beds: the surface shapes of tram routes, resampled every `SAMPLE` m, split where the bed
 * changes, with the second direction of a line dropped wherever it runs within `SAME_TRACK` of a
 * bed already laid for that route.
 */
export function tramBeds(sh: Shapes, routes: Route[]): BedRun[] {
  const out: BedRun[] = [];
  const cell = SAME_TRACK;
  const laid = new Map<string, [number, number][]>();
  const keyOf = (r: number, x: number, y: number) =>
    `${r}:${Math.floor(x / cell)}:${Math.floor(y / cell)}`;
  const near = (r: number, x: number, y: number): boolean => {
    const i = Math.floor(x / cell);
    const j = Math.floor(y / cell);
    for (let di = -1; di <= 1; di++)
      for (let dj = -1; dj <= 1; dj++)
        for (const [px, py] of laid.get(`${r}:${i + di}:${j + dj}`) ?? [])
          if ((px - x) ** 2 + (py - y) ** 2 < SAME_TRACK ** 2) return true;
    return false;
  };
  for (let k = 0; k < sh.count; k++) {
    const r = sh.route[k]!;
    if (routes[r]?.mode !== "tram") continue;
    // Resample: points every SAMPLE m with the bed of the segment they fall on.
    const pts: [number, number, boolean][] = [];
    for (let v = sh.vertexOffset[k]!; v + 1 < sh.vertexOffset[k + 1]!; v++) {
      const x0 = sh.xyz[3 * v]!;
      const y0 = sh.xyz[3 * v + 1]!;
      const x1 = sh.xyz[3 * v + 3]!;
      const y1 = sh.xyz[3 * v + 4]!;
      const g = sh.bed?.[v] === BED_GRASS;
      const n = Math.max(1, Math.ceil(Math.hypot(x1 - x0, y1 - y0) / SAMPLE));
      for (let s = 0; s < n; s++)
        pts.push([x0 + ((x1 - x0) * s) / n, y0 + ((y1 - y0) * s) / n, g]);
    }
    const last = sh.vertexOffset[k + 1]! - 1;
    pts.push([
      sh.xyz[3 * last]!,
      sh.xyz[3 * last + 1]!,
      pts[pts.length - 1]?.[2] ?? false,
    ]);
    // Segments not yet laid, grouped into runs of one bed.
    const fresh: boolean[] = [];
    for (let s = 0; s + 1 < pts.length; s++) {
      const mx = (pts[s]![0] + pts[s + 1]![0]) / 2;
      const my = (pts[s]![1] + pts[s + 1]![1]) / 2;
      fresh.push(!near(r, mx, my));
    }
    let cur: BedRun | null = null;
    for (let s = 0; s + 1 < pts.length; s++) {
      const [x, y, g] = pts[s]!;
      if (!fresh[s]) {
        cur = null;
        continue;
      }
      if (!cur || cur.grass !== g) {
        cur = { route: r, grass: g, pts: [[x, y]] };
        out.push(cur);
      }
      cur.pts.push([pts[s + 1]![0], pts[s + 1]![1]]);
    }
    for (let s = 0; s < pts.length; s++) {
      if (s < fresh.length && !fresh[s]) continue;
      const [x, y] = pts[s]!;
      const key = keyOf(r, x, y);
      const list = laid.get(key);
      if (list) list.push([x, y]);
      else laid.set(key, [[x, y]]);
    }
  }
  return out;
}

// --- layer ---------------------------------------------------------------------------------------

const MARKER = {
  metro: { radius: 4, length: 22, color: "#fffaf2" },
  rer: { radius: 5.5, length: 34, color: "#fff1d6" },
  tram: { radius: 1.6, length: 30, color: "#ffffff" },
} as const;

export class TransitLayer {
  /** Root, always in the scene: `xray` (toggled) and `surface` (always visible). */
  readonly group = new Group();
  readonly xray = new Group();
  readonly surface = new Group();
  routes: Route[] = [];
  stations: Station[] = [];
  /** Station markers per mode (instance k ↔ `markerStations[mode][k]`). */
  readonly markers: Partial<Record<TransitMode, InstancedMesh>> = {};
  readonly markerStations: Record<TransitMode, number[]> = {
    metro: [],
    rer: [],
    tram: [],
  };
  /** The ground everything here is placed on (null: flat). Set before `load`. */
  terrain: Terrain | null = null;
  private tunnels: Mesh | null = null;
  private rails: Mesh | null = null;

  constructor() {
    this.group.name = "transit";
    this.xray.name = "xray";
    this.surface.name = "transit-surface";
    this.xray.visible = false;
    this.group.add(this.xray, this.surface);
  }

  async load(build: Build): Promise<void> {
    const t = build.manifest.transit;
    const [routes, shapes, stations] = await Promise.all([
      fetchJson(build.transitRoot + t.routes).then(parseRoutes),
      fetchBin(build.transitRoot + t.shapes).then(readShapes),
      fetchJson(build.transitRoot + t.stations).then(parseStations),
    ]);
    this.build(routes, shapes, stations);
  }

  /** Build every mesh from decoded transit data (split from `load` for tests). */
  build(routes: Route[], shapes: Shapes, stations: Station[]): void {
    this.routes = routes;
    this.stations = stations;
    this.buildTunnels(shapes);
    this.buildTracks(shapes);
    this.buildMarkers(shapes);
  }

  private buildTunnels(shapes: Shapes): void {
    // One tube per underground run; both directions of a line share one tube.
    const seen = new Set<string>();
    const strip = newStrip();
    for (let k = 0; k < shapes.count; k++) {
      const route = this.routes[shapes.route[k]!];
      if (!route || route.mode === "tram") continue;
      const color = new Color(route.color);
      for (const run of undergroundRuns(shapes, k, this.terrain)) {
        const a = run[0]!;
        const b = run[run.length - 1]!;
        const key = (p: Vector3, q: Vector3) =>
          `${shapes.route[k]}:${Math.round(p.x / 25)},${Math.round(p.z / 25)}:${Math.round(q.x / 25)},${Math.round(q.z / 25)}`;
        if (seen.has(key(a, b)) || seen.has(key(b, a))) continue;
        seen.add(key(a, b));
        addTube(strip, run, route.mode === "rer" ? 4 : 3, color);
      }
    }
    if (!strip.index.length) return;
    const mat = screenSpace(
      new MeshBasicMaterial({
        vertexColors: true,
        transparent: true,
        opacity: 0.9,
        depthWrite: false,
        fog: true,
      }),
    );
    this.tunnels = new Mesh(stripGeometry(strip, false), mat);
    this.tunnels.name = "tunnels";
    // Drawn after the see-through ground (which writes no depth in x-ray), so lines read clearly.
    this.tunnels.renderOrder = 10;
    this.tunnels.onBeforeRender = (renderer, _s, camera) =>
      trackPixelSize(renderer, camera);
    this.xray.add(this.tunnels);
  }

  private buildTracks(shapes: Shapes): void {
    const beds = tramBeds(shapes, this.routes);
    if (!beds.length) return;
    const grass = new Color(BED_COLORS.grass);
    const paved = new Color(BED_COLORS.paved);
    const rail = new Color(BED_COLORS.rail);
    const bedStrip = newStrip();
    const railStrip = newStrip();
    for (const b of beds) {
      const ground = b.pts.map(([x, y]) => heightAt(this.terrain, x, y));
      const pts = b.pts.map(
        ([x, y], i) => new Vector3(x, ground[i]! + BED_Y, -y),
      );
      addRibbon(bedStrip, pts, BED_HALF, b.grass ? grass : paved);
      const top = pts.map((p, i) => new Vector3(p.x, ground[i]! + RAIL_Y, p.z));
      for (const track of [-TRACK_SPACING / 2, TRACK_SPACING / 2])
        for (const r of [-RAIL_GAUGE / 2, RAIL_GAUGE / 2])
          addRibbon(railStrip, top, 0.05, rail, track + r);
    }
    const bedMat = screenSpace(
      new MeshLambertMaterial({
        vertexColors: true,
        polygonOffset: true,
        polygonOffsetFactor: -2,
        polygonOffsetUnits: -2,
      }),
    );
    const bedMesh = new Mesh(stripGeometry(bedStrip, true), bedMat);
    bedMesh.name = "tram-beds";
    bedMesh.receiveShadow = true;
    bedMesh.onBeforeRender = (renderer, _s, camera) =>
      this.frame(renderer, camera);
    this.surface.add(bedMesh);
    // Rails: plain width (no widening), hidden when the camera is far.
    const g = stripGeometry(railStrip, true);
    const off = g.getAttribute("aOff") as BufferAttribute;
    const half = g.getAttribute("aHalf") as BufferAttribute;
    const pos = g.getAttribute("position") as BufferAttribute;
    for (let i = 0; i < pos.count; i++)
      pos.setXYZ(
        i,
        pos.getX(i) + off.getX(i) * half.getX(i),
        pos.getY(i),
        pos.getZ(i) + off.getZ(i) * half.getX(i),
      );
    g.deleteAttribute("aOff");
    g.deleteAttribute("aHalf");
    this.rails = new Mesh(
      g,
      new MeshLambertMaterial({
        vertexColors: true,
        polygonOffset: true,
        polygonOffsetFactor: -4,
        polygonOffsetUnits: -4,
      }),
    );
    this.rails.name = "tram-rails";
    this.surface.add(this.rails);
  }

  private buildMarkers(shapes: Shapes): void {
    const m = new Matrix4();
    const q = new Quaternion();
    const up = new Vector3(0, 1, 0);
    const one = new Vector3(1, 1, 1);
    this.stations.forEach((s, k) => {
      for (const mode of markerModes(s, this.routes))
        this.markerStations[mode].push(k);
    });
    for (const mode of TRANSIT_MODES) {
      const list = this.markerStations[mode];
      if (!list.length) continue;
      const spec = MARKER[mode];
      const geo = new CapsuleGeometry(spec.radius, spec.length, 2, 8).rotateZ(
        Math.PI / 2,
      );
      // Trams: a low platform on the street, not a floating pill.
      if (mode === "tram") geo.scale(1, 0.25, 1.6).translate(0, 0.45, 0);
      const mat = new MeshLambertMaterial({
        color: spec.color,
        emissive: "#fff3dc",
        emissiveIntensity: mode === "tram" ? 0.15 : 0.35,
        transparent: mode !== "tram",
      });
      const mesh = new InstancedMesh(geo, mat, list.length);
      list.forEach((si, i) => {
        const s = this.stations[si]!;
        const modeRoutes = s.routes.filter(
          (r) => this.routes[r]?.mode === mode,
        );
        const dir = nearestDirection(shapes, modeRoutes, s.x, s.y);
        q.setFromAxisAngle(up, Math.atan2(dir[1], dir[0]));
        const y = mode === "tram" ? 0 : MODE_DEPTH[mode] + 1.6;
        // A tram platform stands beside the bed, not on the tracks.
        const l = Math.hypot(dir[0], dir[1]) || 1;
        const side = mode === "tram" ? PLATFORM_OFFSET / l : 0;
        const px = s.x - dir[1] * side;
        const py = s.y + dir[0] * side;
        m.compose(
          new Vector3(px, y + heightAt(this.terrain, px, py), -py),
          q,
          one,
        );
        mesh.setMatrixAt(i, m);
      });
      mesh.name = `stations-${mode}`;
      if (mode === "tram") {
        mesh.receiveShadow = true;
        this.surface.add(mesh);
      } else {
        mesh.renderOrder = 11;
        this.xray.add(mesh);
      }
      this.markers[mode] = mesh;
    }
  }

  /** Per frame (from the bed mesh, always drawn): hide the rails when they'd be sub-pixel. */
  private frame(renderer: WebGLRenderer, camera: Camera): void {
    trackPixelSize(renderer, camera);
    // Height above the ground is what matters for a mostly top-down camera; the change applies
    // from the next frame.
    if (this.rails) this.rails.visible = camera.position.y < RAILS_MAX_DIST;
  }

  /** Train palette: one variant per route (colour + length). */
  trainVariants(): Variant[] {
    // Brighter than the tunnel, so a train reads as a lit capsule inside its line.
    const white = new Color("#ffffff");
    return this.routes.map((r) => ({
      color: `#${new Color(r.color).lerp(white, r.mode === "tram" ? 0.15 : 0.45).getHexString()}`,
      sz: TRAIN_LENGTH[r.mode],
      // Trams run in the street: a slimmer, lower body, lit less.
      sy: r.mode === "tram" ? 0.75 : undefined,
      glow: r.mode === "tram" ? 0.25 : 0.7,
    }));
  }

  /** Toggle the x-ray layer (tunnels, underground stations). The surface layer stays. */
  setVisible(on: boolean): void {
    this.xray.visible = on;
  }
}

function nearestDirection(
  sh: Shapes,
  routes: number[],
  x: number,
  y: number,
): [number, number] {
  let best = Infinity;
  let dir: [number, number] = [1, 0];
  for (let k = 0; k < sh.count; k++) {
    if (!routes.includes(sh.route[k]!)) continue;
    for (let v = sh.vertexOffset[k]!; v + 1 < sh.vertexOffset[k + 1]!; v++) {
      const d = (sh.xyz[3 * v]! - x) ** 2 + (sh.xyz[3 * v + 1]! - y) ** 2;
      if (d < best) {
        best = d;
        dir = [
          sh.xyz[3 * v + 3]! - sh.xyz[3 * v]!,
          sh.xyz[3 * v + 4]! - sh.xyz[3 * v + 1]!,
        ];
      }
    }
  }
  return dir;
}
