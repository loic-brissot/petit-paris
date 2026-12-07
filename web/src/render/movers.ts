// Instanced rendering of every mover layer from the sim buffer. One draw call per layer.
//
// Instances carry a vec4 (x, y, z, heading) and a variant index; the vertex shader rotates and
// places the toy model, and looks the colour and size up in a small per-layer palette.

import {
  BufferAttribute,
  BufferGeometry,
  CapsuleGeometry,
  Color,
  DynamicDrawUsage,
  Group,
  InstancedBufferAttribute,
  InstancedBufferGeometry,
  Mesh,
  MeshLambertMaterial,
  type PerspectiveCamera,
  Points,
  ShaderMaterial,
  Vector2,
  Vector3,
  Vector4,
} from "three";
import { mergeGeometries } from "three/addons/utils/BufferGeometryUtils.js";
import { heightAt, type Terrain } from "../data/formats/terrain";
import { CAPS, countOf, LAYERS, type Layer, type Views } from "../sim/layout";
import {
  bicycle,
  bicycleLow,
  part,
  pedestrian,
  pedestrianLow,
} from "./figures";
import { shared } from "./materials";
import { BIKE, CAR_COLORS, PED, TAXI, VAN, VELIB } from "./palette";

export const PALETTE_SIZE = 64;

/** A palette entry: colour, height scale, length scale, glow (0–1). */
export interface Variant {
  color: string;
  sy?: number;
  sz?: number;
  glow?: number;
}

/**
 * Low-poly toy block (20 triangles): a box of `w × h × l` whose top long edges are chamfered by
 * `c`, base at y = 0, long along z.
 */
function chamferBox(
  w: number,
  h: number,
  l: number,
  c: number,
): BufferGeometry {
  const x = w / 2;
  const prof: [number, number][] = [
    [-x, 0],
    [x, 0],
    [x, h - c],
    [x - c, h],
    [-x + c, h],
    [-x, h - c],
  ];
  const pos: number[] = [];
  const z0 = -l / 2;
  const z1 = l / 2;
  for (let k = 0; k < prof.length; k++) {
    const a = prof[k]!;
    const b = prof[(k + 1) % prof.length]!;
    pos.push(
      a[0],
      a[1],
      z1,
      b[0],
      b[1],
      z0,
      b[0],
      b[1],
      z1,
      a[0],
      a[1],
      z1,
      a[0],
      a[1],
      z0,
      b[0],
      b[1],
      z0,
    );
  }
  for (const [z, flip] of [
    [z1, false],
    [z0, true],
  ] as const) {
    for (let k = 1; k + 1 < prof.length; k++) {
      const t = [prof[0]!, prof[k]!, prof[k + 1]!];
      if (flip) t.reverse();
      for (const p of t) pos.push(p[0], p[1], z);
    }
  }
  const g = new BufferGeometry();
  g.setAttribute("position", new BufferAttribute(new Float32Array(pos), 3));
  g.computeVertexNormals();
  return g;
}

function carGeometry(): BufferGeometry {
  const body = chamferBox(1.9, 1.05, 4.3, 0.3).translate(0, 0.25, 0);
  const cabin = chamferBox(1.6, 0.75, 2.2, 0.3).translate(0, 1.3, 0.25);
  return mergeGeometries([part(body, "#ffffff", 1), part(cabin, "#5b6b80", 0)]);
}

function trainGeometry(): BufferGeometry {
  // Unit length along z (scaled per variant), 5 m wide: chunkier than the 3 m tunnel tube.
  const g = new CapsuleGeometry(2.5, 1, 2, 8)
    .rotateX(Math.PI / 2)
    .scale(1, 1, 1 / 4.2)
    .translate(0, 1.6, 0);
  return part(g, "#ffffff", 1);
}

interface LayerSpec {
  geometry: () => BufferGeometry;
  variants: Variant[];
  /** Model scale as a function of the view width, so movers stay readable when zoomed out. */
  scale: (width: number) => number;
  glow?: number;
  /** Pitched along the slope of the ground (vehicles and bikes; figures on foot stand upright). */
  pitch?: boolean;
  /** Levels of detail: `geometry` near the camera, `low` further out, a point sprite beyond. */
  lod?: { low: () => BufferGeometry; walk: { rate: number; amp: number } };
}

const clamp = (v: number, a: number, b: number): number =>
  Math.min(b, Math.max(a, v));

