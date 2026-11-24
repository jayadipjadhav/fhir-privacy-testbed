#!/usr/bin/env python3
"""Write a dataset's policy data as the OPA data document for V3/V4 (D-POL-1, D-POL-3, D-GW-10).

    python3 -I scripts/opa_data.py p100     # data/policy/p100/opa/data.json

Same facts as the files V2 loads (patient-org.json, optout.json), in the shape the generated Rego reads:
{"patient_org": {id: org}, "optout": {id: true}}, loaded by OPA under data.fhirbench (opa run fhirbench:<file>).
Deterministic; run by scripts/stack.sh before starting OPA, so it is always current. Stdlib only.
"""
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent


def build(dataset):
    pdir = ROOT / "data/policy" / dataset
    org = json.loads((pdir / "patient-org.json").read_text())["patients"]
    opt = json.loads((pdir / "optout.json").read_text())["patient_ids"]
    return {"patient_org": org, "optout": {p: True for p in opt}}


def main():
    dataset = sys.argv[1]
    out = ROOT / "data/policy" / dataset / "opa/data.json"
    out.parent.mkdir(exist_ok=True)
    text = json.dumps(build(dataset), sort_keys=True, separators=(",", ":")) + "\n"
    if not out.exists() or out.read_text() != text:
        out.write_text(text)
    doc = json.loads(text)
    print(f"{out.relative_to(ROOT)}: {len(doc['patient_org'])} patients, {len(doc['optout'])} opted out")


if __name__ == "__main__":
    main()
