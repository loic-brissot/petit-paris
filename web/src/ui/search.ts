// Search (docs/M2-PLAN.md §2, formats.md §9): the baked local index, matched as you type, and
// addresses from the Géoplateforme geocoder (IGN, no key, Paris only).

import { fold, type SearchEntry, type SearchKind } from "../data/formats";
import { l93ToWorld } from "../geo";

export type ResultKind = SearchKind | "address";

export interface Result {
  name: string;
  kind: ResultKind;
  /** World metres (east, north). */
  x: number;
  y: number;
  /** View width that frames it. */
  width: number;
  ref?: string;
  /** Secondary line (an address's postcode and city). */
  detail?: string;
}

/** View width (m) per kind when the index gives none. */
export const DEFAULT_WIDTH: Record<ResultKind, number> = {
  station: 450,
  velib: 250,
  landmark: 600,
  street: 800,
  address: 250,
};

/** Tie-break order between kinds of equal match quality. */
const KIND_RANK: Record<ResultKind, number> = {
  station: 0,
  landmark: 1,
  street: 2,
  velib: 3,
  address: 4,
};

interface Folded {
  e: SearchEntry;
  key: string;
  words: string[];
}

export class SearchIndex {
  private items: Folded[];

  constructor(entries: SearchEntry[]) {
    this.items = entries.map((e) => {
      const key = fold(e.name);
      return { e, key, words: key.split(" ") };
    });
  }

  get size(): number {
    return this.items.length;
  }

  /**
   * Entries whose words start with every word of the query, best first: the whole name, then a
   * name that starts with the query, then words in order, then any word; shorter names first.
   */
  query(q: string, limit = 8): Result[] {
    const key = fold(q);
    if (!key) return [];
    const qw = key.split(" ");
    const scored: { f: Folded; score: number }[] = [];
    for (const f of this.items) {
      if (!qw.every((w) => f.words.some((x) => x.startsWith(w)))) continue;
      let score = 3;
      if (f.key === key) score = 0;
      else if (f.key.startsWith(key)) score = 1;
      else if (f.key.includes(key)) score = 2;
      scored.push({ f, score });
    }
    scored.sort(
      (a, b) =>
        a.score - b.score ||
        KIND_RANK[a.f.e.kind] - KIND_RANK[b.f.e.kind] ||
        a.f.key.length - b.f.key.length ||
        a.f.key.localeCompare(b.f.key),
    );
    // Same name and kind (two halves of a street): keep the first.
    const seen = new Set<string>();
    const out: Result[] = [];
    for (const { f } of scored) {
      const id = `${f.e.kind}:${f.key}`;
      if (seen.has(id)) continue;
      seen.add(id);
      out.push(fromEntry(f.e));
      if (out.length >= limit) break;
    }
    return out;
  }
}

export const fromEntry = (e: SearchEntry): Result => ({
  name: e.name,
  kind: e.kind,
  x: e.x,
  y: e.y,
  width: e.width ?? DEFAULT_WIDTH[e.kind],
  ...(e.ref !== undefined ? { ref: e.ref } : {}),
});

export const GEOCODER = "https://data.geopf.fr/geocodage/search";
/** The geocoder needs at least this many characters. */
export const GEOCODE_MIN = 3;
/** INSEE code of Paris: the geocoder's filter for the 20 arrondissements. */
const PARIS = "75056";

export function geocodeUrl(q: string, limit = 5): string {
  const p = new URLSearchParams({
    q,
    index: "address",
    citycode: PARIS,
    limit: String(limit),
  });
  return `${GEOCODER}?${p}`;
}

/** The geocoder's GeoJSON as results. Its `x` / `y` are Lambert-93, like our world. */
export function parseGeocode(json: unknown): Result[] {
  const fs = (json as { features?: unknown[] } | null)?.features;
  if (!Array.isArray(fs)) return [];
  const out: Result[] = [];
  for (const f of fs) {
    const p = (f as { properties?: Record<string, unknown> }).properties;
    if (!p) continue;
    const { x, y, name, postcode, city, citycode, type } = p;
    if (typeof x !== "number" || typeof y !== "number") continue;
    if (typeof name !== "string" || !name) continue;
    // Paris only (the filter should already ensure it): arrondissements are 75101–75120.
    if (typeof citycode === "string" && !citycode.startsWith("751")) continue;
    const [wx, wy] = l93ToWorld(x, y);
    out.push({
      name,
      kind: "address",
      x: Math.round(wx * 100) / 100,
      y: Math.round(wy * 100) / 100,
      width: type === "street" ? DEFAULT_WIDTH.street : DEFAULT_WIDTH.address,
      detail: [postcode, city].filter((v) => typeof v === "string").join(" "),
    });
  }
  return out;
}

/** Ask the geocoder; aborts with the signal. Throws on network or HTTP errors. */
export async function geocode(
  q: string,
  signal: AbortSignal,
): Promise<Result[]> {
  const r = await fetch(geocodeUrl(q), { signal, mode: "cors" });
  if (!r.ok) throw new Error(`geocoder: HTTP ${r.status}`);
  return parseGeocode(await r.json());
}

/** Addresses the index already has (same name, a few metres away) are dropped. */
export function mergeResults(
  local: Result[],
  remote: Result[],
  limit = 8,
): Result[] {
  const near = (a: Result, b: Result) => Math.hypot(a.x - b.x, a.y - b.y) < 60;
  const extra = remote.filter(
    (r) => !local.some((l) => fold(l.name) === fold(r.name) && near(l, r)),
  );
  return [...local.slice(0, Math.max(3, limit - extra.length)), ...extra].slice(
    0,
    limit,
  );
}
