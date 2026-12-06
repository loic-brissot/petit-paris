#!/usr/bin/env bash
# Build one deployment zip per feed: lambdas/dist/<feed>.zip (a wheel: the package and its
# vendored format codecs at the zip root, which is what Lambda expects). Run before terraform plan.
set -euo pipefail
cd "$(dirname "$0")"
export SOURCE_DATE_EPOCH=315532800  # reproducible zips → stable source_code_hash
rm -rf dist && mkdir -p dist
for dir in */; do
  feed=${dir%/}
  [[ -f $feed/pyproject.toml ]] || continue
  tmp=$(mktemp -d)
  uv build --quiet --wheel --directory "$feed" --out-dir "$tmp"
  mv "$tmp"/*.whl "dist/$feed.zip"
  rm -rf "$tmp"
  echo "dist/$feed.zip"
done
