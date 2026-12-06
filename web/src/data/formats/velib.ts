// Vélib' station placement (docs/formats.md §8). Mirrors pipeline/src/petit_paris/formats/velib.py.

import { type BinInput, BinReader, FormatError } from "./binary";

/** Fixed path, relative to `assets/v{build}/`. Optional: not listed in the manifest. */
export const VELIB_PLACEMENT_PATH = "velib/placement.bin";

/** `velib/placement.bin`. Row k is station `ids[k]` (GBFS `station_id`). */
export interface VelibPlacement {
  count: number;
  /** Sorted, unique. */
  ids: string[];
  /** 2 per station: world x, y of the pad centre. */
  xy: Float32Array;
  /** Pad long axis in radians, [0, π), CCW from +x (east). */
  yaw: Float32Array;
}

export function readVelibPlacement(input: BinInput): VelibPlacement {
  const r = new BinReader(input, "PPVP", 1);
  const n = r.u32(0);
  const ids = r.strings();
  if (ids.length !== n)
    throw new FormatError(`${ids.length} ids, header says ${n}`);
  const p = { count: n, ids, xy: r.f32Array(2 * n), yaw: r.f32Array(n) };
  r.end();
  return p;
}
