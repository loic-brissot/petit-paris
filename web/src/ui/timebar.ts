// Time bar: live badge, scrub slider over the day, pause / ×1 / ×10 / ×60.

import { type SimClock, SPEEDS, type Speed } from "../core/clock";
import { type Lang, t } from "../i18n";
import { h, hhmm } from "./dom";

export class TimeBar {
  readonly el: HTMLElement;
  private liveBtn: HTMLButtonElement;
  private time: HTMLElement;
  private slider: HTMLInputElement;
  private speeds = new Map<Speed, HTMLButtonElement>();
  private dragging = false;
  private lastText = "";

  constructor(
    private readonly clock: SimClock,
    private lang: Lang,
  ) {
    this.liveBtn = h("button", {
      class: "live",
      type: "button",
      onclick: () => clock.goLive(),
    });
    this.time = h("output", { class: "clock" });
    this.slider = h("input", { type: "range", class: "scrub", step: 60_000 });
    this.slider.addEventListener("input", () => {
      this.dragging = true;
      clock.scrubTo(Number(this.slider.value));
    });
    this.slider.addEventListener("change", () => (this.dragging = false));
    const speedBox = h("div", { class: "speeds", role: "group" });
    for (const s of SPEEDS) {
      const b = h("button", {
        type: "button",
        class: "speed",
        onclick: () => clock.setSpeed(s),
      });
      b.textContent = s === 0 ? "❚❚" : `×${s}`;
      this.speeds.set(s, b);
      speedBox.append(b);
    }
    this.el = h(
      "div",
      { class: "timebar" },
      this.liveBtn,
      this.time,
      this.slider,
      speedBox,
    );
    clock.onChange(() => this.refresh(true));
    this.setLang(lang);
  }

  setLang(lang: Lang): void {
    this.lang = lang;
    this.liveBtn.title = t(lang, "goLive");
    this.slider.setAttribute("aria-label", t(lang, "timeSlider"));
    for (const [s, b] of this.speeds) {
      const label = s === 0 ? t(lang, "pause") : t(lang, "speed", { n: s });
      b.title = label;
      b.setAttribute("aria-label", label);
    }
    this.refresh(true);
  }

  /** Called every frame; DOM writes only when something visible changed. */
  refresh(force = false): void {
    const s = this.clock.state();
    const text = hhmm(s.t);
    const key = `${text}|${s.live}|${s.speed}`;
    if (!force && key === this.lastText) return;
    this.lastText = key;
    this.time.textContent = text;
    this.liveBtn.textContent = t(this.lang, "live");
    this.liveBtn.toggleAttribute("data-off", !s.live);
    this.liveBtn.setAttribute("aria-pressed", String(s.live));
    this.slider.min = String(s.dayStart);
    this.slider.max = String(s.dayEnd - 1);
    if (!this.dragging) this.slider.value = String(s.t);
    for (const [sp, b] of this.speeds)
      b.setAttribute(
        "aria-pressed",
        String(s.live ? sp === 1 : s.speed === sp),
      );
  }
}
