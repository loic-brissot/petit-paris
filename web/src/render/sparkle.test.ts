import { describe, expect, it } from "vitest";
import { bulbPositions, eiffelSpot, halfWidth } from "./sparkle";

describe("Eiffel sparkle", () => {
  it("follows the model: wide legs, first platform, narrow top", () => {
    expect(halfWidth(0)).toBeGreaterThan(55);
    expect(halfWidth(57)).toBeCloseTo(50, 0);
    expect(halfWidth(116)).toBeCloseTo(26, 0);
    expect(halfWidth(270)).toBeCloseTo(12, 0);
    expect(halfWidth(300)).toBeLessThan(3);
  });

  it("puts every bulb outside the model's surface, deterministically", () => {
    const p = bulbPositions(500);
    expect(bulbPositions(500)).toEqual(p);
    for (let k = 0; k < 500; k++) {
      const [x, y, z] = [p[3 * k]!, p[3 * k + 1]!, p[3 * k + 2]!];
      expect(y).toBeGreaterThanOrEqual(0);
      expect(y).toBeLessThanOrEqual(305);
      // On a face of the square, never inside the silhouette (the depth test would hide it).
      expect(Math.max(Math.abs(x), Math.abs(z))).toBeGreaterThanOrEqual(
        halfWidth(Math.min(y, 300)) - 1e-3,
      );
    }
  });

  it("spreads the bulbs evenly along the whole height", () => {
    const n = 2400;
    const p = bulbPositions(n);
    const bands = new Array<number>(10).fill(0);
    for (let k = 0; k < n; k++)
      bands[Math.min(9, Math.floor(p[3 * k + 1]! / 30))]!++;
    // Each 30 m band holds 6-14 % of the bulbs (even is 10 %); the decks add a little.
    for (const c of bands) {
      expect(c / n).toBeGreaterThan(0.06);
      expect(c / n).toBeLessThan(0.14);
    }
    // The top 90 m is not empty: more than a quarter of the bulbs are above 210 m.
    const top = bands.slice(7).reduce((a, b) => a + b, 0);
    expect(top / n).toBeGreaterThan(0.27);
  });

  it("stands where the baked model stands", () => {
    const [x, y] = eiffelSpot();
    expect(x).toBeCloseTo(-3763, -1);
    expect(y).toBeCloseTo(256, -1);
  });
});
