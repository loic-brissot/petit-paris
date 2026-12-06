// Tile streaming at city scale (docs/M2-PLAN.md §3).
//
// Three levels: per tile, `lod0` within `lodNear` of the camera (the budget governor moves it) and
// `lod1` beyond, over the tile's ground; per supertile (4 × 4 tiles), `lod2` beyond `lodFar`, which
// replaces all its tiles' buildings and ground at once. A level stays on screen until the one that
// replaces it has loaded, then the two dissolve into each other (render/fade.ts), so nothing pops.
//
// Loads go through one priority queue, rebuilt every frame: the files the view needs, largest on
// screen first (off-screen ones last). Past the fog's far plane nothing is drawn or loaded. Decoded
// meshes are held up to a GPU-memory cap; past it the least recently used hidden ones are dropped
// (they come back from the HTTP cache).

import {
  Box3,
  Frustum,
  Group,
  Matrix4,
  type Mesh,
  type Object3D,
  Vector3,
} from "three";
import { CITY_ORIGIN, TILE_SIZE, tileFromId } from "../geo";
import { Fader, type FadeMesh } from "../render/fade";
import { tileMaterial } from "../render/materials";
import {
  createTileLoader,
  parseTileGlb,
  supertileOf,
  type TileKind,
} from "./formats";
import type { Build } from "./source";
import { fetchBin } from "./source";

export interface TileStats {
  tiles: number;
  supertiles: number;
  loaded: number;
  pending: number;
  /** Bytes downloaded so far (decoded GLB bytes). */
  bytes: number;
  /** Decoded mesh bytes held now. */
  gpuBytes: number;
  triangles: number;
  evicted: number;
}

export interface StreamCamera {
  position: Vector3;
  projectionMatrix: Matrix4;
  matrixWorldInverse: Matrix4;
}

const MAX_CONCURRENT = 6;
/** Tries per file, and the first back-off (doubling). */
const MAX_TRIES = 3;
const RETRY_MS = 4000;
/** Trees show up to this multiple of the near-LOD distance. */
const TREE_RANGE = 1.25;
const HYSTERESIS = 1.15;
/** `lodFar` = this × `lodNear`: 1.4 km → 4 km on the medium tier, and the governor scales both. */
export const FAR_RATIO = 4000 / 1400;
/** Priority factor for files outside the view frustum (needed when the camera turns). */
const OFFSCREEN = 0.25;
/** Box height: tall enough for every tile building (hero landmarks are drawn apart). */
const BOX_TOP = 120;

/** World (x east, y north) bounds of a tile in three.js space (x, z = −y). */
export function tileBox(id: string, height = BOX_TOP): Box3 {
  const { i, j } = tileFromId(id);
  const x0 = i * TILE_SIZE - CITY_ORIGIN[0];
  const y0 = j * TILE_SIZE - CITY_ORIGIN[1];
  return new Box3(
    new Vector3(x0, -30, -(y0 + TILE_SIZE)),
    new Vector3(x0 + TILE_SIZE, height, -y0),
  );
}

/**
 * Which level a region shows, with hysteresis: switch to the coarser level past `limit × H`, back
 * to the finer one under `limit / H`.
 */
export function coarser(current: boolean, d: number, limit: number): boolean {
  return current ? d > limit / HYSTERESIS : d > limit * HYSTERESIS;
}

/** Load priority: apparent size (box radius over distance), lower off screen. */
export function priority(radius: number, d: number, onScreen: boolean): number {
  return (radius / Math.max(d, 1)) * (onScreen ? 1 : OFFSCREEN);
}

/** Least recently used first, among the parts that may go; stop once `excess` bytes are freed. */
export function evictionOrder<T extends { lastUsed: number; gpuBytes: number }>(
  candidates: T[],
  excess: number,
): T[] {
  const out: T[] = [];
  let freed = 0;
  for (const p of [...candidates].sort((a, b) => a.lastUsed - b.lastUsed)) {
    if (freed >= excess) break;
    out.push(p);
    freed += p.gpuBytes;
  }
  return out;
}

