// Inspect card: what a tapped train, car, bike or Vélib' station is, with a Follow button.

import { type Key, type Lang, hasKey, t } from "../i18n";
import type { InspectInfo } from "../sim/sim";
import { h } from "./dom";

export interface Card {
  kind: string;
  title?: string;
  color?: string;
  textColor?: string;
  fields: Record<string, string | number | null>;
  /** Followable (movers); stations are not. */
  follow: boolean;
}

export const fromInspect = (i: InspectInfo): Card => ({ ...i, follow: true });

/** Field value for display; numbers are seconds (eta), km/h (speed), metres (remaining) or counts. */
export function formatField(
  lang: Lang,
  key: string,
  v: string | number | null,
): string | null {
  if (v === null || v === "") return null;
  switch (key) {
    case "eta": {
      const n = Number(v);
      return n < 60
        ? t(lang, "lessMin")
        : t(lang, "min", { n: Math.round(n / 60) });
    }
    case "speed":
      return t(lang, "kmh", { n: v });
    case "remaining": {
      const n = Number(v);
      return n >= 1000
        ? t(lang, "km", { n: (n / 1000).toFixed(1) })
        : t(lang, "m", { n: Math.round(n / 10) * 10 });
    }
    case "atStop":
      return v ? t(lang, "yes") : null;
    case "guess":
      return v ? t(lang, "v_guess") : null;
    case "delay":
      return v === "schedule" ? t(lang, "v_schedule") : String(v);
    default:
      return String(v);
  }
}

export class InspectCard {
  readonly el: HTMLElement;
  private card: Card | null = null;
  private followBtn: HTMLButtonElement;
  private closeBtn: HTMLButtonElement;
  private body: HTMLElement;
  following = false;
  onFollow: ((on: boolean) => void) | null = null;
  onClose: (() => void) | null = null;

  constructor(private lang: Lang) {
    this.body = h("div", { class: "card-body" });
    this.followBtn = h("button", {
      type: "button",
      class: "follow",
      onclick: () => this.setFollowing(!this.following),
    });
    this.closeBtn = h(
      "button",
      { type: "button", class: "close", onclick: () => this.hide() },
      "×",
    );
    this.el = h(
      "section",
      { class: "card", hidden: true, "aria-live": "polite" },
      this.closeBtn,
      this.body,
      this.followBtn,
    );
    this.setLang(lang);
  }

  setLang(lang: Lang): void {
    this.lang = lang;
    this.closeBtn.setAttribute("aria-label", t(lang, "close"));
    if (this.card) this.render();
    this.renderFollow();
  }

  show(c: Card): void {
    this.card = c;
    this.el.hidden = false;
    this.render();
  }

  /** Refresh the fields of the shown card (e.g. eta), keeping the follow state. */
  update(c: Card): void {
    if (!this.card) return;
    this.card = c;
    this.render();
  }

  hide(): void {
    this.setFollowing(false);
    this.card = null;
    this.el.hidden = true;
    this.onClose?.();
  }

  get visible(): boolean {
    return this.card !== null;
  }

  setFollowing(on: boolean): void {
    if (on === this.following) return;
    this.following = on;
    this.renderFollow();
    this.onFollow?.(on);
  }

  private renderFollow(): void {
    this.followBtn.textContent = t(
      this.lang,
      this.following ? "following" : "follow",
    );
    this.followBtn.setAttribute("aria-pressed", String(this.following));
    this.followBtn.hidden = !this.card?.follow;
  }

  private render(): void {
    const c = this.card!;
    const L = this.lang;
    const kind = hasKey(c.kind) ? t(L, c.kind) : c.kind;
    const head = h("header", {});
    if (c.title && (c.kind === "metro" || c.kind === "rer")) {
      const badge = h("span", { class: "badge" }, c.title);
      if (c.color) badge.style.background = c.color;
      if (c.textColor) badge.style.color = c.textColor;
      head.append(badge, h("span", { class: "kind" }, kind));
    } else {
      const label =
        c.kind === "velib" && c.title && hasKey(c.title) ? t(L, c.title) : kind;
      const dot = h("span", { class: "dot" });
      if (c.color) dot.style.background = c.color;
      head.append(dot, h("span", { class: "kind" }, label));
      if (c.title && (c.kind === "station" || c.kind === "stop"))
        head.append(h("strong", { class: "name" }, c.title));
    }
    const dl = h("dl", {});
    for (const [k, v] of Object.entries(c.fields)) {
      const val = formatField(L, k, v);
      const key = `f_${k}`;
      if (val === null || !hasKey(key)) continue;
      dl.append(h("dt", {}, t(L, key as Key)), h("dd", {}, val));
    }
    this.body.replaceChildren(head, dl);
    this.renderFollow();
  }
}
