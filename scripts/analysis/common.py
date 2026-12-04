"""Shared paths and table I/O for the analysis scripts (stdlib only)."""
import json
import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent.parent
VARIANTS = ["v0", "v1", "v2", "v3", "v4", "v5"]
ENFORCING = ["v2", "v3", "v4", "v5"]
DATASETS = ["p100", "p1000", "p5000"]
PATIENTS = {"p100": 100, "p1000": 1000, "p5000": 5000}
USERS = [1, 10, 50]
WORKLOADS = ["patient-read", "obs-search"]
SIZES = [10, 100, 1000]
COMPLEXITIES = ["low", "medium", "high"]
LABEL = {"v0": "V0 direct", "v1": "V1 gateway", "v2": "V2 inline", "v3": "V3 OPA", "v4": "V4 OPA+redact",
         "v5": "V5 in-server", "patient-read": "Patient read", "obs-search": "Observation search"}


def campaign_dir(host, campaign="full"):
    return ROOT / "results" / host / "campaigns" / campaign


def analysis_dir(host, campaign="full"):
    d = ROOT / "results" / host / "analysis" if campaign == "full" else ROOT / "results" / host / "analysis" / campaign
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_runs(host, campaign="full"):
    """The tidy table written by load.py (runs.json)."""
    p = analysis_dir(host, campaign) / "runs.json"
    if not p.is_file():
        raise SystemExit(f"{p} missing: run scripts/analysis/load.py {host} first")
    return json.loads(p.read_text())["runs"]


def write_tsv(path, rows, cols=None):
    cols = cols or list(rows[0])

    def fmt(v):
        if v is None:
            return ""
        if isinstance(v, float):
            return f"{v:.6g}"
        return str(v)

    path.write_text("\t".join(cols) + "\n" + "".join("\t".join(fmt(r.get(c)) for c in cols) + "\n" for r in rows))


def ok_runs(runs, **eq):
    return [r for r in runs if r["status"] == "ok" and all(r[k] == v for k, v in eq.items())]
