// Vélib': live station fill and rides inferred from snapshot diffs (docs/M1-PLAN.md §5.5).
//
// Ride inference (deterministic, same events → same rides in every browser):
// 1. Each history event [t, station, dMech, dEbike] is expanded into unit events per bike type.
// 2. Departures (−1) are taken in event order; each is paired with the earliest later arrival (+1,
//    same type, another station, not yet used) whose speed fits 8–25 km/h, the distance being the
//    straight line × 1.3 (a street detour factor).
// 3. Unpaired departures (the arrival hasn't been seen yet, e.g. "now") head at 14 km/h to a
//    destination drawn by a gravity model seeded by the event. When the arrival shows up in a
//    later history file, the next inference pairs them for real.
//
// City-wide (docs/M2-PLAN.md §6 C14), only rides passing near the view are drawn, nearest first.
// Each follows the bike network of a fixed corridor of tiles around its straight line
// (`RideRouter`), fetched on demand, so its path is the same in every browser.

import { hashSeed, mulberry32 } from "../rng";
import {
  type VelibHistory,
  type VelibLatest,
  type VelibStations,
  parseVelibHistory,
  parseVelibLatest,
  parseVelibStations,
} from "../data/formats";
import type { StationPlacer } from "../data/velibPlacement";
import { TILE_SIZE, CITY_ORIGIN, tileFromId } from "../geo";
import { along, cumulative, PolylineGraph } from "./graph";
import type { Layer, LayerWriter, Views } from "./layout";
import { MAX_STATIONS } from "./layout";
import type { MoverStore } from "./moverdata";
import { ringRadius } from "./ambient";
import type { BuildInfo, FromWorker, VelibStationInfo } from "./protocol";
import {
  type FrameRequest,
  type InspectInfo,
  type SimSource,
  headingOf,
} from "./sim";

export const MIN_KMH = 8;
export const MAX_KMH = 25;
export const DETOUR = 1.3;
export const UNPAIRED_KMH = 14;
/** Departures older than this without an arrival are dropped (bike docked out of view, etc.). */
export const MAX_RIDE_S = 60 * 60;

export interface StationPos {
  x: number;
  y: number;
  capacity: number;
}

export interface UnitEvent {
  t: number;
  station: number;
  ebike: boolean;
  /** Index of this unit within its (t, station, type) event, for stable seeds. */
  unit: number;
}

export interface Ride {
  id: number;
  from: number;
  to: number;
  t0: number;
  t1: number;
  ebike: boolean;
  /** False when the destination is a gravity-model guess. */
  paired: boolean;
}

/** Expand history events into unit departures and arrivals, in event order. */
export function expandEvents(events: [number, number, number, number][]): {
  dep: UnitEvent[];
  arr: UnitEvent[];
} {
  const dep: UnitEvent[] = [];
  const arr: UnitEvent[] = [];
  for (const [t, station, dm, de] of events) {
    for (const [d, ebike] of [
      [dm, false],
      [de, true],
    ] as const) {
      const n = Math.abs(d);
      for (let unit = 0; unit < n; unit++)
        (d < 0 ? dep : arr).push({ t, station, ebike, unit });
    }
  }
  return { dep, arr };
}

const dist = (s: StationPos[], a: number, b: number): number =>
  Math.hypot(s[a]!.x - s[b]!.x, s[a]!.y - s[b]!.y) * DETOUR;

/**
 * Gravity-model destination for an unpaired departure: stations 300 m – 5 km away, weighted by
 * capacity / (1 + (d / 800 m)²). Rational weights only, so every JS engine draws the same station.
 */
export function gravityDestination(
  stations: StationPos[],
  from: number,
  seed: number,
): number {
  const r = mulberry32(seed);
  let total = 0;
  const w: number[] = [];
  for (let k = 0; k < stations.length; k++) {
    const s = stations[k]!;
    const d = Math.hypot(s.x - stations[from]!.x, s.y - stations[from]!.y);
    const v =
      k === from || d < 300 || d > 5000 || s.capacity <= 0
        ? 0
        : s.capacity / (1 + (d / 800) ** 2);
    w.push(v);
    total += v;
  }
  if (total <= 0) return -1;
  let x = r() * total;
  for (let k = 0; k < w.length; k++) if ((x -= w[k]!) < 0) return k;
  return w.length - 1;
}

