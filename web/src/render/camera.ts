// Constrained orbit camera (docs/M1-PLAN.md §2, M2-PLAN.md §2): free yaw, pitch 25–60°, view width
// 150 m – 12 km (all of Paris on a phone), pan clamped to the area + 1 km, inertia on mouse and touch.
//
// Mouse: left-drag pans (grab the ground), right/middle-drag or shift/ctrl+left rotates, wheel zooms
// towards the cursor. Touch: one finger pans, two fingers pinch-zoom, twist rotates, and move
// vertically together to tilt. Keyboard (physical keys, so ZQSD on AZERTY): arrows/WASD pan, +/- zoom, Q/E rotate, R/F tilt.

import {
  MathUtils,
  PerspectiveCamera,
  Plane,
  Raycaster,
  Vector2,
  Vector3,
} from "three";
import { heightAt, type Terrain } from "../data/formats/terrain";

export const PITCH_MIN = 25;
export const PITCH_MAX = 60;
export const WIDTH_MIN = 150;
export const WIDTH_MAX = 12000;
const FRICTION = 4.5; // 1/s, inertia decay
/** How fast the target settles onto the ground it moves over (1/s): no jitter on rough relief. */
const GROUND_EASE = 8;
/** The camera stays at least this far (m) above the ground under it. */
export const CAMERA_CLEARANCE = 4;
/** Fixed-point steps to find where a ray meets the terrain (the slope is far below the ray's). */
const GROUND_STEPS = 5;

/** `from` eased towards `to` over `dt` seconds (exponential, frame-rate independent). */
export const easeTo = (from: number, to: number, dt: number): number =>
  from + (to - from) * (1 - Math.exp(-GROUND_EASE * dt));

/**
 * Camera height (m) that keeps `clearance` above the terrain under `(x, z)` (three.js space),
 * never lower than `y` itself. A flat world (null) is the plane y = 0.
 */
export const aboveGround = (
  terrain: Terrain | null,
  x: number,
  y: number,
  z: number,
  clearance = CAMERA_CLEARANCE,
): number => Math.max(y, heightAt(terrain, x, -z) + clearance);

export interface Bounds {
  /** three.js x / z extents of the pannable area. */
  minX: number;
  maxX: number;
  minZ: number;
  maxZ: number;
}

export interface RigState {
  x: number;
  z: number;
  yaw: number;
  pitch: number;
  width: number;
}

/**
 * Camera input from the held keys. Letters are matched on `KeyboardEvent.code` (the physical key), so
 * WASD / QE / RF mean the same keys on QWERTY and AZERTY (ZQSD, AE, RF). Zoom matches the typed
 * character (`key:+`), since +/- sit in different places per layout.
 */
export function readKeys(k: ReadonlySet<string>): {
  fw: number;
  rt: number;
  zm: number;
  rot: number;
  tilt: number;
} {
  const any = (...names: string[]) => names.some((n) => k.has(n));
  const axis = (pos: string[], neg: string[]) =>
    (any(...pos) ? 1 : 0) - (any(...neg) ? 1 : 0);
  return {
    fw: axis(["ArrowUp", "KeyW"], ["ArrowDown", "KeyS"]),
    rt: axis(["ArrowRight", "KeyD"], ["ArrowLeft", "KeyA"]),
    zm: axis(
      ["key:-", "key:_", "NumpadSubtract"],
      ["key:+", "key:=", "NumpadAdd"],
    ),
    rot: axis(["KeyE"], ["KeyQ"]),
    tilt: axis(["KeyR"], ["KeyF"]),
  };
}

/**
 * Duration and mid-flight zoom-out of a fly-to arc: at the top the view is wide enough to hold both
 * ends (1.3 × the distance), never narrower than either end, never past WIDTH_MAX.
 */
export function arcPlan(
  from: RigState,
  to: RigState,
): { dur: number; lift: number } {
  const dist = Math.hypot(to.x - from.x, to.z - from.z);
  const top = Math.min(WIDTH_MAX, Math.max(from.width, to.width, dist * 1.3));
  const mid = (Math.log(from.width) + Math.log(to.width)) / 2;
  return {
    dur: MathUtils.clamp(1 + dist / 6000, 1, 2),
    lift: Math.max(0, Math.log(top) - mid),
  };
}

export class CameraRig {
  readonly camera: PerspectiveCamera;
  /** Target on the ground (three.js x, z; y follows the terrain, eased). */
  readonly target = new Vector3();
  /** The ground under the target and the camera (null: flat, y = 0). */
  terrain: Terrain | null = null;
  yaw = -0.35; // radians, 0 = looking north
  pitch = 45; // degrees above the horizon
  width = 1800; // metres across the view at the target
  bounds: Bounds = { minX: -2000, maxX: 2000, minZ: -2000, maxZ: 2000 };
  /** Called on any user interaction; `pan` is false for a zoom alone (following survives zooms). */
  onUserInput: ((pan: boolean) => void) | null = null;
  /** Set while following a mover: the rig eases its target there each frame. */
  follow: (() => Vector3 | null) | null = null;

