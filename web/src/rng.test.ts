import { describe, expect, it } from "vitest";
import { hashSeed, mulberry32 } from "./rng";

describe("deterministic rng", () => {
  it("is reproducible for the same seed", () => {
    const a = mulberry32(42);
    const b = mulberry32(42);
    for (let i = 0; i < 100; i++) expect(a()).toBe(b());
  });

  it("stays in [0, 1)", () => {
    const r = mulberry32(hashSeed("2026-12-06:1304_13723:0"));
    for (let i = 0; i < 10_000; i++) {
      const v = r();
      expect(v).toBeGreaterThanOrEqual(0);
      expect(v).toBeLessThan(1);
    }
  });

  it("hashes keys stably", () => {
    expect(hashSeed("petit-paris")).toBe(hashSeed("petit-paris"));
    expect(hashSeed("a")).not.toBe(hashSeed("b"));
  });
});
