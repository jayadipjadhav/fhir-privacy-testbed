#!/usr/bin/env python3
"""Summarise a directory of Synthea FHIR bundles (read-only).

Prints JSON: file counts, resource-type histogram, per-patient Observation stats, and a checksum of the
whole output set (sha256 over sorted "<name> <sha256>" lines). Synthea's run-metadata file is excluded
from the checksum because it contains wall-clock timestamps.
"""
import argparse
import hashlib
import json
import pathlib
import statistics
from collections import Counter


def is_reference_bundle(name: str) -> bool:
    return name.startswith(("hospitalInformation", "practitionerInformation"))


def checksum_line(name: str, raw: bytes) -> str:
    # hospital/practitioner file names embed a wall-clock timestamp: checksum by prefix, not name
    key = name.split("Information")[0] + "Information" if is_reference_bundle(name) else name
    return f"{key} {hashlib.sha256(raw).hexdigest()}"


def set_sha256(lines) -> str:
    return hashlib.sha256("\n".join(sorted(lines)).encode()).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("fhir_dir")
    ap.add_argument("--seconds", type=float, default=None)
    ap.add_argument("--meta", nargs="*", default=[])
    a = ap.parse_args()

    d = pathlib.Path(a.fhir_dir)
    files = sorted(d.glob("*.json"))
    types, obs_per_patient, sha_lines = Counter(), [], []
    ref_files, patient_files, total_bytes = [], 0, 0
    for p in files:
        raw = p.read_bytes()
        total_bytes += len(raw)
        sha_lines.append(checksum_line(p.name, raw))
        bundle = json.loads(raw)
        entries = bundle.get("entry", [])
        local = Counter(e["resource"]["resourceType"] for e in entries)
        types.update(local)
        if is_reference_bundle(p.name):
            ref_files.append(p.name)
        else:
            patient_files += 1
            obs_per_patient.append(local.get("Observation", 0))

    meta_files = sorted(x.name for x in d.parent.glob("metadata/*")) if (d.parent / "metadata").exists() else []
    out = dict(kv.split("=", 1) for kv in a.meta)
    out.update({
        "generate_seconds": round(a.seconds, 1) if a.seconds is not None else None,
        "files": len(files),
        "reference_bundles": ref_files,
        "patient_bundles": patient_files,
        "bytes_total": total_bytes,
        "resources_total": sum(types.values()),
        "resource_types": dict(sorted(types.items())),
        "observations_per_patient": {
            "min": min(obs_per_patient, default=0), "median": statistics.median(obs_per_patient or [0]),
            "mean": round(statistics.fmean(obs_per_patient), 1) if obs_per_patient else 0,
            "max": max(obs_per_patient, default=0)},
        "set_sha256": set_sha256(sha_lines),
        "metadata_files_excluded": meta_files,
    })
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
