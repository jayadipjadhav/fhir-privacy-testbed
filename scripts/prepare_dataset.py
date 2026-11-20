#!/usr/bin/env python3
"""Add the privacy information Synthea does not produce, before loading (D-DATA-7).

    python3 -I scripts/prepare_dataset.py p100      # data/synthea/p100/fhir -> data/prepared/p100/fhir

Reads the generated bundles (refuses unless their set checksum equals the reference in
compose/synthea/reference-checksums.json, D-HOST-5) and writes modified copies; the originals are never changed.
The output checksum is compared with the reference too, so every host loads byte-identical data. Three additions:

  1. Organisations (D-DATA-6): five health-system Organizations in an extra batch bundle
     (hospitalInformation_fhirbench_systems.json, loaded in the hospital phase). Each Synthea provider is
     assigned to a system by a salted sha256 of its Synthea identifier. Each Patient gets
     managingOrganization = the system of its dominant Encounter.serviceProvider (most encounters; ties ->
     lowest provider id), as a conditional reference resolved by HAPI in the patient transaction.
  2. Sensitivity labels (D-DATA-8): Observations whose LOINC code is restricted get two meta.security
     codings, the v3-ActCode sensitivity code and v3-Confidentiality R.
  3. Research opt-out (D-DATA-9): patients sorted by a salted sha256 of their Synthea id; the first
     round(0.05 * N) get one Consent (deny, purpose HRESCH), modelled on the FHIR R4 example
     consent-example-Out, added to their own transaction bundle.

Outputs:
  data/prepared/<ds>/fhir/*.json     bundles to load (same file names, plus the systems bundle)
  data/prepared/<ds>/expected.json   per patient (Synthea id): system, opted_out, labelled Observations;
                                     export_policy_data.py checks the loaded server against it
  results/<host>/prepare/<ds>-prepare.json  parameters, counts and checksums (evidence for the thesis)
Stdlib only. Deterministic: same input -> byte-identical output (checksum recorded).
"""
import argparse
import hashlib
import json
import pathlib
import sys
import uuid
from collections import Counter

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from bundle_stats import checksum_line, is_reference_bundle, set_sha256  # noqa: E402
from hostctx import reference, results_dir  # noqa: E402

N_BY_DS = {"p100": 100, "p1000": 1000, "p5000": 5000}
SYNTHEA_ID = "https://github.com/synthetichealth/synthea"
LOINC = "http://loinc.org"
ACTCODE = "http://terminology.hl7.org/CodeSystem/v3-ActCode"
CONFIDENTIALITY = "http://terminology.hl7.org/CodeSystem/v3-Confidentiality"
ACTREASON = "http://terminology.hl7.org/CodeSystem/v3-ActReason"

# D-DATA-6: five health systems. Identifier is a URI (system urn:ietf:rfc:3986); the same string is the
# token claim subject_organization_id, so enforcers compare it directly.
SYSTEM_LETTERS = "ABCDE"
ORG_ID_SYSTEM = "urn:ietf:rfc:3986"
ORG_SALT = "fhirbench-org-v1"


def system_uri(letter):
    return f"urn:fhirbench:org:system-{letter.lower()}"


# D-DATA-8: restricted LOINC codes -> HL7 v3-ActCode sensitivity code (checked against THO ActCode 11.0.0)
RESTRICTED = {
    "55758-7": "MH", "44261-6": "MH", "89204-2": "MH", "70274-6": "MH",            # PHQ-2, PHQ-9, PHQ-9 teen, GAD-7
    "82667-7": "SUD", "75626-2": "SUD", "65750-2": "SUD", "99999-0": "SUD",        # DAST-10, AUDIT-C, drugs panel, OUD
    "20447-9": "HIV", "55277-8": "HIV", "7917-8": "HIV",                           # viral load, status, antibody
    "76690-7": "SEX",                                                              # sexual orientation
    "28245-9": "SDV",                                                              # abuse status
}

# D-DATA-9
OPTOUT_SHARE = 0.05
OPTOUT_SALT = "fhirbench-optout-v1"
CONSENT_DATE = "2026-01-01"   # = Synthea reference date (D-DATA-1), keeps output deterministic


def salted_hash(salt, value):
    return int.from_bytes(hashlib.sha256(f"{salt}:{value}".encode()).digest()[:8], "big")


def system_of_provider(provider_id):
    return SYSTEM_LETTERS[salted_hash(ORG_SALT, provider_id) % len(SYSTEM_LETTERS)]


