// Ambient mover data of a build, fetched per tile and file (docs/formats.md §5): route libraries
// per mode, pedestrian spawns, and the demand table (all tiles, loaded once). The worker only holds
// the tiles near the camera (docs/M2-PLAN.md §6 C14): sources say which files they want, nearest
// first, and the store fetches them a few at a time and evicts the least recently wanted.
// Shared by the ambient source (C6) and the Vélib' router (C5).

import {
  type Demand,
  type Mode,
  type MoverRoutes,
  type PedSpawns,
  moverRoutesPath,
  parseDemand,
  pedsPath,
  readMoverRoutes,
  readPeds,
} from "../data/formats";
import { CITY_ORIGIN, TILE_SIZE, tileFromId } from "../geo";
import type { BuildInfo } from "./protocol";

/** One file of a tile: a mode's route library, or the pedestrian spawns. */
export type Kind = Mode | "peds";

type Payload<K extends Kind> = K extends "peds" ? PedSpawns : MoverRoutes;

type Entry =
  | { state: "loading" }
  | { state: "ready"; value: MoverRoutes | PedSpawns | null; bytes: number };

export interface StoreOptions {
  /** Files held at most (ready or loading); the least recently wanted go first. */
  maxFiles: number;
  /** Fetches in flight at most. */
  concurrency: number;
}

export const STORE_DEFAULTS: StoreOptions = { maxFiles: 400, concurrency: 6 };

type FetchJson = (url: string) => Promise<unknown>;
type FetchBin = (url: string) => Promise<ArrayBuffer>;

export class MoverStore {
  readonly tiles: string[];
  readonly index = new Map<string, number>();
  /** Tile centres, world x / y (east, north), `[2k, 2k + 1]`. */
  readonly centres: Float64Array;
  /** Row of each area tile in the demand table (-1: none). */
  readonly demandRow: Int32Array;
  private readonly modes: ReadonlySet<Mode>;
  private entries = new Map<string, Entry>();
  /** Last `want` tick per file key (LRU). */
  private used = new Map<string, number>();
  private queue: string[] = [];
  private low: string[] = [];
  private idlers: (() => void)[] = [];
  private inFlight = 0;
  private tick = 0;
  private bytes = 0;
  /** Called when a file is fetched (its value may be null: missing or unreadable). */
  readonly onLoad = new Set<(kind: Kind, k: number) => void>();
  /** Called when a file is evicted. */
  readonly onEvict = new Set<(kind: Kind, k: number) => void>();

  constructor(
    private readonly build: BuildInfo,
    readonly demand: Demand | null,
    private readonly fetchBin: FetchBin,
    private readonly opts: StoreOptions = STORE_DEFAULTS,
  ) {
    const m = build.manifest;
    this.tiles = m.area.tiles;
    this.modes = new Set(m.movers.modes);
    this.centres = new Float64Array(2 * this.tiles.length);
    this.demandRow = new Int32Array(this.tiles.length).fill(-1);
    const drow = new Map(demand?.tiles.map((t, r) => [t, r]) ?? []);
    this.tiles.forEach((id, k) => {
      this.index.set(id, k);
      const { i, j } = tileFromId(id);
      this.centres[2 * k] = (i + 0.5) * TILE_SIZE - CITY_ORIGIN[0];
      this.centres[2 * k + 1] = (j + 0.5) * TILE_SIZE - CITY_ORIGIN[1];
      this.demandRow[k] = drow.get(id) ?? -1;
    });
  }

  /** Load the demand table, then make the store (tile files come later, on demand). */
  static async open(
    build: BuildInfo,
    fetchJson: FetchJson,
    fetchBin: FetchBin,
    opts: StoreOptions = STORE_DEFAULTS,
  ): Promise<MoverStore> {
    let demand: Demand | null = null;
    try {
      demand = parseDemand(
        await fetchJson(build.root + build.manifest.movers.demand),
      );
    } catch (e) {
      console.warn("[movers] demand:", e);
    }
    return new MoverStore(build, demand, fetchBin, opts);
  }

  /** Whether the build has files of this kind at all. */
  has(kind: Kind): boolean {
    return kind === "peds" ? this.modes.has("walk") : this.modes.has(kind);
  }

  /** The file when it is loaded (null: not loaded, missing, or the build has none). */
  get<K extends Kind>(kind: K, k: number): Payload<K> | null {
    const e = this.entries.get(key(kind, k));
    return e?.state === "ready" ? (e.value as Payload<K> | null) : null;
  }

  /** True once the file has been fetched (or failed), or when the build has no such files. */
  settled(kind: Kind, k: number): boolean {
    return !this.has(kind) || this.entries.get(key(kind, k))?.state === "ready";
  }

  /** Start a frame: files wanted from now on count as used in this frame. */
  nextFrame(): void {
    this.tick++;
  }