type PartState = "idle" | "loading" | "ready" | "failed";

/** One GLB file: its load state, its meshes once loaded, and its fade. */
class Part {
  state: PartState = "idle";
  fader: Fader | null = null;
  gpuBytes = 0;
  triangles = 0;
  lastUsed = 0;
  /** Failed loads so far, and when the next try may start (performance.now ms). */
  failures = 0;
  retryAt = 0;
  /** On screen when loaded (the level the region shows). */
  shown = false;
  trees: Object3D[] = [];
  constructor(
    readonly url: string,
    readonly kind: TileKind,
    readonly owner: string,
  ) {}
  get ready(): boolean {
    return this.state === "ready";
  }
  /** Loaded, or given up on. */
  get settled(): boolean {
    return this.state === "ready" || this.state === "failed";
  }
}

interface TileState {
  id: string;
  box: Box3;
  ground: Part | null;
  lods: Part[];
  /** LOD index on screen (-1: none yet) and the one wanted. */
  shown: number;
  want: number;
}

interface SuperState {
  id: string;
  box: Box3;
  lod2: Part | null;
  /** The build has LOD2 for it (`supertiles` in the manifest). */
  hasLod2: boolean;
  tiles: TileState[];
  /** LOD2 wanted, and LOD2 on screen (else the tiles). */
  far: boolean;
  showFar: boolean;
}

export class TileStreamer {
  readonly group = new Group();
  private supers: SuperState[];
  private parts: Part[] = [];
  private inflight = 0;
  private frame = 0;
  private last = 0;
  private lastCamera: StreamCamera | null = null;
  private loader = createTileLoader();
  private frustum = new Frustum();
  private m = new Matrix4();
  private bytes = 0;
  private evicted = 0;
  private tileRadius: number;
  private superRadius: number;
  /** Resolves once the first view has loaded everything it wants (or failed). */
  readonly ready: Promise<void>;
  private resolveReady!: () => void;
  /** Camera distance under which tiles use lod0 (metres). */
  lodNear = 1400;
  /** Beyond this camera distance nothing is drawn or loaded: the fog's far plane. */
  viewFar = Infinity;
  /** Cap on decoded mesh bytes held (LRU eviction beyond it). */
  memoryCap = 400e6;
  onLoad: (() => void) | null = null;

  constructor(private readonly build: Build) {
    this.group.name = "tiles";
    const m = build.manifest;
    const byId = new Map<string, SuperState>();
    for (const id of m.area.tiles) {
      const e = m.tiles[id]!;
      const t: TileState = {
        id,
        box: tileBox(id),
        ground: e.ground
          ? this.part(`${build.root}tiles/${id}/${e.ground}`, "ground", id)
          : null,
        lods: e.buildings.map((f, k) =>
          this.part(`${build.root}tiles/${id}/${f}`, `lod${k}`, id),
        ),
        shown: -1,
        want: -1,
      };
      const sid = supertileOf(id);
      let s = byId.get(sid);
      if (!s) {
        const se = m.supertiles?.[sid];
        s = {
          id: sid,
          box: new Box3(),
          lod2: se?.lod2
            ? this.part(
                `${build.root}supertiles/${sid}/${se.lod2}`,
                "lod2",
                sid,
              )
            : null,
          hasLod2: se !== undefined,
          tiles: [],
          far: false,
          showFar: false,
        };
        byId.set(sid, s);
      }
      s.tiles.push(t);
      s.box.union(t.box);
    }
    this.supers = [...byId.values()];
    const size = (b: Box3) => b.getSize(new Vector3()).length() / 2;
    this.tileRadius = size(tileBox(m.area.tiles[0] ?? "0_0"));
    this.superRadius = this.tileRadius * 4;
    this.ready = new Promise((r) => (this.resolveReady = r));
  }

  get lodFar(): number {
    return this.lodNear * FAR_RATIO;
  }

  private part(url: string, kind: TileKind, owner: string): Part {
    const p = new Part(url, kind, owner);
    this.parts.push(p);
    return p;
  }

