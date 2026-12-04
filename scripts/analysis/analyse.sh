#!/usr/bin/env bash
# Full analysis of one host's campaign (D-ANA-1..8): tidy table, statistics, hypotheses, figures.
#   scripts/analysis/analyse.sh <host> [campaign]        e.g. scripts/analysis/analyse.sh mini
# Output: results/<host>/analysis/. Then, with two hosts analysed:
#   python3 -I scripts/analysis/crosshost.py mini macbook
set -euo pipefail
host=${1:?usage: analyse.sh <host> [campaign]}
campaign=${2:-full}
d=$(cd "$(dirname "$0")" && pwd)
python3 -I "$d/../../tests/test_fbstats.py" 2>&1 | tail -1
python3 -I "$d/load.py" "$host" --campaign "$campaign"
python3 -I "$d/stats.py" "$host" --campaign "$campaign"
python3 -I "$d/hypotheses.py" "$host" --campaign "$campaign"
python3 -I "$d/figures.py" "$host" --campaign "$campaign"
# Optional cross-check against R's ARTool (D-ANA-3); skipped where R is not installed.
if command -v Rscript >/dev/null; then
  R_LIBS_USER=${R_LIBS_USER:-$HOME/Library/R/library} python3 -I "$d/artool_check.py" "$host" --campaign "$campaign"
fi
