// assets/current.json and the world / transit manifests (docs/formats.md §2).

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
  type Json,
  root,
  str,
  strictlyAscending,
} from "./json";

export const DEFAULT_WATER_Z = -4;

export const MODES = ["car", "bike", "walk"] as const;
export type Mode = (typeof MODES)[number];

export const LAYERS = ["world", "transit"] as const;
export type Layer = (typeof LAYERS)[number];
export const LANDMARK_RE = /^[a-z0-9][a-z0-9-]*$/;
/** Tiles per supertile side. */
export const SUPERTILE = 4;

/** One layer's live build: its id and its manifest path, relative to `assets/`. */
export interface LayerRef {
  build: string;
  manifest: string;
}

/**
 * `assets/current.json`, normalized. Schema 2 names a world and a transit build; schema 1 (legacy)
 * names one combined build, which serves as both layers. `paused`: the kill switch fired, show the
 * poster; the layers may then be absent.
 */
export interface Pointer {
  schema: 1 | 2;
  paused: boolean;
  world?: LayerRef;
  transit?: LayerRef;
}

export const worldManifestPath = (build: string): string =>
  `world/v${build}/manifest.json`;
export const transitManifestPath = (build: string): string =>
  `transit/v${build}/manifest.json`;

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

/** `supertiles/{id}/…`: the LOD2 mesh of a 4 × 4 block of tiles. */
export interface SupertileEntry {
  lod2: string | null;
  bytes: number;
}

/** A hero landmark GLB, placed by the client (docs/formats.md §2.3). */
export interface Landmark {
  id: string;
  name: string;
  /** Relative to the world build. */
  glb: string;
  /** Apur footprint id the model stands on, if any. */
  footprint: string | null;
  x: number;
  y: number;
  z: number;
  /** Radians in [0, 2π), CCW from +x seen from above. */
  yaw: number;
  scale: number;
}

export interface Movers {
  modes: Mode[];
  routes: string;
  demand: string;
  peds: string;
}

export interface Transit {
  serviceDays: string[];
  routes: string;
  shapes: string;
  stations: string;
  trips: string;
  tripHours: Record<string, number[]>;
}

/** Optional `terrain` of the world manifest (formats.md §10). Absent: the world is flat. */
export interface TerrainEntry {
  /** `terrain/heights.bin`, relative to the world layer. */
  path: string;
  x0: number;
  y0: number;
  step: number;
  nx: number;
  ny: number;
  /** Metres per stored unit (0.01: the file holds centimetres). */
  scale: number;
  /** Informative: DTM altitude (m) that is world `z = 0`. */
  datum: number;
}

export interface WorldManifest {
  schema: number;
  build: string;
  area: {
    name: string;
    tiles: string[];
    /** World `[xmin, ymin, xmax, ymax]` of the area polygon. Absent: use the tiles' extent. */
    bounds?: [number, number, number, number];
  };
  /** Height of the water surface (m, ≤ 0). Absent in builds before M1.1: use `DEFAULT_WATER_Z`. */
  waterZ?: number;
  /** Absent: flat world, `heightAt = 0`. */
  terrain?: TerrainEntry;
  sources: Source[];
  tiles: Record<string, TileEntry>;
  /** Absent: no LOD2. */
  supertiles?: Record<string, SupertileEntry>;
  landmarks?: Landmark[];
  /** Path of `search/index.json`. Absent: no local search index. */
  search?: string;
  movers: Movers;
}

export interface TransitManifest {
  schema: number;
  build: string;
  sources: Source[];
  calendar: Record<string, DayType>;
  transit: Transit;
}

/**
 * Both layers seen as one manifest (what the client passes around). `build` is the world build;
 * `transitBuild` the transit one. `sources` is the union.
 */
export interface Manifest extends WorldManifest {
  transitBuild: string;
  calendar: Record<string, DayType>;
  transit: Transit;
}

