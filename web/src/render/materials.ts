// Shared tile materials (docs/formats.md §3: the client replaces each GLB material by group name).
//
// Colours come from COLOR_0 (linear palette × baked AO). Its alpha is a per-building seed, not
// opacity: buildings use it for a ±4 % lightness jitter and (C7) night windows.

import {
  Color,
  type Material,
  MeshLambertMaterial,
  Vector2,
  type WebGLProgramParametersWithUniforms,
} from "three";
import type { TileGroup } from "../data/formats";
import { GROUND, JITTER } from "./palette";

/** Uniforms shared by every tile material (time, night, x-ray…), updated once per frame. */
export const shared = {
  uTime: { value: 0 },
  /** 0 day … 1 night: drives window glow. */
  uNight: { value: 0 },
  /** Fraction of windows lit (follows the hour). */
  uLit: { value: 0 },
  uWindow: { value: new Color("#ffcf7a") },
  /** 0 normal … 1 x-ray (ground goes transparent). */
  uXray: { value: 0 },
  /** 0 … 1: monuments floodlit after dusk (render/sparkle.ts drives it). */
  uFlood: { value: 0 },
  uFloodColor: { value: new Color("#ffb257") },
};

type Patch = (shader: WebGLProgramParametersWithUniforms) => void;

/** Keep every fragment: the `uFade` window of a material that is not fading. */
const NO_FADE = new Vector2(0, 2);

/**
 * Install the shader patch on `m`. Every material gets its own `uFade` window `(lo, hi)`: a fragment
 * is kept when its screen-space dither value lies in `[lo, hi)`. Shared materials keep everything;
 * a level fading in uses `(0, a)` and the one it replaces `(a, 1)`, so the two dissolve into each
 * other with no overlap (no z-fighting, no transparency sorting).
 */
function install(m: MeshLambertMaterial, name: string, patch: Patch): void {
  m.name = name;
  const uFade = { value: NO_FADE.clone() };
  m.userData.uFade = uFade;
  m.userData.patch = patch;
  m.onBeforeCompile = (shader) => {
    Object.assign(shader.uniforms, shared, { uFade });
    shader.vertexShader = shader.vertexShader
      .replace(
        "#include <common>",
        "#include <common>\nvarying vec3 vWorld;\nvarying vec3 vWorldN;",
      )
      .replace(
        "#include <worldpos_vertex>",
        `#include <worldpos_vertex>
        vWorld = (modelMatrix * vec4(transformed, 1.0)).xyz;
        vWorldN = normalize(mat3(modelMatrix) * objectNormal);`,
      );
    shader.fragmentShader = shader.fragmentShader.replace(
      "#include <common>",
      `#include <common>
      varying vec3 vWorld;
      varying vec3 vWorldN;
      uniform float uTime, uNight, uLit, uXray, uFlood;
      uniform vec3 uWindow, uFloodColor;
      uniform vec2 uFade;
      float hash12(vec2 p) {
        vec3 p3 = fract(vec3(p.xyx) * 0.1031);
        p3 += dot(p3, p3.yzx + 33.33);
        return fract((p3.x + p3.y) * p3.z);
      }
      float vnoise(vec2 p) {
        vec2 i = floor(p), f = fract(p);
        vec2 u = f * f * (3.0 - 2.0 * f);
        return mix(mix(hash12(i), hash12(i + vec2(1, 0)), u.x),
                   mix(hash12(i + vec2(0, 1)), hash12(i + vec2(1, 1)), u.x), u.y);
      }`,
    );
    shader.fragmentShader = shader.fragmentShader.replace(
      "#include <clipping_planes_fragment>",
      `#include <clipping_planes_fragment>
      // LOD cross-fade: interleaved gradient noise (stable per pixel).
      float dither = fract(52.9829189 * fract(dot(gl_FragCoord.xy, vec2(0.06711056, 0.00583715))));
      if (dither < uFade.x || dither >= uFade.y) discard;`,
    );
    patch(shader);
  };
  // Distinct cache keys so three compiles one program per patch (fade clones share it).
  m.customProgramCacheKey = () => `pp-${name}`;
}

