// Keyboard labels for the help line. The camera reads physical keys (`KeyboardEvent.code`), so the
// same positions work on every layout; only the label printed on the key differs.

import type { Lang } from "../i18n";

export type KbLayout = "qwerty" | "azerty";

const KB_KEY = "pp-kbd";

/** The physical keys the camera uses, and what each does. */
export const CAMERA_KEYS = [
  { code: "KeyW", action: "kbForward" },
  { code: "KeyA", action: "kbLeft" },
  { code: "KeyS", action: "kbBack" },
  { code: "KeyD", action: "kbRight" },
  { code: "KeyQ", action: "kbRotL" },
  { code: "KeyE", action: "kbRotR" },
  { code: "KeyR", action: "kbTiltUp" },
  { code: "KeyF", action: "kbTiltDown" },
] as const;

const AZERTY: Record<string, string> = { KeyW: "Z", KeyA: "Q", KeyQ: "A" };

/** Static label of a physical key on a layout. */
export function labelFor(code: string, layout: KbLayout): string {
  if (layout === "azerty" && code in AZERTY) return AZERTY[code]!;
  return code.replace(/^Key/, "");
}

/** QWERTY unless the UI is French (then AZERTY is the likelier layout). */
export function defaultLayout(lang: Lang): KbLayout {
  return lang === "fr" ? "azerty" : "qwerty";
}

export function loadLayout(lang: Lang): KbLayout {
  try {
    const v = localStorage.getItem(KB_KEY);
    if (v === "qwerty" || v === "azerty") return v;
  } catch {
    /* storage blocked */
  }
  return defaultLayout(lang);
}

export function saveLayout(layout: KbLayout): void {
  try {
    localStorage.setItem(KB_KEY, layout);
  } catch {
    /* storage blocked */
  }
}

interface LayoutMap {
  get(code: string): string | undefined;
}

/**
 * The real labels of the user's layout (Chromium only). `undefined` where the API is missing or
 * refuses (Safari, Firefox, iframes without permission): the caller falls back to the toggle.
 */
export async function systemLabels(): Promise<
  ((code: string) => string) | undefined
> {
  const kb = (
    navigator as Navigator & {
      keyboard?: { getLayoutMap?: () => Promise<LayoutMap> };
    }
  ).keyboard;
  if (!kb?.getLayoutMap) return undefined;
  try {
    const map = await kb.getLayoutMap();
    return (code) => (map.get(code) ?? labelFor(code, "qwerty")).toUpperCase();
  } catch {
    return undefined;
  }
}