export const LAYER_SPECS: Record<Layer, LayerSpec> = {
  train: {
    geometry: trainGeometry,
    variants: [{ color: "#ffffff", sz: 90 }],
    scale: () => 1,
    glow: 0.55,
    pitch: true,
  },
  car: {
    geometry: carGeometry,
    // 0–7 colours, 8 taxi, 9 van.
    variants: [
      ...CAR_COLORS.map((color) => ({ color })),
      { color: TAXI },
      { color: VAN, sy: 1.45, sz: 1.2 },
    ],
    scale: (w) => clamp(w / 450, 1, 3.2),
    pitch: true,
  },
  bike: {
    geometry: bicycle,
    variants: [{ color: BIKE }],
    scale: (w) => clamp(w / 350, 1, 3.5),
    pitch: true,
    lod: { low: bicycleLow, walk: { rate: 1.4, amp: 0.5 } },
  },
  velib: {
    geometry: bicycle,
    // 0 mechanical, 1 e-bike.
    variants: [{ color: VELIB.mech }, { color: VELIB.ebike }],
    scale: (w) => clamp(w / 350, 1.2, 4),
    pitch: true,
    lod: { low: bicycleLow, walk: { rate: 1.4, amp: 0.5 } },
  },
  ped: {
    geometry: pedestrian,
    variants: PED.map((color) => ({ color })),
    scale: (w) => clamp(w / 150, 1.6, 2.6),
    lod: { low: pedestrianLow, walk: { rate: 1.9, amp: 0.65 } },
  },
};

/** Detail levels of the figure layers (docs/M1.1-PLAN.md §1.4). */
export const LOD = {
  /** Full-mesh radius around the view target (m), before the governor shrinks it. */
  near: 250,
  /** Most full-mesh instances drawn at once (all figure layers together). */
  nearCap: 1200,
  /** Most low-mesh instances per layer; the rest are point sprites. */
  lowCap: 4000,
  /** Low mesh out to this fraction of the tile near-LOD distance. */
  lowShare: 0.6,
} as const;

/**
 * Squared distance under which at most `cap` of the `n` squared distances fall, up to `max2`.
 * A 64-bucket histogram, so the nearest instances win when the near ring is crowded.
 */
export function nearCut(
  d2: Float32Array,
  n: number,
  max2: number,
  cap: number,
): number {
  const B = 64;
  const hist = new Uint32Array(B);
  for (let k = 0; k < n; k++) {
    const d = d2[k]!;
    if (d <= max2) hist[Math.min(B - 1, Math.floor((d / max2) * B))]!++;
  }
  let acc = 0;
  for (let b = 0; b < B; b++) {
    if (acc + hist[b]! > cap) return (b / B) * max2;
    acc += hist[b]!;
  }
  return max2;
}

/** Half the baseline (m) over which the slope under a vehicle is measured. */
const PITCH_HALF = 2;

/**
 * Pitch (radians, positive = nose up) of a vehicle at three.js `(x, z)` facing `heading` on the
 * terrain: the slope of the ground along its heading. 0 on a flat world.
 */
export function pitchAt(
  terrain: Terrain | null,
  x: number,
  z: number,
  heading: number,
): number {
  if (!terrain) return 0;
  // Heading 0 faces north (three.js -z), CCW from above: east / north components of the facing.
  const ex = -Math.sin(heading) * PITCH_HALF;
  const ny = Math.cos(heading) * PITCH_HALF;
  const rise =
    heightAt(terrain, x + ex, -z + ny) - heightAt(terrain, x - ex, -z - ny);
  return Math.atan2(rise, 2 * PITCH_HALF);
}

/** One draw call: instanced meshes, or a point cloud for the far level. */
class InstanceSet {
  readonly geometry = new InstancedBufferGeometry();
  readonly xf: InstancedBufferAttribute;
  readonly variant: InstancedBufferAttribute;
  readonly phase: InstancedBufferAttribute;
  readonly pitch: InstancedBufferAttribute;
  readonly mesh: Mesh;
  count = 0;
  /** The ground to pitch on (null: upright). */
  terrain: Terrain | null = null;