function lambert(name: string, patch: Patch): MeshLambertMaterial {
  const m = new MeshLambertMaterial({ vertexColors: true });
  install(m, name, patch);
  return m;
}

/** The COLOR_0 alpha is a seed: keep it out of the output alpha. */
const OPAQUE_COLOR = `
  #if defined( USE_COLOR_ALPHA )
    float seed = vColor.a;
    diffuseColor.rgb *= vColor.rgb;
  #elif defined( USE_COLOR )
    float seed = 1.0;
    diffuseColor.rgb *= vColor;
  #endif
`;

/** Monuments at night: a warm floodlight on their own colours, strongest at the foot. */
const FLOODLIGHT = `
  totalEmissiveRadiance += diffuseColor.rgb * uFloodColor * uFlood *
    mix(1.1, 0.55, clamp(vWorld.y / 180.0, 0.0, 1.0));
`;

/** Night windows: a grid of cells on walls (3.2 m floors, 4 m bays), lit per cell. */
const WINDOWS = `
  if (uNight > 0.01 && abs(vWorldN.y) < 0.3) {
    vec2 t = normalize(vec2(-vWorldN.z, vWorldN.x));
    float along = dot(vWorld.xz, t);
    vec2 cell = vec2(floor(along / 4.0), floor((vWorld.y - 1.0) / 3.2));
    vec2 f = vec2(fract(along / 4.0), fract((vWorld.y - 1.0) / 3.2));
    float inWin = step(0.28, f.x) * step(f.x, 0.72) * step(0.3, f.y) * step(f.y, 0.78);
    float lit = step(hash12(cell + seed * 97.0), uLit) * step(1.0, cell.y);
    totalEmissiveRadiance += uWindow * inWin * lit * uNight * 1.6;
  }
`;

function buildings(
  name: "buildings" | "landmarks" = "buildings",
): MeshLambertMaterial {
  return lambert(name, (s) => {
    s.fragmentShader = s.fragmentShader
      .replace(
        "#include <color_fragment>",
        `${OPAQUE_COLOR}
        diffuseColor.rgb *= 1.0 + ${JITTER.toFixed(3)} * (2.0 * seed - 1.0);
        // Soft toy-like lift on vertical faces near the ground is baked (AO); add a touch of
        // brightness with height so tall blocks read against the street.
        diffuseColor.rgb *= mix(0.96, 1.04, clamp(vWorld.y / 40.0, 0.0, 1.0));
        diffuseColor.a = mix(1.0, 0.5, uXray);`,
      )
      .replace(
        "#include <emissivemap_fragment>",
        `#include <emissivemap_fragment>
        ${name === "landmarks" ? FLOODLIGHT : WINDOWS}`,
      );
  });
}

function ground(): MeshLambertMaterial {
  const m = lambert("ground", (s) => {
    s.fragmentShader = s.fragmentShader.replace(
      "#include <color_fragment>",
      `${OPAQUE_COLOR}
      // Paper grain: two octaves of value noise in world space.
      float g = vnoise(vWorld.xz * 0.35) * 0.6 + vnoise(vWorld.xz * 1.7) * 0.4;
      diffuseColor.rgb *= 0.975 + 0.05 * g;
      // X-ray: 35 % see-through, with the paper grain showing in the alpha.
      diffuseColor.a = mix(1.0, 0.62 + 0.1 * g, uXray);`,
    );
  });
  return m;
}

