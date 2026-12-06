// Wires the UI to the scene: time bar, inspect + follow, x-ray / language / info tools, notices.

import type { SimClock } from "../core/clock";
import { config } from "../config";
import {
  parseRoutes,
  parseSearchIndex,
  parseStations,
  type Route,
  type Station,
} from "../data/formats";
import { type Build, fetchJson } from "../data/source";
import { type Lang, pickLang, t } from "../i18n";
import type { Movers } from "../render/movers";
import { type QualityChoice, storeChoice } from "../render/quality";
import { padScale, type VelibLayer } from "../render/velib";
import type { World } from "../render/world";
import type { SimHost } from "../sim/host";
import type { Layer } from "../sim/layout";
import { h, svg } from "./dom";
import { type Card, fromInspect, InspectCard } from "./inspect";
import { InfoPanel } from "./panel";
import { type Result, SearchIndex } from "./search";
import { SearchBox } from "./searchbox";
import { TimeBar } from "./timebar";

const LANG_KEY = "pp.lang";

export function initialLang(): Lang {
  if (config.lang === "fr" || config.lang === "en") return config.lang;
  try {
    const v = localStorage.getItem(LANG_KEY);
    if (v === "fr" || v === "en") return v;
  } catch {
    /* storage blocked */
  }
  return pickLang(navigator.languages);
}

export interface UIDeps {
  build: Build;
  world: World;
  clock: SimClock;
  sim: SimHost;
  movers: Movers;
  velib: VelibLayer;
  demo: boolean;
  quality: QualityChoice;
  setQuality: (c: QualityChoice) => void;
  setXray: (on: boolean) => void;
}

export class UI {
  readonly card: InspectCard;
  readonly timebar: TimeBar;
  readonly panel: InfoPanel;
  readonly search: SearchBox;
  private transit: Promise<{ routes: Route[]; stations: Station[] }> | null =
    null;
  private status = document.getElementById("status")!;
  private xray = document.getElementById("xray") as HTMLButtonElement;
  private langBtn: HTMLButtonElement;
  private infoBtn: HTMLButtonElement;
  private selected: { layer: Layer; id: number } | null = null;
  private station = -1;
  private velibStale: number | null = null;
  private born = Date.now();

  constructor(
    private lang: Lang,
    private readonly d: UIDeps,
  ) {
    const { world, clock } = d;
    this.timebar = new TimeBar(clock, lang);
    this.card = new InspectCard(lang);
    this.panel = new InfoPanel(lang, d.quality, d.build.manifest.sources);
    this.search = new SearchBox(lang);
    document.body.append(
      this.timebar.el,
      this.card.el,
      this.panel.el,
      this.search.el,
    );
    this.search.onPick = (r) => this.goTo(r);
    const m = d.build.manifest;
    if (m.search)
      fetchJson(d.build.root + m.search)
        .then((j) => this.search.setIndex(new SearchIndex(parseSearchIndex(j))))
        .catch((e) => console.warn("[search] index:", e));

    // Tools: language, x-ray, info.
    const tools = document.getElementById("tools")!;
    this.langBtn = h("button", {
      type: "button",
      class: "tool lang",
      onclick: () => this.setLang(this.lang === "fr" ? "en" : "fr"),
    });
    this.infoBtn = h("button", {
      type: "button",
      class: "tool",
      onclick: () => this.panel.open(),
    });
    this.infoBtn.append(
      svg('<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 7.5v.5"/>'),
    );
    tools.prepend(this.search.button, this.langBtn);
    tools.append(this.infoBtn);
    this.xray.hidden = false;
    this.xray.onclick = () =>
      d.setXray(this.xray.getAttribute("aria-pressed") !== "true");
    this.panel.onLang = (l) => this.setLang(l);
    this.panel.onQuality = (c) => {
      storeChoice(c);
      d.setQuality(c);
    };

    // Inspect + follow.
    this.card.onFollow = (on) => {
      const s = this.selected;
      world.rig.follow = on && s ? () => d.movers.find(s.layer, s.id) : null;
      if (on && world.rig.width > 400) world.rig.flyTo({ width: 300 }, 0.9);
    };
    this.card.onClose = () => {
      this.selected = null;
      this.station = -1;
    };
    world.rig.onUserInput = (pan) => {
      if (pan) this.card.setFollowing(false);
    };
    window.addEventListener("keydown", (e: KeyboardEvent) => {
      if (e.key === "Escape" && this.card.visible) this.card.hide();
    });
    this.tapToInspect(world.canvas);
    setInterval(() => void this.refreshCard(), 1000);
    setInterval(() => this.refreshNotice(), 5000);
    world.onFrame.add(() => this.timebar.refresh());
    this.setLang(lang);
  }

  setLang(lang: Lang): void {
    this.lang = lang;
    try {
      localStorage.setItem(LANG_KEY, lang);
    } catch {
      /* storage blocked */
    }
    document.documentElement.lang = lang;
    this.langBtn.textContent = lang === "fr" ? "EN" : "FR";
    this.langBtn.title = t(lang, "otherLangLabel");
    this.langBtn.setAttribute("aria-label", t(lang, "otherLangLabel"));
    this.xray.title = t(lang, "xray");
    this.xray.setAttribute("aria-label", t(lang, "xray"));
    this.infoBtn.title = t(lang, "credits");
    this.infoBtn.setAttribute("aria-label", t(lang, "credits"));
    this.timebar.setLang(lang);
    this.search.setLang(lang);
    this.card.setLang(lang);
    this.panel.setLang(lang);
    this.refreshNotice();
  }

