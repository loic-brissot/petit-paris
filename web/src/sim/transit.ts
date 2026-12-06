// Metro / RER / tram trains: positions interpolated from the GTFS timetable (docs/formats.md §4).
//
// A trip is shown from its first arrival to its last arrival. At a stop it sits at the stop's
// distance between arr and dep; between stops it moves along the shape with a smoothstep
// speed profile, so it leaves and reaches each stop exactly on the timetable.

import { hashSeed } from "../rng";
import { activeServiceDays, sds } from "../core/time";
import {
  type Route,
  type Shapes,
  type Station,
  type Trips,
  NONE_U16,
  parseRoutes,
  parseStations,
  readShapes,
  readTrips,
  tripsPath,
} from "../data/formats";
import type { Layer, LayerWriter } from "./layout";
import type { BuildInfo } from "./protocol";
import {
  type FrameRequest,
  type InspectInfo,
  type SimSource,
  headingOf,
} from "./sim";

export interface TripState {
  /** Distance along the shape, m. */
  dist: number;
  /** Index (within the trip) of the stop the train is at, or of the next stop when moving. */
  next: number;
  atStop: boolean;
}

/** State of trip `k` at service-day seconds `T`, or null when it isn't running. */
export function tripStateAt(tr: Trips, k: number, T: number): TripState | null {
  const a = tr.stopOffset[k]!;
  const b = tr.stopOffset[k + 1]!;
  if (T < tr.arr[a]! || T > tr.arr[b - 1]!) return null;
  // Binary search the last stop with arr <= T.
  let lo = a;
  let hi = b - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (tr.arr[mid]! <= T) lo = mid;
    else hi = mid - 1;
  }
  const s = lo;
  if (T <= tr.dep[s]! || s === b - 1) {
    return { dist: tr.stopDist[s]!, next: s - a, atStop: true };
  }
  const t0 = tr.dep[s]!;
  const t1 = tr.arr[s + 1]!;
  const u = t1 > t0 ? (T - t0) / (t1 - t0) : 1;
  const e = u * u * (3 - 2 * u);
  const d0 = tr.stopDist[s]!;
  const d1 = tr.stopDist[s + 1]!;
  return { dist: d0 + (d1 - d0) * e, next: s + 1 - a, atStop: false };
}

/** Point on shape `k` at distance `d` (clamped): world x, y, z and the travel direction. */
export function shapePointAt(
  sh: Shapes,
  k: number,
  d: number,
  out: { x: number; y: number; z: number; dx: number; dy: number },
): typeof out {
  const a = sh.vertexOffset[k]!;
  const b = sh.vertexOffset[k + 1]!;
  const dist = sh.dist;
  let lo = a;
  let hi = b - 2;
  if (d <= dist[a]!) hi = a;
  else if (d >= dist[b - 1]!) lo = hi = b - 2;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (dist[mid]! <= d) lo = mid;
    else hi = mid - 1;
  }
  const i = lo;
  const span = dist[i + 1]! - dist[i]!;
  const u = span > 0 ? Math.min(1, Math.max(0, (d - dist[i]!) / span)) : 0;
  const p = sh.xyz;
  const x0 = p[3 * i]!;
  const y0 = p[3 * i + 1]!;
  const z0 = p[3 * i + 2]!;
  const x1 = p[3 * i + 3]!;
  const y1 = p[3 * i + 4]!;
  const z1 = p[3 * i + 5]!;
  out.x = x0 + (x1 - x0) * u;
  out.y = y0 + (y1 - y0) * u;
  out.z = z0 + (z1 - z0) * u;
  out.dx = x1 - x0;
  out.dy = y1 - y0;
  return out;
}

/** Metres a train on the surface (z ≥ 0) is raised; it eases to 0 by 2 m underground. */
export const SURFACE_LIFT = 0.8;

export const trainId = (serviceDay: string, tripKey: number): number =>
  hashSeed(`train:${serviceDay}:${tripKey}`);

interface Loaded {
  day: string;
  hour: number;
  trips: Trips;
}

export class TransitSource implements SimSource {
  readonly name = "transit";
  private files = new Map<string, Loaded | "loading" | "missing">();
  private pt = { x: 0, y: 0, z: 0, dx: 0, dy: 0 };
  /** id → where to find the trip, for inspect. */
  private where = new Map<number, { f: Loaded; k: number }>();

  constructor(
    private readonly build: BuildInfo,
    readonly routes: Route[],
    readonly shapes: Shapes,
    readonly stations: Station[],
    private readonly fetchBin: (url: string) => Promise<ArrayBuffer>,
  ) {}

