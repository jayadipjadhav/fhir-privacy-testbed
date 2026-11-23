#!/usr/bin/env python3
"""Fetch access tokens for all test users BEFORE a run, so login time is never measured (D-KC-2).

    python3 scripts/fetch_tokens.py [--min-validity 900]

Writes data/tokens/tokens.json ({"users": {username: {"access_token", "exp", "claims"}}}), which k6 loads
with open(). Fails if any token is missing an expected claim, has the wrong issuer, or would expire
within --min-validity seconds. Stdlib only.
"""
import argparse
import base64
import datetime as dt
import json
import pathlib
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from gen_realm import CLIENT_ID, PASSWORD, REALM, SMART_SCOPES, USERS  # single source of truth for test users

EXPECTED_ISS = f"http://keycloak:8080/realms/{REALM}"


def decode_payload(jwt):
    seg = jwt.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(seg + "=" * (-len(seg) % 4)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--keycloak", default="http://127.0.0.1:18180")
    ap.add_argument("--min-validity", type=int, default=900, help="seconds the tokens must remain valid")
    a = ap.parse_args()

    url = f"{a.keycloak}/realms/{REALM}/protocol/openid-connect/token"
    out, problems = {}, []
    for username, role, pou, org, _ in USERS:
        body = urllib.parse.urlencode({"grant_type": "password", "client_id": CLIENT_ID,
                                       "username": username, "password": PASSWORD}).encode()
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=body), timeout=30) as r:
                tok = json.loads(r.read())["access_token"]
        except urllib.error.HTTPError as e:
            detail = e.read().decode(errors="replace")[:200]
            sys.exit(f"TOKEN FETCH FAILED for {username}: HTTP {e.code} {detail}\n"
                     "  If the user is unknown, Keycloak is running an older realm: run scripts/stack.sh down, "
                     "then start the stack again (D-KC-10).")
        c = decode_payload(tok)
        iua = c.get("extensions", {}).get("ihe_iua", {})
        got = {
            "iss": c.get("iss"),
            "realm_roles": [x for x in c.get("realm_access", {}).get("roles", []) if not x.startswith(("default-", "offline", "uma"))],
            "subject_role": [x.get("code") for x in iua.get("subject_role", [])],
            "purpose_of_use": [x.get("code") for x in iua.get("purpose_of_use", [])],
            "subject_organization_id": iua.get("subject_organization_id"),
            "smart_scopes": sorted(s for s in c.get("scope", "").split() if s.startswith(("user/", "patient/", "system/"))),
        }
        if got["iss"] != EXPECTED_ISS: problems.append(f"{username}: iss={got['iss']}")
        if got["subject_role"] != [role] or role not in got["realm_roles"]: problems.append(f"{username}: role {got}")
        if got["purpose_of_use"] != [pou]: problems.append(f"{username}: purpose_of_use {got['purpose_of_use']}")
        if got["subject_organization_id"] != org: problems.append(f"{username}: org {got['subject_organization_id']}")
        if got["smart_scopes"] != sorted(SMART_SCOPES[role]): problems.append(f"{username}: SMART scopes {got['smart_scopes']}")
        remaining = c["exp"] - time.time()
        if remaining < a.min_validity: problems.append(f"{username}: expires in {remaining:.0f}s")
        out[username] = {"access_token": tok, "exp": c["exp"], "claims": got,
                         "token_bytes": len(tok), "iua_extension": iua}
        print(f"  {username:<17} roles={got['realm_roles']} pou={got['purpose_of_use']} "
              f"org={got['subject_organization_id']} scopes={','.join(got['smart_scopes'])} valid={remaining/60:.0f}min len={len(tok)}B")

    if problems:
        print("TOKEN CHECK FAILED:\n  " + "\n  ".join(problems), file=sys.stderr)
        sys.exit(1)
    dest = ROOT / "data/tokens/tokens.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps({"fetched_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                                "issuer": EXPECTED_ISS, "users": out}, indent=2))
    print(f"OK: {len(out)} tokens, iss={EXPECTED_ISS} -> {dest.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
