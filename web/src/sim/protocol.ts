// Messages between the main thread (SimHost) and the sim worker.

import type { Manifest, Terrain } from "../data/formats";
import type { Layer } from "./layout";
import type { FrameRequest, InspectInfo } from "./sim";

export interface BuildInfo {
  root: string;
  transitRoot: string;
  liveRoot: string;
  liveFallback?: string;
  manifest: Manifest;
}

export interface VelibStationInfo {
  /** Raw GBFS point (ride routing, distances). */
  x: number;
  y: number;
  /** Pad pose: centre on the sidewalk and long axis (radians, CCW from +x), docs/formats.md §8. */
  px: number;
  py: number;
  yaw: number;
  capacity: number;
  name: string;
}

export type ToWorker =
  | {
      type: "init";
      build: BuildInfo;
      buffer: SharedArrayBuffer | null;
      /** The decoded heightfield (copied once at start), null for a flat world. */
      terrain: Terrain | null;
      debug: string[];
    }
  | { type: "frame"; req: FrameRequest; buffer?: ArrayBuffer }
  | { type: "inspect"; reqId: number; layer: Layer; id: number; t: number };

export type FromWorker =
  | { type: "frame"; seq: number; buffer?: ArrayBuffer }
  | { type: "inspect"; reqId: number; info: InspectInfo | null }
  | { type: "velibStations"; stations: VelibStationInfo[] }
  | { type: "status"; key: string; value: string | number | null };
