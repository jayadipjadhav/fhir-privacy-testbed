#!/usr/bin/env bash
# Single entry point for the FHIRBENCH stack.
#   stack.sh volumes                 create the external dataset volumes (idempotent)
#   stack.sh up <v0|v1|v2|v3|v4|v5> <p100|p1000|p5000> [policy]
#                                    (re)start measured services fresh for that variant + dataset; policy is
#                                    <size>-<complexity> from compose/policies (default 10-medium; enforcing variants)
#   stack.sh down                    stop/remove all containers (volumes are never removed)
#   stack.sh status                  show containers, pinning and limits
#   stack.sh compose <variant> <dataset> <args...>   raw docker compose passthrough
# Start order and readiness polling replace Docker healthchecks (D-HYG-4).
# The host profile (compose/hosts/<host>.env) is chosen by .host or $FHIRBENCH_HOST (scripts/host.sh).
set -euo pipefail

source "$(dirname "${BASH_SOURCE[0]}")/host.sh"   # ROOT, HOST_ID, RESULTS, env, dc() (D-HOST-2)
DATASETS=(p100 p1000 p5000)

check_args() {
  [[ -f "$ROOT/compose/variants/$1.env" ]] || { echo "unknown variant: $1" >&2; exit 2; }
  [[ " ${DATASETS[*]} " == *" $2 "* ]] || { echo "unknown dataset: $2" >&2; exit 2; }
  docker volume inspect "fhirbench_pg_$2" >/dev/null 2>&1 || { echo "volume fhirbench_pg_$2 missing: run '$0 volumes'" >&2; exit 2; }
}

wait_http() {  # wait_http <name> <url> <timeout_s>
  local name=$1 url=$2 timeout=$3 t0=$SECONDS
  printf "waiting for %s " "$name"
  until curl -fsS -o /dev/null "$url" 2>/dev/null; do
    (( SECONDS - t0 > timeout )) && { echo " TIMEOUT after ${timeout}s ($url)"; return 1; }
    printf "."; sleep 2
  done
  echo " ready in $((SECONDS - t0))s"
}

wait_pg() {
  local t0=$SECONDS
  printf "waiting for postgres "
  until docker exec fhirbench-postgres-1 pg_isready -q -U hapi -d hapi 2>/dev/null; do
    (( SECONDS - t0 > 120 )) && { echo " TIMEOUT"; return 1; }
    printf "."; sleep 1
  done
  echo " ready in $((SECONDS - t0))s"
}

cmd_volumes() {
  for d in "${DATASETS[@]}"; do
    if docker volume inspect "fhirbench_pg_$d" >/dev/null 2>&1; then
      echo "exists:  fhirbench_pg_$d"
    else
      docker volume create --label fhirbench.dataset="$d" "fhirbench_pg_$d" >/dev/null && echo "created: fhirbench_pg_$d"
    fi
  done
}

cmd_up() {
  local variant=$1 dataset=$2
  export POLICY=${3:-10-medium}
  check_args "$variant" "$dataset"
  [[ -f "$ROOT/compose/policies/$POLICY/rules.json" ]] || { echo "unknown policy: $POLICY" >&2; exit 2; }
  [[ -f "$ROOT/data/policy/$dataset/patient-org.json" ]] || { echo "no policy data for $dataset (build_dataset.sh)" >&2; exit 2; }
  local profiles
  profiles=$(sed -n 's/^COMPOSE_PROFILES=//p' "$ROOT/compose/variants/$variant.env")
  if ! image_current hapi; then   # D-V5-2
    echo "HAPI image $HAPI_BENCH_IMAGE is missing or older than its sources: run scripts/setup_host.sh" >&2; exit 2
  fi
  if [[ ",$profiles," == *,gateway,* ]] && ! gateway_image_current; then   # D-GW-9
    echo "gateway image $GATEWAY_IMAGE is missing or older than its sources: run scripts/setup_host.sh" >&2; exit 2
  fi
  mkdir -p "$RESULTS/gc"
  echo "== stack up: host=$HOST_ID variant=$variant dataset=$dataset"
  # Measured services always start fresh (containers restarted between runs, scope.md §4).
  dc "$variant" "$dataset" --profile gateway --profile opa rm -sf gateway opa hapi postgres >/dev/null 2>&1 || true
  dc "$variant" "$dataset" up -d --pull never postgres;  wait_pg
  dc "$variant" "$dataset" up -d --pull never keycloak   # kept running across runs; not measured
  wait_http keycloak "http://127.0.0.1:${KEYCLOAK_PORT}/realms/fhirbench" 180
  dc "$variant" "$dataset" up -d --pull never --no-deps hapi
  wait_http hapi "http://127.0.0.1:${HAPI_PORT}/fhir/metadata" 300
  if [[ ",$profiles," == *,opa,* ]]; then   # V3/V4: external decision point (D-GW-10)
    python3 -I "$ROOT/scripts/opa_data.py" "$dataset"
    dc "$variant" "$dataset" up -d --pull never --no-deps opa
    wait_http opa "http://127.0.0.1:${OPA_PORT}/health" 60
  fi
  if [[ ",$profiles," == *,gateway,* ]]; then
    dc "$variant" "$dataset" up -d --pull never --no-deps gateway
    wait_http gateway "http://127.0.0.1:${GATEWAY_PORT}/fhir/metadata" 180
  fi
  echo "== up: $variant / $dataset / policy $POLICY on $HOST_ID"
}

cmd_down() {
  dc v1 "${DATASET:-p100}" --profile gateway --profile opa --profile tools down --remove-orphans   # never -v
}

cmd_status() {
  docker ps --filter label=com.docker.compose.project=fhirbench \
    --format '{{.Names}}\t{{.Status}}' | sort
  for c in $(docker ps --filter label=com.docker.compose.project=fhirbench --format '{{.Names}}'); do
    docker inspect "$c" --format '{{.Name}} cpuset={{.HostConfig.CpusetCpus}} nanocpus={{.HostConfig.NanoCpus}} mem={{.HostConfig.Memory}} swap={{.HostConfig.MemorySwap}} image={{.Config.Image}}'
  done
}

case "${1:-}" in
  volumes) cmd_volumes ;;
  up)      [[ $# -eq 3 || $# -eq 4 ]] || { echo "usage: $0 up <variant> <dataset> [policy]"; exit 2; }; cmd_up "$2" "$3" "${4:-}" ;;
  down)    cmd_down ;;
  status)  cmd_status ;;
  compose) shift; v=$1 d=$2; shift 2; dc "$v" "$d" "$@" ;;
  *) sed -n '2,9p' "$0"; exit 2 ;;
esac
