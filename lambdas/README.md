# lambdas

Live-feed functions (docs/M1-PLAN.md §7). They write the `live/` formats of
[docs/formats.md](../docs/formats.md) §6. Python 3.13 on arm64, stdlib + boto3 only (boto3 comes with
the Lambda runtime).

| Feed | Function | Schedule | Writes |
|---|---|---|---|
| [velib](velib) | `petit-paris-velib` | every minute | `live/velib/stations.json` (hourly), `latest.json`, `history/{YYYY-MM-DD}/{HH}.json` |
| [weather](weather) | `petit-paris-weather` | every 15 min | `live/weather/latest.json` (Open-Meteo `current`, CC BY 4.0) |
| [guard](guard) | `petit-paris-guard` | hourly | the kill switch (M2-PLAN §7 L4): above the egress threshold, pauses `assets/current.json` (formats.md §2.1) and emails; `bash infra/resume.sh` resumes |

Each feed is a small uv project. The format codecs (`_json.py`, `live.py`) live only in
`pipeline/src/petit_paris/formats/`. The wheel vendors them into `<pkg>/_formats/`, and in a source
checkout they are loaded from the pipeline.

```bash
uv run --directory lambdas/velib pytest -q   # also a pre-commit hook
lambdas/build.sh                             # → lambdas/dist/<feed>.zip, needed before terraform plan
```

Tests use recorded responses in `<feed>/tests/data/` and never touch the network or AWS.
Deployment: `infra/prod/feeds.tf` (module `modules/feed`). Build, then
`AWS_PROFILE=petit-paris terraform apply` in `infra/prod`.
