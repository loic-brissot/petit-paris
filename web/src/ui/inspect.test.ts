import { describe, expect, it } from "vitest";
import { formatField } from "./inspect";

describe("formatField", () => {
  it("formats eta, speed, distances and flags in both languages", () => {
    expect(formatField("fr", "eta", 30)).toBe("< 1 min");
    expect(formatField("en", "eta", 150)).toBe("3 min");
    expect(formatField("en", "speed", 17)).toBe("17 km/h");
    expect(formatField("fr", "remaining", 1540)).toBe("1.5 km");
    expect(formatField("en", "remaining", 344)).toBe("340 m");
    expect(formatField("fr", "atStop", 0)).toBeNull();
    expect(formatField("fr", "delay", "schedule")).toBe("théoriques");
    expect(formatField("en", "nextStop", null)).toBeNull();
  });
});
