#!/usr/bin/env bash
# Generate and prepare (if needed), load, export policy data, and back up one dataset into its own volume.
#   build_dataset.sh <p100|p1000|p5000> [workers]
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
ds=${1:?dataset}; workers=${2:-4}
[[ -d "$ROOT/data/synthea/$ds" ]] || "$ROOT/scripts/generate_synthea.sh" "$ds"
[[ -d "$ROOT/data/prepared/$ds" ]] || python3 -I "$ROOT/scripts/prepare_dataset.py" "$ds"   # D-DATA-7
"$ROOT/scripts/host_check.sh" "load-$ds" || true
"$ROOT/scripts/stack.sh" up v0 "$ds" | grep -E "waiting|== up"
python3 "$ROOT/scripts/load_dataset.py" "$ds" --workers "$workers"
python3 "$ROOT/scripts/export_patient_ids.py" "$ds"
python3 "$ROOT/scripts/export_policy_data.py" "$ds"   # D-POL-1, D-POL-3; fails on any mismatch
mkdir -p "$ROOT/data/backups"
t0=$SECONDS
docker exec fhirbench-postgres-1 pg_dump -U hapi -d hapi -Fc > "$ROOT/data/backups/$ds.dump"
echo "backup data/backups/$ds.dump ($(du -h "$ROOT/data/backups/$ds.dump" | cut -f1)) in $((SECONDS - t0))s"
