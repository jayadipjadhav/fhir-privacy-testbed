"""Host context for the Python scripts (D-HOST-2): same rules as scripts/host.sh.

host_id()       $FHIRBENCH_HOST, else the one-line file <repo>/.host
results_dir()   <repo>/results/<host>/   (created on demand)
reference()     compose/synthea/reference-checksums.json: dataset checksums every host must reproduce
"""
import json
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent


def host_id():
    h = os.environ.get("FHIRBENCH_HOST") or ((ROOT / ".host").read_text().strip() if (ROOT / ".host").exists() else "")
    if not h:
        sys.exit(f"No host set: run 'echo <name> > {ROOT / '.host'}' (profiles in compose/hosts/)")
    if not (ROOT / "compose/hosts" / f"{h}.env").exists():
        sys.exit(f"No host profile compose/hosts/{h}.env")
    return h


def results_dir(*parts):
    d = ROOT / "results" / host_id()
    for p in parts:
        d = d / p
    d.mkdir(parents=True, exist_ok=True)
    return d


def reference():
    return json.loads((ROOT / "compose/synthea/reference-checksums.json").read_text())
