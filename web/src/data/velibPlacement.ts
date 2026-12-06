// Vélib' pad poses (docs/formats.md §8): the baked table when it has the station, else the raw GBFS
// point aligned to the nearest street of the client's street graph.

import { FetchError } from "./source";
import {
  type VelibPlacement,
  VELIB_PLACEMENT_PATH,
  readVelibPlacement,
} from "./formats";

export interface PadPose {
  /** World x, y of the pad centre. */
  x: number;
  y: number;
  /** Pad long axis, radians in [0, π), CCW from +x (east). */
  yaw: number;
}

/** Fetch `velib/placement.bin` of a build. Null when the build has none (it is optional) or it is unreadable. */
export async function loadVelibPlacement(
  root: string,
  fetchBin: (url: string) => Promise<ArrayBuffer>,
): Promise<VelibPlacement | null> {
  try {
    return readVelibPlacement(await fetchBin(root + VELIB_PLACEMENT_PATH));
  } catch (e) {
    if (!(e instanceof FetchError && e.status === 404))
      console.warn("[velib] placement:", e);
    return null;
  }
}

/** Nearest street segment lookup over a uniform grid. */
export class StreetSnapper {
  static readonly CELL = 50;
  private seg: number[] = []; // x0, y0, x1, y1 per segment
  private grid = new Map<number, number[]>();

  get size(): number {
    return this.seg.length / 4;
  }

  /** Add the polyline `xy[2a … 2b)` (vertex range, as in a route library). */
  addPolyline(xy: ArrayLike<number>, a: number, b: number): void {
    for (let v = a; v + 1 < b; v++) {
      const x0 = xy[2 * v]!;
      const y0 = xy[2 * v + 1]!;
      const x1 = xy[2 * v + 2]!;
      const y1 = xy[2 * v + 3]!;
      if (x0 === x1 && y0 === y1) continue;
      const k = this.seg.length / 4;
      this.seg.push(x0, y0, x1, y1);
      const C = StreetSnapper.CELL;
      // Cells touched by the bounding box (segments are short: edges split at junctions).
      for (
        let i = Math.floor(Math.min(x0, x1) / C);
        i <= Math.floor(Math.max(x0, x1) / C);
        i++
      )
        for (
          let j = Math.floor(Math.min(y0, y1) / C);
          j <= Math.floor(Math.max(y0, y1) / C);
          j++
        ) {
          const key = StreetSnapper.key(i, j);
          const cell = this.grid.get(key);
          if (cell) cell.push(k);
          else this.grid.set(key, [k]);
        }
    }
  }

  private static key(i: number, j: number): number {
    return i * 100_003 + j;
  }

  /**
   * Bearing of the nearest segment within `maxDist`, as an axis in [0, π) CCW from +x, or null.
   * Ties break on the lower segment index, so the result is deterministic.
   */
  yawAt(x: number, y: number, maxDist = 40): number | null {
    const C = StreetSnapper.CELL;
    const r = Math.ceil(maxDist / C);
    const cx = Math.floor(x / C);
    const cy = Math.floor(y / C);
    let best = -1;
    let bestD = maxDist * maxDist;
    for (let i = cx - r; i <= cx + r; i++)
      for (let j = cy - r; j <= cy + r; j++)
        for (const k of this.grid.get(StreetSnapper.key(i, j)) ?? []) {
          const d = this.dist2(k, x, y);
          if (d < bestD || (d === bestD && best >= 0 && k < best)) {
            bestD = d;
            best = k;
          }
        }
    if (best < 0) return null;
    const s = this.seg;
    const yaw = Math.atan2(
      s[4 * best + 3]! - s[4 * best + 1]!,
      s[4 * best + 2]! - s[4 * best]!,
    );
    return ((yaw % Math.PI) + Math.PI) % Math.PI;
  }

  private dist2(k: number, x: number, y: number): number {
    const s = this.seg;
    const x0 = s[4 * k]!;
    const y0 = s[4 * k + 1]!;
    const dx = s[4 * k + 2]! - x0;
    const dy = s[4 * k + 3]! - y0;
    const t = Math.max(
      0,
      Math.min(1, ((x - x0) * dx + (y - y0) * dy) / (dx * dx + dy * dy)),
    );
    return (x - x0 - t * dx) ** 2 + (y - y0 - t * dy) ** 2;
  }
}

/** Resolves a station's pad pose. */
export class StationPlacer {
  private index = new Map<string, number>();

  constructor(
    private readonly table: VelibPlacement | null,
    private readonly streets: StreetSnapper | null,
  ) {
    table?.ids.forEach((id, k) => this.index.set(id, k));
  }

  /** Baked pose when the table has `id`, else the raw point aligned to the nearest street (yaw 0 if none). */
  place(id: string, x: number, y: number): PadPose {
    const k = this.index.get(id);
    if (k !== undefined && this.table)
      return {
        x: this.table.xy[2 * k]!,
        y: this.table.xy[2 * k + 1]!,
        yaw: this.table.yaw[k]!,
      };
    return { x, y, yaw: this.streets?.yawAt(x, y) ?? 0 };
  }
}
