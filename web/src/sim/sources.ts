// Builds the worker's mover sources from the build. Each layer track (C4 transit, C5 Vélib',
// C6 ambient) registers its source here.

import { fetchBin, fetchJson } from "../data/source";
import {
  StationPlacer,
  StreetSnapper,
  loadVelibPlacement,
} from "../data/velibPlacement";
import { AmbientModel, AmbientSource } from "./ambient";
import { DebugSource } from "./debug";
import { PolylineGraph } from "./graph";
import { loadMoverData } from "./moverdata";
import type { BuildInfo, FromWorker } from "./protocol";
import type { SimSource } from "./sim";
import { TransitSource } from "./transit";
import { VelibSource } from "./velib";

export type Post = (m: FromWorker) => void;

async function velib(build: BuildInfo, post: Post): Promise<VelibSource> {
  // Rides follow the bike network when the build has one, else straight lines.
  const data = await loadMoverData(build, fetchJson, fetchBin).catch(
    () => null,
  );
  let graph: PolylineGraph | null = null;
  for (const r of data?.routes.bike ?? []) {
    if (!r) continue;
    graph ??= new PolylineGraph();
    for (let k = 0; k < r.count; k++)
      graph.addPolyline(r.xy, r.vertexOffset[k]!, r.vertexOffset[k + 1]!);
  }
  // Pads: the baked placement, else the raw point aligned to the nearest drive or bike street.
  const streets = new StreetSnapper();
  for (const mode of ["bike", "car"] as const)
    for (const r of data?.routes[mode] ?? [])
      for (let k = 0; k < (r?.count ?? 0); k++)
        streets.addPolyline(
          r!.xy,
          r!.vertexOffset[k]!,
          r!.vertexOffset[k + 1]!,
        );
  const table = await loadVelibPlacement(build.root, fetchBin);
  const placer = new StationPlacer(table, streets.size ? streets : null);
  const src = new VelibSource(build, fetchJson, graph, post, undefined, placer);
  await src.start();
  return src;
}

async function ambient(build: BuildInfo): Promise<AmbientSource> {
  const data = await loadMoverData(build, fetchJson, fetchBin);
  return new AmbientSource(new AmbientModel(build.manifest, data));
}

export async function createSources(
  build: BuildInfo,
  debug: Set<string>,
  post: Post,
): Promise<SimSource[]> {
  const out: SimSource[] = [];
  if (debug.has("movers")) out.push(new DebugSource());
  const results = await Promise.allSettled([
    TransitSource.load(build, fetchJson, fetchBin),
    velib(build, post),
    ambient(build),
  ]);
  for (const r of results) {
    if (r.status === "fulfilled") out.push(r.value);
    else console.error("[sim] source failed:", r.reason);
  }
  return out;
}
