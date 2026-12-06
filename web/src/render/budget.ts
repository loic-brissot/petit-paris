// Frame budgets (docs/M1-PLAN.md §8, medium tier on iPhone 12 / Pixel 6a) and a governor that keeps
// the scene inside them: when triangles or draw calls stay over budget, near-LOD tiles are pulled in.

export const BUDGETS = {
  firstFrameMs: 4000,
  transferMB: 15,
  triangles: 400_000,
  drawCalls: 120,
} as const;

/** Fraction of the budget the governor aims for, leaving room for UI / post-FX passes. */
const HEADROOM = 0.92;
const MIN_LOD_NEAR = 350;

export class BudgetGovernor {
  private over = 0;
  private under = 0;
  /** Current near-LOD distance, between the floor and the tier's setting. */
  lodNear: number;

  constructor(private tierLodNear: number) {
    this.lodNear = tierLodNear;
  }

  setTier(lodNear: number): void {
    this.tierLodNear = lodNear;
    this.lodNear = Math.min(this.lodNear, lodNear);
  }

  /**
   * One frame's stats; returns the LOD distance to use. Steps down after ~1 s over budget, back up
   * after ~5 s comfortably under it, so it settles instead of oscillating.
   */
  sample(triangles: number, calls: number, dt: number): number {
    const t = triangles / (BUDGETS.triangles * HEADROOM);
    const c = calls / (BUDGETS.drawCalls * HEADROOM);
    const load = Math.max(t, c);
    if (load > 1) {
      this.over += dt;
      this.under = 0;
      if (this.over > 1 && this.lodNear > MIN_LOD_NEAR) {
        this.lodNear = Math.max(MIN_LOD_NEAR, this.lodNear * 0.85);
        this.over = 0;
      }
    } else if (load < 0.75) {
      this.under += dt;
      this.over = 0;
      if (this.under > 5 && this.lodNear < this.tierLodNear) {
        this.lodNear = Math.min(this.tierLodNear, this.lodNear * 1.1);
        this.under = 0;
      }
    } else {
      this.over = 0;
      this.under = 0;
    }
    return this.lodNear;
  }
}

/** "✓" / "✗" against a budget, for the perf overlay. */
export const mark = (v: number, budget: number): string =>
  v <= budget ? "✓" : "✗";
