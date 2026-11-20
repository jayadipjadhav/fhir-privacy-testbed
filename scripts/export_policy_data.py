#!/usr/bin/env python3
"""After loading a prepared dataset, export the policy data from HAPI, keyed by server ids (D-POL-1, D-POL-3).

    python3 scripts/export_policy_data.py p100

HAPI assigns the Patient ids at load time, so the enforcers' lookup data can only be built afterwards. Reads
the loaded server directly (V0 path, port 18080) and checks it against data/prepared/<ds>/expected.json:
every patient's managingOrganization, the opted-out set, and the number of restricted Observations. Exit 1
on any mismatch.

Outputs:
  data/policy/<ds>/patient-org.json   {"dataset", "patients": {"<server id>": "<org URI>"}}
  data/policy/<ds>/optout.json        {"dataset", "patient_ids": ["<server id>", ...]}
  results/<host>/prepare/<ds>-policy-export.json   counts, checks and sha256 of both files
Stdlib only.
"""
import argparse
import hashlib
import json
import pathlib
import sys
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from prepare_dataset import (CONFIDENTIALITY, N_BY_DS, ORG_ID_SYSTEM, SYNTHEA_ID,  # noqa: E402
                             SYSTEM_LETTERS, system_uri)
from hostctx import results_dir  # noqa: E402

BASE = "http://127.0.0.1:18080/fhir"


def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/fhir+json"}),
                                timeout=300) as r:
        return json.loads(r.read())


def search_all(query):
    """Yield every resource of a search, following next links (HAPI writes its internal base into them)."""
    url = f"{BASE}/{query}"
    while url:
        b = get(url)
        for e in b.get("entry", []):
            yield e["resource"]
        url = next((l["url"] for l in b.get("link", []) if l["relation"] == "next"), None)
        if url:
            url = BASE + url.split("/fhir", 1)[1]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dataset", choices=N_BY_DS)
    a = ap.parse_args()
    ds = a.dataset
    expected = json.loads((ROOT / "data/prepared" / ds / "expected.json").read_text())["patients"]
    manifest = json.loads((results_dir("prepare") / f"{ds}-prepare.json").read_text())
    problems = []

    # health systems: server id -> URI
    org_by_server_id = {}
    for letter in SYSTEM_LETTERS:
        q = urllib.parse.quote(f"{ORG_ID_SYSTEM}|{system_uri(letter)}", safe="")
        found = list(search_all(f"Organization?identifier={q}&_elements=id"))
        if len(found) != 1:
            problems.append(f"{system_uri(letter)}: {len(found)} Organizations (expected 1)")
        for r in found:
            org_by_server_id[f"Organization/{r['id']}"] = system_uri(letter)

    # patients: server id -> organisation URI, and server id <-> Synthea id
    patient_org, synthea_to_server = {}, {}
    for r in search_all("Patient?_elements=identifier,managingOrganization&_count=500&_sort=_id"):
        sid = next((i["value"] for i in r.get("identifier", []) if i.get("system") == SYNTHEA_ID), None)
        ref = r.get("managingOrganization", {}).get("reference")
        org = org_by_server_id.get(ref)
        if sid is None or org is None:
            problems.append(f"Patient/{r['id']}: synthea id {sid}, managingOrganization {ref}")
            continue
        patient_org[r["id"]] = org
        synthea_to_server[sid] = r["id"]
        if expected.get(sid, {}).get("system") != org:
            problems.append(f"Patient/{r['id']} ({sid}): org {org}, expected {expected.get(sid, {}).get('system')}")
    if len(patient_org) != len(expected):
        problems.append(f"{len(patient_org)} patients with an organisation, expected {len(expected)}")

    # opt-outs
    optout = sorted({r["patient"]["reference"].split("/", 1)[1]
                     for r in search_all("Consent?_elements=patient&_count=500")}, key=lambda x: (len(x), x))
    want = sorted((synthea_to_server.get(s, f"missing:{s}") for s, v in expected.items() if v["opted_out"]),
                  key=lambda x: (len(x), x))
    if optout != want:
        problems.append(f"opt-out set differs: server {len(optout)}, expected {len(want)}")

    # restricted Observations (one count query; HAPI indexes meta.security as _security)
    q = urllib.parse.quote(f"{CONFIDENTIALITY}|R", safe="")
    restricted = get(f"{BASE}/Observation?_security={q}&_summary=count")["total"]
    if restricted != manifest["labels"]["observations_labelled"]:
        problems.append(f"{restricted} restricted Observations, expected {manifest['labels']['observations_labelled']}")

    out_dir = ROOT / "data/policy" / ds
    out_dir.mkdir(parents=True, exist_ok=True)
    files = {"patient-org.json": {"dataset": ds, "patients": patient_org},
             "optout.json": {"dataset": ds, "patient_ids": optout}}
    sha = {}
    for name, obj in files.items():
        raw = json.dumps(obj, sort_keys=True, separators=(",", ":")).encode()
        (out_dir / name).write_bytes(raw)
        sha[name] = hashlib.sha256(raw).hexdigest()
    summary = {
        "dataset": ds, "decisions": ["D-POL-1", "D-POL-3"],
        "prepared_output_set_sha256": manifest["output_set_sha256"],
        "patients": len(patient_org), "optout": len(optout), "restricted_observations": restricted,
        "patients_per_system": {u: sum(v == u for v in patient_org.values()) for u in map(system_uri, SYSTEM_LETTERS)},
        "files_sha256": sha, "problems": problems,
    }
    dest = results_dir("prepare") / f"{ds}-policy-export.json"
    dest.write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if k != "problems"}, indent=2))
    for p in problems[:20]:
        print("  PROBLEM", p)
    print(("FAILED" if problems else "OK") + f" -> {out_dir.relative_to(ROOT)}, {dest.relative_to(ROOT)}")
    sys.exit(1 if problems else 0)


if __name__ == "__main__":
    main()
