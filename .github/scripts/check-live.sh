#!/usr/bin/env bash
# check-live.sh LAYER BUILD: wait until the CDN's live pointer names BUILD for LAYER
# (docs/formats.md §2.1). While paused the public pointer names nothing: then only check that
# publish left it paused.
set -euo pipefail
layer=$1 build=$2 site=${SITE:?}
live=""
for _ in $(seq 1 12); do
  ptr=$(curl -sf "$site/assets/current.json?t=$(date +%s)" || true)
  if [ "$(jq -r '.paused // false' <<<"$ptr" 2>/dev/null)" = "true" ]; then
    echo "::warning::site is paused: $layer $build is in current.live.json, not live"; exit 0
  fi
  if [ "$(jq -r '.schema' <<<"$ptr" 2>/dev/null)" = "1" ]; then
    echo "::warning::pointer is still schema 1: it moves once both layers have a build"; exit 0
  fi
  live=$(jq -r --arg l "$layer" '.[$l] // empty' <<<"$ptr" 2>/dev/null || true)
  [ "$live" = "$build" ] && { echo "live $layer: $live"; exit 0; }
  sleep 10
done
echo "::error::current.json serves $layer '$live', expected '$build'"; exit 1
