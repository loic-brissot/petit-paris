// Synthetic live feeds for the dev server: Vélib' snapshots/history and weather, computed for "now"
// from seeded rides, so ride inference and station fill can be exercised without the Lambdas.

import { hashSeed, mulberry32 } from "../../src/rng";
import type { SynthBuild } from "./city";

type St = SynthBuild["velibStations"][number];
interface Ride {
  from: number;
  to: number;
  dep: number;
  arr: number;
  ebike: boolean;
}

function poisson(r: () => number, l: number): number {
  const L = Math.exp(-l);
  let k = 0;
  let p = 1;
  while ((p *= r()) > L) k++;
  return k;
}

const ridesCache = new Map<number, Ride[]>();

/** Rides starting during epoch minute `m`. */
function ridesOfMinute(st: St[], m: number): Ride[] {
  let v = ridesCache.get(m);
  if (v) return v;
  const r = mulberry32(hashSeed(`ride:${m}`));
  const h = new Date(m * 60_000).getUTCHours() + 1;
  const busy = h >= 7 && h <= 21 ? 5 : 1.2;
  v = [];
  for (let n = poisson(r, busy); n > 0; n--) {
    const from = Math.floor(r() * st.length);
    let to = from;
    let d = 0;
    for (let tries = 0; tries < 10; tries++) {
      to = Math.floor(r() * st.length);
      d = Math.hypot(st[to]!.x - st[from]!.x, st[to]!.y - st[from]!.y);
      if (d > 400 && d < 3000) break;
    }
    if (to === from || d <= 400) continue;
    const dep = m * 60 + Math.floor(r() * 60);
    const kmh = 11 + r() * 8;
    v.push({
      from,
      to,
      dep,
      arr: dep + Math.round((d * 1.25) / (kmh / 3.6)),
      ebike: r() < 0.35,
    });
  }
  ridesCache.set(m, v);
  return v;
}

/** Events `[t, station, dMech, dEbike]` with t in [a, b), aggregated and sorted. */
function events(
  st: St[],
  a: number,
  b: number,
): [number, number, number, number][] {
  const acc = new Map<string, [number, number, number, number]>();
  const add = (t: number, s: number, dm: number, de: number) => {
    const k = `${t}:${s}`;
    const e = acc.get(k) ?? [t, s, 0, 0];
    e[2] += dm;
    e[3] += de;
    acc.set(k, e);
  };
  for (let m = Math.floor((a - 3600) / 60); m < Math.ceil(b / 60); m++) {
    for (const r of ridesOfMinute(st, m)) {
      if (r.dep >= a && r.dep < b)
        add(r.dep, r.from, r.ebike ? 0 : -1, r.ebike ? -1 : 0);
      if (r.arr >= a && r.arr < b)
        add(r.arr, r.to, r.ebike ? 0 : 1, r.ebike ? 1 : 0);
    }
  }
  return [...acc.values()]
    .filter((e) => e[2] !== 0 || e[3] !== 0)
    .sort((x, y) => x[0] - y[0] || x[1] - y[1]);
}

export function velibStationsJson(st: St[], now: number): string {
  return (
    JSON.stringify({
      schema: 1,
      fetched: now - 600,
      stations: st.map((s) => [s.id, s.code, s.name, s.x, s.y, s.capacity]),
    }) + "\n"
  );
}

export function velibLatestJson(st: St[], now: number): string {
  const t = now - 20;
  const fill = st.map((s, k) => {
    const r = mulberry32(hashSeed(`fill:${k}`));
    return [
      Math.floor(s.capacity * r() * 0.5),
      Math.floor(s.capacity * r() * 0.25),
    ] as [number, number];
  });
  // Base counts are "6 h ago"; replay the deltas since then.
  for (const [, s, dm, de] of events(st, t - 6 * 3600, t + 1)) {
    fill[s]![0] += dm;
    fill[s]![1] += de;
  }
  const s = st.map((x, k) => {
    const m = Math.max(0, fill[k]![0]!);
    const e = Math.max(0, fill[k]![1]!);
    return k % 37 === 5 ? null : [m, e, Math.max(0, x.capacity - m - e)];
  });
  return JSON.stringify({ schema: 1, t, fetched: now, s }) + "\n";
}

export function velibHistoryJson(
  st: St[],
  now: number,
  hourStartUtc: number,
): string | null {
  if (hourStartUtc > now) return null;
  const end = Math.min(hourStartUtc + 3600, now - 20 + 1);
  return (
    JSON.stringify({
      schema: 1,
      fetched: now,
      e: events(st, hourStartUtc, end),
    }) + "\n"
  );
}

export function weatherJson(now: number): string {
  const h = (new Date(now * 1000).getUTCHours() + 1) % 24;
  return (
    JSON.stringify({
      schema: 1,
      fetched: now,
      current: {
        time: now - (now % 900),
        interval: 900,
        temperature_2m: 7.5,
        precipitation: 0,
        cloud_cover: 40,
        visibility: 24000,
        weather_code: 2,
        is_day: h >= 8 && h < 17 ? 1 : 0,
      },
    }) + "\n"
  );
}