  /** World three.js bounds of the whole area. */
  areaBox(): Box3 {
    const b = new Box3();
    for (const s of this.supers) b.union(s.box);
    return b;
  }

  getStats(): TileStats {
    let loaded = 0;
    let gpu = 0;
    let tris = 0;
    for (const p of this.parts) {
      if (!p.ready) continue;
      loaded++;
      gpu += p.gpuBytes;
      tris += p.triangles;
    }
    return {
      tiles: this.build.manifest.area.tiles.length,
      supertiles: this.supers.filter((s) => s.hasLod2).length,
      loaded,
      pending: this.inflight,
      bytes: this.bytes,
      gpuBytes: gpu,
      triangles: tris,
      evicted: this.evicted,
    };
  }

  /** How many regions show each level now (for `?perf`). */
  levels(): { lod2: number; tiles: number } {
    let lod2 = 0;
    let tiles = 0;
    for (const s of this.supers) {
      if (s.showFar) lod2++;
      else tiles++;
    }
    return { lod2, tiles };
  }

  /** Pick levels, advance fades, start loads, evict. Call every frame (cheap). */
  update(camera: StreamCamera): void {
    this.lastCamera = camera;
    this.frame++;
    const now = performance.now();
    const dt = this.last ? Math.min(0.25, (now - this.last) / 1000) : 0;
    this.last = now;
    this.frustum.setFromProjectionMatrix(
      this.m.multiplyMatrices(
        camera.projectionMatrix,
        camera.matrixWorldInverse,
      ),
    );
    const cam = camera.position;
    const queue: { p: Part; prio: number }[] = [];
    const want = (p: Part | null, prio: number) => {
      if (!p) return;
      p.lastUsed = this.frame;
      // A network hiccup should not leave a hole: retry a few times, backing off.
      if (p.state === "failed" && p.failures < MAX_TRIES && now >= p.retryAt)
        p.state = "idle";
      if (p.state === "idle") queue.push({ p, prio });
    };
    const near = this.lodNear;
    for (const s of this.supers) {
      const ds = s.box.distanceToPoint(cam);
      const inRange = ds < this.viewFar;
      if (s.hasLod2) s.far = coarser(s.far, ds, this.lodFar);
      if (inRange && s.far) {
        want(
          s.lod2,
          priority(this.superRadius, ds, this.frustum.intersectsBox(s.box)),
        );
        if (!s.lod2 || s.lod2.settled) s.showFar = true;
      }
      let tilesReady = true;
      for (const t of s.tiles) {
        const d = t.box.distanceToPoint(cam);
        const tIn = d < this.viewFar;
        const onScreen = tIn && this.frustum.intersectsBox(t.box);
        // Trees: one draw call per tile and dense; past the near-LOD range they are sub-pixel.
        const treesOn = d < near * TREE_RANGE;
        for (const m of t.ground?.trees ?? []) m.visible = treesOn;
        if (t.lods.length > 0) {
          const coarse = coarser(t.want === 1, d, near);
          t.want = Math.min(coarse ? 1 : 0, t.lods.length - 1);
        }
        if (t.shown >= 0 && !t.lods[t.shown]!.ready) t.shown = -1;
        if (!inRange || !tIn || s.far) continue;
        const prio = priority(this.tileRadius, d, onScreen);
        want(t.ground, prio * 1.1);
        const lod = t.lods[t.want];
        want(lod ?? null, prio);
        if (lod?.ready) t.shown = t.want;
        else if (t.shown < 0) t.shown = t.lods.findIndex((p) => p.ready);
        // A region switches from LOD2 to its tiles once every tile in view has something to show.
        if (
          onScreen &&
          !(
            (!t.ground || t.ground.settled) &&
            (t.lods.length === 0 || t.shown >= 0 || lod?.settled)
          )
        )
          tilesReady = false;
      }
      if (!s.far && tilesReady) s.showFar = false;
      // What is on screen: LOD2, or each tile's ground and one LOD.
      if (s.lod2) s.lod2.shown = s.showFar;
      for (const t of s.tiles) {
        if (t.ground) t.ground.shown = !s.showFar;
        t.lods.forEach((p, k) => (p.shown = !s.showFar && k === t.shown));
      }
      this.fade(s.lod2, inRange, dt);
      for (const t of s.tiles) {
        const tIn = inRange && t.box.distanceToPoint(cam) < this.viewFar;
        this.fade(t.ground, tIn, dt);
        for (const p of t.lods) this.fade(p, tIn, dt);
      }
    }
    queue.sort((a, b) => b.prio - a.prio);
    for (const q of queue) {
      if (this.inflight >= MAX_CONCURRENT) break;
      void this.load(q.p);
    }
    this.evict();
    if (queue.length === 0 && this.inflight === 0) this.resolveReady();
  }

