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
  DATASET="$dataset" HOST_ID="$HOST_ID" REALM_SHA="$(sha256_file "$ROOT/compose/keycloak/realm-fhirbench.json")" docker compose \
    --env-file "$ROOT/compose/.env" --env-file "$HOST_ENV" --env-file "$ROOT/compose/variants/${variant}.env" \
    -f "$ROOT/compose/compose.yaml" "$@"
}

sha256_file() {  # sha256_file <path> -> hex digest (macOS: shasum; Linux: sha256sum)
  if command -v sha256sum >/dev/null; then sha256sum "$1" | cut -d' ' -f1; else shasum -a 256 "$1" | cut -d' ' -f1; fi
}
