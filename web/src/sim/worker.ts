/// <reference lib="webworker" />
// Sim worker: owns the mover data, computes every transform for the requested time into the
// shared (or transferred) buffer. Posts its CPU time per frame ("simMs") and the mover files it
// holds ("moverFiles") as status, for the perf overlay.

import { allocate, views, type Views } from "./layout";
import type { FromWorker, ToWorker } from "./protocol";
import { Sim } from "./sim";
import { createSources } from "./sources";

declare const self: DedicatedWorkerGlobalScope;

const sim = new Sim();
let shared: Views | null = null;
// Worker CPU per frame (C14 profiling): mean and max over the last second, posted as "simMs".
let msSum = 0;
let msMax = 0;
let msN = 0;
let msLast = 0;

function timed(req: Parameters<Sim["frame"]>[0], v: Views): void {
  const t0 = performance.now();
  sim.frame(req, v);
  const ms = performance.now() - t0;
  msSum += ms;
  msMax = Math.max(msMax, ms);
  msN++;
  const now = Date.now();
  if (now - msLast >= 1000) {
    post({
      type: "status",
      key: "simMs",
      value: `${(msSum / msN).toFixed(1)} ms mean, ${msMax.toFixed(1)} max`,
    });
    msSum = msMax = msN = 0;
    msLast = now;
  }
}
let ready: Promise<void> = Promise.resolve();

const post = (m: FromWorker, transfer: Transferable[] = []): void =>
  self.postMessage(m, transfer);

self.onmessage = async (e: MessageEvent<ToWorker>) => {
  const m = e.data;
  if (m.type === "init") {
    if (m.buffer) shared = views(m.buffer);
    sim.terrain = m.terrain;
    ready = createSources(m.build, new Set(m.debug), post).then((ss) => {
      for (const s of ss) sim.add(s);
    });
    return;
  }
  await ready;
  if (m.type === "frame") {
    if (shared) {
      timed(m.req, shared);
      post({ type: "frame", seq: shared.header[0]! });
    } else {
      const buf = m.buffer ?? (allocate(false) as ArrayBuffer);
      const v = views(buf);
      timed(m.req, v);
      post({ type: "frame", seq: v.header[0]!, buffer: buf }, [buf]);
    }
  } else if (m.type === "inspect") {
    post({
      type: "inspect",
      reqId: m.reqId,
      info: sim.inspect(m.layer, m.id, m.t),
    });
  }
};
