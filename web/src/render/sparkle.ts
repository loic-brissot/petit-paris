// Night landmarks (docs/M2-PLAN.md C13): the Eiffel Tower sparkle and floodlit monuments.
//
// The sparkle is point sprites on the tower's four faces, flashing from a hash of (bulb, time
// step), with the time taken from the sim clock (core/eiffel.ts), so every browser shows the same
// flashes. The floodlights are the `landmarks` material's emissive tint (materials.ts, `uFlood`).

import {
  AdditiveBlending,
  BufferAttribute,
  BufferGeometry,
  Color,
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

/**
 * Where the tower stands when the build has no hero model for it (Lambert-93, centre of the base
 * square). Measured on the baked model (OSM building parts, tile 1296_13724): centre at world
 * (-3763, 256.5).
 */
const EIFFEL_L93 = [648237, 6862256.5] as const;
/** The baked tower's square is aligned with the world axes. */
const EIFFEL_YAW = 0;
export const EIFFEL_ID = /eiffel/;
/** Bulbs drawn (the real tower has 20 000; at our scale more would be one blur). */
const BULBS = 2400;
/** Top of the sparkling structure, metres. */
const HEIGHT = 300;
/** Bulbs sit this far outside the model's surface, so the depth test never hides them (m). */
const STANDOFF = 1.5;
/** Strobe colour: a crisp blue-white, far from the amber street lights (palette.ts `NIGHT`). */
export const SPARKLE_COLOR: readonly [number, number, number] = [0.55, 0.78, 1];

/**
 * Silhouette of the baked tower, [height, half-width] in metres, measured on the model: the legs
 * start at ±62 m, the first platform is at 50-70 m (±50), the second at 110-120 m (±26), then the
 * shaft narrows to the top gallery (±12 at 270 m) and the tip.
 */
const PROFILE: readonly (readonly [number, number])[] = [
  [0, 62],
  [20, 54],
  [57, 50],
  [100, 22],
  [116, 26],
  [270, 12],
  [300, 1.5],
];
/** Platform decks, [height, half-width]: bulbs also run along their edges. */
const DECKS: readonly (readonly [number, number])[] = [
  [57, 50],
  [116, 26],
  [276, 12],
];

/** Half-width (m) of the tower's square section at height `h` (metres), from the model. */
export function halfWidth(h: number): number {
  const hh = Math.min(Math.max(h, 0), HEIGHT);
  for (let i = 1; i < PROFILE.length; i++) {
    const [h1, w1] = PROFILE[i]!;
    if (hh <= h1) {
      const [h0, w0] = PROFILE[i - 1]!;
      return w0 + ((w1 - w0) * (hh - h0)) / (h1 - h0);
    }
  }
  return PROFILE[PROFILE.length - 1]![1];
}

/** Bulb positions in the tower's local frame (x east, y up, z south), deterministic. */
export function bulbPositions(n = BULBS, seed = 1889): Float32Array {
  const r = mulberry32(seed);
  const out = new Float32Array(n * 3);
  const nDeck = Math.floor(n * 0.1);
  for (let k = 0; k < n; k++) {
    let h: number;
    let w: number;
    let along: number;
    if (k < nDeck) {
      // Platform edges: bulbs along each deck.
      const [dh, dw] = DECKS[k % DECKS.length]!;
      h = dh + (r() - 0.5) * 3;
      w = dw + STANDOFF;
      along = (2 * r() - 1) * w;
    } else {
      // Even in height (stratified), not in area, so the whole tower sparkles, not just its foot.
      h = (HEIGHT * (k - nDeck + r())) / (n - nDeck);
      w = halfWidth(h) + STANDOFF;
      along = (2 * r() - 1) * w;
      // Below the second platform the faces are four legs with arches between them.
      if (h < 116) along = Math.sign(along || 1) * (w - r() * 0.32 * w);
    }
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
    uColor: { value: new Color(...SPARKLE_COLOR) },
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
          gl_PointSize = vLit > 0.0 ? clamp(9.0 * uPxPerM / -mv.z, 3.0, 10.0) : 0.0;
        }`,
      fragmentShader: /* glsl */ `
        varying float vLit;
        uniform vec3 uColor;
        void main() {
          float r = length(gl_PointCoord - 0.5) * 2.0;
          float a = pow(max(0.0, 1.0 - r), 1.5) * vLit;
          gl_FragColor = vec4(uColor * a * 2.6, 1.0);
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
