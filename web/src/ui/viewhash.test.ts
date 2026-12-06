import { describe, expect, it } from "vitest";
import { formatView, parseView, rigOfView, viewOfRig } from "./viewhash";

describe("view hash", () => {
  it("round-trips a view", () => {
    const v = { x: -355, y: 245, width: 1200, yaw: 270, pitch: 45 };
    expect(parseView(formatView(v))).toEqual(v);
    expect(formatView(v)).toBe("#-355,245,1200,270,45");
  });

  it("rounds and wraps the heading", () => {
    expect(
      formatView({ x: 1.4, y: -2.6, width: 300.5, yaw: -90.2, pitch: 30.4 }),
    ).toBe("#1,-3,301,270,30");
  });

  it("rejects anything else", () => {
    for (const h of [
      "",
      "#",
      "#1,2,3,4",
      "#a,2,3,4,5",
      "#1,2,0,4,5",
      "#1,2,3,4,5,6",
    ])
      expect(parseView(h)).toBeNull();
  });

  it("maps world y north to three.js −z and degrees to radians", () => {
    const r = rigOfView({ x: 10, y: 20, width: 500, yaw: 90, pitch: 40 });
    expect(r.z).toBe(-20);
    expect(r.yaw).toBeCloseTo(Math.PI / 2);
    const back = viewOfRig(r);
    expect(back.y).toBe(20);
    expect(back.yaw).toBeCloseTo(90);
  });
});
