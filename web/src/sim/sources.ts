// Builds the worker's mover sources from the build. Each layer track (C4 transit, C5 Vélib',
// C6 ambient) registers its source here. Ambient and Vélib' share one per-tile store of mover data
// (C14): nothing is fetched until a frame asks for the tiles around the view.

import { fetchBin, fetchJson } from "../data/source";
import { StationPlacer, loadVelibPlacement } from "../data/velibPlacement";
import { AmbientModel, AmbientSource } from "./ambient";
import { DebugSource } from "./debug";
import { MoverStore } from "./moverdata";
import type { BuildInfo, FromWorker } from "./protocol";
import type { SimSource } from "./sim";
import { TransitSource } from "./transit";
import { RideRouter, VelibSource } from "./velib";

export type Post = (m: FromWorker) => void;

/** Runs first in every frame: starts the store's frame (LRU), and reports its state. */
class StoreSource implements SimSource {
  readonly name = "store";
  private last = 0;
  constructor(
    private readonly store: MoverStore,
    private readonly post: Post,
  ) {}
  write(): void {
    this.store.nextFrame();
    const now = Date.now();
    if (now - this.last < 1000) return;
    this.last = now;
    const s = this.store.stats();
    this.post({
      type: "status",
      key: "moverFiles",
      value: `${s.files} files (${s.loading} loading, ${s.queued} queued), ${(s.bytes / 1e6).toFixed(1)} MB`,
    });
  }
}

async function velib(
  build: BuildInfo,
  store: MoverStore | null,
  post: Post,
): Promise<VelibSource> {
  // Rides follow the bike network when the build has one, else straight lines. Pads: the baked
  // placement, else the raw GBFS point.
  const router = store?.has("bike") ? new RideRouter(store) : null;
  const table = await loadVelibPlacement(build.root, fetchBin);
  const placer = new StationPlacer(table, null);
  const src = new VelibSource(
    build,
    fetchJson,
    router,
    post,
    undefined,
    placer,
  );
  await src.start();
  return src;
}

export async function createSources(
  build: BuildInfo,
  debug: Set<string>,
  post: Post,
): Promise<SimSource[]> {
  const out: SimSource[] = [];
  const store = await MoverStore.open(build, fetchJson, fetchBin).catch(
    (e: unknown) => {
      console.error("[sim] mover store:", e);
      return null;
    },
  );
  if (store) out.push(new StoreSource(store, post));
  if (debug.has("movers")) out.push(new DebugSource());
  const results = await Promise.allSettled([
    TransitSource.load(build, fetchJson, fetchBin),
    velib(build, store, post),
    store
      ? Promise.resolve(
          new AmbientSource(new AmbientModel(build.manifest, store)),
        )
      : Promise.reject(new Error("no mover store")),
  ]);
  for (const r of results) {
    if (r.status === "fulfilled") out.push(r.value);
    else console.error("[sim] source failed:", r.reason);
  }
  return out;
}