  static async load(
    build: BuildInfo,
    fetchJson: (url: string) => Promise<unknown>,
    fetchBin: (url: string) => Promise<ArrayBuffer>,
  ): Promise<TransitSource> {
    const t = build.manifest.transit;
    const [routes, shapes, stations] = await Promise.all([
      fetchJson(build.transitRoot + t.routes).then(parseRoutes),
      fetchBin(build.transitRoot + t.shapes).then(readShapes),
      fetchJson(build.transitRoot + t.stations).then(parseStations),
    ]);
    return new TransitSource(build, routes, shapes, stations, fetchBin);
  }

  /** The (serviceDay, hour) files needed at `t`, loaded or being loaded. */
  private filesAt(t: number): Loaded[] {
    const out: Loaded[] = [];
    const hours = this.build.manifest.transit.tripHours;
    for (const day of activeServiceDays(t)) {
      const avail = hours[day];
      if (!avail) continue;
      const H = Math.floor(sds(t, day) / 3600);
      for (const h of [H - 1, H, H + 1]) {
        if (!avail.includes(h)) continue;
        const key = `${day}/${h}`;
        const f = this.files.get(key);
        if (f === undefined) this.fetch(key, day, h);
        else if (f !== "loading" && f !== "missing") out.push(f);
      }
    }
    return out;
  }

  private fetch(key: string, day: string, hour: number): void {
    this.files.set(key, "loading");
    this.fetchBin(
      this.build.transitRoot + tripsPath(this.build.manifest, day, hour),
    )
      .then((b) => this.files.set(key, { day, hour, trips: readTrips(b) }))
      .catch((e) => {
        console.warn(`[transit] ${key}:`, e);
        this.files.set(key, "missing");
      });
    // Keep memory bounded: drop files more than 3 hours away from any recent request.
    if (this.files.size > 24) {
      for (const k of [...this.files.keys()].slice(0, this.files.size - 24))
        this.files.delete(k);
    }
  }

  write(req: FrameRequest, out: Record<Layer, LayerWriter>): void {
    const w = out.train;
    this.where.clear();
    const files = this.filesAt(req.t);
    // A trip spanning several hours is in each of their files (formats.md §4.4). It's drawn from
    // the earliest loaded one: in file h, skip it when it started before h and file h − 1 of the
    // same day is loaded too (the contract guarantees it's there). No per-trip keys per frame.
    const loaded = new Set(files.map((f) => `${f.day}/${f.hour}`));
    for (const f of files) {
      const T = sds(req.t, f.day);
      const tr = f.trips;
      const start = f.hour * 3600;
      const prevLoaded = loaded.has(`${f.day}/${f.hour - 1}`);
      for (let k = 0; k < tr.count; k++) {
        if (prevLoaded && tr.dep[tr.stopOffset[k]!]! < start) continue;
        const st = tripStateAt(tr, k, T);
        if (!st) continue;
        const p = shapePointAt(this.shapes, tr.shape[k]!, st.dist, this.pt);
        const id = trainId(f.day, tr.tripKey[k]!);
        this.where.set(id, { f, k });
        // three.js space: (x, up, −y). Trains ride their track; on the surface they're lifted so
        // the body sits on the street instead of half in it.
        const y = p.z + SURFACE_LIFT * Math.min(1, Math.max(0, 1 + p.z / 2));
        if (!w.push(p.x, y, -p.y, headingOf(p.dx, p.dy), id, tr.route[k]!))
          return;
      }
    }
  }

  inspect(layer: Layer, id: number, t: number): InspectInfo | null {
    if (layer !== "train") return null;
    const hit = this.where.get(id);
    if (!hit) return null;
    const { f, k } = hit;
    const tr = f.trips;
    const route = this.routes[tr.route[k]!];
    const st = tripStateAt(tr, k, sds(t, f.day));
    const a = tr.stopOffset[k]!;
    let nextName: string | null = null;
    let eta: number | null = null;
    if (st) {
      // Next named stop at or after the current one.
      for (let s = a + st.next; s < tr.stopOffset[k + 1]!; s++) {
        const si = tr.station[s]!;
        if (si === NONE_U16) continue;
        if (st.atStop && s === a + st.next) {
          nextName = this.stations[si]?.name ?? null;
          eta = 0;
          break;
        }
        nextName = this.stations[si]?.name ?? null;
        eta = Math.max(0, Math.round(tr.arr[s]! - sds(t, f.day)));
        break;
      }
    }
    return {
      layer,
      id,
      kind: route?.mode ?? "metro",
      title: route?.short ?? "",
      color: route?.color,
      textColor: route?.textColor,
      fields: {
        line: route?.long ?? "",
        headsign: tr.headsigns[tr.headsign[k]!] ?? "",
        nextStop: nextName,
        eta,
        atStop: st?.atStop ? 1 : 0,
        delay: "schedule",
      },
    };
  }
}
