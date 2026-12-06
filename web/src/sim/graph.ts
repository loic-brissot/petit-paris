// A street graph rebuilt from route-library polylines (the pipeline's routes share their graph's
// vertices, so consecutive vertices are edges and equal vertices are the same node). Used to route
// inferred Vélib' rides along the bike network.
//
// Every edge is tagged with the library (tile) that brought it, and a search may be limited to some
// tags: a ride is routed on the libraries of a fixed corridor of tiles, so its path does not depend
// on which other tiles happen to be loaded. Ties break on coordinates, never on insertion order, so
// the same polylines give the same paths whatever order they arrived in.

export class PolylineGraph {
  private nodes = new Map<string, number>();
  readonly x: number[] = [];
  readonly y: number[] = [];
  /** Per node: neighbour, tag, neighbour, tag, … */
  private adj: number[][] = [];
  private grid = new Map<string, number[]>();
  /** Nodes each tag touched (for `removeTag`). */
  private byTag = new Map<number, Set<number>>();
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

  private link(a: number, b: number, tag: number): void {
    const l = this.adj[a]!;
    for (let i = 0; i < l.length; i += 2)
      if (l[i] === b && l[i + 1] === tag) return;
    l.push(b, tag);
  }

  /** Add polyline `xy[2a … 2b)` under `tag`. */
  addPolyline(xy: ArrayLike<number>, a: number, b: number, tag = 0): void {
    let touched = this.byTag.get(tag);
    if (!touched) this.byTag.set(tag, (touched = new Set()));
    let prev = -1;
    for (let v = a; v < b; v++) {
      const n = this.node(xy[2 * v]!, xy[2 * v + 1]!);
      if (prev >= 0 && prev !== n) {
        this.link(prev, n, tag);
        this.link(n, prev, tag);
        touched.add(prev).add(n);
      }
      prev = n;
    }
  }

  /** Drop every edge added under `tag` (nodes stay; they cost little and come back). */
  removeTag(tag: number): void {
    for (const n of this.byTag.get(tag) ?? []) {
      const l = this.adj[n]!;
      const keep: number[] = [];
      for (let i = 0; i < l.length; i += 2)
        if (l[i + 1] !== tag) keep.push(l[i]!, l[i + 1]!);
      this.adj[n] = keep;
    }
    this.byTag.delete(tag);
  }

  private hasEdge(n: number, allowed: ReadonlySet<number> | null): boolean {
    const l = this.adj[n]!;
    if (!allowed) return l.length > 0;
    for (let i = 1; i < l.length; i += 2) if (allowed.has(l[i]!)) return true;
    return false;
  }

  /** Coordinate order (x, then y): the tie-break that does not depend on insertion order. */
  private before(a: number, b: number): boolean {
    return (
      this.x[a]! < this.x[b]! ||
      (this.x[a] === this.x[b] && this.y[a]! < this.y[b]!)
    );
  }

  /** Nearest node within `maxDist` with an edge (of an `allowed` tag), or -1. */
  nearest(
    x: number,
    y: number,
    maxDist = 400,
    allowed: ReadonlySet<number> | null = null,
  ): number {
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
          if (d > bestD || !this.hasEdge(n, allowed)) continue;
          if (d < bestD || best < 0 || this.before(n, best)) {
            bestD = d;
            best = n;
          }
        }
      }
    }
    return best;
  }

  /**
   * Shortest path (A*) between two points over the edges of `allowed` tags (all when null), as a
   * polyline `[x0, y0, x1, y1, …]` that starts at `(ax, ay)` and ends at `(bx, by)`. Null if the
   * graph can't connect them.
   */
  path(
    ax: number,
    ay: number,
    bx: number,
    by: number,
    allowed: ReadonlySet<number> | null = null,
  ): Float32Array | null {
    const s = this.nearest(ax, ay, 400, allowed);
    const g = this.nearest(bx, by, 400, allowed);
    if (s < 0 || g < 0) return null;
    const nodes = this.astar(s, g, allowed);
    if (!nodes) return null;
    const out = new Float32Array((nodes.length + 2) * 2);
    out[0] = ax;
    out[1] = ay;
    nodes.forEach((n, k) => {
      out[2 + 2 * k] = this.x[n]!;
      out[3 + 2 * k] = this.y[n]!;
    });
    out[out.length - 2] = bx;
    out[out.length - 1] = by;
    return out;
  }

  private astar(
    s: number,
    g: number,
    allowed: ReadonlySet<number> | null,
  ): number[] | null {
    const gx = this.x[g]!;
    const gy = this.y[g]!;
    const h = (n: number) => Math.hypot(this.x[n]! - gx, this.y[n]! - gy);
    const dist = new Map<number, number>([[s, 0]]);
    const from = new Map<number, number>();
    // Binary heap of [f, node]; ties break on coordinates so the result is deterministic.
    const heap: [number, number][] = [[h(s), s]];
    const less = (a: [number, number], b: [number, number]) =>
      a[0] < b[0] || (a[0] === b[0] && this.before(a[1], b[1]));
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
      const l = this.adj[n]!;
      for (let i = 0; i < l.length; i += 2) {
        if (allowed && !allowed.has(l[i + 1]!)) continue;
        const m = l[i]!;
        const d =
          dn + Math.hypot(this.x[m]! - this.x[n]!, this.y[m]! - this.y[n]!);
        const old = dist.get(m) ?? Infinity;
        // Equal costs: keep the predecessor that comes first in coordinate order.
        if (
          d < old ||
          (d === old && from.has(m) && this.before(n, from.get(m)!))
        ) {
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
