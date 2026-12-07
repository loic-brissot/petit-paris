# Petit Paris — notes for Claude

A stylised live-ish 3D Paris. Read before working:

- [docs/SCOPE.md](docs/SCOPE.md): decisions, architecture, sources, licences, milestones,
  and §11 *How a milestone runs*.
- The current milestone's plan in `docs/M*-PLAN.md`. That plan is the spec. If reality differs, fix
  the plan in the same PR.
- [docs/formats.md](docs/formats.md): data contracts between pipeline and client, with golden
  `fixtures/`.
- [CONTRIBUTING.md](CONTRIBUTING.md): setup, branches, hooks.

## Rules

- Never commit to `main`. One feature = one branch = one PR. Open it with `gh pr create --fill`, then
  `gh pr merge --auto --squash`.
- Auto-merge fires as soon as `checks` pass. Before pushing a follow-up commit, check the PR is still
  open (`gh pr view --json state`). If it merged, open a new PR.
- Tests run locally through pre-commit hooks. CI only re-runs `pre-commit run --all-files`. Don't add
  CI-only test jobs, and never use `--no-verify`.
- The git author email for this repo is set in the local repo config. Don't change it.
- Implementation sessions work quietly: no narration, do the work, and report once at the end (what
  merged, what is left, what is unverified).
- Parallel sessions never write the same files. Data-contract changes land first, in their own PR.
- Ask before changing a decision recorded in SCOPE.md or a plan.

## AWS and infra

- Region `eu-west-3`. Profile `petit-paris` (least-privilege role) for `infra/prod`, profile
  `petit-paris-admin` for `infra/bootstrap`. Both assume a role as the IAM user `petit-paris-operator`
  behind MFA. When a command fails with `ExpiredToken`, ask the user to run `bash infra/login.sh`
  (it needs their MFA code; never try to work around it). Never use any other AWS profile.
- Run `bash lambdas/build.sh` before `terraform plan` in `infra/prod`, or the plan fails because
  the Lambda zips are missing.
- Apply as plan → review → `terraform apply tfplan`. Never `-auto-approve`.
- GitHub OIDC subjects use the immutable form (`repo:<owner>@<owner-id>/petit-paris@<repo-id>`,
  variable `github_oidc_sub_prefix`, set in the git-ignored `infra/prod/terraform.tfvars`).
- Secrets live in SSM Parameter Store under `/petit-paris/prod/…`. Never put them in the repo, in
  logs, or in a URL.
- Budget: €10/month. Anything that adds recurring cost needs the user's OK.

## Verifying a deploy

The site is at https://d3euf3c9j7yuof.cloudfront.net. Check:

- No open PRs.
- `assets/current.json` names the expected build.
- `live/velib` and `live/weather` are a few minutes old at most.
- `terraform plan` shows no changes.
- The site renders with no console errors (`?perf` shows the budgets).
- Phone frame rates can't be measured from the agent's browser. Real-device checks are in
  `web/PERF.md` and are done by the user.
