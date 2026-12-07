// Movers stand on the terrain: the writer adds heightAt to the height the sources give.
import { describe, expect, it } from "vitest";
import { heightAt, type Terrain } from "../data/formats/terrain";
import { allocate, countOf, LayerWriter, views } from "./layout";
import { Sim } from "./sim";

/** 3 × 3 samples 100 m apart from (-100, -100); z rises 10 m per column (east), 0 along y. */
const ramp: Terrain = {
  x0: -100,
  y0: -100,
  step: 100,
  nx: 3,
  ny: 3,
  scale: 0.01,
  datum: 0,
  heights: Int16Array.from({ length: 9 }, (_, k) => (k % 3) * 1000),
};

describe("LayerWriter on terrain", () => {
  it("places an instance at heightAt(x, y) plus its own height", () => {
    const v = views(allocate(false));
    const w = new LayerWriter("car", v.layers.car, 4, ramp);
    // three.js (x, y up, z): world (50, 30) is z = -30.
    w.push(50, 0, -30, 1, 1, 0);
    w.push(-100, 1.5, 0, 1, 2, 0);
    w.push(500, -12, 0, 1, 3, 0); // beyond the grid: the edge's height
    const xf = v.layers.car.xf;
    expect(heightAt(ramp, 50, 30)).toBeCloseTo(15);
    expect(xf[1]).toBeCloseTo(15);
    expect(xf[5]).toBeCloseTo(1.5);
    expect(xf[9]).toBeCloseTo(20 - 12); // a tunnel keeps its depth under the surface
    expect([xf[0], xf[2]]).toEqual([50, -30]);
  });

  it("leaves a flat world as it was", () => {
    const v = views(allocate(false));
    new LayerWriter("car", v.layers.car).push(50, 2, -30, 0, 1, 0);
    expect(v.layers.car.xf[1]).toBe(2);
  });

  it("is applied by the Sim to every source", () => {
    const sim = new Sim();
    sim.add({
      name: "one",
      write: (_r, out) => void out.bike.push(100, 0, 0, 0, 1, 0),
    });
    sim.terrain = ramp;
    const v = views(allocate(false));
    sim.frame({ t: 0, cx: 0, cz: 0, width: 1000, pedRadius: 0 }, v);
    expect(countOf(v, "bike")).toBe(1);
    expect(v.layers.bike.xf[1]).toBeCloseTo(20);
  });
});
