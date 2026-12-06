// Toy models for pedestrians and bikes: a detailed figure (≈ 180–300 triangles) and a 12-triangle
// stand-in. Limbs carry a pivot (`aLimb` = swing weight, pivot y, pivot z) so the vertex shader can
// walk / pedal them from a per-instance phase, with no skinning. Models face −z (heading 0).

import {
  BoxGeometry,
  BufferAttribute,
  type BufferGeometry,
  Color,
  CylinderGeometry,
  Quaternion,
  SphereGeometry,
  TorusGeometry,
  Vector3,
} from "three";
import { mergeGeometries } from "three/addons/utils/BufferGeometryUtils.js";

const SKIN = "#f0d3b8";
const TROUSERS = "#4b4f6b";
const RUBBER = "#3b3440";

/**
 * Paint a part: `tint` 1 = takes the variant colour, 0 = keeps `color`. `limb` = (swing weight,
 * pivot y, pivot z): weight 0 keeps the part rigid.
 */
export function part(
  g: BufferGeometry,
  color: string,
  tint: number,
  limb: [number, number, number] = [0, 0, 0],
): BufferGeometry {
  const src = g.index ? g.toNonIndexed() : g;
  src.deleteAttribute("uv");
  const n = src.getAttribute("position").count;
  const c = new Color(color);
  const col = new Float32Array(n * 3);
  const tin = new Float32Array(n).fill(tint);
  const lm = new Float32Array(n * 3);
  for (let k = 0; k < n; k++) {
    c.toArray(col, k * 3);
    lm.set(limb, k * 3);
  }
  src.setAttribute("color", new BufferAttribute(col, 3));
  src.setAttribute("aTint", new BufferAttribute(tin, 1));
  src.setAttribute("aLimb", new BufferAttribute(lm, 3));
  return src;
}

const UP = new Vector3(0, 0, 1);

/** A square bar from `a` to `b` (x, y, z). */
function bar(a: Vector3, b: Vector3, thick: number): BufferGeometry {
  const d = new Vector3().subVectors(b, a);
  const g = new BoxGeometry(thick, thick, d.length());
  g.applyQuaternion(new Quaternion().setFromUnitVectors(UP, d.normalize()));
  const mid = new Vector3().addVectors(a, b).multiplyScalar(0.5);
  return g.translate(mid.x, mid.y, mid.z);
}

/** A prism (r sides) from `a` to `b`, `ra` wide at `a`. */
function limb(
  a: Vector3,
  b: Vector3,
  ra: number,
  rb: number,
  sides: number,
): BufferGeometry {
  const d = new Vector3().subVectors(b, a);
  // CylinderGeometry runs along +y, top radius first.
  const g = new CylinderGeometry(ra, rb, d.length(), sides);
  g.applyQuaternion(
    new Quaternion().setFromUnitVectors(new Vector3(0, 1, 0), d.normalize()),
  );
  const mid = new Vector3().addVectors(a, b).multiplyScalar(0.5);
  return g.translate(mid.x, mid.y, mid.z);
}

const v = (x: number, y: number, z: number): Vector3 => new Vector3(x, y, z);

/** Pedestrian, ≈ 185 triangles: head, torso, two legs and two arms that swing. */
export function pedestrian(): BufferGeometry {
  const hipY = 0.82;
  const shoulderY = 1.4;
  const parts = [
    part(new SphereGeometry(0.14, 8, 5).translate(0, 1.58, 0), SKIN, 0),
    part(limb(v(0, hipY, 0), v(0, shoulderY, 0), 0.19, 0.16, 8), "#fff", 1),
  ];
  for (const s of [1, -1]) {
    parts.push(
      part(
        limb(v(s * 0.09, hipY, 0), v(s * 0.09, 0, 0), 0.075, 0.06, 6),
        TROUSERS,
        0,
        [s, hipY, 0],
      ),
      part(
        limb(v(s * 0.26, shoulderY, 0), v(s * 0.26, 0.82, 0), 0.055, 0.045, 5),
        "#fff",
        1,
        [-0.8 * s, shoulderY, 0],
      ),
    );
  }
  return mergeGeometries(parts);
}

/** Pedestrian stand-in: one 12-triangle tinted box. */
export function pedestrianLow(): BufferGeometry {
  return part(new BoxGeometry(0.45, 1.7, 0.3).translate(0, 0.85, 0), "#fff", 1);
}

/** Bike with rider, ≈ 300 triangles: two wheel rings, frame, handlebar, saddle, rider with pedalling legs. */
export function bicycle(): BufferGeometry {
  const parts: BufferGeometry[] = [];
  const hubY = 0.34;
  for (const z of [0.55, -0.55]) {
    // Ring in the y/z plane, 8 segments around, 3 across.
    parts.push(
      part(
        new TorusGeometry(0.33, 0.035, 3, 8)
          .rotateY(Math.PI / 2)
          .translate(0, hubY, z),
        RUBBER,
        0,
      ),
    );
  }
  const rear = v(0, hubY, 0.55);
  const front = v(0, hubY, -0.55);
  const bb = v(0, 0.32, 0.1);
  const seat = v(0, 0.98, 0.22);
  const head = v(0, 0.98, -0.4);
  for (const [a, b] of [
    [rear, bb],
    [bb, seat],
    [seat, head],
    [bb, head],
    [head, front],
  ] as const) {
    parts.push(part(bar(a, b, 0.05), "#fff", 1));
  }
  parts.push(
    part(new BoxGeometry(0.5, 0.04, 0.04).translate(0, 1.08, -0.4), RUBBER, 0),
    part(new BoxGeometry(0.1, 0.04, 0.22).translate(0, 1.03, 0.24), RUBBER, 0),
  );
  // Rider: torso leaning forward, head, arms to the bars, legs pivoting at the hip.
  const hip = v(0, 1.06, 0.22);
  const shoulder = v(0, 1.58, -0.02);
  parts.push(
    part(limb(hip, shoulder, 0.15, 0.17, 6), "#fff", 1),
    part(new SphereGeometry(0.12, 5, 3).translate(0, 1.76, -0.1), SKIN, 0),
  );
  for (const s of [1, -1]) {
    parts.push(
      part(
        limb(v(s * 0.18, 1.52, -0.02), v(s * 0.23, 1.08, -0.4), 0.045, 0.04, 4),
        "#fff",
        1,
      ),
      part(
        limb(v(s * 0.1, hip.y, hip.z), v(s * 0.1, 0.3, 0.12), 0.07, 0.055, 5),
        TROUSERS,
        0,
        [s, hip.y, hip.z],
      ),
    );
  }
  return mergeGeometries(parts);
}

/** Bike stand-in: one 12-triangle tinted box. */
export function bicycleLow(): BufferGeometry {
  return part(new BoxGeometry(0.35, 1.5, 1.6).translate(0, 0.75, 0), "#fff", 1);
}