export function parseCurrent(input: unknown): Pointer {
  const o = root(input, [1, 2]);
  if (o.schema === 1) {
    const build = str(o.build, "$.build", BUILD_RE);
    const manifest = str(o.manifest, "$.manifest");
    if (manifest !== `v${build}/manifest.json`) {
      throw fail("$.manifest", "must be v{build}/manifest.json");
    }
    const ref = { build, manifest };
    return { schema: 1, paused: false, world: ref, transit: ref };
  }
  const paused = o.paused ?? false;
  if (typeof paused !== "boolean") throw fail("$.paused", "expected boolean");
  const p: Pointer = { schema: 2, paused };
  if (o.world !== undefined || !paused) {
    const build = str(o.world, "$.world", BUILD_RE);
    p.world = { build, manifest: worldManifestPath(build) };
  }
  if (o.transit !== undefined || !paused) {
    const build = str(o.transit, "$.transit", BUILD_RE);
    p.transit = { build, manifest: transitManifestPath(build) };
  }
  return p;
}

/** Supertile id `{⌊i/4⌋}_{⌊j/4⌋}` of a tile id. */
export function supertileOf(tile: string): string {
  const [i, j] = tile.split("_").map(Number) as [number, number];
  return `${Math.floor(i / SUPERTILE)}_${Math.floor(j / SUPERTILE)}`;
}

function layerOf(o: Json, layer: Layer): void {
  if (o.schema === 2 && o.layer !== layer) {
    throw fail("$.layer", `expected ${layer}, got ${String(o.layer)}`);
  }
  str(o.build, "$.build", BUILD_RE);
}

function sources(o: Json): void {
  arr(o.sources, "$.sources").forEach((s, k) => {
    const p = `$.sources[${k}]`;
    const so = obj(s, p);
    str(so.id, `${p}.id`);
    str(so.fetched, `${p}.fetched`, DATE_RE);
    str(so.licence, `${p}.licence`);
  });
}

/** A schema-2 world manifest, or a schema-1 combined one read as its world part. */
export function parseWorldManifest(input: unknown): WorldManifest {
  const o = root(input, [1, 2]);
  layerOf(o, "world");
  const area = obj(o.area, "$.area");
  str(area.name, "$.area.name");
  if (area.bounds !== undefined) {
    const b = arr(area.bounds, "$.area.bounds", 4).map((v) =>
      num(v, "$.area.bounds[]"),
    );
    if (!(b[0]! < b[2]! && b[1]! < b[3]!))
      throw fail("$.area.bounds", "min must be < max");
  }
  if (o.waterZ !== undefined && num(o.waterZ, "$.waterZ") > 0)
    throw fail("$.waterZ", "must be <= 0");
  if (o.terrain !== undefined) {
    const t = obj(o.terrain, "$.terrain");
    str(t.path, "$.terrain.path");
    for (const key of ["x0", "y0", "datum"]) num(t[key], `$.terrain.${key}`);
    if (num(t.step, "$.terrain.step") <= 0)
      throw fail("$.terrain.step", "must be > 0");
    if (num(t.scale, "$.terrain.scale") <= 0)
      throw fail("$.terrain.scale", "must be > 0");
    int(t.nx, "$.terrain.nx", 2);
    int(t.ny, "$.terrain.ny", 2);
  }
  const areaTiles = arr(area.tiles, "$.area.tiles").map((t, k) =>
    str(t, `$.area.tiles[${k}]`, TILE_RE),
  );
  sources(o);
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
  if (o.supertiles !== undefined) {
    const sts = obj(o.supertiles, "$.supertiles");
    const want = [...new Set(areaTiles.map(supertileOf))].sort().join();
    if (Object.keys(sts).sort().join() !== want)
      throw fail("$.supertiles", "keys must be the supertiles of area.tiles");
    for (const [sid, e] of Object.entries(sts)) {
      const p = `$.supertiles.${sid}`;
      const eo = obj(e, p);
      if (!("lod2" in eo)) throw fail(`${p}.lod2`, "missing");
      if (eo.lod2 !== null) str(eo.lod2, `${p}.lod2`);
      int(eo.bytes, `${p}.bytes`, 0);
    }
  }
  if (o.landmarks !== undefined) {
    const seen = new Set<string>();
    arr(o.landmarks, "$.landmarks").forEach((lm, k) => {
      const p = `$.landmarks[${k}]`;
      const lo = obj(lm, p);
      const id = str(lo.id, `${p}.id`, LANDMARK_RE);
      if (seen.has(id)) throw fail(`${p}.id`, `duplicate ${id}`);
      seen.add(id);
      str(lo.name, `${p}.name`);
      str(lo.glb, `${p}.glb`);
      if (!("footprint" in lo)) throw fail(`${p}.footprint`, "missing");
      if (lo.footprint !== null) str(lo.footprint, `${p}.footprint`);
      for (const key of ["x", "y", "z"]) num(lo[key], `${p}.${key}`);
      const yaw = num(lo.yaw, `${p}.yaw`);
      if (!(yaw >= 0 && yaw < 2 * Math.PI))
        throw fail(`${p}.yaw`, "must be in [0, 2π)");
      if (num(lo.scale, `${p}.scale`) <= 0)
        throw fail(`${p}.scale`, "must be > 0");
    });
  }
  if (o.search !== undefined) str(o.search, "$.search");
  const mv = obj(o.movers, "$.movers");
  arr(mv.modes, "$.movers.modes").forEach((m, k) =>
    oneOf(m, `$.movers.modes[${k}]`, MODES),
  );
  for (const key of ["routes", "demand", "peds"])
    str(mv[key], `$.movers.${key}`);
  return o as unknown as WorldManifest;
}