def org_key(ref):
    # Synthea: "Organization?identifier=https://github.com/synthetichealth/synthea|<id>"
    return ref.split("|", 1)[1] if "|" in ref else ref


def org_ref(letter):
    return {"reference": f"Organization?identifier={ORG_ID_SYSTEM}|{system_uri(letter)}",
            "display": f"FHIRBench Health System {letter}"}


def systems_bundle():
    entries = []
    for letter in SYSTEM_LETTERS:
        ident = f"identifier={ORG_ID_SYSTEM}|{system_uri(letter)}"
        entries.append({
            "fullUrl": f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, system_uri(letter))}",
            "resource": {
                "resourceType": "Organization",
                "identifier": [{"system": ORG_ID_SYSTEM, "value": system_uri(letter)}],
                "active": True,
                "type": [{"coding": [{"system": "http://terminology.hl7.org/CodeSystem/organization-type",
                                      "code": "prov", "display": "Healthcare Provider"}]}],
                "name": f"FHIRBench Health System {letter}",
            },
            "request": {"method": "POST", "url": "Organization", "ifNoneExist": ident},
        })
    return {"resourceType": "Bundle", "type": "batch", "entry": entries}


def consent_entry(patient_full_url, patient_id, letter):
    return {
        "fullUrl": f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, 'urn:fhirbench:consent:' + patient_id)}",
        "resource": {
            "resourceType": "Consent",
            "status": "active",
            "scope": {"coding": [{"system": "http://terminology.hl7.org/CodeSystem/consentscope",
                                  "code": "patient-privacy"}]},
            "category": [{"coding": [{"system": LOINC, "code": "59284-0"}]}],
            "patient": {"reference": patient_full_url},
            "dateTime": CONSENT_DATE,
            "organization": [org_ref(letter)],
            "policyRule": {"coding": [{"system": ACTCODE, "code": "OPTOUT"}]},
            "provision": {"type": "deny", "purpose": [{"system": ACTREASON, "code": "HRESCH"}]},
        },
        "request": {"method": "POST", "url": "Consent"},
    }


