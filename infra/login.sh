#!/usr/bin/env bash
# MFA login for the project operator (docs/M2.1-PLAN.md I1). Run it when the session has expired:
#
#   bash infra/login.sh                 # asks for the 6-digit code, session lasts 12 h
#   DURATION=129600 bash infra/login.sh # up to 36 h (the roles reject older MFA sessions)
#   bash infra/login.sh 123456          # code as an argument (shows in shell history; prefer the prompt)
#
# It signs in with the long-term key of profile petit-paris-operator-longterm (IAM user
# petit-paris-operator), asks STS for a temporary session using the MFA code, and stores that session
# as profile petit-paris-operator in ~/.aws/credentials. The role profiles petit-paris and
# petit-paris-admin use it as source_profile (see infra/bootstrap/README.md), so Terraform and the
# CLI then run with no prompt until it expires. Keys and tokens are never printed or put in argv.
set -euo pipefail

longterm=${LONGTERM_PROFILE:-petit-paris-operator-longterm}
session=${SESSION_PROFILE:-petit-paris-operator}
duration=${DURATION:-43200}
export AWS_REGION=${AWS_REGION:-eu-west-3}
creds_file=${AWS_SHARED_CREDENTIALS_FILE:-$HOME/.aws/credentials}

[[ $duration =~ ^[0-9]+$ ]] && ((duration >= 900 && duration <= 129600)) \
  || { echo "login: DURATION must be 900..129600 seconds" >&2; exit 1; }

code=${1:-}
if [[ -z $code ]]; then
  read -r -p "MFA code: " code
fi
[[ $code =~ ^[0-9]{6}$ ]] || { echo "login: the MFA code is 6 digits" >&2; exit 1; }

if [[ -z ${MFA_SERIAL:-} ]]; then
  account=$(AWS_PROFILE=$longterm aws sts get-caller-identity --query Account --output text)
  MFA_SERIAL=arn:aws:iam::$account:mfa/petit-paris-operator
fi

# Credentials go through a pipe, never through argv or the terminal.
AWS_PROFILE=$longterm aws sts get-session-token \
  --serial-number "$MFA_SERIAL" --token-code "$code" \
  --duration-seconds "$duration" --output json \
  | CREDS_FILE=$creds_file SESSION_PROFILE=$session python3 -I -c '
import json, os, sys
c = json.load(sys.stdin)["Credentials"]
path, name = os.environ["CREDS_FILE"], os.environ["SESSION_PROFILE"]
try:
    lines = open(path).read().splitlines()
except FileNotFoundError:
    lines = []
out, skip = [], False
for line in lines:
    s = line.strip()
    if s.startswith("["):
        skip = s == "[" + name + "]"
    if not skip:
        out.append(line)
while out and not out[-1].strip():
    out.pop()
out += ["", "[" + name + "]",
        "aws_access_key_id = " + c["AccessKeyId"],
        "aws_secret_access_key = " + c["SecretAccessKey"],
        "aws_session_token = " + c["SessionToken"],
        "# expires " + c["Expiration"]]
os.makedirs(os.path.dirname(path), exist_ok=True)
fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w") as f:
    f.write("\n".join(out) + "\n")
os.chmod(path, 0o600)
print("login: session stored as profile " + name + ", expires " + c["Expiration"])
'
