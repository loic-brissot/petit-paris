import { describe, expect, it } from "vitest";
import { DebugSource } from "./debug";
import {
  allocate,
  BUFFER_BYTES,
  CAPS,
  countOf,
  LAYERS,
  LayerWriter,
  views,
} from "./layout";
import { headingOf, Sim } from "./sim";

describe("transform buffer", () => {
  it("lays every section out 4-byte aligned and inside the buffer", () => {
    const v = views(allocate(false));
    for (const l of LAYERS) {
      const L = v.layers[l];
      expect(L.xf.length).toBe(CAPS[l] * 4);
      expect(L.id.byteOffset % 4).toBe(0);
      expect(L.variant.byteOffset + L.variant.length).toBeLessThanOrEqual(
        BUFFER_BYTES,
      );
    }
    expect(v.stations.byteOffset + v.stations.byteLength).toBeLessThanOrEqual(
      BUFFER_BYTES,
    );
  });

  it("enforces the per-layer caps", () => {
    const v = views(allocate(false));
    const w = new LayerWriter("car", v.layers.car, 2);
    expect(w.push(1, 0, 2, 0, 7, 3)).toBe(true);
    expect(w.push(1, 0, 2, 0, 8, 3)).toBe(true);
    expect(w.push(1, 0, 2, 0, 9, 3)).toBe(false);
    expect(Array.from(v.layers.car.id.subarray(0, 2))).toEqual([7, 8]);
  });

  it("works on a SharedArrayBuffer too", () => {
    const v = views(allocate(true));
    expect(v.header.buffer).toBeInstanceOf(SharedArrayBuffer);
  });
});

describe("Sim", () => {
  it("writes counts and a sequence number per frame, deterministically", () => {
    const sim = new Sim();
    sim.add(new DebugSource());
    const a = views(allocate(false));
    const b = views(allocate(false));
    const req = {
      t: 1796735400.5,
      cx: 10,
      cz: -20,
      width: 800,
      pedRadius: 300,
    };
    sim.frame(req, a);
    sim.frame(req, b);
    expect(b.header[0]).toBe(2);
    for (const l of LAYERS) {
      expect(countOf(a, l)).toBe(200);
      expect(a.layers[l].xf).toEqual(b.layers[l].xf);
    }
  });

  it("maps world directions to headings about +y (0 = north)", () => {
    expect(headingOf(0, 1)).toBeCloseTo(0);
    // East: the model's forward (−z) rotated to +x is a −90° turn.
    expect(headingOf(1, 0)).toBeCloseTo(-Math.PI / 2);
    expect(Math.abs(headingOf(0, -1))).toBeCloseTo(Math.PI);
  });
});