  /**
   * Ask for files, most wanted first. Missing ones are queued in that order, ahead of older
   * requests of the same priority (`low`: after every normal one); every file named counts as used
   * in this frame, so it is evicted last.
   */
  want(kind: Kind, ks: Iterable<number>, low = false): void {
    if (!this.has(kind)) return;
    const t = this.tick;
    const fresh: string[] = [];
    for (const k of ks) {
      const id = key(kind, k);
      this.used.set(id, t);
      if (!this.entries.has(id)) fresh.push(id);
    }
    if (!fresh.length) return;
    const set = new Set(fresh);
    const q = low ? this.low : this.queue;
    const rest = q.filter((x) => !set.has(x));
    if (low) this.low = [...fresh, ...rest];
    else {
      this.queue = [...fresh, ...rest];
      this.low = this.low.filter((x) => !set.has(x));
    }
    this.pump();
  }

  /** Resolves once nothing is queued or in flight (tests, benchmarks). */
  idle(): Promise<void> {
    if (!this.inFlight && !this.queue.length && !this.low.length)
      return Promise.resolve();
    return new Promise((resolve) => this.idlers.push(resolve));
  }

  stats(): { files: number; loading: number; queued: number; bytes: number } {
    let loading = 0;
    for (const e of this.entries.values()) if (e.state === "loading") loading++;
    return {
      files: this.entries.size,
      loading,
      queued: this.queue.length + this.low.length,
      bytes: this.bytes,
    };
  }

  private pump(): void {
    while (
      this.inFlight < this.opts.concurrency &&
      (this.queue.length || this.low.length)
    ) {
      const id = (this.queue.length ? this.queue : this.low).shift()!;
      if (this.entries.has(id)) continue;
      // Requests not repeated for a while (the camera moved on) are dropped, not fetched.
      if (this.tick - (this.used.get(id) ?? 0) > STALE_FRAMES) {
        this.used.delete(id);
        continue;
      }
      this.evict();
      this.entries.set(id, { state: "loading" });
      this.inFlight++;
      void this.fetch(id).finally(() => {
        this.inFlight--;
        this.pump();
      });
    }
    if (!this.inFlight && !this.queue.length && !this.low.length) {
      const done = this.idlers;
      this.idlers = [];
      for (const f of done) f();
    }
  }

  private async fetch(id: string): Promise<void> {
    const [kind, k] = parseKey(id);
    const tile = this.tiles[k]!;
    const m = this.build.manifest;
    const path =
      kind === "peds" ? pedsPath(m, tile) : moverRoutesPath(m, kind, tile);
    let value: MoverRoutes | PedSpawns | null = null;
    let bytes = 0;
    try {
      const buf = await this.fetchBin(this.build.root + path);
      bytes = buf.byteLength;
      value = kind === "peds" ? readPeds(buf) : readMoverRoutes(buf);
    } catch (e) {
      console.warn(`[movers] ${kind}/${tile}:`, e);
    }
    this.entries.set(id, { state: "ready", value, bytes });
    this.bytes += bytes;
    for (const f of this.onLoad) f(kind, k);
  }

  /** Make room for one more file: drop the least recently wanted ready ones (never one wanted in
   * this frame). */
  private evict(): void {
    const over = this.entries.size + 1 - this.opts.maxFiles;
    if (over <= 0) return;
    const ready = [...this.entries]
      .filter(
        ([id, e]) =>
          e.state === "ready" && (this.used.get(id) ?? 0) < this.tick,
      )
      .map(([id]) => id)
      .sort((a, b) => (this.used.get(a) ?? 0) - (this.used.get(b) ?? 0));
    for (const id of ready.slice(0, over)) {
      const e = this.entries.get(id);
      if (e?.state === "ready") this.bytes -= e.bytes;
      this.entries.delete(id);
      this.used.delete(id);
      const [kind, k] = parseKey(id);
      for (const f of this.onEvict) f(kind, k);
    }
  }
}

/** A queued file not asked for again within this many frames is not fetched. */
const STALE_FRAMES = 120;

const key = (kind: Kind, k: number): string => `${kind}:${k}`;
const parseKey = (id: string): [Kind, number] => {
  const c = id.indexOf(":");
  return [id.slice(0, c) as Kind, Number(id.slice(c + 1))];
};

/**
 * Area tiles whose centre lies within `radius` of world (x, y), nearest first (ties: lower index),
 * at most `max`. Pure: the same view gives the same ring in every browser.
 */
export function ringTiles(
  centres: Float64Array,
  x: number,
  y: number,
  radius: number,
  max = Infinity,
): { k: number; d2: number }[] {
  const out: { k: number; d2: number }[] = [];
  const r2 = radius * radius;
  for (let k = 0; k < centres.length / 2; k++) {
    const d2 = (centres[2 * k]! - x) ** 2 + (centres[2 * k + 1]! - y) ** 2;
    if (d2 <= r2) out.push({ k, d2 });
  }
  out.sort((a, b) => a.d2 - b.d2 || a.k - b.k);
  return out.length > max ? out.slice(0, max) : out;
}