export const rideId = (e: UnitEvent): number =>
  hashSeed(`velib:${e.t}:${e.station}:${e.ebike ? 1 : 0}:${e.unit}`);

/**
 * Pair departures with arrivals. `known` is the time up to which events are known (the latest
 * history `fetched`): an unpaired departure older than MAX_RIDE_S before it is dropped.
 */
export function inferRides(
  events: [number, number, number, number][],
  stations: StationPos[],
  known: number,
): Ride[] {
  const { dep, arr } = expandEvents(events);
  const used = new Uint8Array(arr.length);
  const rides: Ride[] = [];
  for (const d of dep) {
    if (!stations[d.station]) continue;
    let match = -1;
    // Arrivals are in time order: scan forward from the first one after the departure.
    let lo = 0;
    let hi = arr.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (arr[mid]!.t <= d.t) lo = mid + 1;
      else hi = mid;
    }
    for (let k = lo; k < arr.length; k++) {
      const a = arr[k]!;
      if (a.t - d.t > MAX_RIDE_S) break;
      if (
        used[k] ||
        a.ebike !== d.ebike ||
        a.station === d.station ||
        !stations[a.station]
      )
        continue;
      const kmh = (dist(stations, d.station, a.station) / (a.t - d.t)) * 3.6;
      if (kmh >= MIN_KMH && kmh <= MAX_KMH) {
        match = k;
        break;
      }
    }
    const id = rideId(d);
    if (match >= 0) {
      used[match] = 1;
      const a = arr[match]!;
      rides.push({
        id,
        from: d.station,
        to: a.station,
        t0: d.t,
        t1: a.t,
        ebike: d.ebike,
        paired: true,
      });
    } else if (known - d.t <= MAX_RIDE_S) {
      const to = gravityDestination(stations, d.station, id);
      if (to < 0) continue;
      const t1 =
        d.t + Math.round((dist(stations, d.station, to) / UNPAIRED_KMH) * 3.6);
      rides.push({
        id,
        from: d.station,
        to,
        t0: d.t,
        t1,
        ebike: d.ebike,
        paired: false,
      });
    }
  }
  rides.sort((a, b) => a.t0 - b.t0 || a.id - b.id);
  return rides;
}

/**
 * Station fill at time t from the latest snapshot and the events after t (subtracted).
 * Returns [mech, ebike, docks] per station, null where unknown.
 */
export function fillAt(
  latest: VelibLatest,
  events: [number, number, number, number][],
  t: number,
): ([number, number, number] | null)[] {
  const out = latest.s.map((s) =>
    s ? ([...s] as [number, number, number]) : null,
  );
  if (t >= latest.t) return out;
  for (const [te, s, dm, de] of events) {
    if (te <= t || te > latest.t) continue;
    const f = out[s];
    if (!f) continue;
    f[0] -= dm;
    f[1] -= de;
    f[2] += dm + de;
  }
  for (const f of out) {
    if (!f) continue;
    f[0] = Math.max(0, f[0]);
    f[1] = Math.max(0, f[1]);
    f[2] = Math.max(0, f[2]);
  }
  return out;
}

// --- worker source --------------------------------------------------------------------------------

const LATEST_EVERY = 30_000;
const HISTORY_EVERY = 60_000;
const STATIONS_EVERY = 3_600_000;

type Fetch = (url: string, cache?: RequestCache) => Promise<unknown>;

/** Tile centres within this of a ride's straight line make its corridor (m). */
export const CORRIDOR = 600;
/** Longer corridors (rides over ~7 km) are drawn straight. */
export const MAX_CORRIDOR_TILES = 40;

