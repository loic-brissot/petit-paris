// A street graph rebuilt from route-library polylines (the pipeline's routes share their graph's
// vertices, so consecutive vertices are edges and equal vertices are the same node). Used to route
// inferred Vélib' rides along the bike network. Deterministic: same polylines → same paths.

export class PolylineGraph {
  private nodes = new Map<string, number>();
  readonly x: number[] = [];
  readonly y: number[] = [];
  private adj: number[][] = [];
  private grid = new Map<string, number[]>();
  private cache = new Map<string, Float32Array | null>();
  static readonly CELL = 100;

  get size(): number {
    return this.x.length;
  }

  private node(x: number, y: number): number {
    const key = `${Math.round(x)},${Math.round(y)}`;
    let n = this.nodes.get(key);
    if (n === undefined) {
      n = this.x.length;
      this.nodes.set(key, n);
      this.x.push(x);
      this.y.push(y);
      this.adj.push([]);
      const g = `${Math.floor(x / PolylineGraph.CELL)},${Math.floor(y / PolylineGraph.CELL)}`;
      const cell = this.grid.get(g);
      if (cell) cell.push(n);
      else this.grid.set(g, [n]);
    }
    return n;
  }

  /** Add polyline `xy[2a … 2b)`. */
  addPolyline(xy: Float32Array, a: number, b: number): void {
    let prev = -1;
    for (let v = a; v < b; v++) {
      const n = this.node(xy[2 * v]!, xy[2 * v + 1]!);
      if (prev >= 0 && prev !== n) {
        if (!this.adj[prev]!.includes(n)) this.adj[prev]!.push(n);
        if (!this.adj[n]!.includes(prev)) this.adj[n]!.push(prev);
      }
      prev = n;
    }
    this.cache.clear();
  }

  /** Nearest node within `maxDist`, or -1. Ties break on the lower node index. */
  nearest(x: number, y: number, maxDist = 400): number {
    const C = PolylineGraph.CELL;
    const r = Math.ceil(maxDist / C);
    const cx = Math.floor(x / C);
    const cy = Math.floor(y / C);
    let best = -1;
    let bestD = maxDist * maxDist;
    for (let i = cx - r; i <= cx + r; i++) {
      for (let j = cy - r; j <= cy + r; j++) {
        for (const n of this.grid.get(`${i},${j}`) ?? []) {
          const d = (this.x[n]! - x) ** 2 + (this.y[n]! - y) ** 2;
          if (d < bestD || (d === bestD && n < best)) {
            bestD = d;
            best = n;
          }
        }
      }
    }
    return best;
  }

  /**
   * Shortest path (A*) between two points, as a polyline `[x0, y0, x1, y1, …]` that starts at
   * `(ax, ay)` and ends at `(bx, by)`. Null if the graph can't connect them.
   */
  path(ax: number, ay: number, bx: number, by: number): Float32Array | null {
    const key = `${ax},${ay},${bx},${by}`;
    if (this.cache.has(key)) return this.cache.get(key)!;
    const s = this.nearest(ax, ay);
    const g = this.nearest(bx, by);
    let out: Float32Array | null = null;
    if (s >= 0 && g >= 0) {
      const nodes = this.astar(s, g);
      if (nodes) {
        out = new Float32Array((nodes.length + 2) * 2);
        out[0] = ax;
        out[1] = ay;
        nodes.forEach((n, k) => {
          out![2 + 2 * k] = this.x[n]!;
          out![3 + 2 * k] = this.y[n]!;
        });
        out[out.length - 2] = bx;
        out[out.length - 1] = by;
      }
    }
    if (this.cache.size > 4000) this.cache.clear();
    this.cache.set(key, out);
    return out;
  }

  private astar(s: number, g: number): number[] | null {
    const gx = this.x[g]!;
    const gy = this.y[g]!;
    const h = (n: number) => Math.hypot(this.x[n]! - gx, this.y[n]! - gy);
    const dist = new Map<number, number>([[s, 0]]);
    const from = new Map<number, number>();
    // Binary heap of [f, node]; ties break on node index so the result is deterministic.
    const heap: [number, number][] = [[h(s), s]];
    const less = (a: [number, number], b: [number, number]) =>
      a[0] < b[0] || (a[0] === b[0] && a[1] < b[1]);
    const push = (e: [number, number]) => {
      heap.push(e);
      let i = heap.length - 1;
      while (i > 0) {
        const p = (i - 1) >> 1;
        if (!less(heap[i]!, heap[p]!)) break;
        [heap[i], heap[p]] = [heap[p]!, heap[i]!];
        i = p;
      }
    };
    const pop = (): [number, number] => {
      const top = heap[0]!;
      const last = heap.pop()!;
      if (heap.length) {
        heap[0] = last;
        let i = 0;
        for (;;) {
          const l = 2 * i + 1;
          const r = l + 1;
          let m = i;
          if (l < heap.length && less(heap[l]!, heap[m]!)) m = l;
          if (r < heap.length && less(heap[r]!, heap[m]!)) m = r;
          if (m === i) break;
          [heap[i], heap[m]] = [heap[m]!, heap[i]!];
          i = m;
        }
      }
      return top;
    };
    const closed = new Set<number>();
    let guard = 0;
    while (heap.length && guard++ < 200_000) {
      const [, n] = pop();
      if (n === g) {
        const out = [g];
        let c = g;
        while (from.has(c)) {
          c = from.get(c)!;
          out.push(c);
        }
        return out.reverse();
      }
      if (closed.has(n)) continue;
      closed.add(n);
      const dn = dist.get(n)!;
      for (const m of this.adj[n]!) {
        const d =
          dn + Math.hypot(this.x[m]! - this.x[n]!, this.y[m]! - this.y[n]!);
        if (d < (dist.get(m) ?? Infinity)) {
          dist.set(m, d);
          from.set(m, n);
          push([d + h(m), m]);
        }
      }
    }
    return null;
  }
}

/** Cumulative lengths of a polyline `[x0, y0, …]`. */
export function cumulative(xy: Float32Array): Float32Array {
  const n = xy.length / 2;
  const d = new Float32Array(n);
  for (let k = 1; k < n; k++) {
    d[k] =
      d[k - 1]! +
      Math.hypot(xy[2 * k]! - xy[2 * k - 2]!, xy[2 * k + 1]! - xy[2 * k - 1]!);
  }
  return d;
}

/** Point at distance `s` along polyline `xy` with cumulative lengths `d`. */
export function along(
  xy: ArrayLike<number>,
  d: ArrayLike<number>,
  a: number,
  b: number,
  s: number,
  out: { x: number; y: number; dx: number; dy: number },
): typeof out {
  // Vertex range [a, b) of a flat xy array; d is indexed the same way.
  let lo = a;
  let hi = b - 2;
  if (s <= d[a]!) hi = a;
  else if (s >= d[b - 1]!) lo = hi = b - 2;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (d[mid]! <= s) lo = mid;
    else hi = mid - 1;
  }
  const i = Math.max(a, lo);
  const span = d[i + 1]! - d[i]!;
  const u = span > 0 ? Math.min(1, Math.max(0, (s - d[i]!) / span)) : 0;
  const x0 = xy[2 * i]!;
  const y0 = xy[2 * i + 1]!;
  const x1 = xy[2 * i + 2]!;
  const y1 = xy[2 * i + 3]!;
  out.x = x0 + (x1 - x0) * u;
  out.y = y0 + (y1 - y0) * u;
  out.dx = x1 - x0;
  out.dy = y1 - y0;
  return out;
}
