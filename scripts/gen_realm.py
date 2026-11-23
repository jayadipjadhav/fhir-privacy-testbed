#!/usr/bin/env python3
"""Generate compose/keycloak/realm-fhirbench.json (Keycloak 26.x realm import).

Token claims follow IHE IUA rev 2.5 (JWT IUA extension), nested under `extensions.ihe_iua`:
  subject_role            array of FHIR Coding  (local code system, see ROLE_SYSTEM)
  purpose_of_use          array of FHIR Coding  (HL7 v3-ActReason: TREAT / HRESCH / ...)
  subject_organization_id string (URI)
Realm roles are also emitted in the standard `realm_access.roles` claim.
SMART App Launch v2 scopes (D-KC-11) go in the standard `scope` claim, per role (SMART_SCOPES): a client scope with
role scope mappings is only granted to users holding one of those roles.

Users (D-KC-8, D-KC-9): one clinician (TREAT) and one researcher (HRESCH) per health system of D-DATA-6, plus the
deny-path users, who belong to system A. `subject_organization_id` is the system's identifier URI, taken from
prepare_dataset.py (single source of truth), so enforcers compare the claim with the patient's organisation directly.
Re-run this script after editing USERS. Decision references: docs/DECISIONS.md D-KC-*.
"""
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from prepare_dataset import SYSTEM_LETTERS, system_uri  # noqa: E402

REALM = "fhirbench"
CLIENT_ID = "fhirbench-k6"
ROLE_SYSTEM = "urn:fhirbench:role"                       # local code system (D-KC-5)
POU_SYSTEM = "http://terminology.hl7.org/CodeSystem/v3-ActReason"
ORG_DENY_PATH = system_uri("A")

# username, realm role, purpose-of-use code, organisation, which base rule it exercises
USERS = [
    (f"clinician-{x.lower()}", "clinician", "TREAT", system_uri(x),
     "allow (R7) for own-organisation patients; deny (R8) for others") for x in SYSTEM_LETTERS
] + [
    (f"researcher-{x.lower()}", "researcher", "HRESCH", system_uri(x), "allow + redact (R9/R10)")
    for x in SYSTEM_LETTERS
] + [
    ("clinician-hresch", "clinician",    "HRESCH", ORG_DENY_PATH, "deny: purpose/role mismatch (R4)"),
    ("clinician-hmarkt", "clinician",    "HMARKT", ORG_DENY_PATH, "deny: purpose not TREAT/HRESCH (R3)"),
    ("receptionist1",    "receptionist", "TREAT",  ORG_DENY_PATH, "deny: role not clinician/researcher (R2)"),
]
PASSWORD = "fhirbench-test"   # test-only credential, documented in DECISIONS (D-KC-3)

# D-KC-11: SMART App Launch v2 scopes per role (scope.md §6.1, §6.3 low complexity). `.rs` = read + search.
SMART_SCOPES = {
    "clinician":    ["user/Patient.rs", "user/Observation.rs"],
    "researcher":   ["user/Patient.rs", "user/Observation.rs"],
    "receptionist": ["user/Patient.rs"],
}
# Keycloak's built-in client scopes, exported unchanged (D-KC-11); the client keeps its default set
DEFAULTS_FILE = pathlib.Path(__file__).resolve().parent.parent / "compose/keycloak/default-client-scopes.json"
CLIENT_DEFAULT_SCOPES = ["web-origins", "acr", "profile", "roles", "basic", "email"]
CLIENT_OPTIONAL_SCOPES = ["address", "phone", "offline_access", "organization", "microprofile-jwt"]


def smart_scope_names():
    return sorted({s for v in SMART_SCOPES.values() for s in v})


def client_scopes():
    builtin = json.loads(DEFAULTS_FILE.read_text())["clientScopes"]
    smart = [{"name": s, "description": f"SMART App Launch v2 scope {s}", "protocol": "openid-connect",
              "attributes": {"include.in.token.scope": "true", "display.on.consent.screen": "false"}}
             for s in smart_scope_names()]
    return builtin + smart


def scope_mappings():
    return [{"clientScope": s, "roles": sorted(r for r, v in SMART_SCOPES.items() if s in v)}
            for s in smart_scope_names()]

ATTRS = ["iua_subject_role", "iua_purpose_of_use", "iua_subject_organization_id"]


def coding(system, code):
    return [{"system": system, "code": code}]


