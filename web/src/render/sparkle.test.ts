import { describe, expect, it } from "vitest";
import { bulbPositions, eiffelSpot, halfWidth } from "./sparkle";

describe("Eiffel sparkle", () => {
  it("tapers from a 125 m base to a thin top", () => {
    expect(2 * halfWidth(0)).toBeCloseTo(125);
    expect(halfWidth(57)).toBeGreaterThan(25);
    expect(halfWidth(276)).toBeLessThan(6);
  });

  it("puts every bulb on one of the four faces, deterministically", () => {
    const p = bulbPositions(500);
    expect(bulbPositions(500)).toEqual(p);
    for (let k = 0; k < 500; k++) {
      const [x, y, z] = [p[3 * k]!, p[3 * k + 1]!, p[3 * k + 2]!];
      const w = halfWidth(y);
      expect(y).toBeGreaterThanOrEqual(0);
      expect(y).toBeLessThanOrEqual(300);
      expect(Math.max(Math.abs(x), Math.abs(z))).toBeCloseTo(w, 3);
    }
  });

  it("stands on the Champ de Mars by default", () => {
    const [x, y] = eiffelSpot();
    expect(x).toBeCloseTo(-3764, -1);
    expect(y).toBeCloseTo(268, -1);
  });
});
