import { Vector3 } from "three";
import { describe, expect, it } from "vitest";
import { landmarkMatrix } from "./landmarks";

describe("landmark placement (formats.md §2.3)", () => {
  const lm = {
    id: "x",
    name: "X",
    glb: "landmarks/x.glb",
    footprint: null,
    x: -355,
    y: 245,
    z: 2,
    yaw: Math.PI / 2,
    scale: 2,
  };

  it("puts the local origin at (x, z, −y)", () => {
    const p = new Vector3().applyMatrix4(landmarkMatrix(lm));
    expect(p.toArray()).toEqual([-355, 2, -245]);
  });

  it("rotates CCW about +Y, then scales", () => {
    // Local +X (east) turned a quarter CCW seen from above is north, i.e. three.js −Z.
    const p = new Vector3(1, 0, 0).applyMatrix4(landmarkMatrix(lm));
    expect(p.x).toBeCloseTo(-355);
    expect(p.z).toBeCloseTo(-245 - 2);
    expect(p.y).toBeCloseTo(2);
  });
});