/** Distance² from (px, py) to the segment (ax, ay)–(bx, by). */
export function segDist2(
  px: number,
  py: number,
  ax: number,
  ay: number,
  bx: number,
  by: number,
): number {
  const dx = bx - ax;
  const dy = by - ay;
  const l2 = dx * dx + dy * dy;
  const u =
    l2 > 0
      ? Math.max(0, Math.min(1, ((px - ax) * dx + (py - ay) * dy) / l2))
      : 0;
  return (px - ax - u * dx) ** 2 + (py - ay - u * dy) ** 2;
}

export interface Router {
  /** Ride path, null for a straight line, undefined while its data is loading. */
  path(
    ax: number,
    ay: number,
    bx: number,
    by: number,
  ): Float32Array | null | undefined;
}

/** Routes rides on the bike libraries of the tiles along them (one graph, edges tagged by tile). */
export class RideRouter implements Router {
  readonly graph = new PolylineGraph();

  constructor(private readonly store: MoverStore) {
    store.onLoad.add((kind, k) => {
      if (kind !== "bike") return;
      const r = store.get("bike", k);
      for (let q = 0; q < (r?.count ?? 0); q++)
        this.graph.addPolyline(
          r!.xy,
          r!.vertexOffset[q]!,
          r!.vertexOffset[q + 1]!,
          k,
        );
    });
    store.onEvict.add((kind, k) => {
      if (kind === "bike") this.graph.removeTag(k);
    });
  }

  /** Area tiles whose centre is within `CORRIDOR` of the segment, by index. */
  corridor(ax: number, ay: number, bx: number, by: number): number[] {
    const c = this.store.centres;
    const out: number[] = [];
    for (let k = 0; k < c.length / 2; k++)
      if (
        segDist2(c[2 * k]!, c[2 * k + 1]!, ax, ay, bx, by) <=
        CORRIDOR * CORRIDOR
      )
        out.push(k);
    return out;
  }

  path(
    ax: number,
    ay: number,
    bx: number,
    by: number,
  ): Float32Array | null | undefined {
    const c = this.corridor(ax, ay, bx, by);
    if (!c.length || c.length > MAX_CORRIDOR_TILES) return null;
    this.store.want("bike", c, true);
    if (!c.every((k) => this.store.settled("bike", k))) return undefined;
    return this.graph.path(ax, ay, bx, by, new Set(c));
  }
}

export class VelibSource implements SimSource {
  readonly name = "velib";
  private stations: VelibStations | null = null;
  private latest: VelibLatest | null = null;
  /** UTC hour start (epoch s) → history file. */
  private history = new Map<number, VelibHistory | "loading" | "missing">();
  private historyFetchedAt = new Map<number, number>();
  /** Indices (in stations.json) of the stations shown: the slice + margin. */
  private keep: number[] = [];
  private pos: StationPos[] = [];
  private names: string[] = [];
  private rides: Ride[] = [];
  private ridesKey = "";
  private paths = new Map<number, { xy: Float32Array; d: Float32Array }>();
  private pt = { x: 0, y: 0, dx: 0, dy: 0 };
  private bbox: [number, number, number, number];
  private lastLatest = 0;
  private lastStations = 0;
  private version = 0;

  constructor(
    private readonly build: BuildInfo,
    private readonly fetchJson: Fetch,
    private readonly router: Router | null,
    private readonly post: (m: FromWorker) => void,
    margin = 1500,
    private readonly placer: StationPlacer | null = null,
  ) {
    let x0 = Infinity;
    let y0 = Infinity;
    let x1 = -Infinity;
    let y1 = -Infinity;
    for (const id of build.manifest.area.tiles) {
      const { i, j } = tileFromId(id);
      x0 = Math.min(x0, i * TILE_SIZE - CITY_ORIGIN[0]);
      y0 = Math.min(y0, j * TILE_SIZE - CITY_ORIGIN[1]);
      x1 = Math.max(x1, (i + 1) * TILE_SIZE - CITY_ORIGIN[0]);
      y1 = Math.max(y1, (j + 1) * TILE_SIZE - CITY_ORIGIN[1]);
    }
    this.bbox = [x0 - margin, y0 - margin, x1 + margin, y1 + margin];
  }

