// JSON conventions (docs/formats.md §1.4): strict type checks, unknown keys ignored.

import { FormatError } from "./binary";

export const SCHEMA = 1;
export const DAY_TYPES = ["weekday", "saturday", "sunday_holiday"] as const;
export type DayType = (typeof DAY_TYPES)[number];
export const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
export const TILE_RE = /^-?\d+_-?\d+$/;
export const BUILD_RE = /^\d{4}-\d{2}-\d{2}T\d{2}-\d{2}Z-[0-9a-f]{7}$/;

export type Json = Record<string, unknown>;

export const fail = (path: string, msg: string): FormatError =>
  new FormatError(`${path}: ${msg}`);

/** Parse text (or accept an already parsed value) and check `schema` is one of `schemas`. */
export function root(
  input: unknown,
  schemas: readonly number[] = [SCHEMA],
): Json {
  const o = obj(typeof input === "string" ? JSON.parse(input) : input, "$");
  if (!schemas.includes(o.schema as number))
    throw fail("$.schema", `unsupported ${String(o.schema)}`);
  return o;
}

export function obj(v: unknown, path: string): Json {
  if (typeof v !== "object" || v === null || Array.isArray(v)) {
    throw fail(path, "expected object");
  }
  return v as Json;
}

export function arr(v: unknown, path: string, length?: number): unknown[] {
  if (!Array.isArray(v)) throw fail(path, "expected array");
  if (length !== undefined && v.length !== length) {
    throw fail(path, `expected ${length} items, got ${v.length}`);
  }
  return v;
}

export function str(v: unknown, path: string, pattern?: RegExp): string {
  if (typeof v !== "string") throw fail(path, "expected string");
  if (pattern && !pattern.test(v)) throw fail(path, `bad format ${v}`);
  return v;
}

export function num(v: unknown, path: string, min?: number): number {
  if (typeof v !== "number" || !Number.isFinite(v))
    throw fail(path, "expected number");
  if (min !== undefined && v < min) throw fail(path, `expected >= ${min}`);
  return v;
}

export function int(v: unknown, path: string, min?: number): number {
  if (!Number.isInteger(v)) throw fail(path, "expected integer");
  return num(v, path, min);
}

export const nullable = <T>(
  check: (v: unknown, path: string) => T,
  v: unknown,
  path: string,
): T | null => (v === null ? null : check(v, path));

export function oneOf<T extends string>(
  v: unknown,
  path: string,
  allowed: readonly T[],
): T {
  if (!allowed.includes(v as T)) {
    throw fail(path, `expected one of ${allowed.join("|")}, got ${String(v)}`);
  }
  return v as T;
}

export function strictlyAscending(xs: number[] | string[], path: string): void {
  for (let k = 1; k < xs.length; k++) {
    if (xs[k - 1]! >= xs[k]!) throw fail(path, "must be strictly ascending");
  }
}
