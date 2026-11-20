#!/usr/bin/env bash
# Phase 1 smoke test: V0 and V1 x {patient-read, obs-search}, 1 VU x 30 s each, then the V0/V1 data check.
#   run_smoke.sh [dataset]      (default p100)
# Each variant gets a freshly restarted stack; tokens are fetched before any k6 run (D-KC-2).
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/host.sh"   # ROOT, RESULTS (D-HOST-2)
ds=${1:-p100}
ts=$(date -u +%Y%m%dT%H%M%SZ)
out="/results/smoke/$ts-$ds"            # inside the k6 container, /results = results/<host>
mkdir -p "$RESULTS/smoke/$ts-$ds"

"$ROOT/scripts/host_check.sh" "smoke-$ds" || true
rc=0
for v in v0 v1; do
  "$ROOT/scripts/stack.sh" up "$v" "$ds" | grep -E "waiting|== up"
  python3 "$ROOT/scripts/fetch_tokens.py" >/dev/null
  [[ -f "$ROOT/data/ids/$ds.json" ]] || python3 "$ROOT/scripts/export_patient_ids.py" "$ds"
  base=$(grep '^TARGET_BASE=' "$ROOT/compose/variants/$v.env" | cut -d= -f2 | awk '{print $1}')
  for w in patient-read obs-search; do
    "$ROOT/scripts/stack.sh" compose "$v" "$ds" run --rm --no-deps k6 run --quiet --no-usage-report \
      -e VARIANT="$v" -e TARGET_BASE="$base" -e DATASET="$ds" -e WORKLOAD="$w" -e SEED=42 -e OUT_DIR="$out" \
      /k6/smoke.js 2>&1 | grep -vE "^\s*$" | tail -3 || rc=1
  done
done
echo "== V0 vs V1 data equivalence (V1 stack is up; HAPI port gives the V0 path)"
python3 "$ROOT/scripts/compare_variants.py" "$ds" || rc=1
echo "== results in $RESULTS_REL/smoke/$ts-$ds/"
jq -r '"\(.variant) \(.workload): req=\(.requests) p95=\(.latency_ms["p(95)"])ms med=\(.latency_ms.med)ms thresholds_ok=\(.thresholds_ok)"' \
  "$RESULTS"/smoke/$ts-$ds/*-summary.json
exit $rc
