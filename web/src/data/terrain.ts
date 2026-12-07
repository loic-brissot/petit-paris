// Loads the world's heightfield (docs/formats.md §10) once at startup. A build without `terrain`
// is flat, and so is one whose file can't be read: the world still shows, just without relief.

import { type Manifest, readTerrain, type Terrain } from "./formats";

/** The decoded terrain of a build, or null (flat) when the manifest has none or the file fails. */
export async function loadTerrain(
  manifest: { terrain?: Manifest["terrain"] },
  root: string,
  fetchBin: (url: string) => Promise<ArrayBuffer>,
): Promise<Terrain | null> {
  const entry = manifest.terrain;
  if (!entry) return null;
  try {
    return readTerrain(await fetchBin(root + entry.path), entry);
  } catch (e) {
    console.warn("[terrain] unavailable, the world stays flat:", e);
    return null;
  }
}
