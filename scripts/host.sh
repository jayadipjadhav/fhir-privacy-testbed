# Host context, sourced by every shell script (D-HOST-2). Not executable on its own.
#
# Which machine is this? $FHIRBENCH_HOST if set, otherwise the one-line file $ROOT/.host (untracked; written
# once per machine, e.g. `echo macbook > .host`). The name selects compose/hosts/<name>.env (CPU pinning,
# memory, heaps, Postgres sizing) and the results folder results/<name>/, so hosts never overwrite each other.
#
# After sourcing: ROOT, HOST_ID, HOST_ENV, RESULTS (absolute), RESULTS_REL, and every variable from
# compose/.env and the host profile exported; function dc <variant> <dataset> <compose args...>.

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# Commands run over SSH get a minimal PATH (macOS sshd: /usr/bin:/bin:/usr/sbin:/sbin, without Docker in
# /usr/local/bin). Append the standard locations so scripts behave the same in a terminal, over SSH, and on Linux.
export PATH="$PATH:/usr/local/bin:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin"
HOST_ID="${FHIRBENCH_HOST:-$(cat "$ROOT/.host" 2>/dev/null || true)}"
HOST_ID="${HOST_ID//[[:space:]]/}"
if [[ -z "$HOST_ID" ]]; then
  echo "No host set: run 'echo <name> > $ROOT/.host' with a profile from compose/hosts/ ($(ls "$ROOT/compose/hosts" | sed 's/\.env$//' | tr '\n' ' '))" >&2
  exit 2
fi
HOST_ENV="$ROOT/compose/hosts/$HOST_ID.env"
[[ -f "$HOST_ENV" ]] || { echo "No host profile $HOST_ENV" >&2; exit 2; }
set -a; source "$ROOT/compose/.env"; source "$HOST_ENV"; set +a
[[ "$HOST_ID" == "${HOST_PROFILE_ID:-}" ]] || { echo "$HOST_ENV declares HOST_PROFILE_ID=${HOST_PROFILE_ID:-}, expected $HOST_ID" >&2; exit 2; }
RESULTS_REL="results/$HOST_ID"
RESULTS="$ROOT/$RESULTS_REL"
export ROOT HOST_ID HOST_ENV RESULTS RESULTS_REL

dc() {  # dc <variant> <dataset> <compose args...>
  local variant=$1 dataset=$2; shift 2
  # REALM_SHA labels the Keycloak container, so compose recreates it (and it re-imports the realm) whenever the
  # realm file changes; otherwise a restarted container keeps its old realm (D-KC-10).
  # GATEWAY_INPUTS_SHA / HAPI_INPUTS_SHA label the built images (D-GW-9, D-V5-2), see image_current.
  DATASET="$dataset" HOST_ID="$HOST_ID" REALM_SHA="$(sha256_file "$ROOT/compose/keycloak/realm-fhirbench.json")" \
    GATEWAY_INPUTS_SHA="$(image_inputs_sha gateway)" HAPI_INPUTS_SHA="$(image_inputs_sha hapi)" docker compose \
    --env-file "$ROOT/compose/.env" --env-file "$HOST_ENV" --env-file "$ROOT/compose/variants/${variant}.env" \
    -f "$ROOT/compose/compose.yaml" "$@"
}

sha256_file() {  # sha256_file <path> -> hex digest (macOS: shasum; Linux: sha256sum)
  if command -v sha256sum >/dev/null; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi
}

image_inputs_sha() {  # image_inputs_sha gateway|hapi: one digest over everything that image is built from (D-GW-9)
  # gateway: Dockerfile, upstream patches, our checker sources and cases, the policies the build checks, the pinned
  # upstream commit and base images. hapi (D-V5-2): Dockerfile and V5 sources, the cases and policies its build
  # checks, the pinned base images. A change to any of them without a new image tag would otherwise leave a stale
  # image in use, because a present tag is never rebuilt.
  local f pins paths
  case "$1" in
    gateway) pins=("$GATEWAY_COMMIT" "$MAVEN_IMAGE" "$JRE_IMAGE"); paths=(gateway policies) ;;
    hapi)    pins=("$HAPI_IMAGE" "$MAVEN_IMAGE"); paths=(hapi/Dockerfile hapi/fhirbench gateway/fhirbench/policy-cases.json policies) ;;
    *) echo "image_inputs_sha: unknown image $1" >&2; return 2 ;;
  esac
  {
    printf '%s\n' "${pins[@]}"
    (cd "$ROOT/compose" && find "${paths[@]}" -type f ! -name '.DS_Store' | LC_ALL=C sort) | while read -r f; do
      printf '%s %s\n' "$f" "$(sha256_file "$ROOT/compose/$f")"
    done
  } | if command -v sha256sum >/dev/null; then sha256sum | cut -d' ' -f1; else shasum -a 256 | cut -d' ' -f1; fi
}

image_current() {  # image_current gateway|hapi: true if the built image exists and was built from the current inputs
  local img label
  case "$1" in gateway) img=$GATEWAY_IMAGE ;; hapi) img=$HAPI_BENCH_IMAGE ;; esac
  label=$(docker image inspect "$img" --format '{{ index .Config.Labels "fhirbench.inputs_sha256" }}' 2>/dev/null) || return 1
  [[ "$label" == "$(image_inputs_sha "$1")" ]]
}

gateway_image_current() { image_current gateway; }
