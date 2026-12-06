// Day / night and weather (docs/M1-PLAN.md §4): the real sun for the sim time drives the light,
// sky and fog colours, window lights and street lights; the live Open-Meteo block adds cloud
// dimming, visibility fog and rain or snow.

import {
  AdditiveBlending,
  BufferAttribute,
  BufferGeometry,
  Color,
  type Fog,
  LineSegments,
  Points,
  ShaderMaterial,
  Vector2,
  Vector3,
} from "three";
import { localParts } from "../core/time";
import { sunPosition } from "../core/sun";
import type { Weather } from "../data/formats";
import { shared } from "./materials";
import { NIGHT, SKY } from "./palette";
import type { World } from "./world";

const smooth = (a: number, b: number, x: number): number => {
  const t = Math.min(1, Math.max(0, (x - a) / (b - a)));
  return t * t * (3 - 2 * t);
};

/** What the scene shows of the weather (from Open-Meteo `current`, or the `?weather=` override). */
/** Visibility (m) under which the weather fogs the view. */
const MIST_M = 5000;

export interface WeatherLook {
  cloud: number; // 0..1
  rain: number; // mm/h
  snow: boolean;
  /** Visibility, m. */
  visibility: number;
}

export const CLEAR: WeatherLook = {
  cloud: 0.1,
  rain: 0,
  snow: false,
  visibility: 30000,
};

export const OVERRIDES: Record<string, WeatherLook> = {
  clear: CLEAR,
  cloudy: { cloud: 0.9, rain: 0, snow: false, visibility: 20000 },
  rain: { cloud: 0.95, rain: 2.5, snow: false, visibility: 8000 },
  storm: { cloud: 1, rain: 9, snow: false, visibility: 3000 },
  snow: { cloud: 0.95, rain: 1, snow: true, visibility: 4000 },
  fog: { cloud: 1, rain: 0, snow: false, visibility: 400 },
};

/** WMO weather code → snow (71–77, 85–86). */
const isSnow = (code: number | null): boolean =>
  code !== null && ((code >= 71 && code <= 77) || code === 85 || code === 86);

export function weatherLook(w: Weather): WeatherLook {
  const c = w.current;
  const code = c.weather_code;
  const raining =
    code !== null &&
    ((code >= 51 && code <= 67) || (code >= 80 && code <= 82) || code >= 95);
  return {
    cloud: Math.min(1, Math.max(0, (c.cloud_cover ?? 10) / 100)),
    rain: Math.max(
      c.precipitation ?? 0,
      raining ? 0.6 : 0,
      isSnow(code) ? 0.6 : 0,
    ),
    snow: isSnow(code),
    visibility: c.visibility ?? 30000,
  };
}

/** Share of windows lit by local hour: evenings busy, late night sparse. */
export function litShare(hour: number): number {
  const curve = [
    0.14, 0.1, 0.08, 0.07, 0.08, 0.14, 0.32, 0.42, 0.3, 0.18, 0.15, 0.15, 0.15,
    0.15, 0.15, 0.16, 0.22, 0.4, 0.55, 0.62, 0.6, 0.52, 0.38, 0.22,
  ];
  const h = Math.floor(hour) % 24;
  const f = hour - Math.floor(hour);
  return curve[h]! * (1 - f) + curve[(h + 1) % 24]! * f;
}

const RAIN_BOX = 260;
const RAIN_DROPS = 2600;

export class Sky {
  weather: WeatherLook = CLEAR;
  /** Sun altitude, degrees (for the UI and tests). */
  altitude = 0;
  night = 0;
  private c = new Color();
  private tmpV2 = new Vector2();
  private c2 = new Color();
  private rain: LineSegments;
  private snow: Points;
  private lamps: Points | null = null;
  private lampUniforms = {
    uColor: { value: new Color(NIGHT.street) },
    uOpacity: { value: 0 },
    /** Pixels per metre at unit depth: drawing-buffer height × proj[1][1] / 2. */
    uPxPerM: { value: 500 },
  };
  private uniforms = {
    uTime: shared.uTime,
    uCenter: { value: new Vector3() },
    uFall: { value: 70 },
    uOpacity: { value: 0 },
    uBox: { value: RAIN_BOX },
  };