  private fade(p: Part | null, inRange: boolean, dt: number): void {
    if (!p?.fader) return;
    if (p.shown || p.fader.alpha > 0) p.lastUsed = this.frame;
    p.fader.target = p.shown ? 1 : 0;
    // Fogged out: no need to fade, and nothing to draw.
    if (!inRange) p.fader.snap();
    p.fader.step(dt, inRange);
  }

  private evict(): void {
    let held = 0;
    for (const p of this.parts) held += p.gpuBytes;
    if (held <= this.memoryCap) return;
    const idle = this.parts.filter(
      (p) =>
        p.ready && p.lastUsed < this.frame && p.fader!.alpha === 0 && !p.shown,
    );
    for (const p of evictionOrder(idle, held - this.memoryCap * 0.9)) {
      p.fader!.dispose();
      const root = p.fader!.root;
      this.group.remove(root);
      root.traverse((o) => (o as Mesh).geometry?.dispose());
      p.fader = null;
      p.trees = [];
      p.gpuBytes = 0;
      p.triangles = 0;
      p.state = "idle";
      this.evicted++;
    }
  }

  private async load(p: Part): Promise<void> {
    p.state = "loading";
    this.inflight++;
    try {
      const buf = await fetchBin(p.url);
      const { gltf, groups } = await parseTileGlb(
        buf,
        p.kind,
        p.owner,
        this.loader,
      );
      const g = new Group();
      g.name = `${p.owner}:${p.kind}`;
      const meshes: FadeMesh[] = [];
      for (const [name, mesh] of groups) {
        mesh.material = tileMaterial(name);
        mesh.matrixAutoUpdate = false;
        mesh.updateMatrix();
        mesh.castShadow = name === "buildings" || name === "trees";
        mesh.receiveShadow = true;
        if (name === "trees") p.trees.push(mesh);
        const geo = mesh.geometry;
        const idx = geo.index;
        p.triangles +=
          (idx ? idx.count : geo.getAttribute("position").count) / 3;
        for (const a of Object.values(geo.attributes))
          p.gpuBytes += a.array.byteLength;
        p.gpuBytes += idx?.array.byteLength ?? 0;
        geo.computeBoundingSphere();
        meshes.push({ mesh, group: name });
      }
      for (const child of [...gltf.scene.children]) g.add(child);
      g.matrixAutoUpdate = false;
      p.fader = new Fader(g, meshes);
      p.state = "ready";
      this.group.add(g);
      this.bytes += buf.byteLength;
      this.onLoad?.();
    } catch (e) {
      p.failures++;
      p.retryAt = performance.now() + RETRY_MS * 2 ** (p.failures - 1);
      if (p.failures >= MAX_TRIES)
        console.error(`[tiles] ${p.owner} ${p.kind}:`, e);
      else console.warn(`[tiles] ${p.owner} ${p.kind}, will retry:`, e);
      p.state = "failed";
    } finally {
      this.inflight--;
      // Start the next load right away, not on the next frame: on a throttled or background tab
      // (≈1 fps) per-frame pumping would make the first full view take far longer than the network.
      if (this.lastCamera) this.update(this.lastCamera);
    }
  }
}
