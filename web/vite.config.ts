import { defineConfig } from "vitest/config";
import { readFileSync } from "node:fs";
import type { Plugin } from "vite";
import { dataPlugin } from "./dev/plugin";

// Same cross-origin isolation headers as CloudFront, so SharedArrayBuffer works in dev too.
const isolation = {
  "Cross-Origin-Opener-Policy": "same-origin",
  "Cross-Origin-Embedder-Policy": "require-corp",
};

// Serve DATA_LICENSE.md with the site (as text, so browsers show it), linked from the about panel.
const dataLicense = (): Plugin => {
  const text = () =>
    readFileSync(new URL("../DATA_LICENSE.md", import.meta.url), "utf8");
  return {
    name: "data-license",
    configureServer(server) {
      server.middlewares.use("/data-license.txt", (_req, res) => {
        res.setHeader("Content-Type", "text/plain; charset=utf-8");
        res.end(text());
      });
    },
    generateBundle() {
      this.emitFile({
        type: "asset",
        fileName: "data-license.txt",
        source: text(),
      });
    },
  };
};

const CDN = "https://d3euf3c9j7yuof.cloudfront.net";

export default defineConfig({
  // `assets/` on the CDN is reserved for baked data tiles; the app bundle goes to `static/`.
  build: { assetsDir: "static", target: "es2022" },
  worker: { format: "es" },
  plugins: [dataPlugin(), dataLicense()],
  server: {
    headers: isolation,
    // `?data=cdn`: the production CDN, proxied so it stays same-origin.
    proxy: {
      "/cdn/": {
        target: CDN,
        changeOrigin: true,
        rewrite: (p) => p.replace(/^\/cdn/, ""),
      },
    },
  },
  preview: { headers: isolation },
  test: { environment: "node" },
});
