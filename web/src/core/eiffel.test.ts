import { describe, expect, it } from "vitest";
import { eiffelLights } from "./eiffel";
import { localToEpoch } from "./time";

const at = (d: string, h: number, m = 0, s = 0) => localToEpoch(d, h, m) + s;

describe("Eiffel Tower lights (toureiffel.paris schedule)", () => {
  it("is dark by day", () => {
    expect(eiffelLights(at("2026-12-06", 13))).toEqual({
      golden: false,
      sparkle: null,
    });
  });

  it("sparkles on the hour once lit, for 5 minutes (winter: sunset ~16:55)", () => {
    // 17:00 is before nightfall: no sparkle yet.
    expect(eiffelLights(at("2026-12-06", 17, 2)).sparkle).toBeNull();
    expect(eiffelLights(at("2026-12-06", 18, 0, 30)).sparkle).toBe(30);
    expect(eiffelLights(at("2026-12-06", 18, 4, 59)).sparkle).toBe(299);
    expect(eiffelLights(at("2026-12-06", 18, 5)).sparkle).toBeNull();
    expect(eiffelLights(at("2026-12-06", 18, 5)).golden).toBe(true);
  });

  it("goes off at midnight outside summer, with a last sparkle alone", () => {
    expect(eiffelLights(at("2026-12-06", 23, 59)).golden).toBe(true);
    const last = eiffelLights(at("2026-12-07", 0, 1));
    expect(last).toEqual({ golden: false, sparkle: 60 });
    expect(eiffelLights(at("2026-12-07", 1, 0, 10))).toEqual({
      golden: false,
      sparkle: null,
    });
  });

  it("runs until 1:00 in summer (sunset ~21:55: first sparkle at 23:00)", () => {
    expect(eiffelLights(at("2026-07-10", 22, 1)).sparkle).toBeNull();
    expect(eiffelLights(at("2026-07-10", 23, 1)).sparkle).toBe(60);
    expect(eiffelLights(at("2026-07-11", 0, 30)).golden).toBe(true);
    expect(eiffelLights(at("2026-07-11", 1, 2))).toEqual({
      golden: false,
      sparkle: 120,
    });
    expect(eiffelLights(at("2026-07-11", 2, 0, 5)).sparkle).toBeNull();
  });
});
