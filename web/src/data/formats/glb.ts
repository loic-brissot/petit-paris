// Tile GLBs (docs/formats.md §3): loader setup and convention checks. Meshes come from the pipeline.

import type { Mesh, Object3D } from "three";
import { type GLTF, GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import { MeshoptDecoder } from "three/addons/libs/meshopt_decoder.module.js";
import { FormatError } from "./binary";

export type TileKind = `lod${number}` | "ground";
export const TILE_GROUPS = {
  lod: ["buildings"],
  ground: ["ground", "water", "trees"],
} as const;
export type TileGroup = "buildings" | "ground" | "water" | "trees";

/** A GLTFLoader able to read every tile file (meshopt + quantization). Reuse one instance. */
export function createTileLoader(): GLTFLoader {
  return new GLTFLoader().setMeshoptDecoder(MeshoptDecoder);
}

export interface TileGltf {
  gltf: GLTF;
  /** Group name → mesh (its material is the one to replace by name). */
  groups: Map<TileGroup, Mesh>;
}

/** Parse a tile GLB and check its conventions. Throws FormatError when they don't hold. */
export async function parseTileGlb(
  buffer: ArrayBuffer,
  kind: TileKind,
  tile: string,
  loader: GLTFLoader = createTileLoader(),
): Promise<TileGltf> {
  const gltf = await loader.parseAsync(buffer, "");
  const extras = (gltf.asset.extras as { petitParis?: unknown } | undefined)
    ?.petitParis;
  const want = { schema: 1, tile, kind };
  if (JSON.stringify(extras) !== JSON.stringify(want)) {
    throw new FormatError(
      `asset.extras.petitParis mismatch: ${JSON.stringify(extras)}`,
    );
  }
  const allowed: readonly string[] =
    TILE_GROUPS[kind === "ground" ? "ground" : "lod"];
  const groups = new Map<TileGroup, Mesh>();
  for (const child of gltf.scene.children as Object3D[]) {
    const mesh = child as Mesh;
    const name = mesh.name;
    if (
      !mesh.isMesh ||
      !allowed.includes(name) ||
      groups.has(name as TileGroup)
    ) {
      throw new FormatError(`node ${name}: bad or duplicate group for ${kind}`);
    }
    const material = Array.isArray(mesh.material) ? undefined : mesh.material;
    if (material?.name !== name)
      throw new FormatError(`${name}: material name`);
    const geom = mesh.geometry;
    for (const attr of ["position", "normal", "color"]) {
      if (!geom.getAttribute(attr))
        throw new FormatError(`${name}: missing ${attr}`);
    }
    if (geom.getAttribute("color").itemSize !== 4)
      throw new FormatError(`${name}: COLOR_0 VEC4`);
    if (!geom.index) throw new FormatError(`${name}: not indexed`);
    groups.set(name as TileGroup, mesh);
  }
  return { gltf, groups };
}