  constructor(private readonly world: World) {
    // Rain: short streaks in a box that follows the view target, wrapped in the vertex shader.
    const pos = new Float32Array(RAIN_DROPS * 6);
    const base = new Float32Array(RAIN_DROPS * 6);
    let s = 1;
    const rnd = () => ((s = (s * 16807) % 2147483647) - 1) / 2147483646;
    for (let k = 0; k < RAIN_DROPS; k++) {
      const x = rnd() * RAIN_BOX;
      const y = rnd() * RAIN_BOX;
      const z = rnd() * RAIN_BOX;
      pos.set([x, y, z, x - 0.4, y + 3.2, z], 6 * k);
      base.set([x, y, z, x, y, z], 6 * k);
    }
    const g = new BufferGeometry();
    g.setAttribute("position", new BufferAttribute(pos, 3));
    g.setAttribute("aBase", new BufferAttribute(base, 3));
    const vertex = /* glsl */ `
      uniform float uTime, uFall, uBox;
      uniform vec3 uCenter;
      attribute vec3 aBase;
      varying float vFade;
      void main() {
        // Wrap each streak by its base point, so both ends move together.
        vec3 b = aBase;
        b.y -= uTime * uFall;
        vec3 w = mod(b - uCenter + uBox * 0.5, uBox) + uCenter - uBox * 0.5;
        w.y = mod(b.y, uBox);
        vec3 p = w + (position - aBase);
        vFade = smoothstep(0.0, 25.0, p.y) * (1.0 - smoothstep(uBox * 0.6, uBox, p.y));
        gl_Position = projectionMatrix * modelViewMatrix * vec4(p, 1.0);
        gl_PointSize = 2.5;
      }`;
    const mat = (color: string) =>
      new ShaderMaterial({
        uniforms: this.uniforms,
        vertexShader: vertex,
        fragmentShader: /* glsl */ `
          uniform float uOpacity;
          varying float vFade;
          void main() { gl_FragColor = vec4(${new Color(color)
            .toArray()
            .map((v) => v.toFixed(3))
            .join(", ")}, uOpacity * vFade); }`,
        transparent: true,
        depthWrite: false,
      });
    this.rain = new LineSegments(g, mat("#c9d6e6"));
    this.rain.frustumCulled = false;
    this.rain.visible = false;
    this.rain.name = "rain";
    this.snow = new Points(g, mat("#ffffff"));
    this.snow.frustumCulled = false;
    this.snow.visible = false;
    this.snow.name = "snow";
    world.scene.add(this.rain, this.snow);
  }

  /**
   * Street-light pools at the given world (x, y) points: one soft point sprite each (no triangles,
   * one draw call), sized in metres so they shrink with distance.
   */
  setLamps(points: Float32Array): void {
    if (this.lamps) {
      this.world.scene.remove(this.lamps);
      this.lamps.geometry.dispose();
    }
    const n = points.length / 2;
    const pos = new Float32Array(n * 3);
    for (let k = 0; k < n; k++)
      pos.set([points[2 * k]!, 0.3, -points[2 * k + 1]!], 3 * k);
    const g = new BufferGeometry();
    g.setAttribute("position", new BufferAttribute(pos, 3));
    const mat = new ShaderMaterial({
      uniforms: this.lampUniforms,
      vertexShader: /* glsl */ `
        uniform float uPxPerM;
        void main() {
          vec4 mv = modelViewMatrix * vec4(position, 1.0);
          gl_Position = projectionMatrix * mv;
          gl_PointSize = clamp(10.0 * uPxPerM / -mv.z, 1.5, 64.0);
        }`,
      fragmentShader: /* glsl */ `
        uniform vec3 uColor;
        uniform float uOpacity;
        void main() {
          float r = length(gl_PointCoord - 0.5) * 2.0;
          float a = pow(max(0.0, 1.0 - r), 2.0);
          gl_FragColor = vec4(uColor * a * uOpacity, 1.0);
        }`,
      transparent: true,
      depthWrite: false,
      blending: AdditiveBlending,
    });
    this.lamps = new Points(g, mat);
    this.lamps.name = "streetlights";
    this.lamps.renderOrder = 2;
    this.lamps.visible = false;
    this.world.scene.add(this.lamps);
  }

