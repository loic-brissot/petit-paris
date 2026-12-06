import { describe, expect, it } from "vitest";
import { bicycle, bicycleLow, pedestrian, pedestrianLow } from "./figures";
import { LOD, nearCut } from "./movers";

const tris = (g: { getAttribute(n: string): { count: number } }): number =>
  g.getAttribute("position").count / 3;

describe("figure meshes", () => {
  it("pedestrian is a toy figure of 150–250 triangles with swinging limbs", () => {
    const g = pedestrian();
    expect(tris(g)).toBeGreaterThanOrEqual(150);
    expect(tris(g)).toBeLessThanOrEqual(250);
    const limb = g.getAttribute("aLimb");
    let moving = 0;
    for (let k = 0; k < limb.count; k++) if (limb.getX(k) !== 0) moving++;
    expect(moving / 3).toBeGreaterThan(80); // two legs and two arms
  });

  it("bike with rider stays near the 250-triangle target", () => {
    expect(tris(bicycle())).toBeLessThanOrEqual(320);
    expect(tris(bicycle())).toBeGreaterThanOrEqual(200);
  });

  it("low versions are 12 triangles", () => {
    expect(tris(pedestrianLow())).toBe(12);
    expect(tris(bicycleLow())).toBe(12);
  });

  it("all levels share the attribute set the shader needs", () => {
    for (const g of [pedestrian(), pedestrianLow(), bicycle(), bicycleLow()]) {
      for (const a of ["position", "normal", "color", "aTint", "aLimb"])
        expect(g.getAttribute(a), a).toBeDefined();
    }
  });

  it("worst case near ring fits next to the buildings once the governor trims it", () => {
    const worst = LOD.nearCap * 300 + 6000 * 12;
    expect(worst).toBeLessThan(450_000);
  });
});

describe("nearCut", () => {
  it("keeps everything within range when it fits", () => {
    const d2 = Float32Array.from([1, 4, 9, 100_000]);
    expect(nearCut(d2, 4, 250 * 250, 10)).toBe(250 * 250);
  });

  it("shrinks the radius to the nearest `cap` when crowded", () => {
    const d2 = new Float32Array(1000);
    for (let k = 0; k < 1000; k++) d2[k] = (k / 1000) * 250 * 250;
    const cut = nearCut(d2, 1000, 250 * 250, 100);
    const kept = d2.filter((d) => d <= cut).length;
    expect(kept).toBeLessThanOrEqual(100);
    expect(kept).toBeGreaterThan(60);
  });
});
