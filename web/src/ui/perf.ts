// `?perf` overlay: fps, frame time, draw calls, triangles, instances, tier, transfer.

import type { WebGLRenderer } from "three";

export interface PerfSource {
  renderer: WebGLRenderer;
  tier: () => string;
  dpr: () => number;
  /** Extra rows (label → value), e.g. instances per mode, tiles loaded. */
  extra: () => Record<string, string | number>;
}

/** Bytes transferred so far (resource timing; same-origin entries have sizes). */
export function transferredBytes(): number {
  let n = 0;
  for (const e of performance.getEntriesByType(
    "resource",
  ) as PerformanceResourceTiming[]) {
    n += e.transferSize || e.encodedBodySize || 0;
  }
  const nav = performance.getEntriesByType("navigation")[0] as
    PerformanceNavigationTiming | undefined;
  return n + (nav?.transferSize ?? 0);
}

export class PerfOverlay {
  readonly el = document.createElement("pre");
  private frames: number[] = [];
  private last = 0;
  private acc = 0;
  /** Worst frame of the last second, ms. */
  private worst = 0;
  readonly history: { fps: number; calls: number; tris: number }[] = [];

  constructor(private readonly src: PerfSource) {
    this.el.className = "perf";
    document.body.append(this.el);
  }

  /** Call once per frame, after rendering. */
  frame(now: number): void {
    const dt = this.last ? now - this.last : 16;
    this.last = now;
    this.frames.push(dt);
    this.worst = Math.max(this.worst, dt);
    this.acc += dt;
    if (this.acc < 500) return;
    const n = this.frames.length;
    const mean = this.frames.reduce((a, b) => a + b, 0) / n;
    const fps = 1000 / mean;
    const info = this.src.renderer.info;
    const rows: Record<string, string | number> = {
      fps: fps.toFixed(1),
      "frame ms": `${mean.toFixed(1)} (max ${this.worst.toFixed(0)})`,
      "draw calls": info.render.calls,
      triangles: info.render.triangles.toLocaleString("en"),
      tier: this.src.tier(),
      dpr: this.src.dpr().toFixed(2),
      geometries: info.memory.geometries,
      textures: info.memory.textures,
      "MB in": (transferredBytes() / 1e6).toFixed(2),
      ...this.src.extra(),
    };
    this.history.push({
      fps,
      calls: info.render.calls,
      tris: info.render.triangles,
    });
    if (this.history.length > 240) this.history.shift();
    this.el.textContent = Object.entries(rows)
      .map(([k, v]) => `${k.padEnd(11)} ${v}`)
      .join("\n");
    this.frames = [];
    this.acc = 0;
    this.worst = 0;
  }
}
