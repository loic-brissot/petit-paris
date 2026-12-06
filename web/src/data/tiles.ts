// Tile streaming: load ground + building LODs by camera distance and view priority, switch LODs
// with hysteresis, and swap the files' materials for the client's shared ones (by group name).

import {
  Box3,
  Frustum,
  Group,
  Matrix4,
  type Material,
  type Mesh,
  type Object3D,
  Vector3,
} from "three";
import { TILE_SIZE, CITY_ORIGIN, tileFromId } from "../geo";
import {
  createTileLoader,
  parseTileGlb,
  type TileGroup,
  type TileKind,
} from "./formats";
import type { Build } from "./source";
import { fetchBin } from "./source";

export type MaterialFor = (group: TileGroup, mesh: Mesh) => Material;

interface TileState {
  id: string;
  box: Box3;
  center: Vector3;
  ground: string | null;
  lods: string[];
  /** Loaded objects by kind ("ground", "lod0", "lod1"…). */
  loaded: Map<TileKind, Group>;
  pending: Set<TileKind>;
  failed: Set<TileKind>;
  want: number; // desired LOD index, -1 = none yet
  /** Tree meshes of the ground file, hidden beyond `treeRange()` (tiny at that distance). */
  trees: Object3D[];
}

export interface TileStats {
  tiles: number;
  loaded: number;
  pending: number;
  bytes: number;
  triangles: number;
}

const MAX_CONCURRENT = 4;
/** Trees show up to this multiple of the near-LOD distance. */
const TREE_RANGE = 1.25;
const HYSTERESIS = 1.15;

/** World (x east, y north) bounds of a tile in three.js space (x, z = −y). */
export function tileBox(id: string, height = 80): Box3 {
  const { i, j } = tileFromId(id);
  const x0 = i * TILE_SIZE - CITY_ORIGIN[0];
  const y0 = j * TILE_SIZE - CITY_ORIGIN[1];
  return new Box3(
    new Vector3(x0, -30, -(y0 + TILE_SIZE)),
    new Vector3(x0 + TILE_SIZE, height, -y0),
  );
}

export class TileStreamer {
  readonly group = new Group();
  private tiles: TileState[];
  private inflight = 0;
  private lastCamera: Parameters<TileStreamer["update"]>[0] | null = null;
  private loader = createTileLoader();
  private frustum = new Frustum();
  private m = new Matrix4();
  private stats: TileStats = {
    tiles: 0,
    loaded: 0,
    pending: 0,
    bytes: 0,
    triangles: 0,
  };
  /** Resolves once every tile's ground and first LOD have loaded (or failed). */
  readonly ready: Promise<void>;
  private resolveReady!: () => void;
  lodNear = 1400;
  onLoad: (() => void) | null = null;

  constructor(
    private readonly build: Build,
    private readonly materialFor: MaterialFor,
  ) {
    this.group.name = "tiles";
    this.tiles = build.manifest.area.tiles.map((id) => {
      const e = build.manifest.tiles[id]!;
      const box = tileBox(id);
      return {
        id,
        box,
        center: box.getCenter(new Vector3()).setY(0),
        ground: e.ground,
        lods: e.buildings,
        loaded: new Map(),
        pending: new Set(),
        failed: new Set(),
        want: -1,
        trees: [],
      };
    });
    this.stats.tiles = this.tiles.length;
    this.ready = new Promise((r) => (this.resolveReady = r));
  }

  /** World three.js bounds of the whole area. */
  areaBox(): Box3 {
    const b = new Box3();
    for (const t of this.tiles) b.union(t.box);
    return b;
  }

  getStats(): TileStats {
    return { ...this.stats };
  }

