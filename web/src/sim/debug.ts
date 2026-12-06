// `?debug=movers`: a deterministic carousel of every layer around the view target, to check the
// worker → buffer → instancing path (and the caps) without any data.

import { CAPS, LAYERS, type Layer, type LayerWriter } from "./layout";
import {
  type FrameRequest,
  type InspectInfo,
  type SimSource,
  headingOf,
} from "./sim";

export class DebugSource implements SimSource {
  readonly name = "debug";

  write(req: FrameRequest, out: Record<Layer, LayerWriter>): void {
    LAYERS.forEach((l, li) => {
      const n = Math.min(CAPS[l], 200);
      const r = 80 + li * 60;
      for (let k = 0; k < n; k++) {
        const a = (k / n) * Math.PI * 2 + req.t * 0.05 * (li % 2 ? 1 : -1);
        const x = Math.cos(a) * r;
        const y = Math.sin(a) * r;
        // Tangent of the circle, in world (east, north).
        const dir = li % 2 ? 1 : -1;
        out[l].push(
          req.cx + x,
          l === "train" ? -12 : 0,
          req.cz - y,
          headingOf(-Math.sin(a) * dir, Math.cos(a) * dir),
          li * 1000 + k,
          k % 10,
        );
      }
    });
  }

  inspect(layer: Layer, id: number): InspectInfo {
    return {
      layer,
      id,
      kind: layer,
      title: `debug ${layer} #${id}`,
      fields: {},
    };
  }
}
