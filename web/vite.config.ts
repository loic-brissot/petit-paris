import { defineConfig } from "vitest/config";

// Same cross-origin isolation headers as CloudFront, so SharedArrayBuffer works in dev too.
const isolation = {
  "Cross-Origin-Opener-Policy": "same-origin",
  "Cross-Origin-Embedder-Policy": "require-corp",
};

export default defineConfig({
  // `assets/` on the CDN is reserved for baked data tiles; the app bundle goes to `static/`.
  build: { assetsDir: "static", target: "es2022" },
  server: { headers: isolation },
  preview: { headers: isolation },
  test: { environment: "node" },
});
