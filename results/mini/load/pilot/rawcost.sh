#!/usr/bin/env bash
# rawcost.sh <with|without>: one V1 p100 patient-read run at 10 VUs, k6 CPU sampled by docker stats
set -euo pipefail
cd /Users/jay/gh/fhir-privacy-testbed
source scripts/host.sh
mode=$1 name="rawcost-$mode-$(date -u +%H%M%S)"
mkdir -p "$RESULTS/load/$name"
scripts/stack.sh up v1 p100 10-medium 2>&1 | grep -E "TIMEOUT|== up"
python3 -I scripts/fetch_tokens.py >/dev/null
out=(); [[ $mode == with ]] && out=(--out "json=/results/load/$name/raw.json.gz")
( sleep 20; for i in $(seq 1 12); do docker stats --no-stream --format '{{.Name}} {{.CPUPerc}}' | grep k6; sleep 2; done ) > "$RESULTS/load/$name/k6cpu.txt" &
scripts/stack.sh compose v1 p100 run --rm --no-deps k6 run --quiet --no-usage-report ${out[@]+"${out[@]}"} \
  -e VARIANT=v1 -e TARGET_BASE=http://gateway:8080/fhir -e DATASET=p100 -e WORKLOAD=patient-read -e COMPLEXITY=medium \
  -e VUS=10 -e WARMUP=15s -e DURATION=45s -e SEED=42 -e OUT_DIR="/results/load/$name" /k6/workload.js >/dev/null 2>&1 || true
wait
s="$RESULTS/load/$name/v1-patient-read-medium-u10-summary.json"
echo "$mode: $(jq -c '{rps:.measured.rps, lat:.measured.latency_ms}' "$s" 2>/dev/null || ls "$RESULTS/load/$name") k6cpu: $(awk '{gsub("%","",$2); s+=$2; n++} END{printf "%.0f%%", s/n}' "$RESULTS/load/$name/k6cpu.txt")"
