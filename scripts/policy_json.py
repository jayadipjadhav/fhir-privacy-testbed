#!/usr/bin/env python3
"""Evaluate a generated rules.json the way V2 (inline Java checker) and V5 (HAPI interceptor) must (D-POL-5).

This is the algorithm the Java implementations follow, written once in Python so the generated JSON can be checked
against the reference (policy_ref.decide) without any Java. Not in the measured path. Stdlib only.

    evaluate(policy, token, request, data) -> (allow, obligations)
"""

LETTER = {"read": "r", "search": "s"}


def _scope(token, req, params):
    letter = LETTER.get(req["interaction"])
    for s in token["scopes"]:
        ctx, _, rest = s.partition("/")
        rtype, _, perms = rest.partition(".")
        if ctx == "user" and rtype in (req["resource"], "*") and letter and letter in perms:
            return True
    return False


CONDITIONS = {
    "smart_scope": _scope,
    "resource_type_allowed": lambda t, r, p, d: r["resource"] in p["allowed_types"],
    "search_has_patient": lambda t, r, p, d: not (r["resource"] == "Observation" and r["interaction"] == "search")
    or bool(r.get("patient")),
    "patient_in_token_org": lambda t, r, p, d: d["patient_org"].get(r.get("patient")) == t["org"],
    "patient_not_opted_out": lambda t, r, p, d: r.get("patient") not in d["optout"],
}


def evaluate(policy, token, request, data):
    """First rule whose org/purpose/role equal the token's; all its conditions must hold. No match -> deny."""
    params = policy["params"]
    for rule in policy["rules"]:
        if (rule["org"], rule["purpose"], rule["role"]) != (token["org"], token["purpose"], token["role"]):
            continue
        for c in rule["conditions"]:
            fn = CONDITIONS[c]
            ok = fn(token, request, params) if c == "smart_scope" else fn(token, request, params, data)
            if not ok:
                return False, frozenset()
        obl = {o for o in rule["obligations"] if o != "filter-restricted" or request["resource"] == "Observation"}
        return True, frozenset(obl)
    return False, frozenset()
