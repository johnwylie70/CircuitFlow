#!/usr/bin/env bash
# Live provider smoke test: deploy -> curl /health -> delete -> verify gone.
# Run AFTER signing in to each provider (see docs/deploy.md "Your cloud
# account"). Providers you are not signed in to are skipped with the reason.
# Everything created here is deleted by the trap/finally steps; APIs tested
# are scale-to-zero, so even a missed cleanup costs ~nothing — but the
# script always runs its cleanup commands. Usage:
#   scripts/provider-smoke-test.sh [gcp|azure|aws|all]   (default: all)
set -u
cd "$(dirname "$0")/.."
PY="${PYTHON:-.venv/bin/python}"
[ -x "$PY" ] || PY="python3"
export PYTHONPATH=src
STAMP=$(date +%s)
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

cat > "$WORK/triage.py" <<'PYEOF'
from circuitflow import flow


@flow
def triage(input):
    return {"ok": True}
PYEOF

pass=0; skip=0; fail=0
note() { echo "-- $*"; }
ok()   { echo "PASS: $*"; pass=$((pass+1)); }
skip() { echo "SKIP: $*"; skip=$((skip+1)); }
bad()  { echo "FAIL: $*"; fail=$((fail+1)); }

extract() { "$PY" -c "import json,sys; d=json.load(sys.stdin); print(d.get('$1',''))"; }

test_gcp() {
  note "gcp: discovery"
  ACCT=$(gcloud auth list --filter=status:ACTIVE --format='value(account)' 2>/dev/null | head -1)
  [ -n "$ACCT" ] || { skip "gcp: not signed in (gcloud auth login)"; return; }
  PROJECT=$(gcloud config get-value project 2>/dev/null)
  [ -n "$PROJECT" ] || { skip "gcp: no project (gcloud config set project <id>)"; return; }
  REGION="${GCP_REGION:-europe-west2}"
  SVC="cf-smoke-$STAMP"
  note "gcp: deploy $SVC to $PROJECT/$REGION as $ACCT"
  OUT=$("$PY" -m circuitflow deploy "$WORK/triage.py" --provider gcp --region "$REGION" \
        --name "$SVC" --project "$PROJECT" --out "$WORK/gcp" --force 2>&1)
  echo "$OUT" | tail -3
  URL=$(echo "$OUT" | extract url)
  if [ -z "$URL" ]; then URL=$("$PY" -m circuitflow deploy "$WORK/triage.py" --provider gcp --region "$REGION" \
        --name "$SVC" --project "$PROJECT" --out "$WORK/gcp" --force --dry-run >/dev/null 2>&1; \
        gcloud run services describe "$SVC" --region "$REGION" --project "$PROJECT" \
        --format='value(status.url)' 2>/dev/null); fi
  if [ -n "$URL" ] && curl -sf -m 30 "$URL/health" >/dev/null; then ok "gcp health $URL/health"; else bad "gcp health check ($URL)"; fi
  note "gcp: delete $SVC"
  gcloud run services delete "$SVC" --region "$REGION" --project "$PROJECT" --quiet >/dev/null 2>&1
  LEFT=$(gcloud run services list --region "$REGION" --project "$PROJECT" \
         --format='value(metadata.name)' 2>/dev/null | grep -c "^$SVC$" || true)
  [ "$LEFT" = "0" ] && ok "gcp cleanup verified" || bad "gcp service still present"
}

test_azure() {
  note "azure: discovery"
  az account show >/dev/null 2>&1 || { skip "azure: not signed in (az login)"; return; }
  LOC="${AZURE_LOCATION:-westeurope}"
  RG="cf-smoke-$STAMP"
  SVC="cf-smoke-$STAMP"
  note "azure: deploy $SVC to $RG/$LOC"
  OUT=$("$PY" -m circuitflow deploy "$WORK/triage.py" --provider azure --region "$LOC" \
        --name "$SVC" --resource-group "$RG" --out "$WORK/azure" --force 2>&1)
  echo "$OUT" | tail -3
  URL=$(az containerapp show -n "$SVC" -g "$RG" --query properties.configuration.ingress.fqdn -o tsv 2>/dev/null)
  if [ -n "$URL" ] && curl -sf -m 30 "https://$URL/health" >/dev/null; then ok "azure health https://$URL/health"; else bad "azure health check ($URL)"; fi
  note "azure: delete group $RG"
  az group delete -n "$RG" --yes --no-wait >/dev/null 2>&1
  LEFT="true"
  # Container Apps environment deletion is slow (tens of minutes observed);
  # poll long enough to not false-fail a deletion that is merely in flight.
  for _ in $(seq 1 60); do
    LEFT=$(az group exists -n "$RG" 2>/dev/null)
    [ "$LEFT" = "false" ] && break
    sleep 10
  done
  [ "$LEFT" = "false" ] && ok "azure cleanup verified" || bad "azure group still deleting/gone-check failed"
}

test_aws() {
  note "aws: discovery"
  aws sts get-caller-identity >/dev/null 2>&1 || { skip "aws: not signed in (aws sso login / aws configure)"; return; }
  REGION="${AWS_REGION:-eu-west-2}"
  FN="cf-smoke-$STAMP"
  note "aws: lambda deploy (zip deploy.sh, non-interactive)"
  OUT=$("$PY" -m circuitflow deploy "$WORK/triage.py" --provider aws --target lambda \
        --region "$REGION" --name "$FN" --out "$WORK/aws" --force 2>&1)
  echo "$OUT" | tail -3
  URL=$(echo "$OUT" | extract url)
  if [ -n "$URL" ] && curl -sf -m 30 -X POST "$URL/webhook" -H 'Content-Type: application/json' -d '{"ticket_id":7}' >/dev/null; then
    ok "aws lambda invoke $URL/webhook"
  else bad "aws lambda invoke ($URL)"; fi
  note "aws: cleanup $FN"
  (cd "$WORK/aws" && bash cleanup.sh >/dev/null 2>&1)
  sleep 3
  LEFT=$(aws lambda list-functions --region "$REGION" --query "Functions[].FunctionName" --output text 2>/dev/null | grep -c "^$FN$" || true)
  [ "$LEFT" = "0" ] && ok "aws cleanup verified" || bad "aws function still present"
}

case "${1:-all}" in
  gcp) test_gcp ;;
  azure) test_azure ;;
  aws) test_aws ;;
  all) test_gcp; test_azure; test_aws ;;
  *) echo "usage: $0 [gcp|azure|aws|all]" >&2; exit 2 ;;
esac
echo "== pass=$pass skip=$skip fail=$fail"
[ "$fail" = "0" ]
