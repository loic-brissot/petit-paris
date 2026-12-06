// Search box: a combobox (WAI-ARIA 1.2 pattern) opened from the tools or with "/". Local results show
// as you type; addresses join them after a 250 ms pause. Arrow keys move, Enter picks, Escape
// closes. Picking flies there.

import { type Key, type Lang, t } from "../i18n";
import { h, svg } from "./dom";
import {
  geocode,
  GEOCODE_MIN,
  mergeResults,
  type Result,
  type ResultKind,
  type SearchIndex,
} from "./search";

export const DEBOUNCE_MS = 250;

const KIND_KEY: Record<ResultKind, Key> = {
  station: "k_station",
  velib: "k_velib",
  landmark: "k_landmark",
  street: "k_street",
  address: "k_address",
};

const ICONS: Record<ResultKind, string> = {
  station:
    '<rect x="5" y="4" width="14" height="13" rx="3"/><path d="M8 21l2-4M16 21l-2-4M5 11h14"/>',
  velib:
    '<circle cx="6" cy="16" r="3.5"/><circle cx="18" cy="16" r="3.5"/><path d="M6 16l4-7h5l3 7M10 9l3 7"/>',
  landmark: '<path d="M12 3l3 18M12 3L9 21M7 21h10M10 13h4"/>',
  street: '<path d="M8 3L5 21M16 3l3 18M12 5v2M12 11v2M12 17v2"/>',
  address:
    '<path d="M12 21s-6-5.5-6-11a6 6 0 0112 0c0 5.5-6 11-6 11z"/><circle cx="12" cy="10" r="2"/>',
};

export class SearchBox {
  readonly button: HTMLButtonElement;
  readonly el: HTMLElement;
  private input: HTMLInputElement;
  private list: HTMLUListElement;
  private results: Result[] = [];
  private active = -1;
  private timer: ReturnType<typeof setTimeout> | null = null;
  private abort: AbortController | null = null;
  private seq = 0;
  /** No more results are coming for the current text. */
  private final = false;
  onPick: ((r: Result) => void) | null = null;

  constructor(
    private lang: Lang,
    private index: SearchIndex | null = null,
  ) {
    this.button = h("button", {
      type: "button",
      class: "tool",
      "aria-expanded": "false",
      "aria-controls": "search",
      onclick: () => (this.el.hidden ? this.open() : this.close()),
    });
    this.button.append(
      svg('<circle cx="10.5" cy="10.5" r="6"/><path d="M15 15l5 5"/>'),
    );
    this.list = h("ul", {
      id: "search-list",
      role: "listbox",
      class: "results",
    });
    this.input = h("input", {
      type: "search",
      role: "combobox",
      autocomplete: "off",
      autocapitalize: "off",
      spellcheck: "false",
      enterkeyhint: "search",
      "aria-autocomplete": "list",
      "aria-expanded": "false",
      "aria-controls": "search-list",
    });
    this.input.addEventListener("input", () => this.changed());
    this.input.addEventListener("keydown", (e) => this.key(e));
    this.el = h(
      "form",
      { id: "search", class: "search", role: "search", hidden: true },
      this.input,
      this.list,
    );
    this.el.addEventListener("submit", (e) => {
      e.preventDefault();
      this.pick(this.active >= 0 ? this.active : 0);
    });
    window.addEventListener("keydown", (e) => {
      const tag = (e.target as HTMLElement).tagName;
      if (e.key === "/" && tag !== "INPUT" && tag !== "TEXTAREA") {
        e.preventDefault();
        this.open();
      }
    });
    // A tap elsewhere closes an empty box.
    document.addEventListener("pointerdown", (e) => {
      if (this.el.hidden || this.input.value) return;
      const n = e.target as Node;
      if (!this.el.contains(n) && !this.button.contains(n)) this.close();
    });
    this.setLang(lang);
  }

  /** The local index arrived (results until then are addresses only). */
  setIndex(index: SearchIndex): void {
    this.index = index;
    if (!this.el.hidden && this.input.value) this.changed();
  }

  setLang(lang: Lang): void {
    this.lang = lang;
    this.button.title = `${t(lang, "search")} (/)`;
    this.button.setAttribute("aria-label", t(lang, "search"));
    this.input.placeholder = t(lang, "searchPlaceholder");
    this.input.setAttribute("aria-label", t(lang, "search"));
    this.list.setAttribute("aria-label", t(lang, "searchResults"));
    this.render();
  }

  open(): void {
    this.el.hidden = false;
    this.button.setAttribute("aria-expanded", "true");
    this.input.focus();
    this.input.select();
  }

  close(): void {
    this.el.hidden = true;
    this.button.setAttribute("aria-expanded", "false");
    this.cancel();
    this.input.blur();
  }

  private cancel(): void {
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    this.abort?.abort();
    this.abort = null;
  }

  private changed(): void {
    const q = this.input.value.trim();
    this.cancel();
    const seq = ++this.seq;
    const local = this.index?.query(q) ?? [];
    this.show(
      local,
      q.length > 0 && local.length === 0 && q.length < GEOCODE_MIN,
    );
    if (q.length < GEOCODE_MIN) return;
    this.timer = setTimeout(() => {
      const ac = new AbortController();
      this.abort = ac;
      geocode(q, ac.signal)
        .then((remote) => {
          if (seq !== this.seq) return;
          this.show(mergeResults(local, remote), true);
        })
        .catch((e: unknown) => {
          if ((e as Error).name === "AbortError" || seq !== this.seq) return;
          console.warn("[search]", e);
          this.show(local, true);
        });
    }, DEBOUNCE_MS);
  }

  /** `final`: no more results are coming, so an empty list says "nothing found". */
  private show(results: Result[], final: boolean): void {
    this.results = results;
    this.active = results.length ? 0 : -1;
    this.final = final;
    this.render();
  }

  private render(): void {
    const q = this.input.value.trim();
    const items = this.results.map((r, k) => {
      const li = h(
        "li",
        {
          id: `search-${k}`,
          role: "option",
          "aria-selected": String(k === this.active),
        },
        svg(ICONS[r.kind]),
        h(
          "span",
          { class: "name" },
          r.name,
          r.detail ? h("small", {}, ` ${r.detail}`) : null,
        ),
        h("span", { class: "kind" }, t(this.lang, KIND_KEY[r.kind])),
      );
      // pointerdown, not click: picking must not wait for the input's blur.
      li.addEventListener("pointerdown", (e) => {
        e.preventDefault();
        this.pick(k);
      });
      return li;
    });
    if (!items.length && q && this.final)
      items.push(h("li", { class: "empty" }, t(this.lang, "noResults")));
    this.list.replaceChildren(...items);
    const open = this.results.length > 0;
    this.input.setAttribute("aria-expanded", String(open));
    if (this.active >= 0)
      this.input.setAttribute("aria-activedescendant", `search-${this.active}`);
    else this.input.removeAttribute("aria-activedescendant");
  }

  private key(e: KeyboardEvent): void {
    const n = this.results.length;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!n) return;
      this.active = (this.active + (e.key === "ArrowDown" ? 1 : n - 1)) % n;
      this.render();
      document.getElementById(`search-${this.active}`)?.scrollIntoView({
        block: "nearest",
      });
    } else if (e.key === "Escape") {
      e.preventDefault();
      if (this.input.value) {
        this.input.value = "";
        this.changed();
      } else this.close();
    }
  }

  private pick(k: number): void {
    const r = this.results[k];
    if (!r) return;
    this.input.value = r.name;
    this.close();
    this.onPick?.(r);
  }
}
