// Live feed files (docs/formats.md §6). Mirrors pipeline/src/petit_paris/formats/live.py.

import { arr, fail, int, nullable, num, obj, root, str } from "./json";

/** `[id, code, name, x, y, capacity]`; capacity 0 = station left the feed (indices are append-only). */
export type VelibStation = [string, string, string, number, number, number];

export interface VelibStations {
  schema: 1;
  fetched: number;
  stations: VelibStation[];
}

export interface VelibLatest {
  schema: 1;
  t: number;
  fetched: number;
  /** `[mech, ebike, docks]` per station index, null if absent from station_status. */
  s: ([number, number, number] | null)[];
}

export interface VelibHistory {
  schema: 1;
  fetched: number;
  /** `[t, station, dMech, dEbike]`, sorted by (t, station). */
  e: [number, number, number, number][];
}

export interface WeatherCurrent {
  time: number;
  interval: number;
  temperature_2m: number | null;
  precipitation: number | null;
  cloud_cover: number | null;
  visibility: number | null;
  weather_code: number | null;
  is_day: number | null;
}

export interface Weather {
  schema: 1;
  fetched: number;
  current: WeatherCurrent;
}

function base(input: unknown): Record<string, unknown> {
  const o = root(input);
  int(o.fetched, "$.fetched", 0);
  return o;
}

export function parseVelibStations(input: unknown): VelibStations {
  const o = base(input);
  arr(o.stations, "$.stations").forEach((s, k) => {
    const p = `$.stations[${k}]`;
    const row = arr(s, p, 6);
    str(row[0], `${p}[0] id`);
    str(row[1], `${p}[1] code`);
    str(row[2], `${p}[2] name`);
    num(row[3], `${p}[3] x`);
    num(row[4], `${p}[4] y`);
    int(row[5], `${p}[5] capacity`, 0);
  });
  return o as unknown as VelibStations;
}

export function parseVelibLatest(input: unknown): VelibLatest {
  const o = base(input);
  int(o.t, "$.t", 0);
  arr(o.s, "$.s").forEach((s, k) => {
    if (s !== null)
      arr(s, `$.s[${k}]`, 3).forEach((v, c) => int(v, `$.s[${k}][${c}]`, 0));
  });
  return o as unknown as VelibLatest;
}

export function parseVelibHistory(input: unknown): VelibHistory {
  const o = base(input);
  let prevT = -1;
  let prevS = -1;
  arr(o.e, "$.e").forEach((e, k) => {
    const p = `$.e[${k}]`;
    const row = arr(e, p, 4);
    const t = int(row[0], `${p}[0] t`, 0);
    const s = int(row[1], `${p}[1] station`, 0);
    if (
      int(row[2], `${p}[2] dMech`) === 0 &&
      int(row[3], `${p}[3] dEbike`) === 0
    ) {
      throw fail(p, "both deltas are 0");
    }
    if (t < prevT || (t === prevT && s < prevS)) {
      throw fail(p, "events must be sorted by (t, station)");
    }
    prevT = t;
    prevS = s;
  });
  return o as unknown as VelibHistory;
}

export function parseWeather(input: unknown): Weather {
  const o = base(input);
  const c = obj(o.current, "$.current");
  int(c.time, "$.current.time", 0);
  int(c.interval, "$.current.interval", 0);
  for (const key of [
    "temperature_2m",
    "precipitation",
    "cloud_cover",
    "visibility",
  ]) {
    nullable(num, c[key], `$.current.${key}`);
  }
  nullable(int, c.weather_code, "$.current.weather_code");
  nullable(int, c.is_day, "$.current.is_day");
  return o as unknown as Weather;
}

/** `live/velib/history/{YYYY-MM-DD}/{HH}.json` (UTC) for an epoch second. */
export function velibHistoryPath(tUtc: number): string {
  const iso = new Date(tUtc * 1000).toISOString(); // YYYY-MM-DDTHH:…Z
  return `live/velib/history/${iso.slice(0, 10)}/${iso.slice(11, 13)}.json`;
}
