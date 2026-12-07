// The simulation core run by the worker: every source writes its movers for time `t` into the
// transform buffer. Sources are pure functions of (t, data), so the same t gives the same city.

import type { Terrain } from "../data/formats/terrain";
import { CAPS, LAYERS, type Layer, LayerWriter, type Views } from "./layout";

export interface FrameRequest {
  /** Sim time, epoch seconds (fractional). */
  t: number;
  /** View target, three.js x / z, and view width (m). */
  cx: number;
  cz: number;
  width: number;
  /** Pedestrians within this radius of the target, metres (0 = none). */
  pedRadius: number;
}

/** What the inspect card shows: generic key/values, formatted and translated by the UI. */
export interface InspectInfo {
  layer: Layer;
  id: number;
  /** e.g. "metro", "rer", "car", "taxi", "van", "bike", "velib", "ped". */
  kind: string;
  title?: string;
  color?: string;
  textColor?: string;
  fields: Record<string, string | number | null>;
}

export interface SimSource {
  readonly name: string;
  write(req: FrameRequest, out: Record<Layer, LayerWriter>, views: Views): void;
  inspect?(layer: Layer, id: number, t: number): InspectInfo | null;
}

/** World heading → the layout's heading (rotation about +y; 0 = facing −z, i.e. north). */
export const headingOf = (dxEast: number, dyNorth: number): number =>
  Math.atan2(-dxEast, dyNorth);

export class Sim {
  readonly sources: SimSource[] = [];
  private seq = 0;
  /** The ground the movers stand on (absent: flat). */
  terrain: Terrain | null = null;

  add(s: SimSource): void {
    this.sources.push(s);
  }

  frame(req: FrameRequest, v: Views): void {
    const out = {} as Record<Layer, LayerWriter>;
    for (const l of LAYERS)
      out[l] = new LayerWriter(l, v.layers[l], CAPS[l], this.terrain);
    for (const s of this.sources) {
      try {
        s.write(req, out, v);
      } catch (e) {
        console.error(`[sim] ${s.name}:`, e);
      }
    }
    v.header[0] = ++this.seq;
    LAYERS.forEach((l, k) => (v.header[1 + k] = out[l].n));
  }

  inspect(layer: Layer, id: number, t: number): InspectInfo | null {
    for (const s of this.sources) {
      const info = s.inspect?.(layer, id, t);
      if (info) return info;
    }
    return null;
  }
}
