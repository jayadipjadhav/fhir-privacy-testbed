#!/usr/bin/env bash
# Generate (if needed), load, back up and index one dataset into its own volume.
#   build_dataset.sh <p100|p1000|p5000> [workers]
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ds=${1:?dataset}; workers=${2:-4}
[[ -d "$ROOT/data/synthea/$ds" ]] || "$ROOT/scripts/generate_synthea.sh" "$ds"
"$ROOT/scripts/host_check.sh" "load-$ds" || true
"$ROOT/scripts/stack.sh" up v0 "$ds" | grep -E "waiting|== up"
python3 "$ROOT/scripts/load_dataset.py" "$ds" --workers "$workers"
python3 "$ROOT/scripts/export_patient_ids.py" "$ds"
mkdir -p "$ROOT/data/backups"
t0=$SECONDS
docker exec fhirbench-postgres-1 pg_dump -U hapi -d hapi -Fc > "$ROOT/data/backups/$ds.dump"
echo "backup data/backups/$ds.dump ($(du -h "$ROOT/data/backups/$ds.dump" | cut -f1)) in $((SECONDS - t0))s"