function water(): MeshLambertMaterial {
  const m = lambert("water", (s) => {
    s.fragmentShader = s.fragmentShader
      .replace(
        "#include <color_fragment>",
        `${OPAQUE_COLOR}
        // Gentle ripples: drifting value noise brightens crests.
        vec2 p = vWorld.xz * 0.11;
        float r = vnoise(p + vec2(uTime * 0.05, uTime * 0.02)) * 0.6
                + vnoise(p * 2.3 - vec2(uTime * 0.04, -uTime * 0.03)) * 0.4;
        diffuseColor.rgb *= mix(0.97, 1.07, smoothstep(0.45, 0.85, r));
        diffuseColor.a = mix(1.0, 0.6, uXray);`,
      )
      .replace(
        "#include <normal_fragment_maps>",
        `#include <normal_fragment_maps>
        vec2 q = vWorld.xz * 0.15;
        float e = 0.5;
        float h0 = vnoise(q + uTime * 0.08);
        float hx = vnoise(q + vec2(e, 0) + uTime * 0.08);
        float hz = vnoise(q + vec2(0, e) + uTime * 0.08);
        normal = normalize(normal + (mat3(viewMatrix) * vec3(h0 - hx, 0.0, h0 - hz)) * 0.25);`,
      );
  });
  return m;
}

function trees(): MeshLambertMaterial {
  return lambert("trees", (s) => {
    s.fragmentShader = s.fragmentShader.replace(
      "#include <color_fragment>",
      `${OPAQUE_COLOR}
      diffuseColor.a = mix(1.0, 0.5, uXray);`,
    );
  });
}

const cache = new Map<TileGroup, Material>();
const makers: Record<TileGroup, () => Material> = {
  buildings: () => buildings(),
  // Hero and OSM-parts landmarks: buildings by day, floodlit (no windows) at night.
  landmarks: () => buildings("landmarks"),
  ground,
  water,
  trees,
};

/** The shared material for a tile group (one instance per group, so draw state is shared). */
export function tileMaterial(group: TileGroup): Material {
  let m = cache.get(group);
  if (!m) {
    m = makers[group]();
    cache.set(group, m);
    if (xrayOn) applyXray(m, true);
  }
  return m;
}

export const allTileMaterials = (): Material[] => [...cache.values()];

/** Fade clones not in use, by group; and every clone ever made (x-ray applies to them too). */
const fadePool = new Map<TileGroup, MeshLambertMaterial[]>();
const fadeAll = new Set<MeshLambertMaterial>();

/**
 * A private copy of a group's material with its own fade window, for one mesh while it fades.
 * Same program as the shared one. Give it back with `releaseFade`.
 */
export function fadeMaterial(group: TileGroup): MeshLambertMaterial {
  const pooled = fadePool.get(group)?.pop();
  if (pooled) return pooled;
  const base = tileMaterial(group) as MeshLambertMaterial;
  const m = new MeshLambertMaterial({ vertexColors: true });
  install(m, group, base.userData.patch as Patch);
  m.userData.group = group;
  if (xrayOn) applyXray(m, true);
  fadeAll.add(m);
  return m;
}

export function releaseFade(m: MeshLambertMaterial): void {
  const g = m.userData.group as TileGroup;
  let list = fadePool.get(g);
  if (!list) fadePool.set(g, (list = []));
  list.push(m);
}

/**
 * Set a fade material's window for a level at opacity `a` (0…1): rising levels take the low end of
 * the dither range, falling ones the high end, so a pair fading together never overlaps.
 */
export function setFade(m: Material, a: number, rising: boolean): void {
  const u = (m.userData.uFade as { value: Vector2 }).value;
  if (rising) u.set(0, a);
  else u.set(1 - a, 2);
}

export const underlayColor = new Color(GROUND.street);

let xrayOn = false;

function applyXray(m: Material, on: boolean): void {
  m.transparent = on;
  // The ground must not hide what is under it; buildings keep depth so they sort.
  m.depthWrite = !on || m.name === "buildings" || m.name === "landmarks";
  if (!(m.name in makers)) m.opacity = on ? 0.62 : 1;
  m.needsUpdate = true;
}

/** Toggle the x-ray look on every tile material (and any extra, e.g. the underlay). */
export function setXray(on: boolean, extra: Material[] = []): void {
  xrayOn = on;
  shared.uXray.value = on ? 1 : 0;
  for (const m of [...cache.values(), ...fadeAll, ...extra]) applyXray(m, on);
}
