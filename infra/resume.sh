#!/usr/bin/env bash
# Resume the site after the kill switch paused it (docs/formats.md §2.1 "Pause and resume"):
# copy assets/current.live.json back to assets/current.json, invalidate it, delete the copy.
# Refuses to run when current.live.json is missing (the site isn't paused, or already resumed).
#
#   bash infra/resume.sh            # AWS_PROFILE defaults to petit-paris
#
# The guard pauses again on its next hourly run while egress stays above the threshold: raise
# guard_threshold_gb (infra/prod) first if you mean to stay up this month.
set -euo pipefail

export AWS_PROFILE=${AWS_PROFILE:-petit-paris}
export AWS_REGION=${AWS_REGION:-eu-west-3}

account=$(aws sts get-caller-identity --query Account --output text)
bucket=${BUCKET:-petit-paris-web-$account}
distribution=${DISTRIBUTION_ID:-$(aws cloudfront list-distributions \
  --query "DistributionList.Items[?Comment=='petit-paris'].Id | [0]" --output text)}
[[ $distribution =~ ^E[A-Z0-9]+$ ]] || { echo "resume: distribution not found ($distribution)" >&2; exit 1; }

live=assets/current.live.json
current=assets/current.json
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

if ! aws s3api head-object --bucket "$bucket" --key "$live" >/dev/null 2>&1; then
  echo "resume: s3://$bucket/$live is missing: nothing to resume, refusing." >&2
  exit 1
fi

aws s3api get-object --bucket "$bucket" --key "$live" "$tmp/live.json" >/dev/null
python3 - "$tmp/live.json" <<'EOF'
import json, sys
p = json.load(open(sys.argv[1]))
if p.get("paused") or p.get("schema") not in (1, 2):
    sys.exit(f"resume: {sys.argv[1]} is not a live pointer: {p}")
print("resume: live pointer", json.dumps(p))
EOF

aws s3api put-object --bucket "$bucket" --key "$current" --body "$tmp/live.json" \
  --content-type application/json --cache-control "public, max-age=30" >/dev/null
inv=$(aws cloudfront create-invalidation --distribution-id "$distribution" \
  --paths "/$current" --query Invalidation.Id --output text)
aws s3api delete-object --bucket "$bucket" --key "$live" >/dev/null
echo "resume: restored s3://$bucket/$current, invalidation $inv, deleted $live"
