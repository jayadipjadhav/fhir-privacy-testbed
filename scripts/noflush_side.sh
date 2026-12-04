#!/usr/bin/env bash
# Side experiment D-HAPI-7: does HAPI's flush after every JSON value (D-HAPI-6) explain why V1 beats V0 and V5 trails
# V2 on Observation search? Same runs with HAPI as shipped ("stock") and with the flush removed ("noflush",
# compose/hapi-noflush). Not part of the campaigns; nothing in them changes.
#   scripts/noflush_side.sh build      build the noflush image (online; do this before going offline)
#   scripts/noflush_side.sh [reps]     default 3; resumable (skips runs that already have a summary)
# Campaign conditions are enforced: STRICT=1 by default (run_load.sh refuses to start a run if the host is
# online or host_check warns), and the batch stops at the first such refusal. STRICT=0 only for testing.
# Runs: Observation search, 1,000 patients, 1 and 50 users, V0 V1 V2 V5, stock and noflush, policy 10-medium,
# 120 s + 60 s (as the campaigns). Order: one shuffled block of all 16 per repetition (seed 20261126).
# Output: results/<host>/load/noflush/<nn>-<mode>-<variant>-u<users>/ (run_load.sh layout, plus mode.txt).
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/host.sh"
NOFLUSH_IMAGE="${HAPI_BENCH_IMAGE}-noflush"
NOFLUSH_CLASS=org.fhirbench.noflush.NoFlushInterceptor
if [[ "${1:-}" == build ]]; then
  echo "building $NOFLUSH_IMAGE"
  docker build -q -f "$ROOT/compose/hapi-noflush/Dockerfile" --build-arg MAVEN_IMAGE="$MAVEN_IMAGE" \
    --build-arg HAPI_BENCH_IMAGE="$HAPI_BENCH_IMAGE" -t "$NOFLUSH_IMAGE" "$ROOT/compose/hapi-noflush"
  exit 0
fi
reps=${1:-3}
export STRICT=${STRICT:-1}
docker image inspect "$NOFLUSH_IMAGE" >/dev/null 2>&1 || {
  echo "missing $NOFLUSH_IMAGE: run 'scripts/noflush_side.sh build' while online first" >&2; exit 2; }
plan=$(python3 -I - "$reps" <<'EOF'
import random, sys
rnd = random.Random(20261126)
n = 0
for rep in range(int(sys.argv[1])):
    block = [(m, v, u) for m in ("stock", "noflush") for v in ("v0", "v1", "v2", "v5") for u in (1, 50)]
    rnd.shuffle(block)
    for m, v, u in block:
        n += 1
        print(f"{n:02d} {m} {v} {u}")
EOF
)
total=$(wc -l <<<"$plan" | tr -d ' ')
while read -r n mode v u; do
  rel="load/${NOFLUSH_DIR:-noflush}/$n-$mode-$v-u$u"
  if compgen -G "$RESULTS/$rel/*-summary.json" >/dev/null; then continue; fi
  rm -rf "${RESULTS:?}/$rel"
  echo "== $(date +%H:%M) run $n/$total: $mode $v $u users"
  if [[ $mode == noflush ]]; then
    base=$(sed -n 's/^HAPI_INTERCEPTORS=//p' "$ROOT/compose/variants/$v.env")
    export HAPI_RUN_IMAGE="$NOFLUSH_IMAGE" HAPI_INTERCEPTORS="${base:+$base,}$NOFLUSH_CLASS"
  else
    unset HAPI_RUN_IMAGE HAPI_INTERCEPTORS
  fi
  rc=0; OUT="$rel" "$ROOT/scripts/run_load.sh" "$v" p1000 obs-search "$u" 10-medium </dev/null || rc=$?
  if [[ $rc == 3 ]]; then
    rm -rf "${RESULTS:?}/$rel"; rmdir "$RESULTS/load/${NOFLUSH_DIR:-noflush}" 2>/dev/null || true
    echo "== stopped: host not in campaign conditions (see the WARN lines above); fix it and re-run to resume" >&2
    exit 3
  fi
  [[ $rc == 0 ]] || echo "   run $n exited $rc"
  echo "$mode" > "$RESULTS/$rel/mode.txt"
  docker inspect fhirbench-hapi-1 --format '{{.Config.Image}}' >> "$RESULTS/$rel/mode.txt" 2>/dev/null || true
done <<<"$plan"
"$ROOT/scripts/stack.sh" down >/dev/null 2>&1 || true
echo "== done: $total runs in $RESULTS/load/${NOFLUSH_DIR:-noflush}"
