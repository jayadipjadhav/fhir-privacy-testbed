#!/usr/bin/env python3
"""Export all Patient ids of the loaded dataset (direct from HAPI) for the k6 request generator.

    python3 scripts/export_patient_ids.py p100   ->  data/ids/p100.json  {"dataset", "patient_ids": [...]}
"""
import json
import pathlib
import sys
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
BASE = "http://127.0.0.1:18080/fhir"


def get(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers={"Accept": "application/fhir+json"}),
                                timeout=120) as r:
        return json.loads(r.read())


def main(ds):
    ids, url = [], f"{BASE}/Patient?_elements=id&_count=500&_sort=_id"
    while url:
        b = get(url)
        ids += [e["resource"]["id"] for e in b.get("entry", [])]
        url = next((l["url"] for l in b.get("link", []) if l["relation"] == "next"), None)
        url = url.replace("http://localhost:8080/fhir", BASE) if url else None
    ids = sorted(set(ids), key=lambda x: (len(x), x))
    out = ROOT / "data/ids" / f"{ds}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"dataset": ds, "patient_ids": ids}))
    print(f"{len(ids)} patient ids -> {out.relative_to(ROOT)}")


if __name__ == "__main__":
    main(sys.argv[1])
