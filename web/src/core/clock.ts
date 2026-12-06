// Simulation clock: live (wall clock), or scrubbed within today and played at ×N.
//
// Every mover is a pure function of the sim time this clock returns, so two browsers in live mode
// show the same city (up to their system clock skew).

import { localDayBounds } from "./time";

export const SPEEDS = [0, 1, 10, 60] as const;
export type Speed = (typeof SPEEDS)[number];

export type WallClock = () => number; // epoch ms

export interface ClockState {
  live: boolean;
  speed: Speed;
  /** Sim time, epoch ms. */
  t: number;
  /** Today's bounds (local Paris day of the wall clock), epoch ms. */
  dayStart: number;
  dayEnd: number;
}

export class SimClock {
  private anchorWall: number;
  private anchorSim: number;
  private _live = true;
  private _speed: Speed = 1;
  /** Set when started at an explicit time (`?t=`): the scrub range is that day, not today. */
  private ref: number | undefined;
  private listeners = new Set<(s: ClockState) => void>();

  constructor(
    private readonly wall: WallClock = Date.now,
    start?: number,
  ) {
    this.anchorWall = wall();
    this.anchorSim = this.anchorWall;
    if (start !== undefined) {
      this._live = false;
      this.anchorSim = start;
      this.ref = start;
    }
  }

  get live(): boolean {
    return this._live;
  }

  get speed(): Speed {
    return this._speed;
  }

  /** Sim time in epoch ms. */
  now(): number {
    const w = this.wall();
    if (this._live) return w;
    const t = this.anchorSim + (w - this.anchorWall) * this._speed;
    const [, end] = this.bounds(w);
    // Playing fast never runs ahead past the end of the scrub range.
    if (t >= end) {
      this.anchor(end - 1, w);
      this._speed = 0;
      this.emit();
      return end - 1;
    }
    return t;
  }

  /** Bounds of the scrub range: the local Paris day containing the wall clock now (or `?t=`). */
  bounds(w = this.wall()): [number, number] {
    const [a, b] = localDayBounds((this.ref ?? w) / 1000);
    return [a * 1000, b * 1000];
  }

  /** Back to live: sim time snaps to the wall clock at ×1. */
  goLive(): void {
    this._live = true;
    this.ref = undefined;
    this._speed = 1;
    this.emit();
  }

  /** Jump to a sim time (epoch ms), clamped to today. Leaves live mode. */
  scrubTo(t: number): void {
    const w = this.wall();
    const [start, end] = this.bounds(w);
    this._live = false;
    this.anchor(Math.min(Math.max(t, start), end - 1), w);
    this.emit();
  }

  setSpeed(speed: Speed): void {
    const w = this.wall();
    const t = this.now();
    if (this._live && speed !== 1) this._live = false;
    this._speed = speed;
    this.anchor(t, w);
    this.emit();
  }

  state(): ClockState {
    const t = this.now();
    const [dayStart, dayEnd] = this.bounds();
    return { live: this._live, speed: this._speed, t, dayStart, dayEnd };
  }

  onChange(fn: (s: ClockState) => void): () => void {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  }

  private anchor(sim: number, wall: number): void {
    this.anchorSim = sim;
    this.anchorWall = wall;
  }

  private emit(): void {
    const s = this.state();
    for (const fn of this.listeners) fn(s);
  }
}
