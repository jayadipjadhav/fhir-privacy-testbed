#!/usr/bin/env bash
# Generate one Synthea dataset deterministically.
#   generate_synthea.sh <p100|p1000|p5000> [output_subdir]
# Output: data/synthea/<subdir>/fhir/*.json  (subdir defaults to the dataset name)
# Writes results/load/<subdir>-generate.json (timing, counts, checksum of the output set).
# Seeds and reference date are fixed (D-DATA-1); -o false makes the Patient count exactly N (D-DATA-3).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
set -a; source "$ROOT/compose/.env"; set +a

ds=${1:?usage: $0 <p100|p1000|p5000> [subdir]}
sub=${2:-$ds}
case $ds in p100) N=100;; p1000) N=1000;; p5000) N=5000;; *) echo "bad dataset $ds" >&2; exit 2;; esac
SEED=42; CSEED=42; REFDATE=20260101

echo "$SYNTHEA_JAR_SHA256  $ROOT/data/tools/$SYNTHEA_JAR" | shasum -a 256 -c - >/dev/null \
  || { echo "Synthea jar checksum mismatch" >&2; exit 1; }

out="$ROOT/data/synthea/$sub"
if [[ -e "$out" ]]; then echo "refusing to overwrite existing $out" >&2; exit 1; fi
mkdir -p "$ROOT/results/load"

echo "== Synthea v4.0.0: N=$N seed=$SEED clinicianSeed=$CSEED refdate=$REFDATE -> data/synthea/$sub"
t0=$(python3 -c 'import time;print(time.time())')
DATASET=p100 docker compose --env-file "$ROOT/compose/.env" --env-file "$ROOT/compose/variants/v0.env" \
  -f "$ROOT/compose/compose.yaml" run --rm --no-deps synthea \
  -c /config/fhirbench.properties -s $SEED -cs $CSEED -r $REFDATE -p $N -o false \
  --exporter.baseDirectory="/data/synthea/$sub/" \
  > "$ROOT/results/load/$sub-generate.log" 2>&1 \
  || { echo "Synthea failed; see results/load/$sub-generate.log" >&2; tail -20 "$ROOT/results/load/$sub-generate.log"; exit 1; }
t1=$(python3 -c 'import time;print(time.time())')

python3 -I "$ROOT/scripts/bundle_stats.py" "$out/fhir" --seconds "$(python3 -c "print($t1-$t0)")" \
  --meta "dataset=$ds" "subdir=$sub" "N=$N" "seed=$SEED" "clinician_seed=$CSEED" "reference_date=$REFDATE" \
  "synthea=v4.0.0" "jar_sha256=$SYNTHEA_JAR_SHA256" \
  > "$ROOT/results/load/$sub-generate.json"
jq '{generate_seconds, files, patient_bundles, resources_total, set_sha256, top_types: (.resource_types|to_entries|sort_by(-.value)|.[0:12]|from_entries)}' \
  "$ROOT/results/load/$sub-generate.json"
