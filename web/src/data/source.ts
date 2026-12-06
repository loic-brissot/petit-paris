// Resolve the live build (assets/current.json → world + transit manifests) and fetch its files.

import type { DataSource } from "../config";
import {
  type Manifest,
  mergeManifests,
  parseCurrent,
  parseTransitManifest,
  parseWorldManifest,
} from "./formats";

export interface Build {
  source: DataSource;
  /** Both layers as one view (`manifest.build` is the world build). */
  manifest: Manifest;
  /** URL prefix of the world build's files (world manifest paths are relative to it). */
  root: string;
  /** URL prefix of the transit build's files (`manifest.transit` paths are relative to it). */
  transitRoot: string;
  /** URL prefix under which `live/…` paths resolve. */
  liveRoot: string;
  /** Tried when a live file is missing under `liveRoot` (the demo's samples). */
  liveFallback?: string;
  /** True when this is the bundled demo build, not a published one. */
  demo: boolean;
}

/** `assets/current.json` says the site is paused (kill switch): show the poster, load nothing. */
export class PausedError extends Error {
  override name = "PausedError";
  constructor() {
    super("site paused");
  }
}

export class FetchError extends Error {
  override name = "FetchError";
  constructor(
    readonly url: string,
    readonly status: number,
  ) {
    super(`${url}: HTTP ${status}`);
  }
}

async function get(
  url: string,
  cache: RequestCache = "default",
): Promise<Response> {
  const r = await fetch(url, { cache });
  if (!r.ok) throw new FetchError(url, r.status);
  return r;
}

export const fetchJson = async (
  url: string,
  cache?: RequestCache,
): Promise<unknown> => (await get(url, cache)).json();

export const fetchBin = async (url: string): Promise<ArrayBuffer> =>
  (await get(url)).arrayBuffer();

const dirOf = (path: string): string =>
  path.slice(0, path.lastIndexOf("/") + 1);

async function resolveBuild(src: DataSource): Promise<Build> {
  if (src.layout === "flat") {
    // World build at `{root}`, transit build at `{root}transit/` (the fixtures' layout).
    const transitRoot = `${src.root}transit/`;
    const [world, transit] = await Promise.all([
      fetchJson(`${src.root}manifest.json`, "no-cache").then(
        parseWorldManifest,
      ),
      fetchJson(`${transitRoot}manifest.json`, "no-cache").then(
        parseTransitManifest,
      ),
    ]);
    return {
      source: src,
      manifest: mergeManifests(world, transit),
      root: src.root,
      transitRoot,
      liveRoot: src.root,
      demo: src.name === "demo",
    };
  }
  const assets = `${src.root}assets/`;
  const current = parseCurrent(
    await fetchJson(`${assets}current.json`, "no-cache"),
  );
  if (current.paused) throw new PausedError();
  const w = current.world!;
  const t = current.transit!;
  // Manifests are immutable: the browser may keep them (and every tile) across days.
  // Schema 1 (legacy) names one combined manifest for both layers: fetch it once.
  const wj = fetchJson(assets + w.manifest);
  const tj = t.manifest === w.manifest ? wj : fetchJson(assets + t.manifest);
  const [world, transit] = await Promise.all([
    wj.then(parseWorldManifest),
    tj.then(parseTransitManifest),
  ]);
  if (world.build !== w.build || transit.build !== t.build)
    throw new Error("manifest build mismatch");
  return {
    source: src,
    manifest: mergeManifests(world, transit),
    root: assets + dirOf(w.manifest),
    transitRoot: assets + dirOf(t.manifest),
    liveRoot: src.root,
    demo: false,
  };
}

/** Whether the source's pointer says paused now (for the poster's re-check). */
export async function isPaused(src: DataSource): Promise<boolean> {
  if (src.layout === "flat") return false;
  return parseCurrent(
    await fetchJson(`${src.root}assets/current.json`, "no-cache"),
  ).paused;
}

/** The current build of a source, or of its fallback when none is published yet. */
export async function loadBuild(src: DataSource): Promise<Build> {
  try {
    return await resolveBuild(src);
  } catch (e) {
    if (!src.fallback || e instanceof PausedError) throw e;
    console.warn(
      `[data] ${src.name} unavailable (${String(e)}), using ${src.fallback.name}`,
    );
    const b = await resolveBuild(src.fallback);
    // Live feeds may be published before the first pipeline build: keep trying them first.
    return { ...b, liveRoot: src.root, liveFallback: b.liveRoot };
  }
}
