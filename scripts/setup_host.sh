#!/usr/bin/env bash
# Prepare this machine to run the testbed, or check that it is ready (D-HOST-2). Safe to re-run.
#   scripts/setup_host.sh            install what is missing (needs internet): Synthea jar, volumes, images, gateway and HAPI builds
#   scripts/setup_host.sh --check    offline preflight: verify everything is present, change nothing; exit 1 if not
# Prerequisite: `echo <profile> > .host` (profiles in compose/hosts/). Steps per host type: docs/HOSTS.md.
# Datasets are NOT built here (long-running): afterwards run scripts/build_dataset.sh p100|p1000|p5000.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/host.sh"   # ROOT, HOST_ID, profile + pinned versions, dc(), sha256_file()
check_only=false; [[ "${1:-}" == "--check" ]] && check_only=true
fail=0
ok()   { echo "  ok    $*"; }
bad()  { echo "  MISS  $*"; fail=1; }

echo "== host profile: $HOST_ID ($HOST_KIND)  mode: $($check_only && echo check || echo setup)"

echo "== tools"
for t in docker git jq python3 curl; do command -v "$t" >/dev/null && ok "$t" || bad "$t not installed"; done
docker compose version >/dev/null 2>&1 && ok "docker compose $(docker compose version --short)" || bad "docker compose v2"
python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' && ok "python3 $(python3 -V | cut -d' ' -f2)" || bad "python3 >= 3.9"
docker info >/dev/null 2>&1 || { echo "Docker is not running" >&2; exit 1; }

echo "== Synthea jar"
jar="$ROOT/data/tools/$SYNTHEA_JAR"
if [[ ! -f "$jar" ]] && ! $check_only; then
  mkdir -p "$ROOT/data/tools"
  curl -fL --retry 3 -o "$jar.part" "$SYNTHEA_URL" && mv "$jar.part" "$jar"
fi
if [[ -f "$jar" ]] && [[ "$(sha256_file "$jar")" == "$SYNTHEA_JAR_SHA256" ]]; then ok "$SYNTHEA_JAR (sha256 verified)"
else bad "$SYNTHEA_JAR missing or checksum mismatch"; fi

echo "== dataset volumes"
$check_only || "$ROOT/scripts/stack.sh" volumes >/dev/null
for d in p100 p1000 p5000; do
  docker volume inspect "fhirbench_pg_$d" >/dev/null 2>&1 && ok "fhirbench_pg_$d" || bad "volume fhirbench_pg_$d"
done

echo "== images (pinned by digest; never pulled during runs)"
for var in POSTGRES_IMAGE HAPI_IMAGE KEYCLOAK_IMAGE K6_IMAGE JRE_IMAGE OPA_IMAGE; do
  img=${!var}
  if ! docker image inspect "$img" >/dev/null 2>&1 && ! $check_only; then docker pull -q "$img" >/dev/null; fi
  docker image inspect "$img" >/dev/null 2>&1 && ok "$var" || bad "$var ($img)"
done
if ! gateway_image_current && ! $check_only; then   # missing, or built from other inputs (D-GW-9)
  mkdir -p "$RESULTS/build"
  dc v1 p100 build gateway > "$RESULTS/build/gateway-build.log" 2>&1 || { echo "gateway build failed: $RESULTS_REL/build/gateway-build.log" >&2; exit 1; }
fi
if gateway_image_current; then
  ok "GATEWAY_IMAGE $GATEWAY_IMAGE (jar $(docker run --rm --entrypoint cat "$GATEWAY_IMAGE" /opt/gateway/fhir-gateway-exec.jar.sha256 | cut -c1-12)…)"
else bad "GATEWAY_IMAGE $GATEWAY_IMAGE (missing or stale: built from source by scripts/setup_host.sh)"; fi
if ! image_current hapi && ! $check_only; then   # HAPI_IMAGE + V5 interceptors (D-V5-2)
  mkdir -p "$RESULTS/build"
  dc v5 p100 build hapi > "$RESULTS/build/hapi-build.log" 2>&1 || { echo "HAPI build failed: $RESULTS_REL/build/hapi-build.log" >&2; exit 1; }
fi
if image_current hapi; then ok "HAPI_BENCH_IMAGE $HAPI_BENCH_IMAGE"
else bad "HAPI_BENCH_IMAGE $HAPI_BENCH_IMAGE (missing or stale: built by scripts/setup_host.sh)"; fi

echo "== Docker resources vs profile (full record: scripts/host_check.sh)"
"$ROOT/scripts/host_check.sh" "setup" | sed 's/^/  /'

echo "== datasets on this host"
for d in p100 p1000 p5000; do
  f="$RESULTS/prepare/$d-policy-export.json"
  if [[ -f "$f" ]] && [[ "$(jq '.problems|length' "$f")" == 0 ]]; then ok "$d loaded and verified ($RESULTS_REL/prepare/)"
  else echo "  todo  $d: scripts/build_dataset.sh $d"; fi
done

if (( fail )); then echo "NOT READY: fix the MISS lines above"; exit 1; fi
echo "READY (tools, jar, volumes, images). Build any 'todo' datasets next."
