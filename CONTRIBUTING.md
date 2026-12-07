# Contributing to Petit Paris

## Ground rules

- **Never commit to `main`.** `main` is protected: changes land only through pull requests that pass
  the `checks` status. A pre-commit hook also refuses commits on `main` locally.
- **One feature, one branch, one PR.** Keep PRs small and focused. Branch names:
  `feat/<topic>`, `fix/<topic>`, `chore/<topic>`, `docs/<topic>`, `ci/<topic>`, `infra/<topic>`.
- **Squash merge only.** The PR title becomes the commit message on `main`, so write it as one:
  imperative, under ~70 characters (e.g. `Add Lambert-93 tile grid`). Auto-merge is enabled:
  `gh pr merge --auto --squash` once the PR is ready.
- **Tests run locally.** Every check (lint, format, typecheck, unit tests, Terraform validation,
  secret scanning) is a pre-commit hook. CI only re-runs `pre-commit run --all-files` as a safety net,
  so don't add CI-only test jobs for things a hook can enforce.

## Setup

Requirements: Git, [uv](https://docs.astral.sh/uv/), Node.js ≥ 22 with [pnpm](https://pnpm.io/),
Terraform ≥ 1.10 (or OpenTofu), [pre-commit](https://pre-commit.com/) and
[gitleaks](https://github.com/gitleaks/gitleaks).

```bash
uv tool install pre-commit
pre-commit install
uv sync --directory pipeline
pnpm -C web install
```

Run every check by hand at any time:

```bash
pre-commit run --all-files
```

## Workflow

```bash
git switch main && git pull
git switch -c feat/my-topic
# …work, commit (hooks run on each commit)…
git push -u origin feat/my-topic
gh pr create --fill
gh pr merge --auto --squash
```

Never bypass hooks with `--no-verify`. If a hook is wrong, fix the hook in its own PR.

## Repository layout

| Path | What |
|---|---|
| `web/` | Vite + TypeScript + Three.js client |
| `pipeline/` | Python (uv) data pipeline: ingest open data, bake tiles and timelines |
| `lambdas/` | Python live-feed functions (from M1) |
| `infra/bootstrap/` | AWS account setup, applied through `petit-paris-admin`: state bucket, GitHub OIDC, operator user, `petit-paris` and `petit-paris-admin` roles |
| `infra/prod/` | Hosting and feeds, applied through the `petit-paris` role |
| `fixtures/` | Golden data-format fixtures read by both pytest and vitest (see [docs/formats.md](docs/formats.md)) |
| `docs/` | Scope, decisions, data notes, [data formats](docs/formats.md) |

## Secrets

Never commit secrets. API keys (e.g. PRIM) live in AWS SSM Parameter Store under `/petit-paris/`.
For local development, use a git-ignored `.env.local`. `gitleaks` runs on every commit.

AWS access is the IAM user `petit-paris-operator` with MFA: run `bash infra/login.sh` (asks for a code,
valid 12 h) and use the profiles `petit-paris` (`infra/prod`) and `petit-paris-admin` (`infra/bootstrap`).
Setup: [infra/bootstrap/README.md](infra/bootstrap/README.md).

## Data and licences

Code is MIT. Data keeps its source licence. When you add a data source, add it to
[DATA_LICENSE.md](DATA_LICENSE.md) and to the in-app attribution panel in the same PR. Downloaded and
baked data never go in git (`pipeline/data/`, `pipeline/out/` are ignored).
