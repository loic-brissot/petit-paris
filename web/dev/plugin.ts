// Vite plugin: data sources for development, and the demo build bundled into prod.
//
// Dev server routes (same origin, so COOP/COEP hold):
//   /fixtures/…  → repo `fixtures/` (flat layout)
//   /synth/…     → synthetic 30-tile build (dev/synth), CDN layout, live feeds computed for now
// Build: copies the golden fixtures into `dist/demo/`, the fallback while no pipeline build exists.

import { cpSync, existsSync, readFileSync, statSync } from "node:fs";
import { dirname, join, normalize, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import type { Plugin } from "vite";
import { addDays, localDate, serviceDayStart } from "../src/core/time";
import { type SynthBuild, synthBuild } from "./synth/city";
import {
  velibHistoryJson,
  velibLatestJson,
  velibStationsJson,
  weatherJson,
} from "./synth/live";

const here = dirname(fileURLToPath(import.meta.url));
const FIXTURES = resolve(here, "../../fixtures");

const TYPES: Record<string, string> = {
  ".json": "application/json",
  ".bin": "application/octet-stream",
  ".glb": "model/gltf-binary",
};
const typeOf = (p: string): string =>
  TYPES[p.slice(p.lastIndexOf("."))] ?? "application/octet-stream";

let synth: SynthBuild | null = null;
let synthDay = "";
function getSynth(): SynthBuild {
  const today = localDate(Date.now() / 1000);
  if (!synth || synthDay !== today) {
    const t0 = performance.now();
    const days = [-1, 0, 1, 2].map((d) => addDays(today, d));
    synth = synthBuild(
      days,
      today,
      serviceDayStart,
      readFileSync(join(FIXTURES, "landmarks/tour-saint-jacques.glb")),
    );
    synthDay = today;
    console.log(
      `[synth] build ${synth.build}: ${synth.files.size} files in ${Math.round(performance.now() - t0)} ms`,
    );
  }
  return synth;
}

export function dataPlugin(): Plugin {
  return {
    name: "petit-paris-data",
    configureServer(server) {
      server.middlewares.use((req, res, next) => {
        const url = (req.url ?? "").split("?")[0]!;
        const send = (body: string | Uint8Array, type: string) => {
          res.setHeader("Content-Type", type);
          res.setHeader("Cache-Control", "no-cache");
          res.end(body);
        };
        if (url.startsWith("/fixtures/")) {
          const p = normalize(join(FIXTURES, url.slice("/fixtures/".length)));
          if (p.startsWith(FIXTURES) && existsSync(p) && statSync(p).isFile()) {
            return send(readFileSync(p), typeOf(p));
          }
          res.statusCode = 404;
          return res.end();
        }
        if (url === "/synth-paused/assets/current.json")
          return send('{"schema":2,"paused":true}\n', TYPES[".json"]!);
        if (url.startsWith("/synth/")) {
          const s = getSynth();
          const now = Math.floor(Date.now() / 1000);
          const path = url.slice("/synth/".length);
          if (path === "assets/current.json") {
            return send(
              JSON.stringify({
                schema: 2,
                world: s.build,
                transit: s.build,
              }) + "\n",
              TYPES[".json"]!,
            );
          }
          // World files are at the top of the synth build, transit files under `transit/`.
          for (const [prefix, dir] of [
            [`assets/world/v${s.build}/`, ""],
            [`assets/transit/v${s.build}/`, "transit/"],
          ] as const) {
            if (!path.startsWith(prefix)) continue;
            const f = s.files.get(dir + path.slice(prefix.length));
            if (f !== undefined) return send(f, typeOf(path));
          }
          if (path === "live/velib/stations.json")
            return send(
              velibStationsJson(s.velibStations, now),
              TYPES[".json"]!,
            );
          if (path === "live/velib/latest.json")
            return send(velibLatestJson(s.velibStations, now), TYPES[".json"]!);
          if (path === "live/weather/latest.json")
            return send(weatherJson(now), TYPES[".json"]!);
          const m =
            /^live\/velib\/history\/(\d{4}-\d{2}-\d{2})\/(\d{2})\.json$/.exec(
              path,
            );
          if (m) {
            const start = Date.parse(`${m[1]}T${m[2]}:00:00Z`) / 1000;
            const body = velibHistoryJson(s.velibStations, now, start);
            if (body) return send(body, TYPES[".json"]!);
          }
          res.statusCode = 404;
          return res.end();
        }
        next();
      });
    },
    writeBundle(options) {
      const out = options.dir ?? resolve(here, "../dist");
      cpSync(FIXTURES, join(out, "demo"), {
        recursive: true,
        filter: (src) => !/(expected\.json|README\.md)$/.test(src),
      });
    },
  };
}
