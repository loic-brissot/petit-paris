// Messages between the main thread (SimHost) and the sim worker.

import type { Manifest } from "../data/formats";
import type { Layer } from "./layout";
import type { FrameRequest, InspectInfo } from "./sim";

export interface BuildInfo {
  root: string;
  liveRoot: string;
  liveFallback?: string;
  manifest: Manifest;
}

export interface VelibStationInfo {
  x: number;
  y: number;
  capacity: number;
  name: string;
}

export type ToWorker =
  | {
      type: "init";
      build: BuildInfo;
      buffer: SharedArrayBuffer | null;
      debug: string[];
    }
  | { type: "frame"; req: FrameRequest; buffer?: ArrayBuffer }
  | { type: "inspect"; reqId: number; layer: Layer; id: number; t: number };

export type FromWorker =
  | { type: "frame"; seq: number; buffer?: ArrayBuffer }
  | { type: "inspect"; reqId: number; info: InspectInfo | null }
  | { type: "velibStations"; stations: VelibStationInfo[] }
  | { type: "status"; key: string; value: string | number | null };