  private vel = new Vector3(); // pan velocity, m/s
  private yawVel = 0;
  private zoomVel = 0; // d(ln width)/dt
  private pointers = new Map<
    number,
    { x: number; y: number; button: number; shift: boolean }
  >();
  private grab: Vector3 | null = null;
  private lastMove = 0;
  private gesture: { dist: number; angle: number; midY: number } | null = null;
  private keys = new Set<string>();
  private fly: {
    from: RigState;
    to: RigState;
    t: number;
    dur: number;
    /** Extra zoom-out at mid-flight, in ln(width). */
    lift: number;
    /** Called on arrival (not when the user interrupts). */
    done?: () => void;
  } | null = null;
  private plane = new Plane(new Vector3(0, 1, 0), 0);
  private ray = new Raycaster();
  private ndc = new Vector2();
  private changed = true;

  constructor(private readonly el: HTMLElement) {
    this.camera = new PerspectiveCamera(30, 1, 5, 20000);
    el.addEventListener("pointerdown", this.onDown);
    el.addEventListener("pointermove", this.onMove);
    el.addEventListener("pointerup", this.onUp);
    el.addEventListener("pointercancel", this.onUp);
    el.addEventListener("wheel", this.onWheel, { passive: false });
    el.addEventListener("contextmenu", (e) => e.preventDefault());
    window.addEventListener("keydown", (e) => {
      if ((e.target as HTMLElement).closest?.("input, button, select")) return;
      this.keys.add(e.code);
      this.keys.add(`key:${e.key}`);
    });
    window.addEventListener("keyup", (e) => {
      this.keys.delete(e.code);
      this.keys.delete(`key:${e.key}`);
    });
    window.addEventListener("blur", () => this.keys.clear());
    el.style.touchAction = "none";
  }

  setAspect(aspect: number): void {
    this.camera.aspect = aspect;
    this.camera.updateProjectionMatrix();
    this.changed = true;
  }

  state(): RigState {
    return {
      x: this.target.x,
      z: this.target.z,
      yaw: this.yaw,
      pitch: this.pitch,
      width: this.width,
    };
  }

  set(s: Partial<RigState>): void {
    if (s.x !== undefined) this.target.x = s.x;
    if (s.z !== undefined) this.target.z = s.z;
    if (s.yaw !== undefined) this.yaw = s.yaw;
    if (s.pitch !== undefined) this.pitch = s.pitch;
    if (s.width !== undefined) this.width = s.width;
    this.clamp();
    // A jump (shared view, search, fly-to step) lands on the ground at once.
    this.target.y = this.groundHere();
    this.changed = true;
  }

  /** Ground height under the target. */
  private groundHere(): number {
    return heightAt(this.terrain, this.target.x, -this.target.z);
  }

  /** Animate to a state over `dur` seconds, zooming straight. */
  flyTo(to: Partial<RigState>, dur = 1.2): void {
    const from = this.state();
    this.fly = { from, to: { ...from, ...to }, t: 0, dur, lift: 0 };
  }

  /**
   * Fly to a far point in an arc: zoom out so both ends are in view at mid-flight, then in.
   * 1 s for a short hop, up to 2 s across the city.
   */
  flyArc(to: Partial<RigState>, done?: () => void): void {
    const from = this.state();
    const end = { ...from, ...to };
    const p = arcPlan(from, end);
    this.fly = { from, to: end, t: 0, dur: p.dur, lift: p.lift, done };
  }

  /** Horizontal field of view in radians. */
  hfov(): number {
    const v = MathUtils.degToRad(this.camera.fov);
    return 2 * Math.atan(Math.tan(v / 2) * this.camera.aspect);
  }

  /**
   * Camera distance for the view width. "Width" is the extent along the screen's long axis, so a
   * portrait phone sees as much city (top to bottom) as a landscape desktop.
   */
  distance(): number {
    const fov = Math.max(this.hfov(), MathUtils.degToRad(this.camera.fov));
    return this.width / 2 / Math.tan(fov / 2);
  }

