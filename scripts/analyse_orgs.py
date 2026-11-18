#!/usr/bin/env python3
"""Read-only analysis of a generated Synthea dataset to inform the org model and sensitivity labels
(plan: "Decision point after p100"). Nothing is modified.

    python3 -I scripts/analyse_orgs.py data/synthea/p100/fhir > results/analysis/p100-orgs.json

Reports:
  * per patient: encounters, distinct Encounter.serviceProvider organisations, dominant-org share
  * per organisation: name/type, patients for whom it is the dominant org, patients with any encounter
  * Encounter class mix per organisation type
  * Observation code histogram + keyword-matched candidate sensitive codes and their share
"""
import json
import pathlib
import re
import statistics
import sys
from collections import Counter, defaultdict

SENSITIVE_KEYWORDS = re.compile(
    r"depress|anxiety|phq|gad|mental|psych|suicid|alcohol|audit|drug|substance|dast|opioid|"
    r"hiv|sexual|gender identity|pregnan|contracept|abuse|violence|safety|stress|tobacco|smok",
    re.I)


def org_key(ref):
    # Synthea transaction bundles: "Organization?identifier=https://github.com/synthetichealth/synthea|<id>"
    return ref.split("|", 1)[1] if "|" in ref else ref


def main(fhir_dir):
    d = pathlib.Path(fhir_dir)
    files = sorted(d.glob("*.json"))
    orgs = {}
    for p in files:
        if p.name.startswith("hospitalInformation"):
            for e in json.loads(p.read_bytes())["entry"]:
                r = e["resource"]
                if r["resourceType"] == "Organization":
                    ident = next((i["value"] for i in r.get("identifier", [])
                                  if "synthetichealth" in i.get("system", "")), r.get("id"))
                    otype = (r.get("type", [{}])[0].get("coding", [{}])[0].get("code", "?"))
                    orgs[ident] = {"name": r.get("name"), "type": otype}

    patients, dominant_count, any_count = [], Counter(), Counter()
    class_by_type = defaultdict(Counter)
    obs_codes, obs_total, obs_cat = Counter(), 0, Counter()
    for p in files:
        if p.name.startswith(("hospitalInformation", "practitionerInformation")):
            continue
        enc_orgs = Counter()
        for e in json.loads(p.read_bytes())["entry"]:
            r = e["resource"]
            rt = r["resourceType"]
            if rt == "Encounter":
                sp = r.get("serviceProvider", {}).get("reference")
                if sp:
                    k = org_key(sp)
                    enc_orgs[k] += 1
                    class_by_type[orgs.get(k, {}).get("type", "?")][r.get("class", {}).get("code", "?")] += 1
            elif rt == "Observation":
                obs_total += 1
                c = (r.get("code", {}).get("coding") or [{}])[0]
                obs_codes[(c.get("system", ""), c.get("code", ""), c.get("display", ""))] += 1
                for cat in r.get("category", []):
                    for cc in cat.get("coding", []):
                        obs_cat[cc.get("code", "?")] += 1
        n = sum(enc_orgs.values())
        top, top_n = enc_orgs.most_common(1)[0] if enc_orgs else (None, 0)
        patients.append({"file": p.name, "encounters": n, "distinct_orgs": len(enc_orgs),
                         "dominant_org": top, "dominant_share": round(top_n / n, 3) if n else None})
        if top:
            dominant_count[top] += 1
        for k in enc_orgs:
            any_count[k] += 1

    shares = [x["dominant_share"] for x in patients if x["dominant_share"] is not None]
    distinct = [x["distinct_orgs"] for x in patients]
    sens = [{"system": s, "code": c, "display": disp, "count": n}
            for (s, c, disp), n in obs_codes.most_common() if SENSITIVE_KEYWORDS.search(disp or "")]
    sens_total = sum(x["count"] for x in sens)

    def qtiles(v):
        v = sorted(v)
        return {"min": v[0], "p25": v[len(v) // 4], "median": statistics.median(v),
                "p75": v[3 * len(v) // 4], "max": v[-1], "mean": round(statistics.fmean(v), 3)}

    out = {
        "patients": len(patients),
        "organisations_in_hospital_bundle": len(orgs),
        "organisation_types": dict(Counter(o["type"] for o in orgs.values())),
        "distinct_orgs_per_patient": qtiles(distinct),
        "distinct_orgs_per_patient_histogram": dict(sorted(Counter(distinct).items())),
        "dominant_org_share": qtiles(shares),
        "patients_with_dominant_share_ge": {t: sum(s >= t for s in shares) for t in (0.5, 0.75, 0.9)},
        "organisations_that_are_dominant_for_some_patient": len(dominant_count),
        "top_dominant_orgs": [{"org": k, **orgs.get(k, {}), "patients_dominant": n, "patients_any": any_count[k]}
                              for k, n in dominant_count.most_common(15)],
        "encounter_class_by_org_type": {t: dict(c) for t, c in class_by_type.items()},
        "observations_total": obs_total,
        "observation_categories": dict(obs_cat.most_common()),
        "observation_distinct_codes": len(obs_codes),
        "sensitive_candidates_keyword": sens,
        "sensitive_candidates_share": round(sens_total / obs_total, 4) if obs_total else 0,
        "per_patient": patients,
    }
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main(sys.argv[1])
