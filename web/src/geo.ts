// Coordinate and tile conventions. Mirrors pipeline/src/petit_paris/geo.py — keep them in sync.
//
// World space = Lambert-93 (EPSG:2154) metres minus CITY_ORIGIN; x = east, y = north.
// Three.js is y-up, so world (x, y, up) maps to three (x, up, -y).

export const TILE_SIZE = 500;
export const CITY_ORIGIN = [652_000, 6_862_000] as const;

export interface Tile {
  i: number;
  j: number;
}

export const tileId = (t: Tile): string => `${t.i}_${t.j}`;

export function tileFromId(id: string): Tile {
  const [i, j] = id.split("_").map(Number);
  if (
    i === undefined ||
    j === undefined ||
    Number.isNaN(i) ||
    Number.isNaN(j)
  ) {
    throw new Error(`invalid tile id: ${id}`);
  }
  return { i, j };
}

export function tileOfL93(x: number, y: number): Tile {
  return { i: Math.floor(x / TILE_SIZE), j: Math.floor(y / TILE_SIZE) };
}

export function l93ToWorld(x: number, y: number): [number, number] {
  return [x - CITY_ORIGIN[0], y - CITY_ORIGIN[1]];
}

export function worldToThree(
  wx: number,
  wy: number,
  up = 0,
): [number, number, number] {
  return [wx, up, -wy];
}