  /** Re-prioritise and start loads. Call every frame (cheap). */
  update(camera: {
    position: Vector3;
    projectionMatrix: Matrix4;
    matrixWorldInverse: Matrix4;
  }): void {
    this.lastCamera = camera;
    this.frustum.setFromProjectionMatrix(
      this.m.multiplyMatrices(
        camera.projectionMatrix,
        camera.matrixWorldInverse,
      ),
    );
    const queue: {
      t: TileState;
      kind: TileKind;
      file: string;
      prio: number;
    }[] = [];
    for (const t of this.tiles) {
      const d = t.box.distanceToPoint(camera.position);
      // Trees: one draw call per tile and dense; past the near-LOD range they are sub-pixel.
      const treesOn = d < this.lodNear * TREE_RANGE;
      for (const m of t.trees) m.visible = treesOn;
      const visible = this.frustum.intersectsBox(t.box);
      // Desired LOD with hysteresis around the switch distance.
      if (t.lods.length > 0) {
        const near = this.lodNear;
        const cur = t.want;
        let want = d < near ? 0 : 1;
        if (cur === 0 && d < near * HYSTERESIS) want = 0;
        if (cur === 1 && d > near / HYSTERESIS) want = 1;
        t.want = Math.min(want, t.lods.length - 1);
      }
      const prio = d * (visible ? 1 : 4);
      if (t.ground && !t.loaded.has("ground")) {
        queue.push({ t, kind: "ground", file: t.ground, prio: prio * 0.9 });
      }
      if (t.want >= 0) {
        const kind: TileKind = `lod${t.want}`;
        if (!t.loaded.has(kind))
          queue.push({ t, kind, file: t.lods[t.want]!, prio });
        // Also make sure some LOD exists before swapping (coarsest first when far).
      }
      this.applyVisibility(t);
    }
    queue.sort((a, b) => a.prio - b.prio);
    for (const q of queue) {
      if (this.inflight >= MAX_CONCURRENT) break;
      if (q.t.pending.has(q.kind) || q.t.failed.has(q.kind)) continue;
      void this.load(q.t, q.kind, q.file);
    }
    this.checkReady();
  }

  private applyVisibility(t: TileState): void {
    if (t.want < 0) return;
    const wanted = t.loaded.get(`lod${t.want}`);
    for (const [kind, g] of t.loaded) {
      if (kind === "ground") continue;
      // Keep showing the old LOD until the wanted one has arrived.
      g.visible = wanted ? g === wanted : true;
    }
    if (!wanted) {
      // Only one fallback LOD visible at a time.
      let shown = false;
      for (const [kind, g] of t.loaded) {
        if (kind === "ground") continue;
        g.visible = !shown;
        shown = true;
      }
    }
  }

  private async load(
    t: TileState,
    kind: TileKind,
    file: string,
  ): Promise<void> {
    t.pending.add(kind);
    this.inflight++;
    this.stats.pending++;
    try {
      const url = `${this.build.root}tiles/${t.id}/${file}`;
      const buf = await fetchBin(url);
      const { gltf, groups } = await parseTileGlb(buf, kind, t.id, this.loader);
      const g = new Group();
      g.name = `${t.id}:${kind}`;
      for (const [name, mesh] of groups) {
        mesh.material = this.materialFor(name, mesh);
        mesh.matrixAutoUpdate = false;
        mesh.updateMatrix();
        mesh.castShadow = name === "buildings" || name === "trees";
        if (name === "trees") t.trees.push(mesh);
        mesh.receiveShadow = true;
        const idx = mesh.geometry.index;
        this.stats.triangles +=
          (idx ? idx.count : mesh.geometry.getAttribute("position").count) / 3;
        mesh.geometry.computeBoundingSphere();
      }
      for (const child of [...gltf.scene.children]) g.add(child);
      g.matrixAutoUpdate = false;
      t.loaded.set(kind, g);
      this.group.add(g);
      this.stats.loaded++;
      this.stats.bytes += buf.byteLength;
      this.applyVisibility(t);
      this.onLoad?.();
    } catch (e) {
      console.error(`[tiles] ${t.id} ${kind}:`, e);
      t.failed.add(kind);
    } finally {
      t.pending.delete(kind);
      this.inflight--;
      this.stats.pending--;
      this.checkReady();
      // Start the next load right away, not on the next frame: on a throttled or background tab
      // (≈1 fps) per-frame pumping would make the first full view take far longer than the network.
      if (this.lastCamera) this.update(this.lastCamera);
    }
  }

  private checkReady(): void {
    const done = this.tiles.every(
      (t) =>
        (!t.ground || t.loaded.has("ground") || t.failed.has("ground")) &&
        (t.lods.length === 0 ||
          [...t.loaded.keys()].some((k) => k !== "ground") ||
          t.failed.has(`lod${Math.max(t.want, 0)}`)),
    );
    if (done) this.resolveReady();
  }
}
