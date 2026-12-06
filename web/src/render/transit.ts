// X-ray underground layer (docs/M1-PLAN.md §4): glowing tunnels in the line colour, stations as
// rounded pills, and the ground turned see-through. Trains themselves are a mover layer.

import {
  BufferAttribute,
  BufferGeometry,
  CapsuleGeometry,
  Color,
  CurvePath,
  Group,
  InstancedMesh,
  LineCurve3,
  Matrix4,
  Mesh,
  MeshBasicMaterial,
  MeshLambertMaterial,
  Quaternion,
  TubeGeometry,
  Vector3,
} from "three";
import { mergeGeometries } from "three/addons/utils/BufferGeometryUtils.js";
import {
  type Route,
  type Shapes,
  type Station,
  parseRoutes,
  parseStations,
  readShapes,
} from "../data/formats";
import type { Build } from "../data/source";
import { fetchBin, fetchJson } from "../data/source";
import type { Variant } from "./movers";

export const TRAIN_LENGTH = { metro: 75, rer: 140, tram: 45 } as const;

/** Underground runs of a shape (z < 0), as three.js points 1.6 m above the track. */
function undergroundRuns(sh: Shapes, k: number): Vector3[][] {
  const runs: Vector3[][] = [];
  let cur: Vector3[] = [];
  for (let v = sh.vertexOffset[k]!; v < sh.vertexOffset[k + 1]!; v++) {
    const x = sh.xyz[3 * v]!;
    const y = sh.xyz[3 * v + 1]!;
    const z = sh.xyz[3 * v + 2]!;
    if (z < -0.5) cur.push(new Vector3(x, z + 1.6, -y));
    else if (cur.length) {
      // Close the run at the portal.
      cur.push(new Vector3(x, z + 1.6, -y));
      runs.push(cur);
      cur = [];
    }
  }
  if (cur.length > 1) runs.push(cur);
  return runs.filter((r) => r.length > 1);
}

function tube(points: Vector3[], radius: number, color: Color): BufferGeometry {
  const path = new CurvePath<Vector3>();
  for (let k = 0; k + 1 < points.length; k++)
    path.add(new LineCurve3(points[k]!, points[k + 1]!));
  const segs = Math.min(2000, Math.max(2, points.length * 2));
  const g = new TubeGeometry(path, segs, radius, 6, false);
  const n = g.getAttribute("position").count;
  const col = new Float32Array(n * 3);
  for (let i = 0; i < n; i++) color.toArray(col, i * 3);
  g.setAttribute("color", new BufferAttribute(col, 3));
  g.deleteAttribute("uv");
  return g;
}

export class TransitLayer {
  readonly group = new Group();
  routes: Route[] = [];
  stations: Station[] = [];
  private tunnels: Mesh | null = null;
  private pills: InstancedMesh | null = null;

  constructor() {
    this.group.name = "xray";
    this.group.visible = false;
  }

  async load(build: Build): Promise<void> {
    const t = build.manifest.transit;
    const [routes, shapes, stations] = await Promise.all([
      fetchJson(build.transitRoot + t.routes).then(parseRoutes),
      fetchBin(build.transitRoot + t.shapes).then(readShapes),
      fetchJson(build.transitRoot + t.stations).then(parseStations),
    ]);
    this.routes = routes;
    this.stations = stations;
    // Tunnels: one tube per underground run, both directions of a line share one tube.
    const seen = new Set<string>();
    const parts: BufferGeometry[] = [];
    for (let k = 0; k < shapes.count; k++) {
      const route = routes[shapes.route[k]!];
      if (!route) continue;
      for (const run of undergroundRuns(shapes, k)) {
        const a = run[0]!;
        const b = run[run.length - 1]!;
        const key = (p: Vector3, q: Vector3) =>
          `${shapes.route[k]}:${Math.round(p.x / 25)},${Math.round(p.z / 25)}:${Math.round(q.x / 25)},${Math.round(q.z / 25)}`;
        if (seen.has(key(a, b)) || seen.has(key(b, a))) continue;
        seen.add(key(a, b));
        parts.push(
          tube(run, route.mode === "rer" ? 4 : 3, new Color(route.color)),
        );
      }
    }
    if (parts.length) {
      const mat = new MeshBasicMaterial({
        vertexColors: true,
        transparent: true,
        opacity: 0.9,
        depthWrite: false,
        fog: true,
      });
      this.tunnels = new Mesh(mergeGeometries(parts), mat);
      this.tunnels.name = "tunnels";
      // Drawn after the see-through ground (which writes no depth in x-ray), so lines read clearly.
      this.tunnels.renderOrder = 10;
      this.group.add(this.tunnels);
    }
    // Stations: pills at the depth of the deepest line they serve.
    const pill = new CapsuleGeometry(4, 22, 2, 8).rotateZ(Math.PI / 2);
    this.pills = new InstancedMesh(
      pill,
      new MeshLambertMaterial({
        color: "#fffaf2",
        emissive: "#fff3dc",
        emissiveIntensity: 0.35,
      }),
      stations.length,
    );
    const m = new Matrix4();
    const q = new Quaternion();
    stations.forEach((s, k) => {
      const deep = s.routes.some((r) => routes[r]?.mode === "rer") ? -25 : -12;
      // Orient the pill along the first line's nearest shape direction.
      const dir = nearestDirection(shapes, s.routes, s.x, s.y);
      q.setFromAxisAngle(new Vector3(0, 1, 0), Math.atan2(dir[1], dir[0]));
      m.compose(new Vector3(s.x, deep + 1.6, -s.y), q, new Vector3(1, 1, 1));
      this.pills!.setMatrixAt(k, m);
    });
    this.pills.name = "stations";
    this.pills.renderOrder = 11;
    (this.pills.material as MeshLambertMaterial).transparent = true;
    this.group.add(this.pills);
  }

  /** Train palette: one variant per route (colour + length). */
  trainVariants(): Variant[] {
    // Brighter than the tunnel, so a train reads as a lit capsule inside its line.
    const white = new Color("#ffffff");
    return this.routes.map((r) => ({
      color: `#${new Color(r.color).lerp(white, 0.45).getHexString()}`,
      sz: TRAIN_LENGTH[r.mode],
      glow: 0.7,
    }));
  }

  setVisible(on: boolean): void {
    this.group.visible = on;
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
