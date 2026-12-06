import { describe, expect, it } from "vitest";
import { sunPosition } from "./sun";

describe("sunPosition (Paris)", () => {
  // References: NOAA solar calculator.
  it("winter solstice noon: low in the south", () => {
    const p = sunPosition(Date.UTC(2026, 11, 21, 11, 51) / 1000);
    expect(p.altitude).toBeCloseTo(17.7, 0);
    expect(Math.abs(p.azimuth - 180)).toBeLessThan(2);
  });
  it("summer solstice noon: high in the south", () => {
    const p = sunPosition(Date.UTC(2026, 5, 21, 11, 52) / 1000);
    expect(p.altitude).toBeCloseTo(64.6, 0);
  });
  it("sunrise at the equinox is in the east, near 0°", () => {
    const p = sunPosition(Date.UTC(2026, 2, 20, 5, 59) / 1000);
    expect(Math.abs(p.altitude)).toBeLessThan(1.5);
    expect(p.azimuth).toBeGreaterThan(80);
    expect(p.azimuth).toBeLessThan(100);
  });
  it("is below the horizon at midnight", () => {
    expect(sunPosition(Date.UTC(2026, 11, 6, 23) / 1000).altitude).toBeLessThan(
      -50,
    );
  });
});
