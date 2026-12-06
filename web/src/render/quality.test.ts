import { describe, expect, it } from "vitest";
import { FrameProbe, type GpuInfo, guessTier } from "./quality";

const gpu = (renderer: string, mobile: boolean): GpuInfo => ({
  renderer,
  mobile,
  webgl2: true,
  maxTexture: 8192,
  dpr: mobile ? 3 : 2,
});

describe("quality tiers", () => {
  it("starts the budget phones on medium", () => {
    expect(guessTier(gpu("Apple GPU", true))).toBe("medium"); // iPhone 12
    expect(guessTier(gpu("Mali-G78", true))).toBe("medium"); // Pixel 6a
  });

  it("starts old or software GPUs on low, desktops on high", () => {
    expect(guessTier(gpu("Mali-G52", true))).toBe("low");
    expect(guessTier(gpu("Google SwiftShader", false))).toBe("low");
    expect(guessTier(gpu("ANGLE (Apple, Apple M2, OpenGL 4.1)", false))).toBe(
      "high",
    );
  });

  it("steps down when the probe's median frame is too slow", () => {
    const p = new FrameProbe(100);
    for (let k = 0; k < 10; k++) p.sample(30);
    expect(p.done).toBe(true);
    expect(p.verdict("medium")).toBe("low");
    expect(p.verdict("high")).toBe("medium");
    const q = new FrameProbe(100);
    for (let k = 0; k < 10; k++) q.sample(12);
    expect(q.verdict("high")).toBeNull();
  });
});
