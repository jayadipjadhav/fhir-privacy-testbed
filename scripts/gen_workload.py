#!/usr/bin/env python3
"""Seeded request list with expected outcomes: the k6 workload's input and correctness oracle (D-K6-5, D-K6-6).

    python3 -I scripts/gen_workload.py <p100|p1000|p5000> [--seed 42] [--length 100000]

Writes data/workload/<dataset>/seed<seed>.json. k6/workload.js walks the list in order (wrapping around), so every
variant and every Experiment 2 cell receives the same request stream (D-K6-1); only the expected outcome differs.

Request mix (scope.md §1, D-K6-5): 70% clinician/TREAT, 20% researcher/HRESCH, 10% unauthorised split equally
(2% each) into R2 (receptionist), R3 (purpose HMARKT), R4 (clinician with purpose HRESCH), R8 (clinician of another
organisation) and OPTOUT (researcher asking for an opted-out patient). The token follows the patient: a clinician
request uses the clinician of the patient's organisation, an R8 request one of a different organisation; ordinary
researcher requests skip opted-out patients. Patients come from a seeded walk over the exported ids (D-K6-4), so
the whole dataset is covered.

Every entry carries the reference decision (policy_ref.decide) for both workloads at each complexity level, as a
bit mask: 1 allow, 2 redact obligation, 4 filter-restricted obligation (0 = deny). The file also holds
policy_ref.observable for every variant and mask, so k6 never re-implements the policy. Decisions do not depend on
policy size (padding rules never match, D-POL-2), so one list serves every size. Stdlib only; deterministic.
"""
import argparse
import hashlib
import json
import pathlib
import random
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from gen_realm import SMART_SCOPES, USERS  # noqa: E402
from policy_ref import (ALLOW, COMPLEXITIES, REDACT_FIELDS, VARIANTS, Decision, PolicyData, Request,  # noqa: E402
                        Token, canonical_rules, decide, observable)

FORMAT = "fhirbench-workload/1"
MIX = [("clinician", 0.70), ("researcher", 0.20),                      # scope.md §1
       ("R2", 0.02), ("R3", 0.02), ("R4", 0.02), ("R8", 0.02), ("OPTOUT", 0.02)]   # D-K6-5: 10% split equally
DENY_USER = {"R2": "receptionist1", "R3": "clinician-hmarkt", "R4": "clinician-hresch"}   # D-KC-9
WORKLOADS = {"patient-read": ("Patient", "read"), "obs-search": ("Observation", "search")}
RESTRICTED_LABEL = {"system": "http://terminology.hl7.org/CodeSystem/v3-Confidentiality", "code": "R"}   # D-DATA-8


def mask(d):
    return 0 if not d.allow else 1 | (2 if "redact" in d.obligations else 0) | (4 if "filter-restricted" in d.obligations else 0)