  /** Update for the sim time (epoch ms). */
  update(nowMs: number): void {
    const t = nowMs / 1000;
    const { altitude, azimuth } = sunPosition(t);
    this.altitude = altitude;
    const w = this.weather;
    const world = this.world;
    // Sky colour keyframes by altitude.
    const sky = this.c;
    if (altitude >= 5)
      sky.set(SKY.golden).lerp(this.c2.set(SKY.day), smooth(5, 16, altitude));
    else if (altitude >= -2)
      sky.set(SKY.dusk).lerp(this.c2.set(SKY.golden), smooth(-2, 5, altitude));
    else
      sky.set(SKY.night).lerp(this.c2.set(SKY.dusk), smooth(-11, -2, altitude));
    // Clouds and rain grey the sky.
    const grey = w.cloud * 0.45 + Math.min(1, w.rain / 3) * 0.25;
    sky.lerp(
      this.c2
        .set("#b8bcc4")
        .multiplyScalar(0.35 + 0.65 * smooth(-10, 6, altitude)),
      grey,
    );
    (world.scene.background as Color).copy(sky);
    const fog = world.scene.fog as Fog;
    fog.color.copy(sky);
    // Visibility fog: pull the far plane in (world.ts sets it from the camera distance first).
    // Ground visibility says little about an aerial view, so only mist and fog (< 5 km) count, and
    // never closer than twice the camera distance: zoomed out, the city stays readable.
    const vis = Math.max(150, w.visibility);
    const far = Math.max(vis * 1.2, world.rig.distance() * 2);
    if (vis < MIST_M && far < fog.far) {
      fog.far = far;
      fog.near = Math.min(fog.near, far * 0.12);
    }
    // Night: 0 by day, 1 when the sun is 8° below the horizon.
    this.night = 1 - smooth(-8, 2, altitude);
    shared.uNight.value = this.night;
    shared.uLit.value = litShare(
      localParts(t).hour + localParts(t).minute / 60,
    );
    // Sun: real direction by day; a high, cool moon-ish key at night so shapes still read.
    const dayK = smooth(-3, 8, altitude);
    const alt = Math.max(altitude, 4) * (Math.PI / 180);
    const az = azimuth * (Math.PI / 180);
    const dir = new Vector3(
      Math.sin(az) * Math.cos(alt),
      Math.sin(alt),
      -Math.cos(az) * Math.cos(alt),
    );
    const moon = new Vector3(0.35, 0.85, -0.4).normalize();
    world.sunDir.copy(moon.lerp(dir, dayK)).normalize();
    const cloudDim = 1 - 0.6 * w.cloud;
    world.sun.intensity = (0.35 + 1.75 * dayK) * (dayK > 0.5 ? cloudDim : 1);
    world.sun.color
      .set("#9fb0e0")
      .lerp(this.c2.set("#ffcf9a"), dayK)
      .lerp(this.c2.set("#ffe4bd"), smooth(6, 25, altitude));
    world.hemi.intensity = 0.7 + 0.9 * dayK + 0.25 * w.cloud * dayK;
    world.hemi.color.set("#7180b8").lerp(this.c2.set("#fff4e2"), dayK);
    world.hemi.groundColor.set("#2e3150").lerp(this.c2.set("#b9b3c4"), dayK);
    // Street lights.
    if (this.lamps) {
      this.lampUniforms.uOpacity.value = 0.75 * this.night;
      const r = this.world.renderer;
      this.lampUniforms.uPxPerM.value =
        (r.getDrawingBufferSize(this.tmpV2).y *
          this.world.rig.camera.projectionMatrix.elements[5]!) /
        2;
      this.lamps.visible = this.night > 0.02;
    }
    // Rain / snow around the view target.
    const r = world.rig;
    const precip = w.rain > 0.05 && r.width < 2000;
    this.uniforms.uCenter.value.copy(r.target);
    this.uniforms.uOpacity.value =
      Math.min(0.55, 0.15 + w.rain * 0.12) * (1 - smooth(800, 2000, r.width));
    this.uniforms.uFall.value = w.snow ? 6 : 70;
    this.rain.visible = precip && !w.snow;
    this.snow.visible = precip && w.snow;
  }
}
