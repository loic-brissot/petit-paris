// Resolve the live build (assets/current.json → manifest) and fetch its files.

import type { DataSource } from "../config";
import { type Manifest, parseCurrent, parseManifest } from "./formats";

export interface Build {
  source: DataSource;
  manifest: Manifest;
  /** URL prefix of the build's files (manifest paths are relative to it). */
  root: string;
  /** URL prefix under which `live/…` paths resolve. */
  liveRoot: string;
  /** Tried when a live file is missing under `liveRoot` (the demo's samples). */
  liveFallback?: string;
  /** True when this is the bundled demo build, not a published one. */
  demo: boolean;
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

async function resolveBuild(src: DataSource): Promise<Build> {
  if (src.layout === "flat") {
    const manifest = parseManifest(
      await fetchJson(`${src.root}manifest.json`, "no-cache"),
    );
    return {
      source: src,
      manifest,
      root: src.root,
      liveRoot: src.root,
      demo: src.name === "demo",
    };
  }
  const current = parseCurrent(
    await fetchJson(`${src.root}assets/current.json`, "no-cache"),
  );
  const path = current.manifest;
  const root = `${src.root}assets/${path.slice(0, path.lastIndexOf("/") + 1)}`;
  const manifest = parseManifest(await fetchJson(`${src.root}assets/${path}`));
  if (manifest.build !== current.build)
    throw new Error("manifest build mismatch");
  return { source: src, manifest, root, liveRoot: src.root, demo: false };
}

/** The current build of a source, or of its fallback when none is published yet. */
export async function loadBuild(src: DataSource): Promise<Build> {
  try {
    return await resolveBuild(src);
  } catch (e) {
    if (!src.fallback) throw e;
    console.warn(
      `[data] ${src.name} unavailable (${String(e)}), using ${src.fallback.name}`,
    );
    const b = await resolveBuild(src.fallback);
    // Live feeds may be published before the first pipeline build: keep trying them first.
    return { ...b, liveRoot: src.root, liveFallback: b.liveRoot };
  }
}