  /** Live file, from the live root, else the fallback (demo samples). */
  private async live(path: string): Promise<unknown> {
    try {
      return await this.fetchJson(this.build.liveRoot + path, "no-cache");
    } catch (e) {
      if (!this.build.liveFallback) throw e;
      return this.fetchJson(this.build.liveFallback + path, "no-cache");
    }
  }

  async start(): Promise<void> {
    await this.refreshStations();
    await this.refreshLatest();
  }

  private async refreshStations(): Promise<void> {
    this.lastStations = Date.now();
    const st = parseVelibStations(await this.live("live/velib/stations.json"));
    this.stations = st;
    const [x0, y0, x1, y1] = this.bbox;
    // Keep the order of stations.json (append-only), so indices stay stable.
    this.keep = [];
    const pos: StationPos[] = [];
    const names: string[] = [];
    st.stations.forEach((s, k) => {
      if (
        s[3] >= x0 &&
        s[3] <= x1 &&
        s[4] >= y0 &&
        s[4] <= y1 &&
        this.keep.length < MAX_STATIONS
      ) {
        this.keep.push(k);
      }
      pos.push({ x: s[3], y: s[4], capacity: s[5] });
      names.push(s[2]);
    });
    this.pos = pos;
    this.names = names;
    this.paths.clear();
    this.version++;
    const info: VelibStationInfo[] = this.keep.map((k) => {
      const { x, y, capacity } = pos[k]!;
      const pad = this.placer?.place(st.stations[k]![0], x, y) ?? {
        x,
        y,
        yaw: 0,
      };
      return {
        x,
        y,
        px: pad.x,
        py: pad.y,
        yaw: pad.yaw,
        capacity,
        name: names[k]!,
      };
    });
    this.post({ type: "velibStations", stations: info });
  }

  private async refreshLatest(): Promise<void> {
    this.lastLatest = Date.now();
    const l = parseVelibLatest(await this.live("live/velib/latest.json"));
    this.latest = l;
    this.post({ type: "status", key: "velibFetched", value: l.fetched });
    if (this.stations && l.s.length > this.stations.stations.length)
      await this.refreshStations();
  }

  private poll(): void {
    const now = Date.now();
    if (now - this.lastLatest > LATEST_EVERY)
      this.refreshLatest().catch((e) => console.warn("[velib] latest:", e));
    if (now - this.lastStations > STATIONS_EVERY)
      this.refreshStations().catch((e) => console.warn("[velib] stations:", e));
  }

  /** History hours (UTC hour starts) covering [a, b], loading the missing ones. */
  private events(
    a: number,
    b: number,
  ): {
    events: [number, number, number, number][];
    key: string;
    known: number;
  } {
    const out: [number, number, number, number][] = [];
    const keyParts: string[] = [];
    let known = 0;
    const nowS = Date.now() / 1000;
    for (let h = Math.floor(a / 3600) * 3600; h <= b; h += 3600) {
      if (h > nowS) break;
      const f = this.history.get(h);
      const age = Date.now() - (this.historyFetchedAt.get(h) ?? 0);
      const current = h + 3600 > nowS - 120; // still being written
      if (
        f === undefined ||
        (current && f !== "loading" && age > HISTORY_EVERY)
      )
        this.fetchHistory(h);
      if (f && f !== "loading" && f !== "missing") {
        for (const e of f.e) out.push(e);
        keyParts.push(`${h}:${f.fetched}`);
        known = Math.max(known, f.fetched);
      }
    }
    return { events: out, key: keyParts.join("|"), known };
  }

  private fetchHistory(h: number): void {
    const prev = this.history.get(h);
    if (prev === undefined) this.history.set(h, "loading");
    this.historyFetchedAt.set(h, Date.now());
    const iso = new Date(h * 1000).toISOString();
    this.live(
      `live/velib/history/${iso.slice(0, 10)}/${iso.slice(11, 13)}.json`,
    )
      .then((j) => this.history.set(h, parseVelibHistory(j)))
      .catch(() => {
        if (prev === undefined || prev === "loading")
          this.history.set(h, "missing");
      });
    if (this.history.size > 80) {
      for (const k of [...this.history.keys()]
        .sort((x, y) => x - y)
        .slice(0, 20))
        this.history.delete(k);
    }
  }

