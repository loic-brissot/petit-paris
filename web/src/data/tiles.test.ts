import { describe, expect, it } from "vitest";
import { coarser, evictionOrder, FAR_RATIO, priority, tileBox } from "./tiles";

describe("tile levels", () => {
  it("switches with hysteresis around the limit", () => {
    expect(coarser(false, 1500, 1400)).toBe(false); // under limit × 1.15
    expect(coarser(false, 1700, 1400)).toBe(true);
    expect(coarser(true, 1300, 1400)).toBe(true); // over limit / 1.15
    expect(coarser(true, 1100, 1400)).toBe(false);
  });

  it("puts LOD2 at about 4 km on the medium tier", () => {
    expect(1400 * FAR_RATIO).toBeCloseTo(4000);
  });

  it("prefers big-on-screen files, and on-screen over off-screen", () => {
    expect(priority(350, 500, true)).toBeGreaterThan(priority(350, 2000, true));
    expect(priority(350, 500, true)).toBeGreaterThan(priority(350, 500, false));
    expect(priority(1400, 4000, true)).toBeGreaterThan(
      priority(350, 4000, true),
    );
    expect(Number.isFinite(priority(350, 0, true))).toBe(true);
  });

  it("evicts the least recently used first, only as much as needed", () => {
    const p = (lastUsed: number, gpuBytes: number) => ({ lastUsed, gpuBytes });
    const a = p(5, 10);
    const b = p(1, 10);
    const c = p(3, 10);
    expect(evictionOrder([a, b, c], 15)).toEqual([b, c]);
    expect(evictionOrder([a, b, c], 0)).toEqual([]);
  });

  it("boxes a tile in three.js space (z = −y)", () => {
    const b = tileBox("1301_13722");
    expect(b.min.x).toBe(1301 * 500 - 652000);
    expect(b.max.z).toBe(-(13722 * 500 - 6862000));
    expect(b.max.x - b.min.x).toBe(500);
  });
});
