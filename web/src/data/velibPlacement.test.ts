import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { FetchError } from "./source";
import { readVelibPlacement } from "./formats";
import {
  StationPlacer,
  StreetSnapper,
  loadVelibPlacement,
} from "./velibPlacement";

const FIXTURES = new URL("../../../fixtures/", import.meta.url);
const fixtureBin = (): ArrayBuffer => {
  const b = readFileSync(new URL("velib/placement.bin", FIXTURES));
  return b.buffer.slice(
    b.byteOffset,
    b.byteOffset + b.byteLength,
  ) as ArrayBuffer;
};

// An east–west street and a north–south one crossing at the origin, as route-library vertices.
const streets = (): StreetSnapper => {
  const s = new StreetSnapper();
  s.addPolyline(new Float32Array([-100, 0, 100, 0]), 0, 2);
  s.addPolyline(new Float32Array([0, -100, 0, 100]), 0, 2);
  return s;
};

describe("StreetSnapper", () => {
  it("returns the nearest street's bearing as an axis in [0, π)", () => {
    const s = streets();
    expect(s.yawAt(50, 3)).toBeCloseTo(0);
    expect(s.yawAt(3, 50)).toBeCloseTo(Math.PI / 2);
    const reversed = new StreetSnapper();
    reversed.addPolyline(new Float32Array([100, 0, -100, 0]), 0, 2); // westbound: atan2 = π
    expect(reversed.yawAt(0, 2)).toBeCloseTo(0);
  });

  it("follows a diagonal and finds nothing out of range", () => {
    const s = new StreetSnapper();
    s.addPolyline(new Float32Array([0, 0, 100, 100]), 0, 2);
    expect(s.yawAt(50, 52)).toBeCloseTo(Math.PI / 4);
    expect(s.yawAt(500, 500)).toBeNull();
    expect(s.yawAt(0, 60)).toBeNull(); // 42 m from the line, past the 40 m snap
  });
});

describe("StationPlacer", () => {
  const table = readVelibPlacement(fixtureBin());

  it("uses the baked pose when the table has the station", () => {
    const p = new StationPlacer(table, streets()).place("213688169", 0, 0);
    expect(p).toEqual({ x: -457.5, y: 118.25, yaw: 0.5 });
  });

  it("falls back to the raw point aligned to the nearest street", () => {
    const p = new StationPlacer(table, streets()).place("new", 60, 4);
    expect(p.x).toBe(60);
    expect(p.y).toBe(4);
    expect(p.yaw).toBeCloseTo(0);
    expect(
      new StationPlacer(null, streets()).place("a", 4, 60).yaw,
    ).toBeCloseTo(Math.PI / 2);
  });

  it("uses yaw 0 with no street graph or no street nearby", () => {
    expect(new StationPlacer(null, null).place("a", 9, 9)).toEqual({
      x: 9,
      y: 9,
      yaw: 0,
    });
    expect(new StationPlacer(null, streets()).place("a", 500, 500).yaw).toBe(0);
  });
});

describe("loadVelibPlacement", () => {
  it("reads the table, and tolerates a build without one", async () => {
    const ok = await loadVelibPlacement("r/", async (url) => {
      expect(url).toBe("r/velib/placement.bin");
      return fixtureBin();
    });
    expect(ok?.ids).toEqual(["213688169", "516709288"]);
    const missing = await loadVelibPlacement("r/", async (url) => {
      throw new FetchError(url, 404);
    });
    expect(missing).toBeNull();
  });
});