  /** The ride's path, or null while its corridor is loading. */
  private pathOf(r: Ride): { xy: Float32Array; d: Float32Array } | null {
    let p = this.paths.get(r.id);
    if (!p) {
      const a = this.pos[r.from]!;
      const b = this.pos[r.to]!;
      const routed = this.router ? this.router.path(a.x, a.y, b.x, b.y) : null;
      if (routed === undefined) return null;
      const xy = routed ?? new Float32Array([a.x, a.y, b.x, b.y]);
      p = { xy, d: cumulative(xy) };
      if (this.paths.size > 3000) this.paths.clear();
      this.paths.set(r.id, p);
    }
    return p;
  }

  write(req: FrameRequest, out: Record<Layer, LayerWriter>, v: Views): void {
    this.poll();
    const latest = this.latest;
    if (!latest || !this.stations) return;
    const t = req.t;
    // Events from MAX_RIDE_S before t (rides in progress) to MAX_RIDE_S after (to pair them),
    // and up to the latest snapshot when t is earlier (the fill is rebuilt backwards from it).
    // Far past the latest snapshot (stale feed, old fixtures) there is nothing to infer.
    const stale = t > latest.t + 2 * 3600;
    const nowS = Date.now() / 1000;
    const { events, key, known } = stale
      ? { events: [], key: "stale", known: latest.t }
      : this.events(
          t - MAX_RIDE_S,
          Math.max(Math.min(t + MAX_RIDE_S, nowS), latest.t),
        );
    const rk = `${key}#${this.version}`;
    if (rk !== this.ridesKey) {
      this.rides = inferRides(events, this.pos, Math.max(known, latest.t));
      this.ridesKey = rk;
    }
    // Station fill.
    const fill = fillAt(latest, events, t);
    const st = v.stations;
    this.keep.forEach((k, i) => {
      const f = fill[k];
      st[3 * i] = f ? f[0] : 0xffff;
      st[3 * i + 1] = f ? f[1] : 0xffff;
      st[3 * i + 2] = f ? f[2] : 0xffff;
    });
    // Rides in progress whose straight line passes within the ring of the view target, nearest
    // first (ties: ride id), so the cap keeps the ones in view.
    const w = out.velib;
    const vx = req.cx;
    const vy = -req.cz;
    const R = ringRadius(req.width);
    const near: [number, Ride][] = [];
    for (const r of this.rides) {
      if (r.t0 > t) break;
      if (t >= r.t1) continue;
      const a = this.pos[r.from]!;
      const b = this.pos[r.to]!;
      const d2 = segDist2(vx, vy, a.x, a.y, b.x, b.y);
      if (d2 <= R * R) near.push([d2, r]);
    }
    near.sort((p, q) => p[0] - q[0] || p[1].id - q[1].id);
    for (const [, r] of near) {
      const p = this.pathOf(r);
      if (!p) continue;
      const len = p.d[p.d.length - 1]!;
      const s = ((t - r.t0) / (r.t1 - r.t0)) * len;
      const q = along(p.xy, p.d, 0, p.d.length, s, this.pt);
      if (!w.push(q.x, 0, -q.y, headingOf(q.dx, q.dy), r.id, r.ebike ? 1 : 0))
        break;
    }
  }

  inspect(layer: Layer, id: number, t: number): InspectInfo | null {
    if (layer !== "velib") return null;
    const r = this.rides.find((x) => x.id === id);
    if (!r) return null;
    return {
      layer,
      id,
      kind: "velib",
      title: r.ebike ? "ebike" : "mech",
      color: r.ebike ? "#3d8fd6" : "#4bb56a",
      fields: {
        from: this.names[r.from] ?? null,
        to: this.names[r.to] ?? null,
        eta: Math.max(0, Math.round(r.t1 - t)),
        guess: r.paired ? 0 : 1,
      },
    };
  }
}
