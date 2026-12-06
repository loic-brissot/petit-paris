// Ambient mover formats (docs/formats.md §5). Mirrors pipeline/src/petit_paris/formats/movers.py.

import { type BinInput, BinReader, FormatError } from "./binary";
import {
  DAY_TYPES,
  type DayType,
  TILE_RE,
  arr,
  fail,
  int,
  num,
  obj,
  root,
  str,
} from "./json";
import { MODES, type Mode } from "./manifest";

export const PERIODS = ["night", "amPeak", "midday", "pmPeak"] as const;
export const DEMAND_MODES = ["car", "bike"] as const;
export type DemandMode = (typeof DEMAND_MODES)[number];

/** `movers/{mode}/{tile}.bin`. Route k spans `[vertexOffset[k], vertexOffset[k+1])` of `xy` (×2) and `dist`. */
export interface MoverRoutes {
  count: number;
  mode: Mode;
  tileI: number;
  tileJ: number;
  vertexOffset: Uint32Array;
  xy: Float32Array;
  dist: Float32Array;
  /** Base speed, m/s. */
  speed: Float32Array;
  /** 4 per route: night, amPeak, midday, pmPeak. */
  speedFactor: Float32Array;
  weight: Float32Array;
  /** Walk: spawn index in peds/{tile}.bin. Car/bike: NONE_U32. */
  origin: Uint32Array;
}

export function readMoverRoutes(input: BinInput): MoverRoutes {
  const r = new BinReader(input, "PPMR", 5);
  const mode = MODES[r.u32(0)];
  if (mode === undefined) throw new FormatError(`bad mode ${r.u32(0)}`);
  const n = r.u32(3);
  const v = r.u32(4);
  const routes: MoverRoutes = {
    count: n,
    mode,
    tileI: r.i32(1),
    tileJ: r.i32(2),
    vertexOffset: r.offsets(n, v),
    xy: r.f32Array(2 * v),
    dist: r.f32Array(v),
    speed: r.f32Array(n),
    speedFactor: r.f32Array(4 * n),
    weight: r.f32Array(n),
    origin: r.u32Array(n),
  };
  r.end();
  return routes;
}

/** `peds/{tile}.bin`. */
export interface PedSpawns {
  count: number;
  tileI: number;
  tileJ: number;
  xy: Float32Array;
  /** 72 per point: `[dayType * 24 + hour]`, departures per hour. */
  rate: Float32Array;
  /** 0 station entrance, 1 POI. */
  kind: Uint8Array;
}

export function readPeds(input: BinInput): PedSpawns {
  const r = new BinReader(input, "PPPS", 3);
  const n = r.u32(2);
  const peds: PedSpawns = {
    count: n,
    tileI: r.i32(0),
    tileJ: r.i32(1),
    xy: r.f32Array(2 * n),
    rate: r.f32Array(72 * n),
    kind: r.u8Array(n),
  };
  r.end();
  return peds;
}

export interface Demand {
  schema: 1;
  hourPeriod: number[];
  tiles: string[];
  /** `rates[mode][dayType][tileIndex][localHour]`, departures per hour. */
  rates: Record<DemandMode, Record<DayType, number[][]>>;
}

export function parseDemand(input: unknown): Demand {
  const o = root(input);
  arr(o.hourPeriod, "$.hourPeriod", 24).forEach((p, h) => {
    if (int(p, `$.hourPeriod[${h}]`, 0) > 3)
      throw fail(`$.hourPeriod[${h}]`, "expected 0..3");
  });
  const tiles = arr(o.tiles, "$.tiles").map((t) =>
    str(t, "$.tiles[]", TILE_RE),
  );
  const rates = obj(o.rates, "$.rates");
  for (const mode of DEMAND_MODES) {
    const byDay = obj(rates[mode], `$.rates.${mode}`);
    for (const dt of DAY_TYPES) {
      const p = `$.rates.${mode}.${dt}`;
      arr(byDay[dt], p, tiles.length).forEach((row, t) =>
        arr(row, `${p}[${t}]`, 24).forEach((v, h) =>
          num(v, `${p}[${t}][${h}]`, 0),
        ),
      );
    }
  }
  return o as unknown as Demand;
}
