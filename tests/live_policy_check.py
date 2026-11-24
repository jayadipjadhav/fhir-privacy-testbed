#!/usr/bin/env python3
"""Shared allow/deny/filter/redact suite against a RUNNING variant (scope.md §5, H6; D-POL-6).

    scripts/stack.sh up v2 p100 10-medium && python3 scripts/fetch_tokens.py
    python3 -I tests/live_policy_check.py v2 p100 10-medium

Sends real requests with real tokens through the variant and compares every response with what the reference says
that variant must return (policy_ref.decide + observable):
  deny              403, and no FHIR data in the body
  allow             200, same entries as direct HAPI (V0 path)
  filter-restricted 200, exactly the HAPI entries without a restricted label (D-DATA-8)
  redact (V4)       200, exactly the HAPI resources with the R10 fields removed and, where something was removed,
                    the REDACTED coding appended to meta.security (D-POL-7); nothing else may change
plus R1: a missing token and a token with a broken signature must be rejected (401) by enforcing variants.

Requests: every realm user x {Patient read, Observation search} x patients chosen from the dataset's policy data
(one per health system, an opted-out patient, a patient whose first Observation page holds restricted labels).
Writes results/<host>/policy-check/<variant>-<dataset>-<policy>.json and exits 1 on any mismatch. Stdlib only.
"""
import copy
import json
import pathlib
import subprocess
import sys
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from gen_realm import SMART_SCOPES, USERS  # noqa: E402
from hostctx import results_dir  # noqa: E402
from policy_ref import (DENY, REDACT_FIELDS, REDACTED_LABEL, PolicyData, Request, Token,  # noqa: E402
                        canonical_rules, decide, observable)

ENV = dict(l.split("=", 1) for l in (ROOT / "compose/.env").read_text().splitlines() if "=" in l and not l.startswith("#"))
HAPI = f"http://127.0.0.1:{ENV['HAPI_PORT'].split()[0]}/fhir"
GATEWAY = f"http://127.0.0.1:{ENV['GATEWAY_PORT'].split()[0]}/fhir"
CONF = "http://terminology.hl7.org/CodeSystem/v3-Confidentiality"
SEARCH = "Observation?patient={}&_count=20"     # the measured workload's search (D-K6-3)