  /** Advance inertia, keys, fly-to and follow; place the camera. Returns true if the view moved. */
  update(dt: number): boolean {
    dt = Math.min(dt, 0.1);
    const decay = Math.exp(-FRICTION * dt);
    if (this.fly) {
      const f = this.fly;
      f.t += dt;
      const u = Math.min(1, f.t / f.dur);
      const e = u * u * (3 - 2 * u);
      // Zoom in log space; yaw the short way round.
      let dy = f.to.yaw - f.from.yaw;
      dy = Math.atan2(Math.sin(dy), Math.cos(dy));
      this.set({
        x: MathUtils.lerp(f.from.x, f.to.x, e),
        z: MathUtils.lerp(f.from.z, f.to.z, e),
        yaw: f.from.yaw + dy * e,
        pitch: MathUtils.lerp(f.from.pitch, f.to.pitch, e),
        width: Math.exp(
          MathUtils.lerp(Math.log(f.from.width), Math.log(f.to.width), e) +
            f.lift * 4 * u * (1 - u),
        ),
      });
      if (u >= 1) {
        this.fly = null;
        f.done?.();
      }
    }
    if (this.follow) {
      const p = this.follow();
      if (p) {
        const k = 1 - Math.exp(-6 * dt);
        this.target.x += (p.x - this.target.x) * k;
        this.target.z += (p.z - this.target.z) * k;
        this.changed = true;
      }
    }
    this.applyKeys(dt);
    if (this.pointers.size === 0) {
      if (this.vel.lengthSq() > 1e-4) {
        this.target.addScaledVector(this.vel, dt);
        this.vel.multiplyScalar(decay);
        this.changed = true;
      }
      if (Math.abs(this.yawVel) > 1e-4) {
        this.yaw += this.yawVel * dt;
        this.yawVel *= decay;
        this.changed = true;
      }
      if (Math.abs(this.zoomVel) > 1e-4) {
        this.width *= Math.exp(this.zoomVel * dt);
        this.zoomVel *= decay;
        this.changed = true;
      }
    }
    // Ease the target's height onto the terrain it has moved over.
    const goal = this.groundHere();
    if (Math.abs(goal - this.target.y) > 1e-3) {
      this.target.y = easeTo(this.target.y, goal, dt);
      this.changed = true;
    } else this.target.y = goal;
    this.clamp();
    const moved = this.changed;
    this.place();
    this.changed = false;
    return moved;
  }

  private place(): void {
    const d = this.distance();
    const p = MathUtils.degToRad(this.pitch);
    const c = this.camera;
    const x = this.target.x - Math.sin(this.yaw) * Math.cos(p) * d;
    const z = this.target.z + Math.cos(this.yaw) * Math.cos(p) * d;
    // Never under the ground, even looking down a hill from its foot.
    c.position.set(
      x,
      aboveGround(this.terrain, x, this.target.y + Math.sin(p) * d, z),
      z,
    );
    c.lookAt(this.target);
    c.near = Math.max(2, d * 0.05);
    c.far = d * 6 + 4000;
    c.updateProjectionMatrix();
    c.updateMatrixWorld();
  }

  private clamp(): void {
    const b = this.bounds;
    this.target.x = MathUtils.clamp(this.target.x, b.minX, b.maxX);
    this.target.z = MathUtils.clamp(this.target.z, b.minZ, b.maxZ);
    this.pitch = MathUtils.clamp(this.pitch, PITCH_MIN, PITCH_MAX);
    this.width = MathUtils.clamp(this.width, WIDTH_MIN, WIDTH_MAX);
  }

  /** Ground point (on the terrain) under a client-space position, with the current camera. */
  groundAt(cx: number, cy: number, out = new Vector3()): Vector3 | null {
    const r = this.el.getBoundingClientRect();
    this.ndc.set(
      ((cx - r.left) / r.width) * 2 - 1,
      -((cy - r.top) / r.height) * 2 + 1,
    );
    this.place();
    this.ray.setFromCamera(this.ndc, this.camera);
    // Meet the ground by fixed point: intersect the plane at the last height, read the terrain there.
    let h = this.target.y;
    for (let i = 0; i < (this.terrain ? GROUND_STEPS : 1); i++) {
      this.plane.constant = -h;
      if (!this.ray.ray.intersectPlane(this.plane, out)) return null;
      if (!this.terrain) break;
      h = heightAt(this.terrain, out.x, -out.z);
    }
    return out;
  }

  private interacted(pan = true): void {
    this.fly = null;
    this.onUserInput?.(pan);
  }

  private onDown = (e: PointerEvent): void => {
    this.el.setPointerCapture(e.pointerId);
    this.pointers.set(e.pointerId, {
      x: e.clientX,
      y: e.clientY,
      button: e.button,
      shift: e.shiftKey || e.ctrlKey || e.metaKey,
    });
    this.vel.set(0, 0, 0);
    this.yawVel = 0;
    this.zoomVel = 0;
    this.startGesture();
  };

