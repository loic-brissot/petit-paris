/// <reference lib="webworker" />
// Sim worker: owns the mover data, computes every transform for the requested time into the
// shared (or transferred) buffer.

import { allocate, views, type Views } from "./layout";
import type { FromWorker, ToWorker } from "./protocol";
import { Sim } from "./sim";
import { createSources } from "./sources";

declare const self: DedicatedWorkerGlobalScope;

const sim = new Sim();
let shared: Views | null = null;
let ready: Promise<void> = Promise.resolve();

const post = (m: FromWorker, transfer: Transferable[] = []): void =>
  self.postMessage(m, transfer);

self.onmessage = async (e: MessageEvent<ToWorker>) => {
  const m = e.data;
  if (m.type === "init") {
    if (m.buffer) shared = views(m.buffer);
    ready = createSources(m.build, new Set(m.debug), post).then((ss) => {
      for (const s of ss) sim.add(s);
    });
    return;
  }
  await ready;
  if (m.type === "frame") {
    if (shared) {
      sim.frame(m.req, shared);
      post({ type: "frame", seq: shared.header[0]! });
    } else {
      const buf = m.buffer ?? (allocate(false) as ArrayBuffer);
      const v = views(buf);
      sim.frame(m.req, v);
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
