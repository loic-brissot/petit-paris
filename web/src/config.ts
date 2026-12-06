// Runtime configuration from the URL and build-time env.
//
// Data sources (`?data=`):
// - `site` (default in prod): same origin, `/assets/current.json` and `/live/…`. Falls back to the
//   bundled demo build (the golden fixtures) while no pipeline build is published.
// - `fixtures`: the golden fixtures (`fixtures/`, flat layout, no build directory).
// - `synth` (default in dev): a synthetic 30-tile build served by the dev server (web/dev/synth).
// - `synth-paused` (dev): a pointer that says paused, to see the "back soon" poster.
// - `cdn`: the production CDN, proxied by the dev server under `/cdn/` (same origin, so COEP holds).
// - any URL ending in `/`: a CDN-shaped root (`{url}assets/current.json`, `{url}live/…`).
// `VITE_DATA` sets the default.

import { localToEpoch } from "./core/time";

export interface DataSource {
  name: string;
  /** Root URL ending in `/`. */
  root: string;
  /**
   * `cdn`: `{root}assets/current.json` → `{root}assets/world/v{build}/…` and
   *   `{root}assets/transit/v{build}/…`, live under `{root}live/`.
   * `flat`: the world build and `live/` under `{root}`, the transit build under `{root}transit/`.
   */
  layout: "cdn" | "flat";
  fallback?: DataSource;
}

const params = new URLSearchParams(location.search);

const BASE = import.meta.env.BASE_URL; // "/" (ends with a slash)

export const DEMO: DataSource = {
  name: "demo",
  root: `${BASE}demo/`,
  layout: "flat",
};

function source(name: string): DataSource {
  switch (name) {
    case "site":
      return { name, root: BASE, layout: "cdn", fallback: DEMO };
    case "fixtures":
      return { name, root: `${BASE}fixtures/`, layout: "flat" };
    case "synth":
      return { name, root: `${BASE}synth/`, layout: "cdn" };
    case "synth-paused":
      // Dev only: the kill switch fired (the poster).
      return { name, root: `${BASE}synth-paused/`, layout: "cdn" };
    case "cdn":
      return { name, root: `${BASE}cdn/`, layout: "cdn" };
    default:
      if (/^https?:\/\/.+\/$/.test(name))
        return { name, root: name, layout: "cdn" };
      return source("site");
  }
}

const defaultData =
  (import.meta.env.VITE_DATA as string | undefined) ??
  (import.meta.env.DEV ? "synth" : "site");

export const config = {
  data: source(params.get("data") ?? defaultData),
  /** `?t=2026-12-08T08:05` (local Paris time) or an ISO instant: start scrubbed at that time. */
  startTime: parseStart(params.get("t")),
  perf: params.has("perf"),
  quality: params.get("quality") as "low" | "medium" | "high" | null,
  lang: params.get("lang"),
  /** Weather override: clear, cloudy, rain, snow, fog, storm. */
  weather: params.get("weather"),
  debug: new Set((params.get("debug") ?? "").split(",").filter(Boolean)),
};

function parseStart(v: string | null): number | undefined {
  if (!v) return undefined;
  // A bare local time (no zone) is Europe/Paris wall-clock time.
  const m = /^(\d{4}-\d{2}-\d{2})T(\d{2}):(\d{2})$/.exec(v);
  if (m) return localToEpoch(m[1]!, Number(m[2]), Number(m[3])) * 1000;
  const t = Date.parse(v);
  return Number.isNaN(t) ? undefined : t;
}
