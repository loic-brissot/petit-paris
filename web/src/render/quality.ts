// Quality tiers (docs/M1-PLAN.md §8): chosen from GPU caps + DPR + a 2-second frame-time probe,
// overridable (`?quality=`, the UI toggle, persisted in localStorage).

import type { WebGLRenderer } from "three";

export const TIERS = ["low", "medium", "high"] as const;
export type Tier = (typeof TIERS)[number];
export type QualityChoice = Tier | "auto";

export interface TierSettings {
  dprMax: number;
  shadows: boolean;
  shadowSize: number;
  postfx: boolean;
  /** MSAA samples on the post-FX target (0 = none). */
  msaa: number;
  /** Pedestrians are simulated/drawn within this radius of the view target, metres. */
  pedRadius: number;
  /** Camera distance under which a tile uses lod0, metres. */
  lodNear: number;
}

export const SETTINGS: Record<Tier, TierSettings> = {
  low: {
    dprMax: 1.5,
    shadows: false,
    shadowSize: 0,
    postfx: false,
    msaa: 0,
    pedRadius: 300,
    lodNear: 900,
  },
  medium: {
    dprMax: 2,
    shadows: false,
    shadowSize: 1024,
    postfx: true,
    msaa: 0,
    pedRadius: 500,
    lodNear: 1400,
  },
  high: {
    dprMax: 2,
    shadows: true,
    shadowSize: 2048,
    postfx: true,
    msaa: 4,
    pedRadius: 700,
    lodNear: 2000,
  },
};

const KEY = "pp.quality";

export function storedChoice(): QualityChoice {
  try {
    const v = localStorage.getItem(KEY);
    if (v === "auto" || TIERS.includes(v as Tier)) return v as QualityChoice;
  } catch {
    /* storage blocked */
  }
  return "auto";
}

export function storeChoice(c: QualityChoice): void {
  try {
    localStorage.setItem(KEY, c);
  } catch {
    /* storage blocked */
  }
}

export interface GpuInfo {
  renderer: string;
  webgl2: boolean;
  maxTexture: number;
  mobile: boolean;
  dpr: number;
}

export function gpuInfo(r: WebGLRenderer): GpuInfo {
  const gl = r.getContext();
  const ext = gl.getExtension("WEBGL_debug_renderer_info");
  const name = ext ? String(gl.getParameter(ext.UNMASKED_RENDERER_WEBGL)) : "";
  return {
    renderer: name,
    webgl2: r.capabilities.isWebGL2,
    maxTexture: r.capabilities.maxTextureSize,
    mobile:
      matchMedia("(pointer: coarse)").matches ||
      /Mobi|Android|iPhone|iPad/.test(navigator.userAgent),
    dpr: window.devicePixelRatio || 1,
  };
}

/** First guess before the probe. Phones start on medium (the budget tier), weak GPUs on low. */
export function guessTier(g: GpuInfo): Tier {
  const weak =
    /(Mali-(T\d+|G[1-5]\d)\b|Adreno \(TM\) [3-5]\d\d|PowerVR|Intel\(R\) (HD|UHD) Graphics [1-6]\d\d\b|SwiftShader|llvmpipe)/i;
  if (!g.webgl2 || g.maxTexture < 4096 || weak.test(g.renderer)) return "low";
  if (g.mobile) return "medium";
  return "high";
}

/**
 * Frame-time probe: median frame time over ~2 s of rendering. Call `sample(dtMs)` every frame;
 * `verdict()` returns the tier to step down to, or null to keep the current one.
 */
export class FrameProbe {
  private samples: number[] = [];
  private elapsed = 0;
  constructor(private readonly duration = 2000) {}

  get done(): boolean {
    return this.elapsed >= this.duration;
  }

  sample(dtMs: number): void {
    if (this.done) return;
    this.elapsed += dtMs;
    if (dtMs < 250) this.samples.push(dtMs); // skip stalls (tab switch, shader compile)
  }

  median(): number {
    const s = [...this.samples].sort((a, b) => a - b);
    return s[Math.floor(s.length / 2)] ?? 0;
  }

  verdict(tier: Tier): Tier | null {
    const m = this.median();
    if (tier === "high" && m > 19) return "medium";
    if (tier === "medium" && m > 28) return "low";
    return null;
  }
}
