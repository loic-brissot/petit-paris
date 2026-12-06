// Ambient cars, bikes and pedestrians (docs/M1-PLAN.md §5.4, docs/formats.md §5.4). A pure function
// of (t, build): per 5-minute slot, mode and tile, departures are drawn from a seeded RNG, each picks a
// route by weight and a start offset in the slot, then moves along it at the route's speed for the
// departure hour. No floating-point library calls on the draw path (Math.exp etc. may differ by an ulp
// between engines), so every browser draws the same movers.
//
// City-wide (docs/M2-PLAN.md §6 C14), only the tiles of the active ring around the view target are
// simulated, nearest first, and only their files are held (`MoverStore`). A tile's movers depend on
// its own files alone, so the ring changes which tiles are drawn, never what a tile draws.

import {
  DAY_TYPES,
  type DayType,
  type Manifest,
  type MoverRoutes,
} from "../data/formats";
import { SLOT, dowOf, slotAt } from "../core/time";
import { PED } from "../render/palette";
import { hashSeed, mulberry32, type Rng } from "../rng";
import { along } from "./graph";
import type { Layer, LayerWriter } from "./layout";
import { type MoverStore, ringTiles } from "./moverdata";
import {
  type FrameRequest,
  type InspectInfo,
  type SimSource,
  headingOf,
} from "./sim";

/** exp(x) for x ≤ 0 from + − × ÷ only (IEEE-exact, so identical in every engine). */
export function detExp(x: number): number {
  if (x > 0) throw new RangeError("detExp expects x ≤ 0");
  let k = 0;
  while (x < -0.0625) {
    x /= 2;
    k++;
  }
  // Taylor series, |x| ≤ 1/16: 10 terms are well below double precision.
  let term = 1;
  let sum = 1;
  for (let n = 1; n <= 10; n++) {
    term = (term * x) / n;
    sum += term;
  }
  for (let i = 0; i < k; i++) sum *= sum;
  return sum;
}

/** Poisson draw (Knuth), large means split into chunks of ≤ 20 (sums of Poissons are Poisson). */
export function poisson(lambda: number, r: Rng): number {
  let n = 0;
  while (lambda > 0) {
    const l = Math.min(lambda, 20);
    lambda -= l;
    const limit = detExp(-l);
    let p = r();
    while (p > limit) {
      n++;
      p *= r();
    }
  }
  return n;
}

/** Day type of a local date: the manifest's calendar when it covers it, else the weekday rule. */
export function dayTypeOf(
  date: string,
  calendar: Record<string, DayType>,
): DayType {
  const c = calendar[date];
  if (c) return c;
  const dow = dowOf(date);
  return dow === 6 ? "saturday" : dow === 0 ? "sunday_holiday" : "weekday";
}

/** Cumulative-weight picker; returns -1 when every weight is 0. */
export class Picker {
  private cum: Float64Array;
  constructor(
    weights: ArrayLike<number>,
    readonly items: ArrayLike<number> | null = null,
  ) {
    const n = items ? items.length : weights.length;
    this.cum = new Float64Array(n);
    let s = 0;
    for (let k = 0; k < n; k++) {
      s += Math.max(0, weights[items ? items[k]! : k]!);
      this.cum[k] = s;
    }
  }
  get total(): number {
    return this.cum.length ? this.cum[this.cum.length - 1]! : 0;
  }
  pick(u: number): number {
    const t = this.total;
    if (t <= 0) return -1;
    const x = u * t;
    let lo = 0;
    let hi = this.cum.length - 1;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (this.cum[mid]! > x) hi = mid;
      else lo = mid + 1;
    }
    return this.items ? this.items[lo]! : lo;
  }
}

export type AmbientMode = "car" | "bike" | "walk";
const LAYER_OF: Record<AmbientMode, Layer> = {
  car: "car",
  bike: "bike",
  walk: "ped",
};

/** One departure: a route of a tile's library, a start time and a speed (m/s). */
export interface Departure {
  id: number;
  route: number;
  t0: number;
  speed: number;
  /** Duration on the route, s. */
  dur: number;
  variant: number;
}

interface TileLib {
  routes: MoverRoutes;
  picker: Picker;
  /** Walk: picker per spawn point over the routes starting there. */
  byOrigin?: Picker[];
  /** Walk: spawn rates, 72 per spawn. */
  pedRate?: Float32Array;
  /** Longest route duration, s (how far back slots can still have movers). */
  maxDur: number;
}