/** A schema-2 transit manifest, or a schema-1 combined one read as its transit part. */
export function parseTransitManifest(input: unknown): TransitManifest {
  const o = root(input, [1, 2]);
  layerOf(o, "transit");
  sources(o);
  const calendar = obj(o.calendar, "$.calendar");
  for (const [day, dt] of Object.entries(calendar)) {
    str(day, "$.calendar key", DATE_RE);
    oneOf(dt, `$.calendar.${day}`, DAY_TYPES);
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
  return o as unknown as TransitManifest;
}

/** The client's combined view of a world and a transit manifest. */
export function mergeManifests(
  world: WorldManifest,
  transit: TransitManifest,
): Manifest {
  const ids = new Set(world.sources.map((s) => s.id));
  return {
    ...world,
    transitBuild: transit.build,
    sources: [
      ...world.sources,
      ...transit.sources.filter((s) => !ids.has(s.id)),
    ],
    calendar: transit.calendar,
    transit: transit.transit,
  };
}

/** A schema-1 combined manifest (legacy), as the merged view. */
export function parseManifest(input: unknown): Manifest {
  const o = root(input, [1]);
  return mergeManifests(parseWorldManifest(o), parseTransitManifest(o));
}

export const tripsPath = (
  m: Pick<TransitManifest, "transit">,
  serviceDay: string,
  hour: number,
): string =>
  m.transit.trips
    .replace("{serviceDay}", serviceDay)
    .replace("{HH}", String(hour).padStart(2, "0"));

export const moverRoutesPath = (
  m: Pick<WorldManifest, "movers">,
  mode: Mode,
  tile: string,
): string => m.movers.routes.replace("{mode}", mode).replace("{tile}", tile);

export const pedsPath = (
  m: Pick<WorldManifest, "movers">,
  tile: string,
): string => m.movers.peds.replace("{tile}", tile);

/** Day type of a service day: the manifest calendar, else Mon–Fri / Sat / Sun without holidays. */
export function dayTypeOf(
  m: Pick<TransitManifest, "calendar">,
  serviceDay: string,
): DayType {
  const known = m.calendar[serviceDay];
  if (known) return known;
  const dow = new Date(`${serviceDay}T12:00:00Z`).getUTCDay();
  return dow === 0 ? "sunday_holiday" : dow === 6 ? "saturday" : "weekday";
}
