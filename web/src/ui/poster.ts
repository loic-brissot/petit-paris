// The "back soon" poster (docs/formats.md §2.1): `current.json` says the kill switch fired, so
// nothing is loaded. The page checks the pointer every few minutes and reloads once it is live.

import { type Lang, t } from "../i18n";
import { h } from "./dom";

export const RECHECK_MS = 3 * 60_000;

export function showPoster(
  lang: Lang,
  isPaused: () => Promise<boolean>,
): HTMLElement {
  const el = h(
    "section",
    { class: "poster", role: "alert", lang },
    h("h2", {}, t(lang, "pausedTitle")),
    h("p", {}, t(lang, "paused")),
    h("p", { class: "small" }, t(lang, "pausedRetry")),
  );
  document.body.append(el);
  document.getElementById("status")!.hidden = true;
  document.getElementById("tools")!.hidden = true;
  const check = () =>
    isPaused()
      .then((p) => {
        if (!p) location.reload();
      })
      .catch(() => {
        /* offline or the CDN hiccupped: try again later */
      });
  setInterval(check, RECHECK_MS);
  return el;
}
