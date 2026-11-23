#!/usr/bin/env python3
"""Check that V0 (direct HAPI) and V1 (via gateway) return the same data.

    python3 scripts/compare_variants.py p100 [--n 20] [--seed 42]

Needs the V1 stack running (HAPI's port is exposed, so V0's path = direct HAPI). For n seeded patients it
fetches Patient/{id} and Observation?patient={id}&_count=20 through both paths with the same token, then
normalises only what legitimately differs: base URLs (the gateway rewrites them), Bundle.id,
Bundle.meta.lastUpdated and Bundle.link (these carry per-search ids). Entries are compared by resource id
as a set and then field by field. Exit code 1 on any difference.
"""
import argparse
import json
import pathlib
import random
import sys
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from hostctx import results_dir  # noqa: E402
V0 = "http://127.0.0.1:18080/fhir"
V1 = "http://127.0.0.1:18081/fhir"
BASES = ["http://localhost:8080/fhir", "http://hapi:8080/fhir", "http://127.0.0.1:18080/fhir",
         "http://localhost:18081/fhir", "http://127.0.0.1:18081/fhir", "http://gateway:8080/fhir"]


def get(url, token):
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}",
                                               "Accept": "application/fhir+json"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.status, r.read().decode()


def norm(text):
    for b in BASES:
        text = text.replace(b, "BASE")
    d = json.loads(text)
    if d.get("resourceType") == "Bundle":
        d.pop("id", None)
        d.pop("link", None)
        d.get("meta", {}).pop("lastUpdated", None)
        d["entry"] = {e["resource"]["id"]: e for e in d.get("entry", [])}
    return d


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dataset")
    ap.add_argument("--n", type=int, default=20)
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()
    ids = json.loads((ROOT / "data/ids" / f"{a.dataset}.json").read_text())["patient_ids"]
    token = json.loads((ROOT / "data/tokens/tokens.json").read_text())["users"]["clinician-a"]["access_token"]
    sample = random.Random(a.seed).sample(ids, min(a.n, len(ids)))

    checked, diffs, obs_compared = 0, [], 0
    for pid in sample:
        for path in (f"Patient/{pid}", f"Observation?patient={pid}&_count=20"):
            s0, b0 = get(f"{V0}/{path}", token)
            s1, b1 = get(f"{V1}/{path}", token)
            checked += 1
            if s0 != s1:
                diffs.append((path, f"status {s0} vs {s1}"))
                continue
            n0, n1 = norm(b0), norm(b1)
            if n0.get("resourceType") == "Bundle":
                obs_compared += len(n0["entry"])
                if set(n0["entry"]) != set(n1["entry"]):
                    diffs.append((path, f"entry ids differ: {len(n0['entry'])} vs {len(n1['entry'])}"))
                    continue
            if n0 != n1:
                diffs.append((path, "content differs after normalisation"))
    result = {"dataset": a.dataset, "patients": len(sample), "requests_compared": checked,
              "observations_compared": obs_compared, "differences": len(diffs), "details": diffs[:20]}
    out = results_dir("smoke") / f"{a.dataset}-compare-v0-v1.json"
    out.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "details"}), "->", out.relative_to(ROOT))
    for d in diffs[:10]:
        print("  DIFF", d)
    sys.exit(1 if diffs else 0)


if __name__ == "__main__":
    main()
