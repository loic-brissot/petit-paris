# Web

Vite + TypeScript + Three.js client.

```bash
pnpm install
pnpm dev        # http://localhost:5173
pnpm build      # dist/ (app bundle in dist/static/, demo build in dist/demo/)
```

Checks (also run by pre-commit): `pnpm lint`, `pnpm format:check`, `pnpm typecheck`, `pnpm test`.

## Data sources

The client always fetches same-origin paths. Pick a source with `?data=` (default: `synth` in dev,
`site` in prod, or set `VITE_DATA`):

| `?data=`   | What                                                                                                                                                                                      |
| ---------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `site`     | `/assets/current.json` → `/assets/v{build}/…` and `/live/…` on the same origin. Falls back to the bundled demo build (`/demo/`, the golden fixtures) while no pipeline build is published |
| `synth`    | Dev only: a synthetic 30-tile build with live feeds computed for now (`dev/synth/`). Toy geography, never deployed                                                                        |
| `fixtures` | Dev only: the golden fixtures (`fixtures/`, one tile; trips on 2026-12-08, try `&t=2026-12-08T08:05`)                                                                                     |
| `cdn`      | Dev only: the production CDN, proxied under `/cdn/` so COOP/COEP still hold                                                                                                               |

Other URL parameters: `?t=YYYY-MM-DDTHH:MM` (start at a Paris local time), `?perf` (perf overlay),
`?quality=low|medium|high`, `?lang=fr|en`.
