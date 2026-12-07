// Terrain heightfield (docs/formats.md §10). Mirrors pipeline/src/petit_paris/formats/terrain.py.

import { type BinInput, BinReader, FormatError } from "./binary";
import type { TerrainEntry } from "./manifest";

export const TERRAIN_PATH = "terrain/heights.bin";

/** A decoded heightfield. `heights[j * nx + i]` (cm of world z, absolute) is the sample at
 * `(x0 + i·step, y0 + j·step)`: row 0 is the southern row, column 0 the western column. */
export interface Terrain {
  x0: number;
  y0: number;
  step: number;
  nx: number;
  ny: number;
  /** Metres per stored unit. */
  scale: number;
  datum: number;
  heights: Int16Array;
}

/** Decode `terrain/heights.bin` (row deltas summed back to absolute heights). */
export function readHeights(input: BinInput): {
  nx: number;
  ny: number;
  heights: Int16Array;
} {
  const r = new BinReader(input, "PPTH", 2);
  const nx = r.u32(0);
  const ny = r.u32(1);
  if (nx < 2 || ny < 2) throw new FormatError("nx and ny must be >= 2");
  const delta = r.i16Array(nx * ny);
  r.end();
  const heights = new Int16Array(nx * ny);
  for (let j = 0; j < ny; j++) {
    let acc = 0;
    for (let i = 0; i < nx; i++) {
      acc += delta[j * nx + i]!;
      if (acc < -32768 || acc > 32767)
        throw new FormatError("decoded height outside the int16 range");
      heights[j * nx + i] = acc;
    }
  }
  return { nx, ny, heights };
}

/** The file's heights with the manifest's grid. `nx`, `ny` must match the header. */
export function readTerrain(input: BinInput, entry: TerrainEntry): Terrain {
  const { nx, ny, heights } = readHeights(input);
  if (nx !== entry.nx || ny !== entry.ny)
    throw new FormatError(
      `file is ${nx}x${ny}, manifest says ${entry.nx}x${entry.ny}`,
    );
  const { x0, y0, step, scale, datum } = entry;
  return { x0, y0, step, nx, ny, scale, datum, heights };
}

/**
 * World z (metres) of the ground at world `(x, y)`: the normative `heightAt` (formats.md §10.2).
 * Bilinear between the four surrounding samples, `(x, y)` clamped to the grid. `null` (a world with
 * no terrain) is flat: 0.
 */
export function heightAt(
  terrain: Terrain | null | undefined,
  x: number,
  y: number,
): number {
  if (!terrain) return 0;
  const { nx, ny, heights: h } = terrain;
  const u = Math.min(Math.max((x - terrain.x0) / terrain.step, 0), nx - 1);
  const v = Math.min(Math.max((y - terrain.y0) / terrain.step, 0), ny - 1);
  const i = Math.min(Math.floor(u), nx - 2);
  const j = Math.min(Math.floor(v), ny - 2);
  const fx = u - i;
  const fy = v - j;
  const a = j * nx + i;
  const south = h[a]! * (1 - fx) + h[a + 1]! * fx;
  const north = h[a + nx]! * (1 - fx) + h[a + nx + 1]! * fx;
  return (south * (1 - fy) + north * fy) * terrain.scale;
}
