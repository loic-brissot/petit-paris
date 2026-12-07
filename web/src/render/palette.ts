// Art direction v0 "Townscaper × Tiny SFO" (docs/M1-PLAN.md §4, docs/art/). Tunable constants.
// All colours are sRGB hex; three.js converts them to linear where needed.

/** Wall colour by construction period (Apur `c_perconst`). */
export const ERA = {
  pre1800: "#e9c58f", // warm ochre
  y1801_1850: "#ecd7ab", // sand
  y1851_1914: "#f3e7cf", // Haussmann cream / limestone
  y1915_1939: "#e8b5a4", // brick rose
  y1940_1975: "#c8d3df", // pale grey-blue
  y1976: "#d2ecdf", // mint / white
  monument: "#d7dbd6", // cooler stone (c_tissu = Edifice remarquable)
} as const;
export type Era = keyof typeof ERA;

export const ROOF = {
  mansard: "#8c9bab", // zinc blue-grey (Brisis-terrasson)
  gable: "#c97a5d", // terracotta (À deux pentes)
  flat: "#d9d6cf", // light grey (Plate)
  green: "#a9c79a", // Végétal
} as const;

export const GROUND = {
  paper: "#efe4d2",
  street: "#e1d3bc",
  quay: "#e8dcc6",
  park: "#cfe3c8",
  water: "#6fb4d8",
  waterDeep: "#5497bf",
  treeCrown: "#9cc78f",
  treeTrunk: "#9b7b5c",
} as const;

/** Sky / fog keyframes by sun altitude (degrees). */
export const SKY = {
  day: "#f6efe4",
  golden: "#f7d9b8",
  dusk: "#c9a7c7",
  night: "#1d2a4a",
} as const;

/** Lightness jitter amplitude per building (from the COLOR_0 alpha seed). */
export const JITTER = 0.04;

/** Ambient movers. */
export const CAR_COLORS = [
  "#e86a5c",
  "#f2b84b",
  "#6bb3d9",
  "#7cc4a0",
  "#f4f1ea",
  "#9a8fd1",
  "#e889b4",
  "#5f6f8a",
] as const;
export const TAXI = "#fbfaf5";
export const VAN = "#dfe6ea";
export const VELIB = { mech: "#4bb56a", ebike: "#3d8fd6" } as const;
export const BIKE = "#e5874f";
export const PED = ["#5d6b8a", "#c25d5d", "#e0a44a", "#5c9a7a", "#8a6ab0"];

/** Night: warm window glow and sodium-amber street lights (the Eiffel sparkle is blue-white). */
export const NIGHT = { window: "#ffcf7a", street: "#ffa640" } as const;

export const INK = "#3b3440";