  private startGesture(): void {
    const pts = [...this.pointers.values()];
    this.grab = null;
    this.gesture = null;
    if (pts.length === 1) {
      const p = pts[0]!;
      if (p.button === 0 && !p.shift) this.grab = this.groundAt(p.x, p.y);
    } else if (pts.length >= 2) {
      const [a, b] = pts as [(typeof pts)[0], (typeof pts)[0]];
      this.gesture = {
        dist: Math.hypot(b.x - a.x, b.y - a.y),
        angle: Math.atan2(b.y - a.y, b.x - a.x),
        midY: (a.y + b.y) / 2,
      };
      this.grab = this.groundAt((a.x + b.x) / 2, (a.y + b.y) / 2);
    }
    this.lastMove = performance.now();
  }

  private onMove = (e: PointerEvent): void => {
    const p = this.pointers.get(e.pointerId);
    if (!p) return;
    const dx = e.clientX - p.x;
    const dy = e.clientY - p.y;
    if (dx === 0 && dy === 0) return;
    p.x = e.clientX;
    p.y = e.clientY;
    const now = performance.now();
    const dt = Math.max(1, now - this.lastMove) / 1000;
    this.lastMove = now;
    this.interacted(this.pointers.size === 1);
    const pts = [...this.pointers.values()];
    if (pts.length === 1) {
      if (this.grab) {
        const before = this.target.clone();
        this.dragTo(p.x, p.y);
        const v = this.target.clone().sub(before).divideScalar(dt);
        this.vel.lerp(v, 0.5);
      } else {
        const yawRate = -dx * 0.006;
        this.yaw += yawRate;
        this.pitch += dy * 0.25;
        this.yawVel = MathUtils.lerp(this.yawVel, yawRate / dt, 0.5);
      }
    } else if (pts.length >= 2 && this.gesture) {
      const [a, b] = pts as [(typeof pts)[0], (typeof pts)[0]];
      const dist = Math.hypot(b.x - a.x, b.y - a.y);
      const angle = Math.atan2(b.y - a.y, b.x - a.x);
      const midY = (a.y + b.y) / 2;
      const g = this.gesture;
      const scale = g.dist / Math.max(dist, 1);
      this.width *= scale;
      let da = angle - g.angle;
      da = Math.atan2(Math.sin(da), Math.cos(da));
      this.yaw -= da;
      this.pitch += (midY - g.midY) * 0.2;
      this.zoomVel = MathUtils.lerp(this.zoomVel, Math.log(scale) / dt, 0.5);
      this.yawVel = MathUtils.lerp(this.yawVel, -da / dt, 0.5);
      g.dist = dist;
      g.angle = angle;
      g.midY = midY;
      this.clamp();
      if (this.grab) this.dragTo((a.x + b.x) / 2, (a.y + b.y) / 2);
    }
    this.changed = true;
  };

  /** Move the target so the grabbed ground point sits under the cursor again. */
  private dragTo(cx: number, cy: number): void {
    if (!this.grab) return;
    const at = this.groundAt(cx, cy);
    if (!at) return;
    this.target.x += this.grab.x - at.x;
    this.target.z += this.grab.z - at.z;
    this.clamp();
  }

  private onUp = (e: PointerEvent): void => {
    this.pointers.delete(e.pointerId);
    // A pause before release kills the fling.
    if (performance.now() - this.lastMove > 80) {
      this.vel.set(0, 0, 0);
      this.yawVel = 0;
      this.zoomVel = 0;
    }
    this.startGesture();
  };

  private onWheel = (e: WheelEvent): void => {
    e.preventDefault();
    this.interacted(false);
    const k = e.deltaMode === 1 ? 0.05 : 0.0015;
    const before = this.groundAt(e.clientX, e.clientY);
    this.width *= Math.exp(e.deltaY * k);
    this.clamp();
    const after = this.groundAt(e.clientX, e.clientY);
    if (before && after) {
      this.target.x += before.x - after.x;
      this.target.z += before.z - after.z;
    }
    this.clamp();
    this.changed = true;
  };

  private applyKeys(dt: number): void {
    if (this.keys.size === 0) return;
    const k = this.keys;
    const pan = this.width * 0.6 * dt;
    const f = new Vector3(Math.sin(this.yaw), 0, -Math.cos(this.yaw));
    const r = new Vector3(Math.cos(this.yaw), 0, Math.sin(this.yaw));
    const { fw, rt, zm, rot, tilt } = readKeys(k);
    if (!(fw || rt || zm || rot || tilt)) return;
    this.interacted(Boolean(fw || rt));
    this.target.addScaledVector(f, fw * pan).addScaledVector(r, rt * pan);
    this.width *= Math.exp(zm * 1.2 * dt);
    this.yaw += rot * 1.2 * dt;
    this.pitch += tilt * 30 * dt;
    this.changed = true;
  }
}
