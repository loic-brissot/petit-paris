import { describe, expect, it } from "vitest";
import { BUDGETS, BudgetGovernor } from "./budget";

describe("BudgetGovernor", () => {
  it("pulls the near LOD in while over budget, then recovers slowly", () => {
    const g = new BudgetGovernor(1400);
    for (let k = 0; k < 90; k++) g.sample(BUDGETS.triangles * 1.2, 50, 1 / 30);
    expect(g.lodNear).toBeLessThan(1400);
    const low = g.lodNear;
    for (let k = 0; k < 60; k++) g.sample(BUDGETS.triangles * 0.5, 50, 1 / 30);
    expect(g.lodNear).toBe(low); // 2 s under: not yet
    for (let k = 0; k < 600; k++) g.sample(BUDGETS.triangles * 0.5, 50, 1 / 30);
    expect(g.lodNear).toBe(1400);
  });
  it("reacts to draw calls too, with a floor", () => {
    const g = new BudgetGovernor(900);
    for (let k = 0; k < 3000; k++) g.sample(1000, 500, 1 / 30);
    expect(g.lodNear).toBe(350);
  });
  it("holds steady in the comfortable band", () => {
    const g = new BudgetGovernor(1400);
    for (let k = 0; k < 900; k++)
      g.sample(BUDGETS.triangles * 0.85, 80, 1 / 30);
    expect(g.lodNear).toBe(1400);
  });
});
