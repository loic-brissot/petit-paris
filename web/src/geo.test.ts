import { describe, expect, it } from "vitest";
import {
  CITY_ORIGIN,
  TILE_SIZE,
  l93ToWorld,
  tileFromId,
  tileId,
  tileOfL93,
  worldToThree,
} from "./geo";

describe("geo conventions (must match pipeline/src/petit_paris/geo.py)", () => {
  it("keeps the origin on the tile grid", () => {
    expect(CITY_ORIGIN[0] % TILE_SIZE).toBe(0);
    expect(CITY_ORIGIN[1] % TILE_SIZE).toBe(0);
  });

  it("matches the pipeline's tile for a known point", () => {
    expect(tileOfL93(652_000, 6_861_999.9)).toEqual({ i: 1304, j: 13723 });
  });

  it("round-trips tile ids", () => {
    expect(tileFromId(tileId({ i: 1304, j: 13723 }))).toEqual({
      i: 1304,
      j: 13723,
    });
    expect(() => tileFromId("nope")).toThrow();
  });

  it("maps north to -z in three space", () => {
    const [wx, wy] = l93ToWorld(652_100, 6_862_200);
    expect(worldToThree(wx, wy, 5)).toEqual([100, 5, -200]);
  });
});
