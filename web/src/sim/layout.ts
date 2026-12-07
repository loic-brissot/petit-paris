// Layout of the transform buffer the sim worker fills and the main thread reads
// (a SharedArrayBuffer when crossOriginIsolated, else a transferred ArrayBuffer).
//
//   header   i32[16]          [0] frame seq, [1 + m] instance count of mode m
//   per mode f32[4 cap]        x, y, z (three.js space), heading (radians, 0 = −z, CCW from above)
//            u32[cap]          stable mover id (follow / inspect)
//            u8[cap] (pad 4)   variant: colour/shape index (car colour, route index…)
//   (the sim adds the terrain height to y: positions in the buffer are absolute, docs/formats.md §1.1)
//   stations u16[3 S] (pad 4)  Vélib' station fill: mech, ebike, docks (0xFFFF = unknown)

import { heightAt, type Terrain } from "../data/formats/terrain";

export const LAYERS = ["train", "car", "bike", "velib", "ped"] as const;
export type Layer = (typeof LAYERS)[number];

/**
 * Instance caps (docs/M1.1-PLAN.md §1.1: cars : bikes : pedestrians = 1 : 2 : 10, so 800 : 1 600 :
 * 8 000). Trains: all of them (bounded by the timetable; the city-wide weekday peak is about
 * 740, docs/M2-PLAN.md C11).
 */
export const CAPS: Record<Layer, number> = {
  train: 1200,
  car: 800,
  bike: 1600,
  velib: 600,
  ped: 8000,
};
export const MAX_STATIONS = 2048;

const HEADER = 16 * 4;
const pad4 = (n: number): number => (n + 3) & ~3;

export interface LayerViews {
  xf: Float32Array;
  id: Uint32Array;
  variant: Uint8Array;
}

export interface Views {
  header: Int32Array;
  layers: Record<Layer, LayerViews>;
  stations: Uint16Array;
}

function offsets(): {
  layer: Record<Layer, number>;
  stations: number;
  size: number;
} {
  let o = HEADER;
  const layer = {} as Record<Layer, number>;
  for (const l of LAYERS) {
    layer[l] = o;
    o += CAPS[l] * 16 + CAPS[l] * 4 + pad4(CAPS[l]);
  }
  const stations = o;
  o += pad4(MAX_STATIONS * 3 * 2);
  return { layer, stations, size: o };
}

const OFF = offsets();
export const BUFFER_BYTES = OFF.size;

export function views(buf: ArrayBufferLike): Views {
  const layers = {} as Record<Layer, LayerViews>;
  for (const l of LAYERS) {
    const o = OFF.layer[l];
    const cap = CAPS[l];
    layers[l] = {
      xf: new Float32Array(buf, o, cap * 4),
      id: new Uint32Array(buf, o + cap * 16, cap),
      variant: new Uint8Array(buf, o + cap * 20, cap),
    };
  }
  return {
    header: new Int32Array(buf, 0, 16),
    layers,
    stations: new Uint16Array(buf, OFF.stations, MAX_STATIONS * 3),
  };
}

export const countOf = (v: Views, l: Layer): number =>
  v.header[1 + LAYERS.indexOf(l)]!;

/** Allocate the transform buffer: shared when the page is cross-origin isolated. */
export function allocate(shared: boolean): ArrayBuffer | SharedArrayBuffer {
  return shared
    ? new SharedArrayBuffer(BUFFER_BYTES)
    : new ArrayBuffer(BUFFER_BYTES);
}

/** Writes one layer's instances for a frame, enforcing its cap. */
export class LayerWriter {
  n = 0;
  constructor(
    readonly layer: Layer,
    private readonly v: LayerViews,
    readonly cap = CAPS[layer],
    /** Added under every instance: sources write z relative to the surface (formats.md §1.1). */
    readonly terrain: Terrain | null = null,
  ) {}

  get full(): boolean {
    return this.n >= this.cap;
  }

  /** `(x, y, z)` in three.js space; `y` is the height above the surface. */
  push(
    x: number,
    y: number,
    z: number,
    heading: number,
    id: number,
    variant: number,
  ): boolean {
    if (this.n >= this.cap) return false;
    const k = this.n++;
    const xf = this.v.xf;
    xf[4 * k] = x;
    xf[4 * k + 1] = this.terrain ? y + heightAt(this.terrain, x, -z) : y;
    xf[4 * k + 2] = z;
    xf[4 * k + 3] = heading;
    this.v.id[k] = id;
    this.v.variant[k] = variant;
    return true;
  }
}
