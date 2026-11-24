#!/usr/bin/env bash
# One measured run (scope.md §4): host check, fresh stack, fresh tokens, CPU/memory sampler, k6 workload with the
# correctness oracle (D-K6-6), then logs, GC logs and resource accounting into the run's folder (D-RUN-1).
#   run_load.sh <variant> <dataset> <patient-read|obs-search> <vus> [policy] [warmup] [duration]
#   e.g. run_load.sh v3 p1000 obs-search 10 10-medium           (defaults: policy 10-medium, 120s + 60s, D-RUN-3)
# Environment:
#   OUT=<dir under results/<host>>  run folder (default results/<host>/load/<ts>-<variant>-...); set by the harness
#   STRICT=1        exit 3 before starting anything if host_check warns or the host is online (harness campaigns)
#   ALLOW_ONLINE=1  with STRICT, accept a network connection
#   RAW=1           also write k6's per-request JSON (debugging only: costs k6 ~22% throughput, D-K6-7)
# Exit codes: 0 run complete, 99 complete but a k6 threshold failed (oracle error or exposure; see the summary),
#   3 host not ready (nothing started), anything else = the run failed.
# Never pulls an image (--pull never) and never reaches anything beyond the local stack.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/host.sh"   # ROOT, RESULTS, dc() (D-HOST-2)
[[ $# -ge 4 ]] || { sed -n '2,5p' "$0"; exit 2; }
v=$1 ds=$2 w=$3 vus=$4 policy=${5:-10-medium} warmup=${6:-120s} duration=${7:-60s}
cx=${policy#*-}
seed=42
ts=$(date -u +%Y%m%dT%H%M%SZ)
rel=${OUT:-load/$ts-$v-$ds-$w-$policy-u$vus}
rel=${rel#"$RESULTS"/}
out="$RESULTS/$rel"
mkdir -p "$out"

# --- 1. host state (validity record; fatal in STRICT mode)
hc=$("$ROOT/scripts/host_check.sh" "run" 2>&1) || true
hc_file=$(sed -n 's/^host state -> //p' <<<"$hc" | cut -d' ' -f1)
[[ -n "$hc_file" && -f "$ROOT/$hc_file" ]] && mv "$ROOT/$hc_file" "$out/host.json"
printf '%s\n' "$hc" > "$out/host_check.txt"
if [[ "${STRICT:-0}" == 1 ]]; then
  bad=$(grep '^WARN' <<<"$hc" || true)
  if [[ "${ALLOW_ONLINE:-0}" != 1 ]] && jq -e '.online' "$out/host.json" >/dev/null 2>&1; then
    bad+=$'\n'"WARN: host is online (campaign runs are offline; ALLOW_ONLINE=1 to override)"; fi
  if [[ -n "${bad//[[:space:]]/}" ]]; then printf '%s\n' "$bad" | grep . >&2; exit 3; fi
fi

# --- 2. fresh stack and tokens (GC logs present now belong to earlier stacks)
mkdir -p "$RESULTS/gc"; ls "$RESULTS/gc" > "$out/.gc_before"
wl="$ROOT/data/workload/$ds/seed$seed.json"
[[ -f "$wl" ]] || python3 -I "$ROOT/scripts/gen_workload.py" "$ds" --seed "$seed"
"$ROOT/scripts/stack.sh" up "$v" "$ds" "$policy" > "$out/stack_up.txt" 2>&1 || { tail -5 "$out/stack_up.txt" >&2; exit 1; }
python3 -I "$ROOT/scripts/fetch_tokens.py" >/dev/null
base=$(grep '^TARGET_BASE=' "$ROOT/compose/variants/$v.env" | cut -d= -f2 | awk '{print $1}')

jq -n --arg v "$v" --arg ds "$ds" --arg w "$w" --arg p "$policy" --argjson u "$vus" --arg host "$HOST_ID" \
  --arg commit "$(git -C "$ROOT" rev-parse HEAD)$(git -C "$ROOT" diff --quiet HEAD || echo +dirty)" \
  --arg wl_sha "$(sha256_file "$wl")" --arg warmup "$warmup" --arg duration "$duration" --arg ts "$ts" \
  --argjson raw "$([[ "${RAW:-0}" == 1 ]] && echo true || echo false)" \
  --argjson k6cpus "$CPUS_K6" \
  '{run: $ts, host: $host, commit: $commit, variant: $v, dataset: $ds, workload: $w, policy: $p, vus: $u,
    warmup: $warmup, duration: $duration, workload_file_sha256: $wl_sha, raw_output: $raw, cpus_k6: $k6cpus}' \
  > "$out/run.json"

# --- 3. CPU/memory sampler: 1 Hz cgroup v2 counters of every container, on the system vCPU (D-RUN-2)
docker rm -f fhirbench-sampler fhirbench-k6-run >/dev/null 2>&1 || true
docker run -d --pull never --name fhirbench-sampler --network none --cgroupns host \
  --cpuset-cpus "$CPUSET_SYSTEM" --memory 64m -v /sys/fs/cgroup:/cg:ro -v "$out":/out \
  --entrypoint sh "$POSTGRES_IMAGE" -c '
    while :; do
      t=$(date +%s%3N)
      for d in /cg/docker/*/; do
        id=${d%/}; id=${id##*/}
        [ -r "$d/cpu.stat" ] || continue
        awk -v t="$t" -v id="$id" -v m="$(cat "$d/memory.current" 2>/dev/null)" \
          "/^usage_usec /{u=\$2} /^throttled_usec /{th=\$2} END{print t, substr(id, 1, 12), u, th+0, m}" "$d/cpu.stat"
      done
      sleep 1
    done > /out/samples.tsv' >/dev/null
docker ps --no-trunc --format '{{.ID}} {{.Names}}' | awk '{print substr($1,1,12), $2}' > "$out/containers.txt"

# --- 4. k6 (container kept until its id is recorded, then removed)
raw=(); [[ "${RAW:-0}" == 1 ]] && raw=(--out "json=/results/$rel/raw.json.gz")
rc=0
"$ROOT/scripts/stack.sh" compose "$v" "$ds" run --pull never --name fhirbench-k6-run --no-deps k6 run --quiet \
  --no-usage-report ${raw[@]+"${raw[@]}"} \
  -e VARIANT="$v" -e TARGET_BASE="$base" -e DATASET="$ds" -e WORKLOAD="$w" -e COMPLEXITY="$cx" -e VUS="$vus" \
  -e WARMUP="$warmup" -e DURATION="$duration" -e SEED="$seed" -e OUT_DIR="/results/$rel" \
  /k6/workload.js > "$out/k6.log" 2>&1 || rc=$?
docker ps -a --no-trunc --filter name=fhirbench-k6-run --format '{{.ID}} {{.Names}}' \
  | awk '{print substr($1,1,12), $2}' >> "$out/containers.txt"
docker rm -f fhirbench-k6-run fhirbench-sampler >/dev/null 2>&1 || true
gzip -f "$out/samples.tsv"

# --- 5. service logs (counts + tail), then stop the measured services so GC logs are complete, and collect them
for c in hapi gateway opa; do
  docker inspect "fhirbench-$c-1" >/dev/null 2>&1 || continue
  docker logs "fhirbench-$c-1" > "$out/$c.log.tmp" 2>&1 || true
  jq -n --arg c "$c" --argjson lines "$(wc -l < "$out/$c.log.tmp")" \
    --argjson error "$(grep -c ' ERROR ' "$out/$c.log.tmp" || true)" --argjson warn "$(grep -c ' WARN ' "$out/$c.log.tmp" || true)" \
    --argjson bind "$(grep -c 'BindException' "$out/$c.log.tmp" || true)" \
    -c '{($c): {lines: $lines, error: $error, warn: $warn, bind_exception: $bind}}' >> "$out/logs.jsonl"
  tail -100 "$out/$c.log.tmp" > "$out/$c.log.tail"; rm -f "$out/$c.log.tmp"
done
dc "$v" "$ds" --profile gateway --profile opa stop -t 30 gateway opa hapi postgres >/dev/null 2>&1 || true
mkdir -p "$out/gc"
ls "$RESULTS/gc" | grep -vxF -f "$out/.gc_before" | while read -r f; do mv "$RESULTS/gc/$f" "$out/gc/"; done || true
rm -f "$out/.gc_before"
gzip -f "$out"/gc/* 2>/dev/null || true

# --- 6. resource accounting over the measured window (resources.json) and a one-line result
python3 -I "$ROOT/scripts/run_resources.py" "$out" || echo "WARN: resource accounting failed" >&2
grep -vE "^\s*$|Container fhirbench" "$out/k6.log" | tail -2 || true
echo "== $RESULTS_REL/$rel/"
exit $rc