  constructor(
    base: BufferGeometry,
    cap: number,
    material: MeshLambertMaterial,
  ) {
    for (const name of ["position", "normal", "color", "aTint", "aLimb"]) {
      this.geometry.setAttribute(name, base.getAttribute(name));
    }
    this.xf = new InstancedBufferAttribute(
      new Float32Array(cap * 4),
      4,
    ).setUsage(DynamicDrawUsage);
    this.variant = new InstancedBufferAttribute(
      new Float32Array(cap),
      1,
    ).setUsage(DynamicDrawUsage);
    this.phase = new InstancedBufferAttribute(
      new Float32Array(cap),
      1,
    ).setUsage(DynamicDrawUsage);
    this.pitch = new InstancedBufferAttribute(
      new Float32Array(cap),
      1,
    ).setUsage(DynamicDrawUsage);
    this.geometry.setAttribute("aPitch", this.pitch);
    this.geometry.setAttribute("aXf", this.xf);
    this.geometry.setAttribute("aVar", this.variant);
    this.geometry.setAttribute("aPh", this.phase);
    this.geometry.instanceCount = 0;
    this.mesh = new Mesh(this.geometry, material);
    this.mesh.frustumCulled = false;
    this.mesh.matrixAutoUpdate = false;
  }

  /** Append instance `k` of the layer's source arrays. */
  push(
    xf: Float32Array,
    variant: Float32Array,
    ids: Uint32Array,
    k: number,
  ): void {
    const i = this.count++;
    const a = this.xf.array as Float32Array;
    a[4 * i] = xf[4 * k]!;
    a[4 * i + 1] = xf[4 * k + 1]!;
    a[4 * i + 2] = xf[4 * k + 2]!;
    a[4 * i + 3] = xf[4 * k + 3]!;
    (this.variant.array as Float32Array)[i] = variant[k]!;
    // Golden-ratio hash of the stable id: each figure walks out of step.
    (this.phase.array as Float32Array)[i] =
      (Math.imul(ids[k]!, 2654435761) >>> 0) / 4294967296;
    (this.pitch.array as Float32Array)[i] = this.terrain
      ? pitchAt(this.terrain, a[4 * i]!, a[4 * i + 2]!, a[4 * i + 3]!)
      : 0;
  }

  flush(): void {
    for (const attr of [this.xf, this.variant, this.phase, this.pitch]) {
      attr.clearUpdateRanges();
      attr.addUpdateRange(0, this.count * attr.itemSize);
      attr.needsUpdate = true;
    }
    this.geometry.instanceCount = this.count;
  }
}

const FAR_SIZE = 1.8; // metres, before the layer scale

class MoverLayer {
  readonly mesh: Mesh;
  /** Low-detail stand-ins and far dots (figure layers only). */
  readonly low: InstanceSet | null;
  readonly far: Points | null;
  readonly material: MeshLambertMaterial;
  readonly near: InstanceSet;
  /** Every instance the sim sent, for picking and following, whatever level it is drawn at. */
  readonly xf: Float32Array;
  readonly variant: Float32Array;
  readonly ids: Uint32Array;
  readonly uniforms = {
    uPal: {
      value: Array.from(
        { length: PALETTE_SIZE },
        () => new Vector4(1, 1, 1, 1),
      ),
    },
    uShape: {
      value: Array.from({ length: PALETTE_SIZE }, () => new Vector2(1, 1)),
    },
    uScale: { value: 1 },
    uGlow: { value: 0 },
    uRate: { value: 0 },
    uAmp: { value: 0 },
    uTime: shared.uTime,
  };
  private d2: Float32Array;
  private farPos: BufferAttribute | null = null;
  private farVar: BufferAttribute | null = null;
  private readonly farUniforms = {
    uPal: this.uniforms.uPal,
    uScale: this.uniforms.uScale,
    uPxPerM: { value: 500 },
  };
  count = 0;
  /** Drawn at each level at the last copy: [near, low, far]. */
  levels: [number, number, number] = [0, 0, 0];

