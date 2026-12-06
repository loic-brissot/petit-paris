import { defineConfig } from "vitest/config";
import { dataPlugin } from "./dev/plugin";

// Same cross-origin isolation headers as CloudFront, so SharedArrayBuffer works in dev too.
const isolation = {
  "Cross-Origin-Opener-Policy": "same-origin",
  "Cross-Origin-Embedder-Policy": "require-corp",
};

const CDN = "https://d3euf3c9j7yuof.cloudfront.net";

export default defineConfig({
  // `assets/` on the CDN is reserved for baked data tiles; the app bundle goes to `static/`.
  build: { assetsDir: "static", target: "es2022" },
  worker: { format: "es" },
  plugins: [dataPlugin()],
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
