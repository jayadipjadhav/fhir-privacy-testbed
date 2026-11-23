#!/usr/bin/env python3
"""Cross-check the generated policies against the reference implementation (D-POL-5).

For each of the 9 policies (compose/policies/<size>-<complexity>/), every case is decided three ways and must agree:
  reference   policy_ref.decide()                     (the executable spec, D-POL-4)
  rules.json  policy_json.evaluate()                  (the algorithm V2 and V5 implement)
  policy.rego OPA itself, data.fhirbench.authz.decision, in the pinned OPA image (needs Docker)

Cases: all 13 realm users plus edge-case tokens (unknown or padding organisation, missing, read-only or wildcard
scopes) x requests (Patient read, Observation search with and without a patient, Observation read, other types)
x patients (own organisation, other organisation, opted out, unknown). R1 (token signature) is outside the policy
files and is tested against the running variants instead.
Run: python3 -I tests/test_policies.py            (SKIP_OPA=1 to skip the OPA part)
"""
import json
import os
import pathlib
import subprocess
import sys
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from gen_realm import SMART_SCOPES, USERS  # noqa: E402
from policy_json import evaluate  # noqa: E402
from policy_ref import COMPLEXITIES, SIZES, PolicyData, Request, Token, canonical_rules, decide  # noqa: E402

A, B, C = (f"urn:fhirbench:org:system-{x}" for x in "abc")
DATA = PolicyData(patient_org={"pa": A, "pb": B, "popt": C}, optout=frozenset({"popt"}))
BOTH = ("user/Patient.rs", "user/Observation.rs")


def tokens():
    out = [Token(role, pou, org, tuple(SMART_SCOPES[role])) for _, role, pou, org, _ in USERS]
    out += [Token("clinician", "TREAT", "urn:fhirbench:org:unknown", BOTH),
            Token("clinician", "TREAT", "urn:fhirbench:org:pad-0002", BOTH),      # a TREAT padding rule (size >= 100)
            Token("researcher", "HRESCH", "urn:fhirbench:org:pad-0001", BOTH),    # an HRESCH padding rule
            Token("clinician", "TREAT", A, ()),
            Token("clinician", "TREAT", A, ("user/Patient.rs",)),
            Token("clinician", "TREAT", A, ("user/Observation.r", "user/Patient.r")),
            Token("researcher", "HRESCH", C, ("user/*.rs",)),
            Token("clinician", "TREAT", A, BOTH + ("user/Encounter.rs",)),
            Token("clinician", "TREAT", A, ("patient/Observation.rs", "patient/Patient.rs"))]
    return out


def requests():
    out = []
    for p in ("pa", "pb", "popt", "nobody"):
        out += [Request("Patient", "read", p), Request("Observation", "search", p),
                Request("Observation", "read", p), Request("Encounter", "search", p)]
    return out + [Request("Observation", "search", None), Request("Patient", "search", None)]


CASES = [(t, r) for t in tokens() for r in requests()]


def as_input(t, r):
    return {"token": {"role": t.role, "purpose": t.purpose, "org": t.org, "scopes": list(t.scopes)},
            "request": {"resource": r.resource, "interaction": r.interaction, "patient": r.patient}}


def ref(t, r, size, cx):
    d = decide(t, r, canonical_rules(size), DATA, cx)
    return d.allow, (d.obligations if d.allow else frozenset())


def opa_decisions(policy_dir):
    """Evaluate every case in one OPA run: data.fhirbench.authz.decision `with input as` each case."""
    image = next(line.split("=", 1)[1] for line in (ROOT / "compose/.env").read_text().splitlines()
                 if line.startswith("OPA_IMAGE="))
    data = {"fhirbench": {"patient_org": DATA.patient_org, "optout": {p: True for p in DATA.optout}},
            "tests": {"cases": [as_input(t, r) for t, r in CASES]}}
    with tempfile.TemporaryDirectory() as tmp:
        pathlib.Path(tmp, "data.json").write_text(json.dumps(data))
        q = "[d | some x in data.tests.cases; d := data.fhirbench.authz.decision with input as x]"
        out = subprocess.run(["docker", "run", "--rm", "-v", f"{policy_dir}:/p:ro", "-v", f"{tmp}:/d:ro", image,
                              "eval", "--format", "json", "-d", "/p/policy.rego", "-d", "/d/data.json", q],
                             capture_output=True, text=True, check=True)
    value = json.loads(out.stdout)["result"][0]["expressions"][0]["value"]
    return [(v["allow"], frozenset(v["obligations"]) if v["allow"] else frozenset()) for v in value]


class GeneratedPolicies(unittest.TestCase):
    def test_json_matches_reference(self):
        for size in SIZES:
            for cx in COMPLEXITIES:
                policy = json.loads((ROOT / f"compose/policies/{size}-{cx}/rules.json").read_text())
                data = {"patient_org": DATA.patient_org, "optout": DATA.optout}
                for t, r in CASES:
                    inp = as_input(t, r)
                    with self.subTest(size=size, cx=cx, token=t, request=r):
                        self.assertEqual(evaluate(policy, inp["token"], inp["request"], data), ref(t, r, size, cx))

    @unittest.skipIf(os.environ.get("SKIP_OPA") == "1", "SKIP_OPA=1")
    def test_rego_matches_reference(self):
        for size in SIZES:
            for cx in COMPLEXITIES:
                got = opa_decisions(ROOT / f"compose/policies/{size}-{cx}")
                self.assertEqual(len(got), len(CASES))
                for (t, r), g in zip(CASES, got):
                    with self.subTest(size=size, cx=cx, token=t, request=r):
                        self.assertEqual(g, ref(t, r, size, cx))

    def test_cases_cover_every_outcome(self):
        seen = {(cx, ref(t, r, 10, cx)[0], tuple(sorted(ref(t, r, 10, cx)[1]))) for t, r in CASES for cx in COMPLEXITIES}
        for cx in COMPLEXITIES:
            self.assertIn((cx, False, ()), seen)
            self.assertIn((cx, True, ()), seen)
            self.assertIn((cx, True, ("redact",)), seen)
        self.assertIn(("high", True, ("filter-restricted", "redact")), seen)

    def test_generated_files_are_current(self):
        """compose/policies must equal a fresh generation (manifest checksums)."""
        out = subprocess.run([sys.executable, "-I", "-c",
                              "import sys,pathlib; sys.path.insert(0,'scripts'); import gen_policies as g; "
                              "import json; print(json.dumps({f'{s}-{c}': [g.rules_json(s,c), g.policy_rego(s,c)] "
                              "for s in g.SIZES for c in g.COMPLEXITIES}))"],
                             cwd=ROOT, capture_output=True, text=True, check=True)
        fresh = json.loads(out.stdout)
        for key, (rj, rego) in fresh.items():
            with self.subTest(policy=key):
                self.assertEqual(json.loads((ROOT / f"compose/policies/{key}/rules.json").read_text()), rj)
                self.assertEqual((ROOT / f"compose/policies/{key}/policy.rego").read_text(), rego)

    def test_exported_java_cases_are_current(self):
        """compose/gateway/fhirbench/policy-cases.json (checked in the gateway build) must match these cases."""
        sys.path.insert(0, str(ROOT / "tests"))
        import export_policy_cases
        on_disk = json.loads(export_policy_cases.OUT.read_text())
        self.assertEqual(on_disk, json.loads(json.dumps(export_policy_cases.build())))


if __name__ == "__main__":
    print(f"{len(CASES)} cases x {len(SIZES) * len(COMPLEXITIES)} policies")
    unittest.main(verbosity=1)