def restricted_code(obs):
    for c in obs.get("code", {}).get("coding", []):
        if c.get("system") == LOINC and c.get("code") in RESTRICTED:
            return c["code"]
    return None


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dataset", choices=N_BY_DS)
    a = ap.parse_args()
    ds, n_expected = a.dataset, N_BY_DS[a.dataset]

    src = ROOT / "data/synthea" / ds / "fhir"
    out_root = ROOT / "data/prepared" / ds
    out = out_root / "fhir"
    if out_root.exists():
        sys.exit(f"refusing to overwrite existing {out_root.relative_to(ROOT)}")
    files = sorted(src.glob("*.json"))
    patient_files = [p for p in files if not is_reference_bundle(p.name)]
    if len(patient_files) != n_expected:
        sys.exit(f"expected {n_expected} patient bundles in {src}, found {len(patient_files)}")

    # -- pass 1: verify the input is the recorded generation output; find each patient's dominant provider
    ref = reference()[ds]
    sha_lines, patients = [], {}
    for p in files:
        raw = p.read_bytes()
        sha_lines.append(checksum_line(p.name, raw))
        if is_reference_bundle(p.name):
            continue
        entries = json.loads(raw)["entry"]
        pat = next(e for e in entries if e["resource"]["resourceType"] == "Patient")
        enc = Counter(org_key(e["resource"]["serviceProvider"]["reference"]) for e in entries
                      if e["resource"]["resourceType"] == "Encounter" and e["resource"].get("serviceProvider"))
        if not enc:
            sys.exit(f"{p.name}: patient has no Encounter.serviceProvider; organisation undefined (D-DATA-6)")
        top = max(enc.values())
        dominant = min(k for k, v in enc.items() if v == top)          # tie -> lowest provider id
        patients[p.name] = {"synthea_id": pat["resource"]["id"], "dominant_provider": dominant,
                            "dominant_share": round(top / sum(enc.values()), 3),
                            "tie": sum(v == top for v in enc.values()) > 1,
                            "system": system_of_provider(dominant)}
    input_sha = set_sha256(sha_lines)
    if input_sha != ref["generated_set_sha256"]:
        sys.exit(f"ABORT: input set_sha256 {input_sha} != reference {ref['generated_set_sha256']} "
                 "(compose/synthea/reference-checksums.json)")

    ranked = sorted(patients.values(), key=lambda x: (salted_hash(OPTOUT_SALT, x["synthea_id"]), x["synthea_id"]))
    n_optout = round(OPTOUT_SHARE * n_expected)
    optout_ids = {x["synthea_id"] for x in ranked[:n_optout]}

    # -- pass 2: write modified bundles
    out.mkdir(parents=True)
    out_lines, label_counts, obs_total, obs_labelled_by_system = [], Counter(), 0, Counter()
    expected = {}
    for p in files:
        raw = p.read_bytes()
        if is_reference_bundle(p.name):
            new = raw                                                  # hospital / practitioner: unchanged
        else:
            info = patients[p.name]
            bundle = json.loads(raw)
            labelled = 0
            for e in bundle["entry"]:
                r = e["resource"]
                if r["resourceType"] == "Patient":
                    if r.get("managingOrganization"):
                        sys.exit(f"{p.name}: Patient already has managingOrganization; refusing to overwrite")
                    r["managingOrganization"] = org_ref(info["system"])
                    patient_full_url = e["fullUrl"]
                elif r["resourceType"] == "Observation":
                    obs_total += 1
                    code = restricted_code(r)
                    if code:
                        r.setdefault("meta", {}).setdefault("security", []).extend([
                            {"system": ACTCODE, "code": RESTRICTED[code]},
                            {"system": CONFIDENTIALITY, "code": "R"}])
                        label_counts[RESTRICTED[code]] += 1
                        labelled += 1
            opted = info["synthea_id"] in optout_ids
            if opted:
                bundle["entry"].append(consent_entry(patient_full_url, info["synthea_id"], info["system"]))
            obs_labelled_by_system[info["system"]] += labelled
            expected[info["synthea_id"]] = {"system": system_uri(info["system"]), "opted_out": opted,
                                            "labelled_observations": labelled}
            new = dump(bundle)
        (out / p.name).write_bytes(new)
        out_lines.append(checksum_line(p.name, new))
    sys_bundle = dump(systems_bundle())
    sys_name = "hospitalInformation_fhirbench_systems.json"
    (out / sys_name).write_bytes(sys_bundle)
    out_lines.append(f"{sys_name} {hashlib.sha256(sys_bundle).hexdigest()}")
    (out_root / "expected.json").write_text(json.dumps({"dataset": ds, "patients": expected}, indent=1) + "\n")

    per_system = Counter(x["system"] for x in patients.values())
    labelled_total = sum(label_counts.values())
    manifest = {
        "dataset": ds,
        "input_set_sha256": input_sha,
        "output_set_sha256": set_sha256(out_lines),
        "output_dir": str(out.relative_to(ROOT)),
        "decisions": ["D-DATA-6", "D-DATA-7", "D-DATA-8", "D-DATA-9"],
        "organisations": {
            "systems": {system_uri(k): per_system[k] for k in SYSTEM_LETTERS},
            "providers_dominant_for_some_patient": len({x["dominant_provider"] for x in patients.values()}),
            "patients_with_tied_dominant_provider": sum(x["tie"] for x in patients.values()),
            "salt": ORG_SALT,
        },
        "labels": {
            "observations_total": obs_total,
            "observations_labelled": labelled_total,
            "labelled_share": round(labelled_total / obs_total, 4),
            "by_sensitivity_code": dict(sorted(label_counts.items())),
            "by_system": {system_uri(k): obs_labelled_by_system[k] for k in SYSTEM_LETTERS},
            "patients_with_any_labelled": sum(v["labelled_observations"] > 0 for v in expected.values()),
        },
        "optout": {
            "share": OPTOUT_SHARE, "salt": OPTOUT_SALT, "patients": len(optout_ids),
            "by_system": {system_uri(k): sum(1 for v in expected.values()
                                             if v["opted_out"] and v["system"] == system_uri(k))
                          for k in SYSTEM_LETTERS},
        },
    }
    manifest["output_matches_reference"] = manifest["output_set_sha256"] == ref.get("prepared_set_sha256")
    dest = results_dir("prepare") / f"{ds}-prepare.json"
    dest.write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(manifest, indent=2))
    if not manifest["output_matches_reference"]:
        sys.exit(f"FAIL: output set_sha256 differs from the reference {ref.get('prepared_set_sha256')}: this host would "
                 "load different data than the others (output kept for inspection)")
    print(f"-> {out.relative_to(ROOT)}  ({len(files) + 1} files)  manifest {dest.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