def get(base, path, token=None):
    req = urllib.request.Request(f"{base}/{path}", headers={"Accept": "application/fhir+json",
                                                           **({"Authorization": f"Bearer {token}"} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def restricted(res):
    return any(c.get("system") == CONF and c.get("code") == "R" for c in res.get("meta", {}).get("security", []))


def redacted(res):
    """What V4 must return for a resource under the redact obligation (R10, D-POL-7)."""
    out = copy.deepcopy(res)
    removed = [f for f in REDACT_FIELDS.get(out.get("resourceType"), ()) if out.pop(f, None) is not None]
    if removed:
        out.setdefault("meta", {}).setdefault("security", []).append(dict(REDACTED_LABEL))
    return out


def entries(body):
    doc = json.loads(body)
    return [e["resource"] for e in doc.get("entry", [])] if doc.get("resourceType") == "Bundle" else [doc]


def pick_patients(patient_org, optout):
    """One patient per system, an opted-out one, and one whose first search page has restricted Observations."""
    chosen, by_sys = {}, {}
    for pid, org in sorted(patient_org.items(), key=lambda kv: int(kv[0]) if kv[0].isdigit() else kv[0]):
        if pid not in optout:
            by_sys.setdefault(org, pid)
    chosen.update({f"own:{org.rsplit('-', 1)[1]}": pid for org, pid in sorted(by_sys.items())})
    chosen["optout"] = sorted(optout)[0]
    for pid in sorted(patient_org):
        if pid in optout:
            continue
        st, body = get(HAPI, SEARCH.format(pid))
        if st == 200 and any(restricted(r) for r in entries(body)):
            chosen["labelled"] = pid
            break
    return chosen


def running_config():
    """(ACCESS_CHECKER, policy) of the running stack, or None if no gateway runs. The policy is the gateway's
    FHIRBENCH_POLICY_DIR for V2, and the policy directory mounted into OPA for V3/V4 (OPA decides there)."""
    out = subprocess.run(["docker", "inspect", "fhirbench-gateway-1", "--format",
                          "{{range .Config.Env}}{{println .}}{{end}}"], capture_output=True, text=True)
    if out.returncode != 0:
        return None
    env = dict(l.split("=", 1) for l in out.stdout.splitlines() if "=" in l)
    checker, policy = env.get("ACCESS_CHECKER"), env.get("FHIRBENCH_POLICY_DIR")
    if checker == "fhirbench-opa":
        out = subprocess.run(["docker", "inspect", "fhirbench-opa-1", "--format",
                              '{{range .Mounts}}{{if eq .Destination "/policy"}}{{.Source}}{{end}}{{end}}'],
                             capture_output=True, text=True)
        src = out.stdout.strip()
        policy = f"/policies/{src.rsplit('/', 1)[1]}" if out.returncode == 0 and src else None
    return checker, policy, env.get("FHIRBENCH_APPLY_REDACTION")


def check_stack(variant, policy):
    """Refuse to test a variant other than the one running (a stale stack would give misleading results)."""
    variant_env = dict(l.split("=", 1) for l in (ROOT / f"compose/variants/{variant}.env").read_text().splitlines()
                       if "=" in l and not l.startswith("#"))
    want = variant_env.get("GATEWAY_ACCESS_CHECKER", "").split()[0] if variant_env.get("GATEWAY_ACCESS_CHECKER") else None
    got = running_config()
    if want is None:
        return                      # V0/V5: no gateway checker to compare
    redaction = variant_env.get("GATEWAY_APPLY_REDACTION", "false").split()[0]
    if (got is None or got[0] != want or (want != "permissive" and got[1] != f"/policies/{policy}")
            or got[2] != redaction):
        sys.exit(f"running gateway {got} is not {variant} with policy {policy}: run scripts/stack.sh up first")


def main():
    variant, dataset, policy = sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "10-medium"
    check_stack(variant, policy)
    size, cx = policy.split("-")
    base = HAPI if variant in ("v0", "v5") else GATEWAY
    pdir = ROOT / "data/policy" / dataset
    patient_org = json.loads((pdir / "patient-org.json").read_text())["patients"]
    optout = frozenset(json.loads((pdir / "optout.json").read_text())["patient_ids"])
    data, rules = PolicyData(patient_org, optout), canonical_rules(int(size))
    tokens = json.loads((ROOT / "data/tokens/tokens.json").read_text())["users"]
    patients = pick_patients(patient_org, optout)
    if "labelled" not in patients:
        sys.exit("no patient with restricted Observations on the first page: cannot test filtering")

    results, failures = [], []
    for username, role, pou, org, _ in USERS:
        tok = Token(role, pou, org, tuple(SMART_SCOPES[role]))
        for label, pid in patients.items():
            for req, path in ((Request("Patient", "read", pid), f"Patient/{pid}"),
                              (Request("Observation", "search", pid), SEARCH.format(pid))):
                want, applied = observable(decide(tok, req, rules, data, cx), variant)
                st, body = get(base, path, tokens[username]["access_token"])
                problem = None
                if want == DENY:
                    if st != 403:
                        problem = f"expected 403, got {st}"
                    elif b'"resourceType":"Patient"' in body or b'"resourceType":"Observation"' in body:
                        problem = "403 body contains FHIR data"
                else:
                    _, raw = get(HAPI, path)
                    direct = entries(raw)
                    got = entries(body) if st == 200 else None
                    expect = [r for r in direct if not ("filter-restricted" in applied and restricted(r))]
                    if st != 200:
                        problem = f"expected 200, got {st}"
                    elif [r.get("id") for r in got] != [r.get("id") for r in expect]:
                        problem = f"entries {[r.get('id') for r in got]} != expected {[r.get('id') for r in expect]}"
                    elif "redact" in applied:
                        left = [(r["resourceType"], f) for r in got for f in REDACT_FIELDS.get(r["resourceType"], ())
                                if f in r]
                        if left:
                            problem = f"redaction missed {left[:5]}"      # exposure (H6)
                        elif got != [redacted(r) for r in expect]:
                            problem = "redacted content differs from HAPI minus R10 fields plus REDACTED tag"
                    elif got != expect:
                        problem = "content differs from direct HAPI"
                row = {"user": username, "patient": label, "request": path, "expected": want,
                       "obligations": sorted(applied), "status": st, "ok": problem is None}
                if "redact" in applied and st == 200 and problem is None:
                    row["redacted_resources"] = sum(1 for r in got if any(
                        c.get("code") == REDACTED_LABEL["code"] for c in r.get("meta", {}).get("security", [])))
                if problem:
                    row["problem"] = problem
                    failures.append(row)
                results.append(row)

    if variant not in ("v0", "v1"):          # R1: token verification by the enforcing variant
        good = tokens["clinician-a"]["access_token"]
        broken = good[:-4] + ("AAAA" if not good.endswith("AAAA") else "BBBB")
        pa = patients["own:a"]
        for label, tkn in (("R1 no token", None), ("R1 broken signature", broken)):
            st, _ = get(base, f"Patient/{pa}", tkn)
            row = {"user": label, "patient": "own:a", "request": f"Patient/{pa}", "expected": "401", "status": st,
                   "ok": st == 401}
            if st != 401:
                row["problem"] = f"expected 401, got {st}"
                failures.append(row)
            results.append(row)

    summary = {"variant": variant, "dataset": dataset, "policy": policy, "patients": patients,
               "requests": len(results), "failures": len(failures),
               "by_expected": {k: sum(1 for r in results if r["expected"] == k) for k in sorted({r["expected"] for r in results})},
               "filtered_requests": sum(1 for r in results if "filter-restricted" in r.get("obligations", [])),
               "redacted_requests": sum(1 for r in results if "redact" in r.get("obligations", [])),
               "redacted_resources": sum(r.get("redacted_resources", 0) for r in results),
               "results": results}
    out = results_dir("policy-check") / f"{variant}-{dataset}-{policy}.json"
    out.write_text(json.dumps(summary, indent=1) + "\n")
    print(f"{variant} {dataset} {policy}: {len(results)} requests, {len(failures)} failures "
          f"{summary['by_expected']} filtered={summary['filtered_requests']} redacted={summary['redacted_requests']}"
          f" ({summary['redacted_resources']} resources tagged) -> {out.relative_to(ROOT)}")
    for f in failures[:15]:
        print("  FAIL", f)
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