/** Car look: 8 % taxis, 7 % vans, else one of the 8 colours. */
export function carVariant(u: number): number {
  if (u < 0.08) return 8;
  if (u < 0.15) return 9;
  return Math.min(7, Math.floor(((u - 0.15) / 0.85) * 8));
}

/**
 * The active ring (C14): tiles whose centre is within `ringRadius(width)` of the view target, at
 * most `RING.maxTiles`. Cars and bikes drive up to ~4 km from their tile, so the ring reaches past
 * the view; it stops growing at `RING.max`, so the worker's cost does not grow with the area.
 */
export const RING = { min: 1500, max: 2000, reach: 1000, maxTiles: 50 };
export const ringRadius = (width: number): number =>
  Math.min(RING.max, Math.max(RING.min, width / 2 + RING.reach));
/** A tile's walkers stay within ~1 km of it (walk routes ≤ 700 m from spawns inside the tile). */
export const WALK_REACH = 1100;

/** Generation core, independent of the worker: same tile files → same departures. */
export class AmbientModel {
  private libs = new Map<string, TileLib | null>();
  private cache = new Map<string, Departure[]>();

  constructor(
    readonly manifest: Manifest,
    readonly store: MoverStore,
  ) {
    store.onEvict.add((kind, k) => {
      const mode: AmbientMode = kind === "peds" ? "walk" : kind;
      this.libs.delete(`${mode}:${k}`);
    });
  }

  /** The tile's library once its files are in (null: not loaded yet, or empty). */
  lib(mode: AmbientMode, k: number): TileLib | null {
    const id = `${mode}:${k}`;
    const hit = this.libs.get(id);
    if (hit !== undefined) return hit;
    const s = this.store;
    if (!s.settled(mode, k) || (mode === "walk" && !s.settled("peds", k)))
      return null;
    const lib = this.build(mode, k);
    this.libs.set(id, lib);
    return lib;
  }

  private build(mode: AmbientMode, k: number): TileLib | null {
    const r = this.store.get(mode, k);
    if (!r || r.count === 0) return null;
    const lib: TileLib = { routes: r, picker: new Picker(r.weight), maxDur: 0 };
    if (mode === "walk") {
      const peds = this.store.get("peds", k);
      if (!peds) return null;
      const n = peds.count;
      const lists: number[][] = Array.from({ length: n }, () => []);
      for (let q = 0; q < r.count; q++) {
        const o = r.origin[q]!;
        if (o < n) lists[o]!.push(q);
      }
      lib.byOrigin = lists.map((l) => new Picker(r.weight, l));
      lib.pedRate = peds.rate;
    }
    const hp = new Set(this.store.demand?.hourPeriod ?? []);
    for (let q = 0; q < r.count; q++) {
      let minF = Infinity;
      for (const p of hp) minF = Math.min(minF, r.speedFactor[4 * q + p]!);
      if (!Number.isFinite(minF) || minF <= 0) minF = 1;
      const len = r.dist[r.vertexOffset[q + 1]! - 1]!;
      lib.maxDur = Math.max(lib.maxDur, len / (r.speed[q]! * minF));
    }
    lib.maxDur = Math.min(lib.maxDur, 3600);
    return lib;
  }

  private speedOf(r: MoverRoutes, q: number, hour: number): number {
    const p = this.store.demand?.hourPeriod[hour] ?? 2;
    const f = r.speedFactor[4 * q + p]!;
    return r.speed[q]! * (f > 0 ? f : 1);
  }

