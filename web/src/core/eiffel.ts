// The Eiffel Tower's lights, from the clock alone (so every browser agrees).
//
// Official schedule (toureiffel.paris, "Les illuminations", checked 2026-12-06):
// - The golden lighting and the beacon switch on at nightfall (light sensors, within 10 minutes).
// - The sparkle runs 5 minutes at the start of every hour once the Tower is lit ("if night falls
//   at 20:35, the first sparkle is at 21:00"), until the Tower closes.
// - Outside the summer months everything goes off at midnight, and the last sparkle is at
//   midnight. In summer (closing 00:45) the sparkle runs every hour until 1:00; at 1:00 the golden
//   lighting and beacon go off and the Tower sparkles alone for a few minutes.
// We take "summer" as July and August, and model the last sparkle (midnight or 1:00) the same way:
// golden lighting off, sparkle alone.

import { sunPosition } from "./sun";
import { localParts } from "./time";

/** Sun altitude (degrees) at which the sensors see nightfall. */
export const NIGHTFALL_ALT = -3;
/** Sparkle length, seconds. */
export const SPARKLE_S = 300;

export interface EiffelLights {
  /** Golden lighting and beacon. */
  golden: boolean;
  /** Seconds into a sparkle (0…300), or null. */
  sparkle: number | null;
}

/** Local hour (past midnight counts as 24, 25) at which the lights go off on that evening. */
export function lightsOff(month: number): number {
  return month === 7 || month === 8 ? 25 : 24;
}

const isNight = (t: number) => sunPosition(t).altitude < NIGHTFALL_ALT;

export function eiffelLights(epochS: number): EiffelLights {
  const p = localParts(epochS);
  // Hours since the evening's noon: 12…35 (so 00:30 is 24.5, after that evening's midnight).
  let h = p.hour + p.minute / 60 + p.second / 3600;
  let month = p.month;
  if (h < 12) {
    h += 24;
    // The evening started the day before: its month decides the closing time.
    month = localParts(epochS - 86400).month;
  }
  const off = lightsOff(month);
  const sinceHour = (p.minute * 60 + p.second) % 3600;
  const hourStart = epochS - sinceHour;
  const golden = h < off && isNight(epochS);
  let sparkle: number | null = null;
  // A sparkle on this hour if the Tower was lit at its start (the last one at the closing hour).
  if (sinceHour < SPARKLE_S && Math.floor(h) <= off && isNight(hourStart))
    sparkle = sinceHour;
  return { golden, sparkle };
}
