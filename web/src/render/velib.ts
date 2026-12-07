// Vélib' stations (docs/M1-PLAN.md §2): a grey dock pad per station, sized by capacity, with the
// docked bikes as a green (mechanical) then blue (e-bike) bar along it. Fill comes from the sim
// worker's station section, so it follows the sim time (scrub included).

import {
  BoxGeometry,
  Group,
  InstancedMesh,
  Matrix4,
  MeshLambertMaterial,
  Quaternion,
  Vector3,
} from "three";
import { heightAt, type Terrain } from "../data/formats/terrain";
import type { VelibStationInfo } from "../sim/protocol";
import { VELIB } from "./palette";

const UNKNOWN = 0xffff;
/** Pads grow with the view width so stations stay visible zoomed out, like the movers. */
export const padScale = (width: number): number =>
  Math.min(4, Math.max(1, width / 700));

const padLength = (capacity: number): number =>
  4 + Math.min(60, capacity) * 0.35;

export class VelibLayer {
  readonly group = new Group();
  stations: VelibStationInfo[] = [];
  /** Pads stand on the ground (formats.md §1.1: pad `z` is relative to the surface). */
  terrain: Terrain | null = null;
  private pad: InstancedMesh | null = null;
  private mech: InstancedMesh | null = null;
  private ebike: InstancedMesh | null = null;
  private last = new Uint16Array(0);
  private lastScale = 0;
  private box = new BoxGeometry(1, 1, 1).translate(0, 0.5, 0);
  private m = new Matrix4();
  private q = new Quaternion();
  private p = new Vector3();
  private s = new Vector3();
  private tilt = new Quaternion();
  private zAxis = new Vector3(0, 0, 1);

  constructor() {
    this.group.name = "velib";
  }

  setStations(st: VelibStationInfo[]): void {
    for (const mesh of [this.pad, this.mech, this.ebike]) {
      if (!mesh) continue;
      this.group.remove(mesh);
      mesh.dispose();
      (mesh.material as MeshLambertMaterial).dispose();
    }
    this.stations = st;
    const n = Math.max(1, st.length);
    const mk = (color: string, name: string) => {
      const mesh = new InstancedMesh(
        this.box,
        new MeshLambertMaterial({ color }),
        n,
      );
      mesh.name = name;
      mesh.count = st.length;
      mesh.frustumCulled = false;
      mesh.receiveShadow = true;
      this.group.add(mesh);
      return mesh;
    };
    this.pad = mk("#d8d2c8", "velib-pads");
    this.mech = mk(VELIB.mech, "velib-mech");
    this.ebike = mk(VELIB.ebike, "velib-ebike");
    this.last = new Uint16Array(st.length * 3).fill(UNKNOWN - 1);
    this.lastScale = 0;
  }

  /** Fill per station [mech, ebike, docks]; only rewrites the instances that changed. */
  update(fill: Uint16Array, width: number): void {
    if (!this.pad || !this.mech || !this.ebike) return;
    const k = padScale(width);
    const all = k !== this.lastScale;
    this.lastScale = k;
    let dirty = false;
    // Pads lie on the sidewalk, parallel to the street (pose from the placement table).
    for (let i = 0; i < this.stations.length; i++) {
      const a = fill[3 * i]!;
      const b = fill[3 * i + 1]!;
      const c = fill[3 * i + 2]!;
      if (
        !all &&
        a === this.last[3 * i] &&
        b === this.last[3 * i + 1] &&
        c === this.last[3 * i + 2]
      )
        continue;
      this.last[3 * i] = a;
      this.last[3 * i + 1] = b;
      this.last[3 * i + 2] = c;
      dirty = true;
      const st = this.stations[i]!;
      const L = padLength(st.capacity) * k;
      const yaw = st.yaw;
      this.q.setFromAxisAngle(this.p.set(0, 1, 0), yaw);
      const dir = this.s.set(Math.cos(yaw), 0, -Math.sin(yaw)).clone();
      // The pad follows the slope along its long axis.
      const ground = heightAt(this.terrain, st.px, st.py);
      let slope = 0;
      if (this.terrain) {
        // World (east, north) of the long axis is (cos yaw, sin yaw).
        const hx = (dir.x * L) / 2;
        const hy = (-dir.z * L) / 2;
        slope =
          (heightAt(this.terrain, st.px + hx, st.py + hy) -
            heightAt(this.terrain, st.px - hx, st.py - hy)) /
          L;
        this.q.multiply(
          this.tilt.setFromAxisAngle(this.zAxis, Math.atan(slope)),
        );
      }
      // Pad.
      this.p.set(st.px, ground, -st.py);
      this.m.compose(this.p, this.q, this.s.set(L, 0.35 * k, 3 * k));
      this.pad.setMatrixAt(i, this.m);
      // Bars: share of the dock count, mech from one end, then ebike.
      const known = a !== UNKNOWN;
      const total = known ? Math.max(1, a + b + c, st.capacity) : 1;
      const lm = known ? (a / total) * L : 0;
      const le = known ? (b / total) * L : 0;
      const bar = (mesh: InstancedMesh, from: number, len: number) => {
        const mid = -L / 2 + from + len / 2;
        this.p.set(
          st.px + dir.x * mid,
          ground + slope * mid + 0.3 * k,
          -st.py + dir.z * mid,
        );
        this.m.compose(
          this.p,
          this.q,
          this.s.set(Math.max(len, 1e-3), len > 0 ? 1.2 * k : 0, 2.1 * k),
        );
        mesh.setMatrixAt(i, this.m);
      };
      bar(this.mech, 0, lm);
      bar(this.ebike, lm, le);
    }
    if (dirty) {
      this.pad.instanceMatrix.needsUpdate = true;
      this.mech.instanceMatrix.needsUpdate = true;
      this.ebike.instanceMatrix.needsUpdate = true;
    }
  }

  /** Last fill of station i, [mech, ebike, docks], null when unknown. */
  fillOf(i: number): [number, number, number] | null {
    const a = this.last[3 * i];
    if (a === undefined || a >= UNKNOWN - 1) return null;
    return [a, this.last[3 * i + 1]!, this.last[3 * i + 2]!];
  }

  /** Index of the station nearest a ground point within `radius` m, or -1. */
  nearest(x: number, y: number, radius: number): number {
    let best = -1;
    let bd = radius * radius;
    this.stations.forEach((s, k) => {
      const d = (s.px - x) ** 2 + (s.py - y) ** 2;
      if (d < bd) {
        bd = d;
        best = k;
      }
    });
    return best;
  }
}
