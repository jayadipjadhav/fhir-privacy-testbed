#!/usr/bin/env bash
# Supervisor demo, one short command per step.
#   scripts/demo.sh start    # before the meeting: start V1 stack on p100 + fresh tokens (~1 min)
#   scripts/demo.sh stack    # step 1: running containers with CPU pinning and memory limits
#   scripts/demo.sh access   # step 2: V0 direct vs V1 gateway (no token -> 401, token -> 200)
#   scripts/demo.sh token    # step 3: what the access token carries (IHE IUA claims)
#   scripts/demo.sh k6       # step 4: live 30-second k6 test through the gateway
#   scripts/demo.sh results  # step 5: smoke results V0 vs V1, data equivalence, load times
#   scripts/demo.sh stop     # after the meeting (dataset volumes are kept)
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/host.sh"   # ROOT, RESULTS_REL (D-HOST-2)
cd "$ROOT"
H=$'\033[1;36m'; N=$'\033[0m'
say() { echo; echo "${H}== $*${N}"; }
token() { jq -r '.users["clinician-a"].access_token' data/tokens/tokens.json; }
PID=1989

case "${1:-}" in
  start)
    docker info >/dev/null 2>&1 || { echo "Docker is not running: open Docker Desktop first, wait for it, then re-run."; exit 1; }
    scripts/stack.sh up v1 p100 | grep -E "waiting|== up"
    python3 scripts/fetch_tokens.py | tail -1
    say "Ready. Tokens are valid for 60 minutes (re-run 'scripts/demo.sh start' if the meeting starts later)." ;;
  stack)
    say "Running containers (each pinned to its own vCPUs, fixed memory, no swap)"
    scripts/stack.sh status ;;
  access)
    say "V0: direct to HAPI FHIR (port 18080), no security"
    curl -s http://127.0.0.1:18080/fhir/Patient/$PID | jq '{resourceType, id, name: .name[0]}'
    say "V1: through FHIR Info Gateway (port 18081), WITHOUT a token"
    curl -s -w "  -> HTTP %{http_code}\n" http://127.0.0.1:18081/fhir/Patient/$PID
    say "V1: through the gateway, with a Keycloak token"
    curl -s -H "Authorization: Bearer $(token)" http://127.0.0.1:18081/fhir/Patient/$PID | jq '{resourceType, id, name: .name[0]}' ;;
  token)
    say "Claims in clinician-a's access token (IHE IUA format; purpose of use = HL7 v3-ActReason)"
    jq '.users["clinician-a"] | {issuer: .claims.iss, roles: .claims.realm_roles, ihe_iua: .iua_extension}' data/tokens/tokens.json
    say "All test users (allowed and to-be-denied cases for later variants)"
    jq -r '.users | to_entries[] | "  \(.key): role=\(.value.claims.realm_roles[0]) purpose=\(.value.claims.purpose_of_use[0])"' data/tokens/tokens.json ;;
  k6)
    stamp="demo-$(date +%Y%m%dT%H%M%S)"; mkdir -p "$RESULTS_REL/smoke/$stamp"
    say "k6: 1 virtual user, 30 s, Observation search by patient, through the gateway (V1)"
    scripts/stack.sh compose v1 p100 run --rm --no-deps k6 run --quiet --no-usage-report \
      -e VARIANT=v1 -e TARGET_BASE=http://gateway:8080/fhir -e DATASET=p100 \
      -e WORKLOAD=obs-search -e OUT_DIR="/results/smoke/$stamp" /k6/smoke.js 2>&1 | grep -E "^v1 " ;;
  results)
    s=$(ls -d "$RESULTS_REL"/smoke/2026*-p100 | tail -1)
    say "Smoke test, 1 user x 30 s per cell ($s)"
    printf "  %-8s %-14s %9s %10s %10s %7s\n" variant workload requests median p95 errors
    for f in "$s"/v0-patient-read "$s"/v1-patient-read "$s"/v0-obs-search "$s"/v1-obs-search; do
      jq -r '"  \(.variant|.[0:8]|ascii_upcase)       \(.workload)\t\(.requests)\t\(.latency_ms.med) ms\t\(.latency_ms["p(95)"]) ms\t\(.failed_rate)"' "$f-summary.json"
    done | column -t -s $'\t'
    say "Do V0 and V1 return the same data?"
    jq -r '"  \(.requests_compared) requests, \(.observations_compared) Observations compared -> \(.differences) differences"' "$RESULTS_REL/smoke/p100-compare-v0-v1.json"
    say "Dataset load times (Synthea, one Postgres volume per dataset)"
    awk -F, 'NR==1{printf "  %-8s %10s %9s %13s %10s\n","dataset","load","patients","observations","db size";next}
      {printf "  %-8s %9.1fs %9s %13s %8.1f GB\n",$2,$5,$8,$9,$11/1e9}' "$RESULTS_REL/load/summary.csv" ;;
  stop)
    scripts/stack.sh down ;;
  *) sed -n '2,9p' "$0"; exit 2 ;;
esac
