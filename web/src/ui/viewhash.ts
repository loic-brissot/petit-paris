// The view in the URL hash, so a view can be shared: `#x,y,width,yaw,pitch`.
//
// `x`, `y`: world metres (east, north; docs/formats.md §1.1) of the view target, `width`: view width
// in metres, `yaw`: compass heading of the view in degrees (0 = looking north, 90 = east), `pitch`:
// degrees above the horizon. All rounded to integers.

import { MathUtils } from "three";
import type { RigState } from "../render/camera";

export interface View {
  x: number;
  y: number;
  width: number;
  /** Degrees, 0 = north, clockwise. */
  yaw: number;
  /** Degrees above the horizon. */
  pitch: number;
}

/** A hash (with or without `#`) as a view, or null when it isn't one. */
export function parseView(hash: string): View | null {
  const parts = hash.replace(/^#/, "").split(",");
  if (parts.length !== 5) return null;
  const n = parts.map((p) => (/^-?\d+(\.\d+)?$/.test(p) ? Number(p) : NaN));
  if (n.some((v) => !Number.isFinite(v))) return null;
  const [x, y, width, yaw, pitch] = n as [
    number,
    number,
    number,
    number,
    number,
  ];
  if (width <= 0) return null;
  return { x, y, width, yaw, pitch };
}

export function formatView(v: View): string {
  const yaw = ((Math.round(v.yaw) % 360) + 360) % 360;
  return `#${[v.x, v.y, v.width].map(Math.round).join(",")},${yaw},${Math.round(v.pitch)}`;
}

/** Rig state (three.js x / z, yaw in radians) → view. */
export const viewOfRig = (s: RigState): View => ({
  x: s.x,
  y: -s.z,
  width: s.width,
  yaw: MathUtils.radToDeg(s.yaw),
  pitch: s.pitch,
});

export const rigOfView = (v: View): RigState => ({
  x: v.x,
  z: -v.y,
  width: v.width,
  yaw: MathUtils.degToRad(v.yaw),
  pitch: v.pitch,
});

/**
 * Keeps `location.hash` in step with the view (throttled, `replaceState` so the history isn't
 * flooded) and follows hash edits (a pasted link) with a fly-to.
 */
export class ViewHash {
  private last = "";
  private at = 0;

  constructor(
    private readonly read: () => RigState,
    private readonly go: (s: RigState) => void,
    private readonly every = 500,
  ) {
    window.addEventListener("hashchange", () => {
      const v = parseView(location.hash);
      if (!v || location.hash === this.last) return;
      this.last = location.hash;
      this.go(rigOfView(v));
    });
  }

  /** The view in the URL at load, if any. */
  static initial(): RigState | null {
    const v = parseView(location.hash);
    return v ? rigOfView(v) : null;
  }

  /** Call every frame. */
  tick(now: number): void {
    if (now - this.at < this.every) return;
    this.at = now;
    const h = formatView(viewOfRig(this.read()));
    if (h === this.last) return;
    this.last = h;
    history.replaceState(history.state, "", h);
  }
}
