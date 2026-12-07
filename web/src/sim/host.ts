// Main-thread side of the sim worker: requests a frame for the current sim time, and hands the
// filled buffer to the renderer. Uses a SharedArrayBuffer when the page is cross-origin isolated,
// else ping-pongs a transferred ArrayBuffer (same protocol, one copy either way).

import type { Terrain } from "../data/formats/terrain";
import type { Build } from "../data/source";
import { allocate, type Layer, type Views, views } from "./layout";
import type { FromWorker, ToWorker, VelibStationInfo } from "./protocol";
import type { FrameRequest, InspectInfo } from "./sim";

export class SimHost {
  readonly shared: boolean;
  private worker: Worker;
  private buffer: ArrayBuffer | SharedArrayBuffer | null;
  private v: Views | null;
  private busy = false;
  private reqId = 0;
  private pending = new Map<number, (i: InspectInfo | null) => void>();
  /** Called with the freshly filled buffer, before the next request is sent. */
  onFrame: ((v: Views) => void) | null = null;
  onVelibStations: ((s: VelibStationInfo[]) => void) | null = null;
  readonly status = new Map<string, string | number | null>();
  /** Worker round trips per second (perf overlay). */
  frames = 0;

  constructor(
    build: Build,
    debug: Set<string>,
    terrain: Terrain | null = null,
  ) {
    // `?debug=nosab` forces the transferable fallback.
    this.shared =
      typeof SharedArrayBuffer !== "undefined" &&
      self.crossOriginIsolated === true &&
      !debug.has("nosab");
    this.buffer = allocate(this.shared);
    this.v = views(this.buffer);
    this.worker = new Worker(new URL("./worker.ts", import.meta.url), {
      type: "module",
      name: "sim",
    });
    this.worker.onmessage = (e: MessageEvent<FromWorker>) =>
      this.receive(e.data);
    this.send({
      type: "init",
      build: {
        root: new URL(build.root, location.href).href,
        transitRoot: new URL(build.transitRoot, location.href).href,
        liveRoot: new URL(build.liveRoot, location.href).href,
        liveFallback: build.liveFallback
          ? new URL(build.liveFallback, location.href).href
          : undefined,
        manifest: build.manifest,
      },
      buffer: this.shared ? (this.buffer as SharedArrayBuffer) : null,
      terrain,
      debug: [...debug],
    });
  }

  /** The last filled buffer (valid until the next `request`). */
  get latest(): Views | null {
    return this.v;
  }

  /** Ask for a frame at `req.t` unless one is still being computed. */
  request(req: FrameRequest): void {
    if (this.busy) return;
    this.busy = true;
    if (this.shared) this.send({ type: "frame", req });
    else {
      const buf = this.buffer as ArrayBuffer;
      this.buffer = null;
      this.v = null;
      this.send({ type: "frame", req, buffer: buf }, [buf]);
    }
  }

  inspect(layer: Layer, id: number, t: number): Promise<InspectInfo | null> {
    const reqId = ++this.reqId;
    return new Promise((resolve) => {
      this.pending.set(reqId, resolve);
      this.send({ type: "inspect", reqId, layer, id, t });
    });
  }

  private send(m: ToWorker, transfer: Transferable[] = []): void {
    this.worker.postMessage(m, transfer);
  }

  private receive(m: FromWorker): void {
    if (m.type === "frame") {
      if (m.buffer) {
        this.buffer = m.buffer;
        this.v = views(m.buffer);
      }
      this.frames++;
      if (this.v) this.onFrame?.(this.v);
      this.busy = false;
    } else if (m.type === "inspect") {
      this.pending.get(m.reqId)?.(m.info);
      this.pending.delete(m.reqId);
    } else if (m.type === "velibStations") {
      this.onVelibStations?.(m.stations);
    } else if (m.type === "status") {
      this.status.set(m.key, m.value);
    }
  }
}
