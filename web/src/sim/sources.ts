// Builds the worker's mover sources from the build. Each layer track (C4 transit, C5 Vélib',
// C6 ambient) registers its source here.

import { fetchBin, fetchJson } from "../data/source";
import { DebugSource } from "./debug";
import type { BuildInfo, FromWorker } from "./protocol";
import type { SimSource } from "./sim";
import { TransitSource } from "./transit";

export type Post = (m: FromWorker) => void;

export async function createSources(
  build: BuildInfo,
  debug: Set<string>,
  post: Post,
): Promise<SimSource[]> {
  void post;
  const out: SimSource[] = [];
  if (debug.has("movers")) out.push(new DebugSource());
  const results = await Promise.allSettled([
    TransitSource.load(build, fetchJson, fetchBin),
  ]);
  for (const r of results) {
    if (r.status === "fulfilled") out.push(r.value);
    else console.error("[sim] source failed:", r.reason);
  }
  return out;
}
