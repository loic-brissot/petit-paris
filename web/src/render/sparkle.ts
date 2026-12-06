// Night landmarks (docs/M2-PLAN.md C13): the Eiffel Tower sparkle and floodlit monuments.
//
// The sparkle is point sprites on the tower's four faces, flashing from a hash of (bulb, time
// step), with the time taken from the sim clock (core/eiffel.ts), so every browser shows the same
// flashes. The floodlights are the `landmarks` material's emissive tint (materials.ts, `uFlood`).

import {
  AdditiveBlending,
  BufferAttribute,
  BufferGeometry,
  Points,
  ShaderMaterial,
  Vector2,
} from "three";
import { eiffelLights, lightsOff } from "../core/eiffel";
import { localParts } from "../core/time";
import type { Landmark } from "../data/formats";
import { l93ToWorld } from "../geo";
import { mulberry32 } from "../rng";
import { shared } from "./materials";
import type { World } from "./world";

/** Where the tower stands when the build has no hero model for it (Lambert-93, base centre). */
const EIFFEL_L93 = [648236, 6862268] as const;
/** Base square rotated about this from the east axis (the Champ de Mars runs NW–SE). */
const EIFFEL_YAW = 0.75;
export const EIFFEL_ID = /eiffel/;
/** Bulbs drawn (the real tower has 20 000; at our scale more would be one blur). */
const BULBS = 2400;
/** Top of the sparkling structure, metres. */
const HEIGHT = 300;

/** Half-width (m) of the tower's square section at height `h` (metres): 62 m at the base, ~3 at the top. */
export const halfWidth = (h: number): number => 3 + 59.5 * Math.exp(-h / 70);

/** Bulb positions in the tower's local frame (x east, y up, z south), deterministic. */
export function bulbPositions(n = BULBS, seed = 1889): Float32Array {
  const r = mulberry32(seed);
  const out = new Float32Array(n * 3);
  for (let k = 0; k < n; k++) {
    // More bulbs low down, where the faces are wide: sample height by face area.
    const h = HEIGHT * (1 - Math.sqrt(r()));
    const w = halfWidth(h);
    const along = (2 * r() - 1) * w;
    const face = Math.floor(r() * 4);
    const [x, z] =
      face === 0
        ? [along, w]
        : face === 1
          ? [w, -along]
          : face === 2
            ? [-along, -w]
            : [-w, along];
    out.set([x, h, z], 3 * k);
  }
  return out;
}

/** World x / y of the tower when the build has no hero model for it. */
export const eiffelSpot = (): [number, number] => l93ToWorld(...EIFFEL_L93);

export class NightLandmarks {
  readonly points: Points;
  /** Draw the sparkle (the tower is in this build). Floodlights run regardless. */
  enabled = false;
  private uniforms = {
    uStep: { value: 0 },
    uOn: { value: 0 },
    uPxPerM: { value: 500 },
  };
  private tmp = new Vector2();

  constructor(private readonly world: World) {
    const g = new BufferGeometry();
    g.setAttribute("position", new BufferAttribute(bulbPositions(), 3));
    const id = new Float32Array(BULBS);
    for (let k = 0; k < BULBS; k++) id[k] = k;
    g.setAttribute("bulb", new BufferAttribute(id, 1));
    const mat = new ShaderMaterial({
      uniforms: this.uniforms,
      vertexShader: /* glsl */ `
        attribute float bulb;
        uniform float uStep, uOn, uPxPerM;
        varying float vLit;
        float hash(vec2 p) {
          vec3 p3 = fract(vec3(p.xyx) * 0.1031);
          p3 += dot(p3, p3.yzx + 33.33);
          return fract((p3.x + p3.y) * p3.z);
        }
        void main() {
          // Each bulb flashes in about one step out of eight, each step a tenth of a second.
          vLit = uOn * step(0.86, hash(vec2(bulb, uStep)));
          vec4 mv = modelViewMatrix * vec4(position, 1.0);
          gl_Position = projectionMatrix * mv;
          gl_PointSize = vLit > 0.0 ? clamp(5.0 * uPxPerM / -mv.z, 1.5, 7.0) : 0.0;
        }`,
      fragmentShader: /* glsl */ `
        varying float vLit;
        void main() {
          float r = length(gl_PointCoord - 0.5) * 2.0;
          float a = pow(max(0.0, 1.0 - r), 1.5) * vLit;
          gl_FragColor = vec4(vec3(0.92, 0.95, 1.0) * a * 1.6, 1.0);
        }`,
      transparent: true,
      depthWrite: false,
      blending: AdditiveBlending,
    });
    this.points = new Points(g, mat);
    this.points.name = "eiffel-sparkle";
    this.points.renderOrder = 3;
    this.points.frustumCulled = false;
    this.points.visible = false;
    this.place(null);
    world.scene.add(this.points);
  }

  /** Stand the sparkle on the Eiffel Tower's hero model if the build has one, else on its spot. */
  place(lm: Landmark | null): void {
    const [x, y] = lm ? [lm.x, lm.y] : l93ToWorld(...EIFFEL_L93);
    const p = this.points;
    p.position.set(x, lm?.z ?? 0, -y);
    p.rotation.set(0, lm ? lm.yaw : EIFFEL_YAW, 0);
    p.scale.setScalar(lm?.scale ?? 1);
    p.updateMatrixWorld();
  }

  /** Call every frame with the sim time (epoch seconds) and the night factor (0 day … 1 night). */
  update(t: number, night: number): void {
    const { sparkle } = eiffelLights(t);
    const on = sparkle !== null && this.enabled;
    this.points.visible = on;
    // Floodlights follow the night, and go off with the Tower at midnight (1:00 in summer).
    const p = localParts(t);
    const h = p.hour < 12 ? p.hour + 24 : p.hour;
    const month = p.hour < 12 ? localParts(t - 86400).month : p.month;
    shared.uFlood.value = h < lightsOff(month) ? night : 0;
    if (!on) return;
    this.uniforms.uOn.value = 1;
    this.uniforms.uStep.value = Math.floor(sparkle * 10);
    const r = this.world.renderer;
    this.uniforms.uPxPerM.value =
      (r.getDrawingBufferSize(this.tmp).y *
        this.world.rig.camera.projectionMatrix.elements[5]!) /
      2;
  }
}