  constructor(
    readonly layer: Layer,
    readonly spec: LayerSpec,
  ) {
    const cap = CAPS[layer];
    this.xf = new Float32Array(cap * 4);
    this.variant = new Float32Array(cap);
    this.ids = new Uint32Array(cap);
    this.d2 = new Float32Array(cap);
    this.setVariants(spec.variants);
    this.uniforms.uGlow.value = spec.glow ?? 0;
    const walk = spec.lod?.walk;
    this.uniforms.uRate.value = walk?.rate ?? 0;
    this.uniforms.uAmp.value = walk?.amp ?? 0;
    this.material = this.createMaterial(Boolean(spec.lod));
    this.near = new InstanceSet(
      spec.geometry(),
      spec.lod ? LOD.nearCap : cap,
      this.material,
    );
    this.mesh = this.near.mesh;
    this.mesh.name = `movers:${layer}`;
    if (spec.lod) {
      this.low = new InstanceSet(
        spec.lod.low(),
        Math.min(cap, LOD.lowCap),
        this.material,
      );
      this.low.mesh.name = `movers:${layer}:low`;
      const g = new BufferGeometry();
      this.farPos = new BufferAttribute(new Float32Array(cap * 3), 3).setUsage(
        DynamicDrawUsage,
      );
      this.farVar = new BufferAttribute(new Float32Array(cap), 1).setUsage(
        DynamicDrawUsage,
      );
      g.setAttribute("position", this.farPos);
      g.setAttribute("aVar", this.farVar);
      g.setDrawRange(0, 0);
      this.far = new Points(g, this.createDotMaterial());
      this.far.name = `movers:${layer}:far`;
      this.far.frustumCulled = false;
      this.far.onBeforeRender = (r, _s, camera) => {
        this.farUniforms.uPxPerM.value =
          (r.getDrawingBufferSize(tmp2).y *
            camera.projectionMatrix.elements[5]!) /
          2;
      };
    } else {
      this.low = null;
      this.far = null;
    }
  }

  /** Every mesh of the layer, finest first. */
  objects(): (Mesh | Points)[] {
    return [
      this.near.mesh,
      ...(this.low ? [this.low.mesh] : []),
      ...(this.far ? [this.far] : []),
    ];
  }

  private createMaterial(animated: boolean): MeshLambertMaterial {
    const m = new MeshLambertMaterial({ vertexColors: true });
    m.name = `movers-${this.layer}`;
    m.onBeforeCompile = (s) => {
      Object.assign(s.uniforms, this.uniforms);
      s.vertexShader = s.vertexShader
        .replace(
          "#include <common>",
          `#include <common>
          attribute vec4 aXf;
          attribute float aVar;
          attribute float aPh;
          attribute float aPitch;
          attribute float aTint;
          attribute vec3 aLimb;
          uniform vec4 uPal[${PALETTE_SIZE}];
          uniform vec2 uShape[${PALETTE_SIZE}];
          uniform float uScale, uTime, uRate, uAmp;
          varying vec3 vTint;
          varying float vGlow;
          vec3 yaw(vec3 p, float a) {
            float c = cos(a), s = sin(a);
            return vec3(p.x * c + p.z * s, p.y, -p.x * s + p.z * c);
          }
          // Nose up by a (the model is long along z, its front at -z).
          vec3 tilt(vec3 p, float a) {
            float c = cos(a), s = sin(a);
            return vec3(p.x, p.y * c - p.z * s, p.y * s + p.z * c);
          }
          // Swing a limb about the side axis through its pivot (weight 0 = rigid).
          vec3 swing(vec3 p, vec3 limb, float ang) {
            float a = ang * limb.x;
            float c = cos(a), s = sin(a);
            vec2 q = p.yz - limb.yz;
            return vec3(p.x, limb.y + q.x * c - q.y * s, limb.z + q.x * s + q.y * c);
          }`,
        )
        .replace(
          "#include <beginnormal_vertex>",
          `${animated ? "float ang = sin((uTime * uRate + aPh) * 6.2831853) * uAmp;" : ""}
          vec3 objectNormal = yaw(tilt(${animated ? "swing(normal, vec3(aLimb.x, 0.0, 0.0), ang)" : "normal"}, aPitch), aXf.w);`,
        )
        .replace(
          "#include <begin_vertex>",
          `int vi = int(aVar + 0.5);
          vec4 pal = uPal[vi];
          vec2 shape = uShape[vi];
          vec3 p0 = ${animated ? "swing(position, aLimb, ang)" : "position"};
          vec3 p = p0 * vec3(1.0, shape.x, shape.y);
          vec3 transformed = yaw(tilt(p * uScale, aPitch), aXf.w) + aXf.xyz;
          vTint = mix(color, pal.rgb, aTint);
          vGlow = pal.w;`,
        );
      s.fragmentShader = s.fragmentShader
        .replace(
          "#include <common>",
          `#include <common>
          varying vec3 vTint;
          varying float vGlow;`,
        )
        .replace("#include <color_fragment>", "diffuseColor.rgb *= vTint;")
        .replace(
          "#include <emissivemap_fragment>",
          "#include <emissivemap_fragment>\ntotalEmissiveRadiance += vTint * vGlow;",
        );
    };
    m.customProgramCacheKey = () =>
      `pp-movers-${PALETTE_SIZE}-${animated ? "walk" : "rigid"}`;
    return m;
  }