def unmask(m):
    obl = frozenset(o for bit, o in ((2, "redact"), (4, "filter-restricted")) if m & bit)
    return Decision(bool(m & 1), "", obl)


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build(dataset, seed, length):
    pdir = ROOT / "data/policy" / dataset
    ids_file, org_file, opt_file = ROOT / "data/ids" / f"{dataset}.json", pdir / "patient-org.json", pdir / "optout.json"
    ids = json.loads(ids_file.read_text())["patient_ids"]
    patient_org = json.loads(org_file.read_text())["patients"]
    optout_ids = sorted(json.loads(opt_file.read_text())["patient_ids"])
    data = PolicyData(patient_org, frozenset(optout_ids))
    rules = canonical_rules(10)
    if not optout_ids:
        sys.exit(f"{dataset}: no opted-out patients, cannot generate OPTOUT requests")
    missing = [p for p in ids if p not in patient_org]
    if missing:
        sys.exit(f"{dataset}: {len(missing)} patient ids without an organisation (rerun export_policy_data.py)")

    users = {u[0]: u for u in USERS}
    user_names = [u[0] for u in USERS]
    clinician_of = {org: name for name, role, pou, org, _ in USERS if role == "clinician" and pou == "TREAT"}
    researchers = sorted(name for name, role, pou, _, _ in USERS if role == "researcher")
    orgs = sorted(clinician_of)

    rnd = random.Random(seed)
    cum, acc = [], 0.0
    for cat, share in MIX:
        acc += share
        cum.append((acc, cat))

    def next_patient(skip_optout):
        while True:
            pid = ids[int(rnd.random() * len(ids))]
            if not (skip_optout and pid in data.optout):
                return pid

    requests, counts = [], {cat: 0 for cat, _ in MIX}
    for _ in range(length):
        u = rnd.random()
        cat = next(c for bound, c in cum if u < bound) if u < cum[-1][0] else cum[-1][1]
        if cat == "clinician":
            pid = next_patient(False)
            user = clinician_of[patient_org[pid]]
        elif cat == "researcher":
            pid = next_patient(True)
            user = researchers[int(rnd.random() * len(researchers))]
        elif cat == "R8":
            pid = next_patient(False)
            others = [o for o in orgs if o != patient_org[pid]]
            user = clinician_of[others[int(rnd.random() * len(others))]]
        elif cat == "OPTOUT":
            pid = optout_ids[int(rnd.random() * len(optout_ids))]
            user = researchers[int(rnd.random() * len(researchers))]
        else:
            pid = next_patient(False)
            user = DENY_USER[cat]
        name, role, pou, org, _ = users[user]
        tok = Token(role, pou, org, tuple(SMART_SCOPES[role]))
        expect = {w: [mask(decide(tok, Request(res, inter, pid), rules, data, cx)) for cx in COMPLEXITIES]
                  for w, (res, inter) in WORKLOADS.items()}
        requests.append([cat, user_names.index(user), pid] + expect["patient-read"] + expect["obs-search"])
        counts[cat] += 1

    # observable[variant][mask] -> mask of what that variant must return (policy_ref.observable)
    obs = {}
    for v in VARIANTS:
        row = []
        for m in range(8):
            out, applied = observable(unmask(m), v)
            row.append(0 if out != ALLOW else mask(Decision(True, "", applied)))
        obs[v] = row
    return {
        "format": FORMAT,
        "about": "Generated by scripts/gen_workload.py from policy_ref (D-POL-4, D-K6-5, D-K6-6). Do not edit.",
        "dataset": dataset, "seed": seed, "length": length,
        "inputs_sha256": {str(p.relative_to(ROOT)): sha256(p) for p in (ids_file, org_file, opt_file)},
        "mix": dict(MIX), "counts": counts,
        "complexities": list(COMPLEXITIES),
        "workloads": {w: {"resource": r, "interaction": i, "columns": [3 + 3 * k + j for j in range(3)]}
                      for k, (w, (r, i)) in enumerate(WORKLOADS.items())},
        "users": user_names,
        "observable": obs,
        "redact_fields": {k: list(v) for k, v in REDACT_FIELDS.items()},
        "restricted_label": RESTRICTED_LABEL,
        "columns": ["category", "user", "patient"] + [f"{w}:{cx}" for w in WORKLOADS for cx in COMPLEXITIES],
        "requests": requests,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dataset", choices=["p100", "p1000", "p5000"])
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--length", type=int, default=100_000, help="entries before k6 wraps around")
    a = ap.parse_args()
    doc = build(a.dataset, a.seed, a.length)
    out = ROOT / "data/workload" / a.dataset / f"seed{a.seed}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(doc, separators=(",", ":")) + "\n")
    shares = {c: round(n / a.length, 4) for c, n in doc["counts"].items()}
    print(f"wrote {out.relative_to(ROOT)}: {a.length} requests {shares} sha256 {sha256(out)[:12]}")


if __name__ == "__main__":
    main()
