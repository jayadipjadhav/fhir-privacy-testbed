#!/usr/bin/env python3
"""Reference implementation of the privacy policy: the executable specification (D-POL-4).

Every enforcing variant (V2 inline Java, V3/V4 Rego in OPA, V5 HAPI interceptors) must make the same decision as
`decide()` for every request. The rule generator, the shared allow/deny/redact test suite and the k6 correctness
oracle all derive their expected outcomes from this module; it is never in the measured path. Stdlib only.

Rules (docs/scope.md §6.2) and what each complexity level checks (§6.3, decided in docs/DECISIONS.md):

  level   checks
  low     R1 valid token; R2 role; R3 purpose; R4 role/purpose match; a data-sharing rule for (token org, purpose);
          SMART v2 scope covers the resource type and interaction (D-KC-11)
  medium  low + R5 resource type; R6 Observation search has a patient; R7/R8 clinician sees own organisation only
  high    medium + researcher: opted-out patients denied (D-POL-3), restricted Observations filtered out (D-DATA-8)

  R9  researcher (HRESCH, approved research partner): all patients (D-POL-2), with the redaction obligation R10.
  R10 redaction removes Patient.name/identifier/telecom/address/birthDate and Observation.performer/note/encounter/
      issued (D-POL-8); only V4 applies it (scope.md §6.2), so `observable()` maps obligations to what each variant
      actually returns.

Policy size (D-POL-2): one data-sharing rule per (organisation, purpose); 10 real rules = 5 health systems x
{TREAT, HRESCH}, preceded by padding rules for organisations that never send requests.
"""
from dataclasses import dataclass, field

COMPLEXITIES = ("low", "medium", "high")
SIZES = (10, 100, 1000)
SYSTEM_LETTERS = "ABCDE"                       # D-DATA-6 (same as prepare_dataset.SYSTEM_LETTERS)
ROLE_PURPOSE = {"clinician": "TREAT", "researcher": "HRESCH"}   # R2, R3, R4
ALLOWED_TYPES = ("Patient", "Observation")     # R5
INTERACTION_LETTER = {"read": "r", "search": "s"}               # SMART v2 .cruds letters
REDACT_FIELDS = {"Patient": ("name", "identifier", "telecom", "address", "birthDate"),   # R10
                 "Observation": ("performer", "note", "encounter", "issued")}   # D-POL-8: + encounter, issued
# Tag on every resource redaction removed something from (scope.md §6.1, D-POL-7): v3-ObservationValue REDACTED,
# "a flag to indicate to a user or receiver that some portion of an IT resource has filtered" (CodeSystem 6.0.0).
REDACTED_LABEL = {"system": "http://terminology.hl7.org/CodeSystem/v3-ObservationValue", "code": "REDACTED",
                  "display": "redacted"}

# Observable outcomes, per variant
ALLOW = "allow"            # 200, full content
DENY = "deny"              # 403 (every deny path, D-POL-3)
ENFORCING = ("v2", "v3", "v4", "v5")
VARIANTS = ("v0", "v1") + ENFORCING


def system_uri(letter):    # same string as prepare_dataset.system_uri and the token claim (D-KC-9)
    return f"urn:fhirbench:org:system-{letter.lower()}"


@dataclass(frozen=True)
class Token:
    role: str
    purpose: str
    org: str
    scopes: tuple = ()     # SMART v2 scopes, e.g. ("user/Patient.rs", "user/Observation.rs")
    valid: bool = True     # signature, issuer and expiry verified (R1)


@dataclass(frozen=True)
class Request:
    resource: str          # FHIR resource type
    interaction: str       # "read" (Patient/{id}) or "search" (Observation?patient={id})
    patient: str = None    # patient id: the read id, or the search's patient parameter; None if absent


@dataclass(frozen=True)
class Rule:
    org: str
    purpose: str
    padding: bool = False


@dataclass(frozen=True)
class PolicyData:
    patient_org: dict      # patient id -> organisation URI (D-POL-1)
    optout: frozenset      # patient ids that opted out of research (D-POL-3)


@dataclass(frozen=True)
class Decision:
    allow: bool
    reason: str            # rule that decided: "R1".."R9", "RULE" (no data-sharing rule), "SCOPE", "OPTOUT"
    obligations: frozenset = field(default_factory=frozenset)   # {"redact"} (R10), {"filter-restricted"} (high)


def canonical_rules(size):
    """The ordered rule list for a policy size: padding first, the 10 real rules last (scope.md §6.4)."""
    if size not in SIZES:
        raise ValueError(f"size must be one of {SIZES}")
    real = [Rule(system_uri(x), p) for x in SYSTEM_LETTERS for p in ("TREAT", "HRESCH")]
    pad = [Rule(f"urn:fhirbench:org:pad-{i:04d}", ("TREAT", "HRESCH")[i % 2], padding=True)
           for i in range(1, size - len(real) + 1)]
    return pad + real


def scope_covers(scopes, resource, interaction):
    """SMART v2 (D-KC-11): user/<Type or *>.<subset of cruds> must contain the interaction's letter."""
    letter = INTERACTION_LETTER.get(interaction)
    for s in scopes:
        ctx, _, rest = s.partition("/")
        rtype, _, perms = rest.partition(".")
        if ctx == "user" and rtype in (resource, "*") and letter and letter in perms:
            return True
    return False


def decide(token, request, rules, data, complexity):
    """The access decision for one request. Checks run in rule order; the first failing check gives the reason."""
    if complexity not in COMPLEXITIES:
        raise ValueError(f"complexity must be one of {COMPLEXITIES}")
    deny = lambda reason: Decision(False, reason)  # noqa: E731

    # --- low: token attributes only
    if not token.valid:
        return deny("R1")
    if token.role not in ROLE_PURPOSE:
        return deny("R2")
    if token.purpose not in ROLE_PURPOSE.values():
        return deny("R3")
    if ROLE_PURPOSE[token.role] != token.purpose:
        return deny("R4")
    if not any(r.org == token.org and r.purpose == token.purpose for r in rules):
        return deny("RULE")
    if not scope_covers(token.scopes, request.resource, request.interaction):
        return deny("SCOPE")
    obligations = {"redact"} if token.role == "researcher" else set()

    # --- medium: + resource attributes
    if complexity in ("medium", "high"):
        if request.resource not in ALLOWED_TYPES:
            return deny("R5")
        if request.resource == "Observation" and request.interaction == "search" and not request.patient:
            return deny("R6")
        if token.role == "clinician" and data.patient_org.get(request.patient) != token.org:
            return deny("R8")     # unknown patients have no organisation, so they are denied too

    # --- high: + data labels and consent (researchers)
    if complexity == "high" and token.role == "researcher":
        if request.patient in data.optout:
            return deny("OPTOUT")
        if request.resource == "Observation":
            obligations.add("filter-restricted")

    return Decision(True, "R9" if token.role == "researcher" else "R7", frozenset(obligations))


def observable(decision, variant):
    """What a variant returns for a decision: (outcome, applied obligations).

    V0/V1 enforce nothing. V2, V3 and V5 apply decisions and label filtering; only V4 also redacts (R10)."""
    if variant not in VARIANTS:
        raise ValueError(f"variant must be one of {VARIANTS}")
    if variant in ("v0", "v1"):
        return ALLOW, frozenset()
    if not decision.allow:
        return DENY, frozenset()
    applied = {"filter-restricted"} & decision.obligations
    if variant == "v4":
        applied |= {"redact"} & decision.obligations
    return ALLOW, frozenset(applied)
