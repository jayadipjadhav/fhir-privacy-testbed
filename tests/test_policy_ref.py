#!/usr/bin/env python3
"""Hand-written checks of the policy reference implementation (D-POL-4).

Each case is written from docs/scope.md §6.2 (rules R1-R10) and §6.3 (complexity levels) and the decisions D-POL-2,
D-POL-3 and D-KC-11, not from the code, so the reference that checks every variant is itself checked.
Run: python3 -I tests/test_policy_ref.py
"""
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "scripts"))
from policy_ref import (ALLOW, DENY, PolicyData, Request, Token, canonical_rules, decide,  # noqa: E402
                        observable)

A, B, C = (f"urn:fhirbench:org:system-{x}" for x in "abc")
BOTH = ("user/Patient.rs", "user/Observation.rs")
DATA = PolicyData(patient_org={"pa": A, "pb": B, "popt": C}, optout=frozenset({"popt"}))
RULES = canonical_rules(10)

CLIN_A = Token("clinician", "TREAT", A, BOTH)
RES_B = Token("researcher", "HRESCH", B, BOTH)
READ = lambda p: Request("Patient", "read", p)          # noqa: E731
SEARCH = lambda p: Request("Observation", "search", p)  # noqa: E731

# (name, token, request, {complexity: (allow, reason, obligations)}); "*" = same at every level
CASES = [
    # R1-R4 and the data-sharing rule: token attributes, decided at every level
    ("R1 invalid token", Token("clinician", "TREAT", A, BOTH, valid=False), READ("pa"), {"*": (False, "R1", set())}),
    ("R2 receptionist", Token("receptionist", "TREAT", A, ("user/Patient.rs",)), READ("pa"),
     {"*": (False, "R2", set())}),
    ("R3 marketing purpose", Token("clinician", "HMARKT", A, BOTH), READ("pa"), {"*": (False, "R3", set())}),
    ("R4 clinician for research", Token("clinician", "HRESCH", A, BOTH), READ("pa"), {"*": (False, "R4", set())}),
    ("no rule for organisation", Token("clinician", "TREAT", "urn:fhirbench:org:unknown", BOTH), READ("pa"),
     {"*": (False, "RULE", set())}),
    ("padding organisation is a rule but not a real one",
     Token("clinician", "TREAT", "urn:fhirbench:org:pad-0001", BOTH), READ("pa"),
     {"*": (False, "RULE", set())}),   # size 10 has no padding rules
    # SMART scope (D-KC-11)
    ("scope missing Observation", Token("clinician", "TREAT", A, ("user/Patient.rs",)), SEARCH("pa"),
     {"*": (False, "SCOPE", set())}),
    ("scope read-only cannot search", Token("clinician", "TREAT", A, ("user/Observation.r",)), SEARCH("pa"),
     {"*": (False, "SCOPE", set())}),
    ("wildcard scope covers type", Token("clinician", "TREAT", A, ("user/*.rs",)), SEARCH("pa"),
     {"*": (True, "R7", set())}),
    ("other resource type, no scope", CLIN_A, Request("Encounter", "search", "pa"), {"*": (False, "SCOPE", set())}),
    # R5: a scope that allows the type still fails at medium/high
    ("R5 type allowed by scope", Token("clinician", "TREAT", A, BOTH + ("user/Encounter.rs",)),
     Request("Encounter", "search", "pa"),
     {"low": (True, "R7", set()), "medium": (False, "R5", set()), "high": (False, "R5", set())}),
    # R6
    ("R6 search without patient", CLIN_A, SEARCH(None),
     {"low": (True, "R7", set()), "medium": (False, "R6", set()), "high": (False, "R6", set())}),
    # R7 / R8
    ("R7 own patient read", CLIN_A, READ("pa"), {"*": (True, "R7", set())}),
    ("R7 own patient search", CLIN_A, SEARCH("pa"), {"*": (True, "R7", set())}),
    ("R8 other organisation", CLIN_A, READ("pb"),
     {"low": (True, "R7", set()), "medium": (False, "R8", set()), "high": (False, "R8", set())}),
    ("R8 unknown patient", CLIN_A, READ("nobody"),
     {"low": (True, "R7", set()), "medium": (False, "R8", set()), "high": (False, "R8", set())}),
    ("clinician, opted-out patient of own org", Token("clinician", "TREAT", C, BOTH), READ("popt"),
     {"*": (True, "R7", set())}),     # opt-out is from research only
    # R9 / R10: researchers see all patients with redaction (D-POL-2)
    ("R9 researcher other org read", RES_B, READ("pa"), {"*": (True, "R9", {"redact"})}),
    ("R9 researcher search", RES_B, SEARCH("pa"),
     {"low": (True, "R9", {"redact"}), "medium": (True, "R9", {"redact"}),
      "high": (True, "R9", {"redact", "filter-restricted"})}),
    ("researcher, opted-out patient", RES_B, READ("popt"),
     {"low": (True, "R9", {"redact"}), "medium": (True, "R9", {"redact"}), "high": (False, "OPTOUT", set())}),
    ("researcher, opted-out patient search", RES_B, SEARCH("popt"),
     {"low": (True, "R9", {"redact"}), "medium": (True, "R9", {"redact"}), "high": (False, "OPTOUT", set())}),
]


class ReferenceCases(unittest.TestCase):
    def test_cases(self):
        for name, token, req, expected in CASES:
            for cx in ("low", "medium", "high"):
                allow, reason, obligations = expected.get(cx, expected.get("*"))
                with self.subTest(case=name, complexity=cx):
                    d = decide(token, req, RULES, DATA, cx)
                    self.assertEqual((d.allow, d.reason, set(d.obligations)), (allow, reason, obligations))

    def test_size_does_not_change_decisions(self):
        for size in (100, 1000):
            rules = canonical_rules(size)
            for name, token, req, _ in CASES:
                for cx in ("low", "medium", "high"):
                    with self.subTest(case=name, size=size, complexity=cx):
                        self.assertEqual(decide(token, req, rules, DATA, cx), decide(token, req, RULES, DATA, cx))

    def test_canonical_rules(self):
        for size in (10, 100, 1000):
            rules = canonical_rules(size)
            self.assertEqual(len(rules), size)
            self.assertTrue(all(not r.padding for r in rules[-10:]))           # real rules last (§6.4)
            self.assertTrue(all(r.padding for r in rules[:-10]))
            self.assertEqual(len(set(rules)), size)                              # no duplicates
            self.assertEqual({(r.org, r.purpose) for r in rules[-10:]},
                             {(f"urn:fhirbench:org:system-{x}", p) for x in "abcde" for p in ("TREAT", "HRESCH")})

    def test_observable_per_variant(self):
        redact_filter = decide(RES_B, SEARCH("pa"), RULES, DATA, "high")
        denied = decide(CLIN_A, READ("pb"), RULES, DATA, "medium")
        self.assertEqual(observable(denied, "v0"), (ALLOW, frozenset()))      # no enforcement
        self.assertEqual(observable(denied, "v1"), (ALLOW, frozenset()))
        for v in ("v2", "v3", "v4", "v5"):
            self.assertEqual(observable(denied, v), (DENY, frozenset()))
        for v in ("v2", "v3", "v5"):                                           # label filtering, no redaction
            self.assertEqual(observable(redact_filter, v), (ALLOW, frozenset({"filter-restricted"})))
        self.assertEqual(observable(redact_filter, "v4"), (ALLOW, frozenset({"filter-restricted", "redact"})))


if __name__ == "__main__":
    unittest.main(verbosity=1)
