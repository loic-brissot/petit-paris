// Pure Europe/Paris calendar helpers (DST-safe). No state: everything is a function of epoch time.
//
// - Service-day seconds (`sds`): seconds since *noon − 12 h* of a GTFS service day, local time
//   (equals local midnight except on DST change days). See docs/formats.md §1.2.
// - Every Paris UTC offset is a whole hour, so 5-minute slot boundaries are multiples of 300 s in
//   epoch time too.

export const TZ = "Europe/Paris";
const DAY = 86_400;

const fmt = new Intl.DateTimeFormat("en-US", {
  timeZone: TZ,
  hourCycle: "h23",
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  second: "2-digit",
  weekday: "short",
});

export interface LocalParts {
  year: number;
  month: number;
  day: number;
  hour: number;
  minute: number;
  second: number;
  /** 0 = Sunday … 6 = Saturday. */
  dow: number;
}

const DOW = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
let cacheKey = NaN;
let cacheVal: LocalParts | null = null;

/** Wall-clock parts in Europe/Paris for an epoch second (fractions are floored). */
export function localParts(epochS: number): LocalParts {
  const s = Math.floor(epochS);
  if (s === cacheKey && cacheVal) return cacheVal;
  const p: Record<string, string> = {};
  for (const { type, value } of fmt.formatToParts(new Date(s * 1000)))
    p[type] = value;
  const out: LocalParts = {
    year: Number(p.year),
    month: Number(p.month),
    day: Number(p.day),
    hour: Number(p.hour),
    minute: Number(p.minute),
    second: Number(p.second),
    dow: DOW.indexOf(p.weekday ?? ""),
  };
  cacheKey = s;
  cacheVal = out;
  return out;
}

/** UTC offset of Europe/Paris at an instant, in seconds (3600 or 7200). */
export function utcOffset(epochS: number): number {
  const p = localParts(epochS);
  const asUtc =
    Date.UTC(p.year, p.month - 1, p.day, p.hour, p.minute, p.second) / 1000;
  return asUtc - Math.floor(epochS);
}

const pad = (n: number, w = 2): string => String(n).padStart(w, "0");

/** Local calendar date `YYYY-MM-DD` of an instant. */
export function localDate(epochS: number): string {
  const p = localParts(epochS);
  return `${pad(p.year, 4)}-${pad(p.month)}-${pad(p.day)}`;
}

export const localHour = (epochS: number): number => localParts(epochS).hour;

/** `YYYY-MM-DD` shifted by `days` (pure calendar arithmetic). */
export function addDays(date: string, days: number): string {
  const [y, m, d] = date.split("-").map(Number) as [number, number, number];
  const t = new Date(Date.UTC(y, m - 1, d + days));
  return `${pad(t.getUTCFullYear(), 4)}-${pad(t.getUTCMonth() + 1)}-${pad(t.getUTCDate())}`;
}

/** Epoch second of a local wall-clock time on a date (the first match on a DST fall-back hour). */
export function localToEpoch(date: string, hour = 0, minute = 0): number {
  const [y, m, d] = date.split("-").map(Number) as [number, number, number];
  const guess = Date.UTC(y, m - 1, d, hour, minute) / 1000;
  // Try both possible offsets; prefer the earlier instant that maps back to the wall time.
  for (const off of [7200, 3600]) {
    const t = guess - off;
    if (utcOffset(t) === off) return t;
  }
  return guess - utcOffset(guess); // non-existent wall time (spring-forward gap)
}

const startCache = new Map<string, number>();

/** Epoch second of "noon minus 12 h" of a service day: the origin of service-day seconds. */
export function serviceDayStart(serviceDay: string): number {
  let v = startCache.get(serviceDay);
  if (v === undefined) {
    v = localToEpoch(serviceDay, 12) - 12 * 3600;
    startCache.set(serviceDay, v);
  }
  return v;
}

/** Service-day seconds of an instant relative to `serviceDay` (may be negative or > 86 400). */
export const sds = (epochS: number, serviceDay: string): number =>
  epochS - serviceDayStart(serviceDay);

/**
 * Service days whose trips can be running at an instant: the local date, and the day before (trips
 * past midnight have `sds ≥ 86 400`). Most recent first.
 */
export function activeServiceDays(epochS: number): [string, string] {
  const today = localDate(epochS);
  return [today, addDays(today, -1)];
}

/** Bounds of the local calendar day containing an instant: `[start, end)` epoch seconds. */
export function localDayBounds(epochS: number): [number, number] {
  const d = localDate(epochS);
  return [localToEpoch(d), localToEpoch(addDays(d, 1))];
}

export const SLOT = 300;

/** The 5-minute slot of an instant, keyed as the ambient-mover contract wants (docs/formats.md §5.4). */
export interface Slot {
  /** Epoch second the slot starts. */
  start: number;
  /** Local date of the slot start (the ambient "service day"). */
  serviceDay: string;
  /** `floor(sds / 300)` within that service day (may be negative on a DST fall-back day). */
  index: number;
  /** Local hour of the slot start. */
  hour: number;
}

export function slotAt(epochS: number): Slot {
  const start = Math.floor(epochS / SLOT) * SLOT;
  const serviceDay = localDate(start);
  return {
    start,
    serviceDay,
    index: Math.floor(sds(start, serviceDay) / SLOT),
    hour: localHour(start),
  };
}

/** Weekday of a `YYYY-MM-DD` (0 = Sunday). */
export function dowOf(date: string): number {
  const [y, m, d] = date.split("-").map(Number) as [number, number, number];
  return new Date(Date.UTC(y, m - 1, d)).getUTCDay();
}

export { DAY };
