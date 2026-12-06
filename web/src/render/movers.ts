// Instanced rendering of every mover layer from the sim buffer. One draw call per layer.
//
// Instances carry a vec4 (x, y, z, heading) and a variant index; the vertex shader rotates and
// places the toy model, and looks the colour and size up in a small per-layer palette.

import {
  BufferAttribute,
  BufferGeometry,
  BoxGeometry,
  CapsuleGeometry,
  Color,
  DynamicDrawUsage,
  Group,
  InstancedBufferAttribute,
  InstancedBufferGeometry,
  Mesh,
  MeshLambertMaterial,
  type PerspectiveCamera,
  Vector2,
  Vector3,
  Vector4,
} from "three";
import { mergeGeometries } from "three/addons/utils/BufferGeometryUtils.js";
import { CAPS, countOf, LAYERS, type Layer, type Views } from "../sim/layout";
import { BIKE, CAR_COLORS, PED, TAXI, VAN, VELIB } from "./palette";

export const PALETTE_SIZE = 64;

/** A palette entry: colour, height scale, length scale, glow (0–1). */
export interface Variant {
  color: string;
  sy?: number;
  sz?: number;
  glow?: number;
}

/** Paint a part: `tint` 1 = takes the variant colour, 0 = keeps `color`. */
function part(g: BufferGeometry, color: string, tint: number): BufferGeometry {
  const n = g.getAttribute("position").count;
  const c = new Color(color);
  const col = new Float32Array(n * 3);
  for (let k = 0; k < n; k++) c.toArray(col, k * 3);
  g.setAttribute("color", new BufferAttribute(col, 3));
  g.setAttribute(
    "aTint",
    new BufferAttribute(new Float32Array(n).fill(tint), 1),
  );
  if (g.index) return g.toNonIndexed();
  return g;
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

function bikeGeometry(): BufferGeometry {
  const frame = new BoxGeometry(0.2, 0.7, 1.8).translate(0, 0.55, 0);
  const rider = new CapsuleGeometry(0.32, 0.6, 1, 4).translate(0, 1.45, 0.15);
  return mergeGeometries([
    part(frame, "#ffffff", 1),
    part(rider, "#4b4f6b", 0),
  ]);
}

function pedGeometry(): BufferGeometry {
  const g = part(
    new CapsuleGeometry(0.34, 1.0, 1, 5).translate(0, 0.85, 0),
    "#f0d3b8",
    1,
  );
  // The head (top cap) keeps the skin colour.
  const pos = g.getAttribute("position");
  const tint = g.getAttribute("aTint");
  for (let k = 0; k < pos.count; k++) if (pos.getY(k) > 1.45) tint.setX(k, 0);
  return g;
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
}

const clamp = (v: number, a: number, b: number): number =>
  Math.min(b, Math.max(a, v));

export const LAYER_SPECS: Record<Layer, LayerSpec> = {
  train: {
    geometry: trainGeometry,
    variants: [{ color: "#ffffff", sz: 90 }],
    scale: () => 1,
    glow: 0.55,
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
  },
  bike: {
    geometry: bikeGeometry,
    variants: [{ color: BIKE }],
    scale: (w) => clamp(w / 350, 1, 3.5),
  },
  velib: {
    geometry: bikeGeometry,
    // 0 mechanical, 1 e-bike.
    variants: [{ color: VELIB.mech }, { color: VELIB.ebike }],
    scale: (w) => clamp(w / 350, 1.2, 4),
  },
  ped: {
    geometry: pedGeometry,
    variants: PED.map((color) => ({ color })),
    scale: (w) => clamp(w / 150, 1.6, 2.6),
  },
};

class MoverLayer {
  readonly mesh: Mesh;
  readonly geometry = new InstancedBufferGeometry();
  readonly xf: InstancedBufferAttribute;
  readonly variant: InstancedBufferAttribute;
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
  };
  count = 0;

  constructor(
    readonly layer: Layer,
    readonly spec: LayerSpec,
  ) {
    const base = spec.geometry();
    for (const name of ["position", "normal", "color", "aTint"]) {
      this.geometry.setAttribute(name, base.getAttribute(name));
    }
    const cap = CAPS[layer];
    this.xf = new InstancedBufferAttribute(
      new Float32Array(cap * 4),
      4,
    ).setUsage(DynamicDrawUsage);
    this.variant = new InstancedBufferAttribute(
      new Float32Array(cap),
      1,
    ).setUsage(DynamicDrawUsage);
    this.geometry.setAttribute("aXf", this.xf);
    this.geometry.setAttribute("aVar", this.variant);
    this.geometry.instanceCount = 0;
    this.ids = new Uint32Array(cap);
    this.setVariants(spec.variants);
    this.uniforms.uGlow.value = spec.glow ?? 0;
    const m = new MeshLambertMaterial({ vertexColors: true });
    m.name = `movers-${layer}`;
    m.onBeforeCompile = (s) => {
      Object.assign(s.uniforms, this.uniforms);
      s.vertexShader = s.vertexShader
        .replace(
          "#include <common>",
          `#include <common>
          attribute vec4 aXf;
          attribute float aVar;
          attribute float aTint;
          uniform vec4 uPal[${PALETTE_SIZE}];
          uniform vec2 uShape[${PALETTE_SIZE}];
          uniform float uScale;
          varying vec3 vTint;
          varying float vGlow;
          vec3 yaw(vec3 p, float a) {
            float c = cos(a), s = sin(a);
            return vec3(p.x * c + p.z * s, p.y, -p.x * s + p.z * c);
          }`,
        )
        .replace(
          "#include <beginnormal_vertex>",
          `vec3 objectNormal = yaw(normal, aXf.w);`,
        )
        .replace(
          "#include <begin_vertex>",
          `int vi = int(aVar + 0.5);
          vec4 pal = uPal[vi];
          vec2 shape = uShape[vi];
          vec3 p = position * vec3(1.0, shape.x, shape.y);
          vec3 transformed = yaw(p * uScale, aXf.w) + aXf.xyz;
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
    m.customProgramCacheKey = () => `pp-movers-${PALETTE_SIZE}`;
    this.mesh = new Mesh(this.geometry, m);
    this.mesh.name = `movers:${layer}`;
    this.mesh.frustumCulled = false;
    this.mesh.matrixAutoUpdate = false;
  }

  setVariants(vs: Variant[]): void {
    const glow = this.spec.glow ?? 0;
    vs.slice(0, PALETTE_SIZE).forEach((v, k) => {
      const c = new Color(v.color);
      this.uniforms.uPal.value[k]!.set(c.r, c.g, c.b, v.glow ?? glow);
      this.uniforms.uShape.value[k]!.set(v.sy ?? 1, v.sz ?? 1);
    });
  }

  copy(v: Views): void {
    const n = countOf(v, this.layer);
    const src = v.layers[this.layer];
    (this.xf.array as Float32Array).set(src.xf.subarray(0, n * 4));
    const vr = this.variant.array as Float32Array;
    for (let k = 0; k < n; k++) vr[k] = src.variant[k]!;
    this.ids.set(src.id.subarray(0, n));
    this.xf.clearUpdateRanges();
    this.xf.addUpdateRange(0, n * 4);
    this.xf.needsUpdate = true;
    this.variant.clearUpdateRanges();
    this.variant.addUpdateRange(0, n);
    this.variant.needsUpdate = true;
    this.geometry.instanceCount = n;
    this.count = n;
  }

  /** Position of instance `k` (three.js space). */
  position(k: number, out: Vector3): Vector3 {
    const a = this.xf.array as Float32Array;
    return out.set(a[4 * k]!, a[4 * k + 1]!, a[4 * k + 2]!);
  }

  indexOf(id: number): number {
    for (let k = 0; k < this.count; k++) if (this.ids[k] === id) return k;
    return -1;
  }
}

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
  private tmp = new Vector3();

  constructor() {
    this.group.name = "movers";
    for (const l of LAYERS) {
      this.layers[l] = new MoverLayer(l, LAYER_SPECS[l]);
      this.group.add(this.layers[l].mesh);
    }
  }

  copy(v: Views): void {
    for (const l of LAYERS) this.layers[l].copy(v);
  }

  setWidth(width: number): void {
    for (const l of LAYERS)
      this.layers[l].uniforms.uScale.value = LAYER_SPECS[l].scale(width);
  }

  setVariants(layer: Layer, vs: Variant[]): void {
    this.layers[layer].setVariants(vs);
  }

  counts(): Record<Layer, number> {
    const out = {} as Record<Layer, number>;
    for (const l of LAYERS) out[l] = this.layers[l].count;
    return out;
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
