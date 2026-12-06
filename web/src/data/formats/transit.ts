// Transit formats (docs/formats.md §4). Mirrors pipeline/src/petit_paris/formats/transit.py.

import { type BinInput, BinReader } from "./binary";
import {
  arr,
  fail,
  int,
  num,
  obj,
  oneOf,
  root,
  str,
  strictlyAscending,
} from "./json";

const COLOR_RE = /^#[0-9a-f]{6}$/;

export interface Route {
  id: string;
  short: string;
  long: string;
  mode: "metro" | "rer";
  color: string;
  textColor: string;
}

export interface Station {
  id: string;
  name: string;
  x: number;
  y: number;
  routes: number[];
}

export function parseRoutes(input: unknown): Route[] {
  return arr(root(input).routes, "$.routes").map((r, k) => {
    const p = `$.routes[${k}]`;
    const o = obj(r, p);
    for (const key of ["id", "short", "long"]) str(o[key], `${p}.${key}`);
    oneOf(o.mode, `${p}.mode`, ["metro", "rer"] as const);
    str(o.color, `${p}.color`, COLOR_RE);
    str(o.textColor, `${p}.textColor`, COLOR_RE);
    return o as unknown as Route;
  });
}

export function parseStations(input: unknown): Station[] {
  return arr(root(input).stations, "$.stations").map((s, k) => {
    const p = `$.stations[${k}]`;
    const o = obj(s, p);
    str(o.id, `${p}.id`);
    str(o.name, `${p}.name`);
    num(o.x, `${p}.x`);
    num(o.y, `${p}.y`);
    strictlyAscending(
      arr(o.routes, `${p}.routes`).map((r) => int(r, `${p}.routes[]`, 0)),
      `${p}.routes`,
    );
    return o as unknown as Station;
  });
}

/** `transit/shapes.bin`. Shape k spans `[vertexOffset[k], vertexOffset[k+1])` of `xyz` (×3) and `dist`. */
export interface Shapes {
  count: number;
  vertexOffset: Uint32Array;
  route: Uint16Array;
  xyz: Float32Array;
  dist: Float32Array;
  ids: string[];
}

export function readShapes(input: BinInput): Shapes {
  const r = new BinReader(input, "PPSH", 2);
  const n = r.u32(0);
  const v = r.u32(1);
  const shapes: Shapes = {
    count: n,
    vertexOffset: r.offsets(n, v),
    route: r.u16Array(n),
    xyz: r.f32Array(3 * v),
    dist: r.f32Array(v),
    ids: r.strings(),
  };
  r.end();
  if (shapes.ids.length !== n) throw fail("shapes.bin", "ids count mismatch");
  return shapes;
}

/** `transit/{serviceDay}/{HH}.bin`. Trip k's stops span `[stopOffset[k], stopOffset[k+1])`. */
export interface Trips {
  count: number;
  serviceDay: string;
  hour: number;
  tripKey: Uint32Array;
  stopOffset: Uint32Array;
  route: Uint16Array;
  shape: Uint16Array;
  headsign: Uint16Array;
  /** GTFS direction_id, NONE_U8 if absent. */
  direction: Uint8Array;
  stopDist: Float32Array;
  /** Service-day seconds. */
  arr: Int32Array;
  dep: Int32Array;
  /** Index in stations.json, NONE_U16 if none. */
  station: Uint16Array;
  headsigns: string[];
}

export function readTrips(input: BinInput): Trips {
  const r = new BinReader(input, "PPTR", 4);
  const t = r.u32(0);
  const n = r.u32(1);
  const day = r.u32(2);
  const serviceDay = `${String(Math.floor(day / 10000)).padStart(4, "0")}-${String(
    Math.floor(day / 100) % 100,
  ).padStart(2, "0")}-${String(day % 100).padStart(2, "0")}`;
  const trips: Trips = {
    count: t,
    serviceDay,
    hour: r.u32(3),
    tripKey: r.u32Array(t),
    stopOffset: r.offsets(t, n),
    route: r.u16Array(t),
    shape: r.u16Array(t),
    headsign: r.u16Array(t),
    direction: r.u8Array(t),
    stopDist: r.f32Array(n),
    arr: r.i32Array(n),
    dep: r.i32Array(n),
    station: r.u16Array(n),
    headsigns: r.strings(),
  };
  r.end();
  return trips;
}
