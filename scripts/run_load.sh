#!/usr/bin/env bash
# One measured run (scope.md §4): fresh stack, fresh tokens, k6 workload with the correctness oracle (D-K6-6).
#   run_load.sh <variant> <dataset> <patient-read|obs-search> <vus> [policy] [warmup] [duration]
#   e.g. run_load.sh v3 p1000 obs-search 10 10-medium           (defaults: policy 10-medium, 30s + 60s)
# Writes results/<host>/load/<ts>-<variant>-<dataset>-<workload>-<policy>-u<vus>/ with the k6 summary, the raw
# per-request samples (raw.json.gz, warm-up tagged phase=warmup) and the run's metadata. The run harness (step 6)
# calls this per run; it never pulls images or touches the network beyond the local stack.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/host.sh"   # ROOT, RESULTS, dc() (D-HOST-2)
[[ $# -ge 4 ]] || { sed -n '2,4p' "$0"; exit 2; }
v=$1 ds=$2 w=$3 vus=$4 policy=${5:-10-medium} warmup=${6:-30s} duration=${7:-60s}
cx=${policy#*-}
seed=42
ts=$(date -u +%Y%m%dT%H%M%SZ)
name="$ts-$v-$ds-$w-$policy-u$vus"
out="$RESULTS/load/$name"
mkdir -p "$out"

wl="$ROOT/data/workload/$ds/seed$seed.json"
[[ -f "$wl" ]] || python3 -I "$ROOT/scripts/gen_workload.py" "$ds" --seed "$seed"
"$ROOT/scripts/stack.sh" up "$v" "$ds" "$policy" 2>&1 | grep -E "TIMEOUT|== up"
python3 -I "$ROOT/scripts/fetch_tokens.py" >/dev/null
base=$(grep '^TARGET_BASE=' "$ROOT/compose/variants/$v.env" | cut -d= -f2 | awk '{print $1}')

jq -n --arg v "$v" --arg ds "$ds" --arg w "$w" --arg p "$policy" --argjson u "$vus" --arg host "$HOST_ID" \
  --arg commit "$(git -C "$ROOT" rev-parse HEAD)$(git -C "$ROOT" diff --quiet HEAD || echo +dirty)" \
  --arg wl_sha "$(sha256_file "$wl")" --arg warmup "$warmup" --arg duration "$duration" --arg ts "$ts" \
  '{run: $ts, host: $host, commit: $commit, variant: $v, dataset: $ds, workload: $w, policy: $p, vus: $u,
    warmup: $warmup, duration: $duration, workload_file_sha256: $wl_sha}' > "$out/run.json"

rc=0
"$ROOT/scripts/stack.sh" compose "$v" "$ds" run --rm --no-deps k6 run --quiet --no-usage-report \
  --out "json=/results/load/$name/raw.json.gz" \
  -e VARIANT="$v" -e TARGET_BASE="$base" -e DATASET="$ds" -e WORKLOAD="$w" -e COMPLEXITY="$cx" -e VUS="$vus" \
  -e WARMUP="$warmup" -e DURATION="$duration" -e SEED="$seed" -e OUT_DIR="/results/load/$name" \
  /k6/workload.js 2>&1 | grep -vE "^\s*$|Container fhirbench" | tail -3 || rc=$?
echo "== $RESULTS_REL/load/$name/"
exit $rc
