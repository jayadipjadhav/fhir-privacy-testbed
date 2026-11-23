#!/usr/bin/env bash
# Generate one Synthea dataset deterministically.
#   generate_synthea.sh <p100|p1000|p5000> [output_subdir]
# Output: data/synthea/<subdir>/fhir/*.json  (subdir defaults to the dataset name)
# Writes results/<host>/load/<subdir>-generate.json (timing, counts, checksum of the output set) and FAILS if the
# checksum differs from compose/synthea/reference-checksums.json: every host must produce identical data (D-HOST-5).
# Seeds, reference date and end date are fixed (D-DATA-1); -o false makes the Patient count exactly N (D-DATA-3).
# Without -e, Synthea simulates up to the wall-clock time of the run, so output would depend on the day it is generated.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/host.sh"   # ROOT, HOST_ID, RESULTS, dc() (D-HOST-2)

ds=${1:?usage: $0 <p100|p1000|p5000> [subdir]}
sub=${2:-$ds}
case $ds in p100) N=100;; p1000) N=1000;; p5000) N=5000;; *) echo "bad dataset $ds" >&2; exit 2;; esac
SEED=42; CSEED=42; REFDATE=20260101; ENDDATE=20260101

[[ "$(sha256_file "$ROOT/data/tools/$SYNTHEA_JAR")" == "$SYNTHEA_JAR_SHA256" ]] \
  || { echo "Synthea jar checksum mismatch (run scripts/setup_host.sh)" >&2; exit 1; }

out="$ROOT/data/synthea/$sub"
if [[ -e "$out" ]]; then echo "refusing to overwrite existing $out" >&2; exit 1; fi
mkdir -p "$RESULTS/load"

echo "== Synthea v4.0.0: N=$N seed=$SEED clinicianSeed=$CSEED refdate=$REFDATE enddate=$ENDDATE -> data/synthea/$sub"
t0=$(python3 -c 'import time;print(time.time())')
dc v0 p100 run --rm --no-deps synthea \
  -c /config/fhirbench.properties -s $SEED -cs $CSEED -r $REFDATE -e $ENDDATE -p $N -o false \
  --exporter.baseDirectory="/data/synthea/$sub/" \
  > "$RESULTS/load/$sub-generate.log" 2>&1 \
  || { echo "Synthea failed; see $RESULTS_REL/load/$sub-generate.log" >&2; tail -20 "$RESULTS/load/$sub-generate.log"; exit 1; }
t1=$(python3 -c 'import time;print(time.time())')

python3 -I "$ROOT/scripts/bundle_stats.py" "$out/fhir" --seconds "$(python3 -c "print($t1-$t0)")" \
  --meta "dataset=$ds" "subdir=$sub" "N=$N" "seed=$SEED" "clinician_seed=$CSEED" "reference_date=$REFDATE" "end_date=$ENDDATE" \
  "synthea=v4.0.0" "jar_sha256=$SYNTHEA_JAR_SHA256" \
  > "$RESULTS/load/$sub-generate.json"
jq '{generate_seconds, files, patient_bundles, resources_total, set_sha256, top_types: (.resource_types|to_entries|sort_by(-.value)|.[0:12]|from_entries)}' \
  "$RESULTS/load/$sub-generate.json"

got=$(jq -r .set_sha256 "$RESULTS/load/$sub-generate.json")
want=$(jq -r --arg d "$ds" '.[$d].generated_set_sha256' "$ROOT/compose/synthea/reference-checksums.json")
if [[ "$got" != "$want" ]]; then
  echo "FAIL: $ds set_sha256 $got differs from the reference $want; this host does not reproduce the dataset" >&2
  exit 1
fi
echo "OK: $ds matches the reference checksum (identical to every other host)"