def user_profile():
    perm_user = {"view": ["admin", "user"], "edit": ["admin", "user"]}
    perm_admin = {"view": ["admin"], "edit": ["admin"]}
    attributes = [
        {"name": "username", "displayName": "${username}", "permissions": perm_user, "multivalued": False,
         "validations": {"length": {"min": 3, "max": 255}, "username-prohibited-characters": {},
                         "up-username-not-idn-homograph": {}}},
        {"name": "email", "displayName": "${email}", "permissions": perm_user, "multivalued": False,
         "validations": {"email": {}, "length": {"max": 255}}},
        {"name": "firstName", "displayName": "${firstName}", "permissions": perm_user, "multivalued": False,
         "validations": {"length": {"max": 255}, "person-name-prohibited-characters": {}}},
        {"name": "lastName", "displayName": "${lastName}", "permissions": perm_user, "multivalued": False,
         "validations": {"length": {"max": 255}, "person-name-prohibited-characters": {}}},
    ] + [{"name": a, "displayName": a, "permissions": perm_admin, "multivalued": False} for a in ATTRS]
    return {"attributes": attributes,
            "groups": [{"name": "user-metadata", "displayHeader": "User metadata",
                        "displayDescription": "Attributes, which refer to user metadata"}]}


def attr_mapper(attr, claim):
    return {"name": claim, "protocol": "openid-connect", "protocolMapper": "oidc-usermodel-attribute-mapper",
            "consentRequired": False,
            "config": {"user.attribute": attr, "claim.name": claim, "jsonType.label": "JSON"
                       if attr != "iua_subject_organization_id" else "String",
                       "access.token.claim": "true", "id.token.claim": "false",
                       "userinfo.token.claim": "false", "introspection.token.claim": "true",
                       "multivalued": "false"}}


def realm():
    roles = sorted({u[1] for u in USERS})
    users = []
    for username, role, pou, org, _ in USERS:
        users.append({
            "username": username, "enabled": True, "emailVerified": True,
            "email": f"{username}@fhirbench.test", "firstName": username, "lastName": "Test",
            "credentials": [{"type": "password", "value": PASSWORD, "temporary": False}],
            "realmRoles": [role],
            "attributes": {
                "iua_subject_role": [json.dumps(coding(ROLE_SYSTEM, role))],
                "iua_purpose_of_use": [json.dumps(coding(POU_SYSTEM, pou))],
                "iua_subject_organization_id": [org],
            },
        })
    return {
        "realm": REALM, "enabled": True, "sslRequired": "none",
        "accessTokenLifespan": 3600,                  # D-KC-4: no expiry inside a run
        "defaultSignatureAlgorithm": "RS256",         # FHIR Info Gateway accepts RS256 only
        "organizationsEnabled": False,                # avoid built-in `organization` claim
        "roles": {"realm": [{"name": r} for r in roles]},
        "users": users,
        "clientScopes": client_scopes(),
        "scopeMappings": scope_mappings(),
        "clients": [{
            "clientId": CLIENT_ID, "enabled": True, "publicClient": True,
            "directAccessGrantsEnabled": True,        # D-KC-3: password grant, test only
            "standardFlowEnabled": False, "implicitFlowEnabled": False,
            "serviceAccountsEnabled": False, "fullScopeAllowed": True,
            "protocol": "openid-connect",
            "defaultClientScopes": CLIENT_DEFAULT_SCOPES + smart_scope_names(),
            "optionalClientScopes": CLIENT_OPTIONAL_SCOPES,
            "protocolMappers": [
                attr_mapper("iua_subject_role", "extensions.ihe_iua.subject_role"),
                attr_mapper("iua_purpose_of_use", "extensions.ihe_iua.purpose_of_use"),
                attr_mapper("iua_subject_organization_id", "extensions.ihe_iua.subject_organization_id"),
            ],
        }],
        "components": {"org.keycloak.userprofile.UserProfileProvider": [{
            "providerId": "declarative-user-profile",
            "config": {"kc.user.profile.config": [json.dumps(user_profile())]},
        }]},
    }


if __name__ == "__main__":
    out = pathlib.Path(__file__).resolve().parent.parent / "compose/keycloak/realm-fhirbench.json"
    out.write_text(json.dumps(realm(), indent=2) + "\n")
    print(f"wrote {out}")
    for u in USERS:
        print(f"  {u[0]:<17} role={u[1]:<12} pou={u[2]:<6} scopes={' '.join(SMART_SCOPES[u[1]])} -> {u[4]}")
