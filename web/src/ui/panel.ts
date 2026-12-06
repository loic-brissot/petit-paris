// Info panel: about, graphics quality, language, and every data source with its licence.

import { type Lang, SOURCES, t } from "../i18n";
import type { QualityChoice } from "../render/quality";
import { h } from "./dom";
import {
  CAMERA_KEYS,
  type KbLayout,
  labelFor,
  loadLayout,
  saveLayout,
  systemLabels,
} from "./keyboard";

const CHOICES: QualityChoice[] = ["auto", "low", "medium", "high"];

export class InfoPanel {
  readonly el: HTMLDialogElement;
  onQuality: ((c: QualityChoice) => void) | null = null;
  onLang: ((l: Lang) => void) | null = null;
  private layout: KbLayout;
  /** Real key labels from the browser (Chromium); otherwise the QWERTY/AZERTY toggle decides. */
  private sysLabel: ((code: string) => string) | undefined;

  constructor(
    private lang: Lang,
    private quality: QualityChoice,
  ) {
    this.el = h("dialog", { class: "panel" });
    this.el.addEventListener("click", (e) => {
      // Click on the backdrop closes.
      if (e.target === this.el) this.el.close();
    });
    this.layout = loadLayout(lang);
    void systemLabels().then((f) => {
      this.sysLabel = f;
      this.render();
    });
    this.render();
  }

  open(): void {
    this.render();
    this.el.showModal();
  }

  setLang(lang: Lang): void {
    this.lang = lang;
    this.layout = loadLayout(lang);
    this.render();
  }

  setQuality(q: QualityChoice): void {
    this.quality = q;
    this.render();
  }

  private render(): void {
    const L = this.lang;
    const close = h(
      "button",
      {
        type: "button",
        class: "close",
        "aria-label": t(L, "close"),
        onclick: () => this.el.close(),
      },
      "×",
    );
    const quality = h("div", {
      class: "seg",
      role: "radiogroup",
      "aria-label": t(L, "quality"),
    });
    for (const c of CHOICES) {
      quality.append(
        h(
          "button",
          {
            type: "button",
            role: "radio",
            "aria-checked": String(c === this.quality),
            onclick: () => {
              this.quality = c;
              this.onQuality?.(c);
              this.render();
            },
          },
          t(L, c === "auto" ? "qualityAuto" : c),
        ),
      );
    }
    const langs = h("div", {
      class: "seg",
      role: "radiogroup",
      "aria-label": "Langue / Language",
    });
    for (const [l, name] of [
      ["fr", "Français"],
      ["en", "English"],
    ] as const) {
      langs.append(
        h(
          "button",
          {
            type: "button",
            role: "radio",
            lang: l,
            "aria-checked": String(l === L),
            onclick: () => this.onLang?.(l),
          },
          name,
        ),
      );
    }
    const keys = h("ul", { class: "keys" });
    for (const k of CAMERA_KEYS) {
      keys.append(
        h(
          "li",
          {},
          h(
            "kbd",
            {},
            this.sysLabel?.(k.code) ?? labelFor(k.code, this.layout),
          ),
          ` ${t(L, k.action)}`,
        ),
      );
    }
    keys.append(h("li", {}, t(L, "kbZoom")), h("li", {}, t(L, "kbSearch")));
    const layouts = this.sysLabel
      ? null
      : h("div", {
          class: "seg",
          role: "radiogroup",
          "aria-label": t(L, "kbLayout"),
        });
    for (const l of ["qwerty", "azerty"] as const) {
      layouts?.append(
        h(
          "button",
          {
            type: "button",
            role: "radio",
            "aria-checked": String(l === this.layout),
            onclick: () => {
              this.layout = l;
              saveLayout(l);
              this.render();
            },
          },
          l.toUpperCase(),
        ),
      );
    }
    const list = h("ul", { class: "sources" });
    for (const s of SOURCES) {
      list.append(
        h(
          "li",
          {},
          h("a", { href: s.url, target: "_blank", rel: "noopener" }, s.name),
          h("span", {}, ` — ${s.data[L]} · ${s.licence}`),
        ),
      );
    }
    this.el.replaceChildren(
      close,
      h("h2", {}, t(L, "aboutTitle")),
      h("p", {}, t(L, "about")),
      h("h3", {}, t(L, "quality")),
      quality,
      h("h3", {}, "Langue · Language"),
      langs,
      h("h3", {}, t(L, "kbTitle")),
      keys,
      ...(layouts ? [layouts] : []),
      h("h3", {}, t(L, "sourcesTitle")),
      list,
      h(
        "p",
        { class: "small" },
        t(L, "codeLicence"),
        " ",
        h(
          "a",
          {
            href: "https://github.com/loic-brissot/petit-paris/blob/main/DATA_LICENSE.md",
            target: "_blank",
            rel: "noopener",
          },
          "DATA_LICENSE.md",
        ),
      ),
    );
  }
}
