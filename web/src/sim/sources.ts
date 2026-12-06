// Builds the worker's mover sources from the build. Each layer track (C4 transit, C5 Vélib',
// C6 ambient) registers its source here.

import type { BuildInfo, FromWorker } from "./protocol";
import { DebugSource } from "./debug";
import type { SimSource } from "./sim";

export type Post = (m: FromWorker) => void;

export async function createSources(
  build: BuildInfo,
  debug: Set<string>,
  post: Post,
): Promise<SimSource[]> {
  void build;
  void post;
  const out: SimSource[] = [];
  if (debug.has("movers")) out.push(new DebugSource());
  return out;
}
