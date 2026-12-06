// Search index (docs/formats.md §9). Mirrors pipeline/src/petit_paris/formats/search.py.

import { arr, fail, num, obj, oneOf, root, str } from "./json";

export const SEARCH_KINDS = ["station", "velib", "landmark", "street"] as const;
export type SearchKind = (typeof SEARCH_KINDS)[number];

export interface SearchEntry {
  name: string;
  kind: SearchKind;
  x: number;
  y: number;
  /** View width (m) that frames the result, e.g. a street's length. Absent: the client's default. */
  width?: number;
  /** Station `id` (stations.json), GBFS `station_id` (velib) or landmark `id`. Absent for streets. */
  ref?: string;
}

const LIGATURES: Record<string, string> = { œ: "oe", æ: "ae", ß: "ss" };

/**
 * Search key: lowercase, ligatures split, accents dropped, anything else non-alphanumeric becomes
 * one space, trimmed. Must equal the pipeline's `search.fold` (checked against the fixtures).
 */
export const fold = (s: string): string =>
  s
    .toLowerCase()
    .replace(/[œæß]/g, (c) => LIGATURES[c]!)
    .normalize("NFKD")
    .replace(/\p{M}/gu, "")
    .replace(/[^a-z0-9]+/g, " ")
    .trim();

export function parseSearchIndex(input: unknown): SearchEntry[] {
  return arr(root(input).entries, "$.entries").map((e, k) => {
    const p = `$.entries[${k}]`;
    const o = obj(e, p);
    if (!fold(str(o.name, `${p}.name`)))
      throw fail(`${p}.name`, "folds to an empty key");
    const kind = oneOf(o.kind, `${p}.kind`, SEARCH_KINDS);
    num(o.x, `${p}.x`);
    num(o.y, `${p}.y`);
    if (o.width !== undefined && num(o.width, `${p}.width`) <= 0)
      throw fail(`${p}.width`, "must be > 0");
    if (kind === "street") {
      if (o.ref !== undefined) throw fail(`${p}.ref`, "streets have no ref");
    } else str(o.ref, `${p}.ref`);
    return o as unknown as SearchEntry;
  });
}