  /** Departures of (slot starting at `start`, mode, tile index k), cached. Empty until the tile's
   * files are loaded. */
  departures(start: number, mode: AmbientMode, k: number): Departure[] {
    const lib = this.lib(mode, k);
    if (!lib) return [];
    const slot = slotAt(start);
    const tile = this.store.tiles[k]!;
    const key = `${slot.serviceDay}:${mode}:${tile}:${slot.index}`;
    let out = this.cache.get(key);
    if (out) return out;
    out = [];
    const r = mulberry32(hashSeed(key));
    const dt = DAY_TYPES.indexOf(
      dayTypeOf(slot.serviceDay, this.manifest.calendar),
    );
    const h = slot.hour;
    const add = (route: number, u: number, v: number) => {
      if (route < 0) return;
      const speed = this.speedOf(lib.routes, route, h);
      const len = lib.routes.dist[lib.routes.vertexOffset[route + 1]! - 1]!;
      out!.push({
        id: hashSeed(`${key}:${out!.length}`),
        route,
        t0: start + u * SLOT,
        speed,
        dur: len / speed,
        variant: v,
      });
    };
    if (mode === "walk") {
      const rate = lib.pedRate!;
      for (let p = 0; p < lib.byOrigin!.length; p++) {
        const n = poisson((rate[72 * p + 24 * dt + h]! * SLOT) / 3600, r);
        for (let i = 0; i < n; i++) {
          const route = lib.byOrigin![p]!.pick(r());
          add(route, r(), Math.floor(r() * PED.length));
        }
      }
    } else {
      const demand = this.store.demand;
      const d = this.store.demandRow[k]!;
      const row =
        demand && d >= 0 ? demand.rates[mode][DAY_TYPES[dt]!][d] : null;
      const n = row ? poisson((row[h]! * SLOT) / 3600, r) : 0;
      for (let i = 0; i < n; i++) {
        const route = lib.picker.pick(r());
        const u = r();
        add(route, u, mode === "car" ? carVariant(r()) : 0);
      }
    }
    if (this.cache.size > 12_000) this.cache.clear();
    this.cache.set(key, out);
    return out;
  }

  /** Every departure of a mode and tile still on its route at t, in slot then draw order. */
  *active(t: number, mode: AmbientMode, k: number): Generator<Departure> {
    const lib = this.lib(mode, k);
    if (!lib) return;
    const first = Math.floor((t - lib.maxDur) / SLOT) * SLOT;
    for (let s = first; s <= t; s += SLOT) {
      for (const d of this.departures(s, mode, k)) {
        if (d.t0 <= t && t < d.t0 + d.dur) yield d;
      }
    }
  }
}

interface Live {
  mode: AmbientMode;
  k: number;
  d: Departure;
}

export class AmbientSource implements SimSource {
  readonly name = "ambient";
  private pt = { x: 0, y: 0, dx: 0, dy: 0 };
  private seen = new Map<number, Live>();
  /** Tiles simulated in the last frame (perf overlay). */
  ringSize = 0;

  constructor(readonly model: AmbientModel) {}

  write(req: FrameRequest, out: Record<Layer, LayerWriter>): void {
    const t = req.t;
    const vx = req.cx;
    const vy = -req.cz;
    const store = this.model.store;
    const ring = ringTiles(
      store.centres,
      vx,
      vy,
      ringRadius(req.width),
      RING.maxTiles,
    );
    this.ringSize = ring.length;
    const ks = ring.map((r) => r.k);
    store.want("car", ks);
    store.want("bike", ks);
    const walkRing =
      req.pedRadius > 0
        ? ring.filter((r) => Math.sqrt(r.d2) <= req.pedRadius + WALK_REACH)
        : [];
    const wk = walkRing.map((r) => r.k);
    store.want("walk", wk);
    store.want("peds", wk);
    this.seen.clear();
    const r2 = req.pedRadius * req.pedRadius;
    for (const mode of ["car", "bike", "walk"] as const) {
      const w = out[LAYER_OF[mode]];
      for (const { k } of mode === "walk" ? walkRing : ring) {
        const lib = this.model.lib(mode, k);
        if (!lib) continue;
        const R = lib.routes;
        let full = false;
        for (const d of this.model.active(t, mode, k)) {
          const a = R.vertexOffset[d.route]!;
          const b = R.vertexOffset[d.route + 1]!;
          const p = along(R.xy, R.dist, a, b, (t - d.t0) * d.speed, this.pt);
          if (mode === "walk" && (p.x - vx) ** 2 + (p.y - vy) ** 2 > r2)
            continue;
          if (!w.push(p.x, 0, -p.y, headingOf(p.dx, p.dy), d.id, d.variant)) {
            full = true;
            break;
          }
          if (mode !== "walk") this.seen.set(d.id, { mode, k, d });
        }
        if (full) break;
      }
    }
  }

  inspect(layer: Layer, id: number, t: number): InspectInfo | null {
    if (layer !== "car" && layer !== "bike") return null;
    const l = this.seen.get(id);
    if (!l) return null;
    const { d } = l;
    const kind =
      layer === "bike"
        ? "bike"
        : d.variant === 8
          ? "taxi"
          : d.variant === 9
            ? "van"
            : "car";
    return {
      layer,
      id,
      kind,
      fields: {
        speed: Math.round(d.speed * 3.6),
        remaining: Math.max(0, Math.round((d.t0 + d.dur - t) * d.speed)),
        eta: Math.max(0, Math.round(d.t0 + d.dur - t)),
      },
    };
  }
}
