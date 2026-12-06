// assets/current.json and assets/v{build}/manifest.json (docs/formats.md §2).

import {
  BUILD_RE,
  DATE_RE,
  DAY_TYPES,
  type DayType,
  TILE_RE,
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

export const DEFAULT_WATER_Z = -4;

export const MODES = ["car", "bike", "walk"] as const;
export type Mode = (typeof MODES)[number];

export interface Current {
  schema: 1;
  build: string;
  manifest: string;
}

export interface Source {
  id: string;
  fetched: string;
  licence: string;
}

export interface TileEntry {
  buildings: string[];
  ground: string | null;
  bytes: number;
}

export interface Manifest {
  schema: 1;
  build: string;
  area: { name: string; tiles: string[] };
  /** Height of the water surface (m, ≤ 0). Absent in builds before M1.1: use `DEFAULT_WATER_Z`. */
  waterZ?: number;
  sources: Source[];
  calendar: Record<string, DayType>;
  tiles: Record<string, TileEntry>;
  transit: {
    serviceDays: string[];
    routes: string;
    shapes: string;
    stations: string;
    trips: string;
    tripHours: Record<string, number[]>;
  };
  movers: { modes: Mode[]; routes: string; demand: string; peds: string };
}

export function parseCurrent(input: unknown): Current {
  const o = root(input);
  const build = str(o.build, "$.build", BUILD_RE);
  if (str(o.manifest, "$.manifest") !== `v${build}/manifest.json`) {
    throw fail("$.manifest", "must be v{build}/manifest.json");
  }
  return o as unknown as Current;
}

export function parseManifest(input: unknown): Manifest {
  const o = root(input);
  str(o.build, "$.build", BUILD_RE);
  const area = obj(o.area, "$.area");
  str(area.name, "$.area.name");
  if (o.waterZ !== undefined && num(o.waterZ, "$.waterZ") > 0)
    throw fail("$.waterZ", "must be <= 0");
  const areaTiles = arr(area.tiles, "$.area.tiles").map((t, k) =>
    str(t, `$.area.tiles[${k}]`, TILE_RE),
  );
  arr(o.sources, "$.sources").forEach((s, k) => {
    const p = `$.sources[${k}]`;
    const so = obj(s, p);
    str(so.id, `${p}.id`);
    str(so.fetched, `${p}.fetched`, DATE_RE);
    str(so.licence, `${p}.licence`);
  });
  const calendar = obj(o.calendar, "$.calendar");
  for (const [day, dt] of Object.entries(calendar)) {
    str(day, "$.calendar key", DATE_RE);
    oneOf(dt, `$.calendar.${day}`, DAY_TYPES);
  }
  const tiles = obj(o.tiles, "$.tiles");
  const keys = Object.keys(tiles).sort();
  if (keys.join() !== [...areaTiles].sort().join()) {
    throw fail("$.tiles", "keys must equal area.tiles");
  }
  for (const [tid, e] of Object.entries(tiles)) {
    const p = `$.tiles.${tid}`;
    const eo = obj(e, p);
    arr(eo.buildings, `${p}.buildings`).forEach((b, k) =>
      str(b, `${p}.buildings[${k}]`),
    );
    if (!("ground" in eo)) throw fail(`${p}.ground`, "missing");
    if (eo.ground !== null) str(eo.ground, `${p}.ground`);
    int(eo.bytes, `${p}.bytes`, 0);
  }
  const tr = obj(o.transit, "$.transit");
  const days = arr(tr.serviceDays, "$.transit.serviceDays").map((d, k) =>
    str(d, `$.transit.serviceDays[${k}]`, DATE_RE),
  );
  strictlyAscending(days, "$.transit.serviceDays");
  for (const d of days) {
    if (!(d in calendar)) throw fail("$.calendar", `missing service day ${d}`);
  }
  for (const key of ["routes", "shapes", "stations", "trips"]) {
    str(tr[key], `$.transit.${key}`);
  }
  for (const [d, hs] of Object.entries(
    obj(tr.tripHours, "$.transit.tripHours"),
  )) {
    const p = `$.transit.tripHours.${d}`;
    if (!days.includes(d)) throw fail(p, "not a service day");
    strictlyAscending(
      arr(hs, p).map((h) => int(h, `${p}[]`, 0)),
      p,
    );
  }
  const mv = obj(o.movers, "$.movers");
  arr(mv.modes, "$.movers.modes").forEach((m, k) =>
    oneOf(m, `$.movers.modes[${k}]`, MODES),
  );
  for (const key of ["routes", "demand", "peds"])
    str(mv[key], `$.movers.${key}`);
  return o as unknown as Manifest;
}

export const tripsPath = (
  m: Manifest,
  serviceDay: string,
  hour: number,
): string =>
  m.transit.trips
    .replace("{serviceDay}", serviceDay)
    .replace("{HH}", String(hour).padStart(2, "0"));

export const moverRoutesPath = (
  m: Manifest,
  mode: Mode,
  tile: string,
): string => m.movers.routes.replace("{mode}", mode).replace("{tile}", tile);

export const pedsPath = (m: Manifest, tile: string): string =>
  m.movers.peds.replace("{tile}", tile);

/** Day type of a service day: the manifest calendar, else Mon–Fri / Sat / Sun without holidays. */
export function dayTypeOf(m: Manifest, serviceDay: string): DayType {
  const known = m.calendar[serviceDay];
  if (known) return known;
  const dow = new Date(`${serviceDay}T12:00:00Z`).getUTCDay();
  return dow === 0 ? "sunday_holiday" : dow === 6 ? "saturday" : "weekday";
}