  /** Far level: one flat dot per instance, sized in metres so it fades into the crowd. */
  private createDotMaterial(): ShaderMaterial {
    return new ShaderMaterial({
      uniforms: this.farUniforms,
      vertexShader: /* glsl */ `
        attribute float aVar;
        uniform vec4 uPal[${PALETTE_SIZE}];
        uniform float uScale, uPxPerM;
        varying vec3 vColor;
        void main() {
          vec4 mv = modelViewMatrix * vec4(position, 1.0);
          gl_Position = projectionMatrix * mv;
          gl_PointSize = clamp(${FAR_SIZE.toFixed(1)} * uScale * uPxPerM / -mv.z, 1.5, 7.0);
          vColor = uPal[int(aVar + 0.5)].rgb;
        }`,
      fragmentShader: /* glsl */ `
        varying vec3 vColor;
        void main() { gl_FragColor = vec4(pow(vColor, vec3(0.4545)), 1.0); }`,
    });
  }

  setVariants(vs: Variant[]): void {
    const glow = this.spec.glow ?? 0;
    vs.slice(0, PALETTE_SIZE).forEach((v, k) => {
      const c = new Color(v.color);
      this.uniforms.uPal.value[k]!.set(c.r, c.g, c.b, v.glow ?? glow);
      this.uniforms.uShape.value[k]!.set(v.sy ?? 1, v.sz ?? 1);
    });
  }

  /**
   * Copy a sim frame. Figure layers are split by distance to the focus (x, z): the nearest within
   * `nearR` get the full mesh (at most `nearCap` of them), the rest out to `lowR` a 12-triangle
   * stand-in, and everything beyond a dot.
   */
  copy(
    v: Views,
    focus: Vector3,
    nearR: number,
    lowR: number,
    nearCap: number,
  ): void {
    const n = countOf(v, this.layer);
    const src = v.layers[this.layer];
    this.xf.set(src.xf.subarray(0, n * 4));
    for (let k = 0; k < n; k++) this.variant[k] = src.variant[k]!;
    this.ids.set(src.id.subarray(0, n));
    this.count = n;
    if (!this.low || !this.far || !this.farPos || !this.farVar) {
      this.near.count = 0;
      for (let k = 0; k < n; k++)
        this.near.push(this.xf, this.variant, this.ids, k);
      this.near.flush();
      this.levels = [n, 0, 0];
      return;
    }
    for (let k = 0; k < n; k++) {
      const dx = this.xf[4 * k]! - focus.x;
      const dz = this.xf[4 * k + 2]! - focus.z;
      this.d2[k] = dx * dx + dz * dz;
    }
    const cut = nearCut(this.d2, n, nearR * nearR, nearCap);
    const lowMax = lowR * lowR;
    this.near.count = 0;
    this.low.count = 0;
    let nf = 0;
    const fp = this.farPos.array as Float32Array;
    const fv = this.farVar.array as Float32Array;
    for (let k = 0; k < n; k++) {
      const d = this.d2[k]!;
      if (d <= cut && this.near.count < LOD.nearCap) {
        this.near.push(this.xf, this.variant, this.ids, k);
      } else if (d <= lowMax && this.low.count < LOD.lowCap) {
        this.low.push(this.xf, this.variant, this.ids, k);
      } else {
        fp[3 * nf] = this.xf[4 * k]!;
        fp[3 * nf + 1] = this.xf[4 * k + 1]! + 1;
        fp[3 * nf + 2] = this.xf[4 * k + 2]!;
        fv[nf] = this.variant[k]!;
        nf++;
      }
    }
    this.near.flush();
    this.low.flush();
    this.farPos.clearUpdateRanges();
    this.farPos.addUpdateRange(0, nf * 3);
    this.farPos.needsUpdate = true;
    this.farVar.clearUpdateRanges();
    this.farVar.addUpdateRange(0, nf);
    this.farVar.needsUpdate = true;
    this.far.geometry.setDrawRange(0, nf);
    this.levels = [this.near.count, this.low.count, nf];
  }

  /** Position of instance `k` (three.js space). */
  position(k: number, out: Vector3): Vector3 {
    return out.set(this.xf[4 * k]!, this.xf[4 * k + 1]!, this.xf[4 * k + 2]!);
  }

