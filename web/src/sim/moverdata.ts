// Ambient mover data of a build: route libraries per mode and tile, demand, pedestrian spawns.
// Loaded once per worker, shared by the ambient source (C6) and the Vélib' router (C5).

import {
  type Demand,
  type Mode,
  type MoverRoutes,
  type PedSpawns,
  moverRoutesPath,
  parseDemand,
  pedsPath,
  readMoverRoutes,
  readPeds,
} from "../data/formats";
import type { BuildInfo } from "./protocol";

export interface MoverData {
  tiles: string[];
  routes: Record<Mode, (MoverRoutes | null)[]>;
  peds: (PedSpawns | null)[];
  demand: Demand | null;
}

const cache = new Map<string, Promise<MoverData>>();

export function loadMoverData(
  build: BuildInfo,
  fetchJson: (url: string) => Promise<unknown>,
  fetchBin: (url: string) => Promise<ArrayBuffer>,
): Promise<MoverData> {
  let p = cache.get(build.root);
  if (!p) {
    p = load(build, fetchJson, fetchBin);
    cache.set(build.root, p);
  }
  return p;
}

async function load(
  build: BuildInfo,
  fetchJson: (url: string) => Promise<unknown>,
  fetchBin: (url: string) => Promise<ArrayBuffer>,
): Promise<MoverData> {
  const m = build.manifest;
  const tiles = m.area.tiles;
  const soft = <T>(p: Promise<T>, what: string): Promise<T | null> =>
    p.catch((e) => {
      console.warn(`[movers] ${what}:`, e);
      return null;
    });
  const routes = {} as Record<Mode, (MoverRoutes | null)[]>;
  const jobs: Promise<unknown>[] = [];
  for (const mode of ["car", "bike", "walk"] as const) {
    const has = m.movers.modes.includes(mode);
    routes[mode] = tiles.map(() => null);
    if (!has) continue;
    tiles.forEach((tile, k) => {
      jobs.push(
        soft(
          fetchBin(build.root + moverRoutesPath(m, mode, tile)).then(
            readMoverRoutes,
          ),
          `${mode}/${tile}`,
        ).then((r) => (routes[mode][k] = r)),
      );
    });
  }
  const peds: (PedSpawns | null)[] = tiles.map(() => null);
  tiles.forEach((tile, k) => {
    jobs.push(
      soft(
        fetchBin(build.root + pedsPath(m, tile)).then(readPeds),
        `peds/${tile}`,
      ).then((p) => (peds[k] = p)),
    );
  });
  let demand: Demand | null = null;
  jobs.push(
    soft(
      fetchJson(build.root + m.movers.demand).then(parseDemand),
      "demand",
    ).then((d) => (demand = d)),
  );
  await Promise.all(jobs);
  return { tiles, routes, peds, demand };
}
