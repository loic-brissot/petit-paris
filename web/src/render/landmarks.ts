// Hero landmarks (docs/formats.md §2.3): hand-modelled GLBs in local space, placed by the manifest
// transform and drawn at every LOD. All of them are merged into one mesh, so they cost one draw call
// at the overview, and the mesh dissolves in once they have all arrived.

import {
  BufferAttribute,
  type BufferGeometry,
  Group,
  Matrix4,
  Mesh,
  Quaternion,
  Vector3,
} from "three";
import { mergeGeometries } from "three/addons/utils/BufferGeometryUtils.js";
import { createTileLoader, type Landmark, parseTileGlb } from "../data/formats";
import { type Build, fetchBin } from "../data/source";
import { Fader } from "./fade";
import { tileMaterial } from "./materials";

const Y = new Vector3(0, 1, 0);

/** translate(x, z, −y) · rotateY(yaw) · scale(scale), in glTF / three.js space. */
export function landmarkMatrix(lm: Landmark): Matrix4 {
  return new Matrix4().compose(
    new Vector3(lm.x, lm.z, -lm.y),
    new Quaternion().setFromAxisAngle(Y, lm.yaw),
    new Vector3(lm.scale, lm.scale, lm.scale),
  );
}

/** Plain float copies of the attributes (packed GLBs quantize them), ready to transform and merge. */
function toFloat(g: BufferGeometry): BufferGeometry {
  for (const name of Object.keys(g.attributes)) {
    if (!["position", "normal", "color"].includes(name)) {
      g.deleteAttribute(name);
      continue;
    }
    const a = g.getAttribute(name);
    const out = new Float32Array(a.count * a.itemSize);
    const get = [a.getX, a.getY, a.getZ, a.getW];
    for (let i = 0; i < a.count; i++)
      for (let c = 0; c < a.itemSize; c++)
        out[i * a.itemSize + c] = get[c]!.call(a, i);
    g.setAttribute(name, new BufferAttribute(out, a.itemSize));
  }
  return g;
}

export class LandmarkLayer {
  readonly group = new Group();
  private fader: Fader | null = null;
  /** World x/y (east/north) and name of each placed landmark, for the night effects. */
  placed: Landmark[] = [];

  constructor() {
    this.group.name = "landmarks";
  }

  /** Fetch, place and merge every hero landmark of the build. Failures are logged and skipped. */
  async load(build: Build): Promise<void> {
    const list = build.manifest.landmarks ?? [];
    if (list.length === 0) return;
    const loader = createTileLoader();
    const parts = await Promise.all(
      list.map(async (lm) => {
        try {
          const buf = await fetchBin(build.root + lm.glb);
          const { groups } = await parseTileGlb(buf, "landmark", lm.id, loader);
          const mesh = groups.get("landmarks")!;
          mesh.updateMatrix();
          const world = landmarkMatrix(lm).multiply(mesh.matrix);
          this.placed.push(lm);
          return toFloat(mesh.geometry.clone()).applyMatrix4(world);
        } catch (e) {
          console.error(`[landmarks] ${lm.id}:`, e);
          return null;
        }
      }),
    );
    const geos = parts.filter((g): g is BufferGeometry => g !== null);
    if (geos.length === 0) return;
    const merged = geos.length === 1 ? geos[0]! : mergeGeometries(geos);
    if (!merged) throw new Error("landmarks: cannot merge geometries");
    for (const g of geos) if (g !== merged) g.dispose();
    merged.computeBoundingSphere();
    const mesh = new Mesh(merged, tileMaterial("landmarks"));
    mesh.name = "landmarks";
    mesh.castShadow = true;
    mesh.receiveShadow = true;
    mesh.matrixAutoUpdate = false;
    this.group.add(mesh);
    this.fader = new Fader(mesh, [{ mesh, group: "landmarks" }]);
    this.fader.target = 1;
  }

  update(dt: number): void {
    this.fader?.step(dt);
  }
}