  indexOf(id: number): number {
    for (let k = 0; k < this.count; k++) if (this.ids[k] === id) return k;
    return -1;
  }
}

const tmp2 = new Vector2();

export interface Pick {
  layer: Layer;
  id: number;
  index: number;
}

export class Movers {
  readonly group = new Group();
  readonly layers = {} as Record<Layer, MoverLayer>;
  /** Layers that can be inspected / followed (pedestrians cannot). */
  pickable: Layer[] = ["train", "car", "bike", "velib"];
  /** View target (x, z) the detail levels are measured from. */
  readonly focus = new Vector3();
  /** Tile near-LOD distance (m) and its tier setting: the governor's pressure on mover detail. */
  private lodNear = 1400;
  private lodTier = 1400;
  private tmp = new Vector3();

  constructor() {
    this.group.name = "movers";
    for (const l of LAYERS) {
      this.layers[l] = new MoverLayer(l, LAYER_SPECS[l]);
      this.group.add(...this.layers[l].objects());
    }
  }

  /**
   * Where the camera looks and how much detail the budget allows: `lodNear` is the governor's
   * current tile distance, `tier` its ceiling. The full-mesh radius and the low-mesh radius shrink
   * with it.
   */
  setFocus(target: Vector3, lodNear: number, tier: number): void {
    this.focus.copy(target);
    this.lodNear = lodNear;
    this.lodTier = tier;
  }

  /** The ground the movers stand on: vehicles and bikes pitch along its slope (null: flat). */
  set terrain(t: Terrain | null) {
    for (const l of LAYERS) {
      const L = this.layers[l];
      if (!L.spec.pitch) continue;
      L.near.terrain = t;
      if (L.low) L.low.terrain = t;
    }
  }

  /** Full-mesh radius now (m). */
  get nearRadius(): number {
    return LOD.near * Math.min(1, this.lodNear / this.lodTier);
  }

  copy(v: Views): void {
    const nearR = this.nearRadius;
    const lowR = Math.max(nearR * 2, this.lodNear * LOD.lowShare);
    // The full-mesh cap is shared by the figure layers, in proportion to what each sent.
    const figures = LAYERS.filter((l) => LAYER_SPECS[l].lod);
    const total = figures.reduce((a, l) => a + countOf(v, l), 0) || 1;
    for (const l of LAYERS) {
      const share = LAYER_SPECS[l].lod
        ? Math.ceil((LOD.nearCap * countOf(v, l)) / total)
        : 0;
      this.layers[l].copy(v, this.focus, nearR, lowR, share);
    }
  }

  setWidth(width: number): void {
    for (const l of LAYERS) {
      this.layers[l].uniforms.uScale.value = LAYER_SPECS[l].scale(width);
    }
  }

  setVariants(layer: Layer, vs: Variant[]): void {
    this.layers[layer].setVariants(vs);
  }

  counts(): Record<Layer, number> {
    const out = {} as Record<Layer, number>;
    for (const l of LAYERS) out[l] = this.layers[l].count;
    return out;
  }

  /** Instances drawn per level as "near/low/far", for the perf overlay. */
  levelCounts(): string {
    return LAYERS.filter((l) => LAYER_SPECS[l].lod)
      .map((l) => `${l} ${this.layers[l].levels.join("/")}`)
      .join(" ");
  }

  /** World position (three.js) of a mover by id, or null if it is not on screen data anymore. */
  find(layer: Layer, id: number, out = new Vector3()): Vector3 | null {
    const L = this.layers[layer];
    const k = L.indexOf(id);
    return k < 0 ? null : L.position(k, out);
  }

  /** Nearest pickable mover to a screen point (CSS px), within `radius` px. */
  pick(
    x: number,
    y: number,
    w: number,
    h: number,
    camera: PerspectiveCamera,
    radius = 28,
  ): Pick | null {
    let best: Pick | null = null;
    let bestD = radius * radius;
    for (const l of this.pickable) {
      const L = this.layers[l];
      if (!L.mesh.visible) continue;
      for (let k = 0; k < L.count; k++) {
        const p = L.position(k, this.tmp).project(camera);
        if (p.z > 1 || p.z < -1) continue;
        const sx = ((p.x + 1) / 2) * w;
        const sy = ((1 - p.y) / 2) * h;
        const d = (sx - x) ** 2 + (sy - y) ** 2;
        if (d < bestD) {
          bestD = d;
          best = { layer: l, id: L.ids[k]!, index: k };
        }
      }
    }
    return best;
  }
}