  /** Fly to a search result; a station gets its card on arrival. */
  private goTo(r: Result): void {
    const { world } = this.d;
    this.card.hide();
    world.rig.follow = null;
    world.rig.flyArc({ x: r.x, z: -r.y, width: r.width }, () => {
      if (r.kind === "station" && r.ref) void this.showStop(r.ref);
      else if (r.kind === "velib") this.showVelibNear(r.x, r.y);
    });
  }

  /** A metro / RER / tram station's card: its name and lines. */
  private async showStop(ref: string): Promise<void> {
    const b = this.d.build;
    const tr = b.manifest.transit;
    this.transit ??= Promise.all([
      fetchJson(b.transitRoot + tr.routes).then(parseRoutes),
      fetchJson(b.transitRoot + tr.stations).then(parseStations),
    ]).then(([routes, stations]) => ({ routes, stations }));
    try {
      const { routes, stations } = await this.transit;
      const s = stations.find((x) => x.id === ref);
      if (!s) return;
      const lines = s.routes.map((k) => routes[k]!).filter(Boolean);
      const label = (r: Route) =>
        r.mode === "metro"
          ? r.short
          : r.mode === "rer"
            ? `RER ${r.short}`
            : r.short;
      this.selected = null;
      this.station = -1;
      this.card.show({
        kind: "stop",
        title: s.name,
        color: lines[0]?.color,
        fields: { lines: lines.map(label).join(" · ") },
        follow: false,
      });
    } catch (e) {
      console.warn("[search] stations:", e);
    }
  }

  /** The Vélib' station at a point, once the worker has sent the stations in view. */
  private showVelibNear(x: number, y: number, tries = 10): void {
    const k = this.d.velib.nearest(x, y, 40);
    if (k >= 0) {
      this.selected = null;
      this.station = k;
      this.card.show(this.stationCard(k));
    } else if (tries > 0)
      setTimeout(() => this.showVelibNear(x, y, tries - 1), 300);
  }

  /** A tap (not a drag) picks the nearest mover, else a Vélib' station. */
  private tapToInspect(canvas: HTMLCanvasElement): void {
    let down: { x: number; y: number; t: number; id: number } | null = null;
    canvas.addEventListener("pointerdown", (e) => {
      down = e.isPrimary
        ? { x: e.clientX, y: e.clientY, t: performance.now(), id: e.pointerId }
        : null;
    });
    canvas.addEventListener("pointerup", (e) => {
      const p = down;
      down = null;
      if (!p || p.id !== e.pointerId) return;
      if (
        Math.hypot(e.clientX - p.x, e.clientY - p.y) > 6 ||
        performance.now() - p.t > 500
      )
        return;
      void this.inspectAt(e.clientX, e.clientY);
    });
  }

  private async inspectAt(cx: number, cy: number): Promise<void> {
    const { world, movers, sim, velib } = this.d;
    const r = world.canvas.getBoundingClientRect();
    const pick = movers.pick(
      cx - r.left,
      cy - r.top,
      r.width,
      r.height,
      world.rig.camera,
      28,
    );
    if (pick) {
      const info = await sim.inspect(
        pick.layer,
        pick.id,
        this.d.clock.now() / 1000,
      );
      if (info) {
        this.card.setFollowing(false);
        this.selected = { layer: pick.layer, id: pick.id };
        this.station = -1;
        this.card.show(fromInspect(info));
        return;
      }
    }
    const g = world.rig.groundAt(cx, cy);
    const k = g ? velib.nearest(g.x, -g.z, 14 * padScale(world.rig.width)) : -1;
    if (k >= 0) {
      this.card.setFollowing(false);
      this.selected = null;
      this.station = k;
      this.card.show(this.stationCard(k));
      return;
    }
    this.card.hide();
  }

  private stationCard(k: number): Card {
    const s = this.d.velib.stations[k]!;
    const f = this.d.velib.fillOf(k);
    return {
      kind: "station",
      title: s.name,
      color: "#4bb56a",
      fields: {
        mech: f ? f[0] : null,
        ebike: f ? f[1] : null,
        docks: f ? f[2] : null,
      },
      follow: false,
    };
  }

  private async refreshCard(): Promise<void> {
    if (!this.card.visible) return;
    if (this.station >= 0) {
      this.card.update(this.stationCard(this.station));
      return;
    }
    const s = this.selected;
    if (!s) return;
    const info = await this.d.sim.inspect(
      s.layer,
      s.id,
      this.d.clock.now() / 1000,
    );
    if (this.selected !== s) return;
    // Gone (arrived, or left the view): close the card.
    if (!info) this.card.hide();
    else this.card.update(fromInspect(info));
  }

  /** Status line: demo data, or Vélib' data older than 5 min. */
  private refreshNotice(): void {
    const fetched = this.d.sim.status.get("velibFetched");
    const age =
      typeof fetched === "number" ? Date.now() / 1000 - fetched : null;
    this.velibStale = age !== null && age > 300 ? Math.round(age / 60) : null;
    const msgs: string[] = [];
    if (this.d.demo) msgs.push(t(this.lang, "demoData"));
    else if (this.velibStale !== null)
      msgs.push(t(this.lang, "dataAge", { n: this.velibStale }));
    else if (age === null && Date.now() - this.born > 20_000)
      msgs.push(t(this.lang, "noVelib"));
    this.status.textContent = msgs.join(" ");
    this.status.hidden = msgs.length === 0;
  }
}
