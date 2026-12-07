// What follows the terrain on the render side: pitch, tunnels, pads, the camera.
import { describe, expect, it } from "vitest";
import { Vector3 } from "three";
import { heightAt, type Shapes, type Terrain } from "../data/formats";
import { aboveGround, CAMERA_CLEARANCE, CameraRig, easeTo } from "./camera";
import { pitchAt } from "./movers";
import { undergroundRuns } from "./transit";
import { VelibLayer } from "./velib";

/** 3 × 3 samples 100 m apart from (-100, -100); z rises 10 m per column (east): slope 0.1. */
const ramp: Terrain = {
  x0: -100,
  y0: -100,
  step: 100,
  nx: 3,
  ny: 3,
  scale: 0.01,
  datum: 0,
  heights: Int16Array.from({ length: 9 }, (_, k) => (k % 3) * 1000),
};

describe("pitchAt", () => {
  it("is the slope along the heading", () => {
    // Heading -pi/2 faces east (uphill, 0.1), +pi/2 west, 0 north (level).
    expect(pitchAt(ramp, 0, 0, -Math.PI / 2)).toBeCloseTo(Math.atan(0.1));
    expect(pitchAt(ramp, 0, 0, Math.PI / 2)).toBeCloseTo(-Math.atan(0.1));
    expect(pitchAt(ramp, 0, 0, 0)).toBeCloseTo(0);
  });
  it("is 0 on a flat world", () => {
    expect(pitchAt(null, 0, 0, 1)).toBe(0);
  });
});

describe("tunnels", () => {
  const shapes = {
    count: 1,
    route: new Uint16Array([0]),
    vertexOffset: new Uint32Array([0, 4]),
    // Surface, two underground, surface again; z is relative to the surface.
    xyz: new Float32Array([-50, 0, 0, -20, 0, -12, 20, 0, -12, 50, 0, 0]),
    dist: new Float32Array(4),
    bed: null,
  } as unknown as Shapes;

  it("keep a constant depth under the surface", () => {
    const [run] = undergroundRuns(shapes, 0, ramp);
    expect(run!.length).toBe(3);
    for (const p of run!) {
      const depth = p.y - heightAt(ramp, p.x, -p.z);
      expect(depth).toBeCloseTo(Math.abs(p.x) === 20 ? -10.4 : 1.6);
    }
  });
  it("are as before on a flat world", () => {
    const ys = undergroundRuns(shapes, 0)[0]!.map((p) => p.y);
    expect(ys).toEqual([-10.4, -10.4, 1.6]);
  });
});

describe("velib pads", () => {
  it("stand on the ground and lean with it", () => {
    const layer = new VelibLayer();
    layer.terrain = ramp;
    // A pad along the east axis (yaw 0): it rises with the ramp.
    layer.setStations([
      { x: 0, y: 0, px: 0, py: 0, yaw: 0, capacity: 20, name: "s" },
    ]);
    layer.update(new Uint16Array([5, 2, 13]), 700);
    const m = (
      layer as unknown as { pad: { instanceMatrix: { array: number[] } } }
    ).pad.instanceMatrix.array;
    expect(m[13]).toBeCloseTo(heightAt(ramp, 0, 0));
    // The long axis (first column) tilts up by the slope.
    expect(m[1]! / m[0]!).toBeCloseTo(0.1, 3);
  });
});

describe("camera", () => {
  const rig = () => {
    const el = {
      addEventListener() {},
      style: {},
      getBoundingClientRect: () => ({
        left: 0,
        top: 0,
        width: 800,
        height: 600,
      }),
    } as unknown as HTMLElement;
    (globalThis as { window?: unknown }).window ??= {
      addEventListener() {},
    };
    const r = new CameraRig(el);
    r.setAspect(800 / 600);
    r.bounds = { minX: -1e5, maxX: 1e5, minZ: -1e5, maxZ: 1e5 };
    r.terrain = ramp;
    return r;
  };

  it("lands the target on the ground when placed, then follows it eased", () => {
    const r = rig();
    r.set({ x: 100, z: 0, width: 800 });
    expect(r.target.y).toBeCloseTo(20);
    r.target.x = -100; // a pan: the ground is 20 m lower there
    r.update(0.016);
    expect(r.target.y).toBeLessThan(20);
    expect(r.target.y).toBeGreaterThan(0);
    for (let i = 0; i < 300; i++) r.update(0.016);
    expect(r.target.y).toBeCloseTo(0, 2);
  });

  it("never lets the camera under the terrain, and keeps the zoom limits", () => {
    const r = rig();
    r.set({ x: -90, z: 0, width: 150, pitch: 25, yaw: Math.PI / 2 });
    r.update(0.016);
    const c = r.camera.position;
    expect(c.y).toBeGreaterThanOrEqual(
      heightAt(ramp, c.x, -c.z) + CAMERA_CLEARANCE - 1e-6,
    );
    r.set({ width: 1e9 });
    expect(r.width).toBe(12000);
    r.set({ width: 1 });
    expect(r.width).toBe(150);
  });

  it("picks the ground on the terrain, not on z = 0", () => {
    const r = rig();
    r.set({ x: 100, z: 0, width: 800, yaw: 0, pitch: 45 });
    r.update(0.016);
    const g = r.groundAt(400, 300, new Vector3())!;
    expect(g.y).toBeCloseTo(heightAt(ramp, g.x, -g.z), 2);
    expect(g.y).toBeGreaterThan(10);
  });

  it("clamps heights and eases", () => {
    expect(aboveGround(ramp, 100, 0, 0)).toBeCloseTo(20 + CAMERA_CLEARANCE);
    expect(aboveGround(ramp, 100, 50, 0)).toBe(50);
    expect(aboveGround(null, 0, 0, 0)).toBe(CAMERA_CLEARANCE);
    expect(easeTo(0, 10, 1000)).toBeCloseTo(10);
    expect(easeTo(0, 10, 0)).toBe(0);
  });
});
