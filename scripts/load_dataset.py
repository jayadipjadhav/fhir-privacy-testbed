#!/usr/bin/env python3
"""Load one Synthea dataset into the HAPI FHIR server currently attached to that dataset's volume.

    python3 scripts/load_dataset.py p100 [--workers 4] [--src data/prepared/p100/fhir]

Loads the PREPARED bundles by default (scripts/prepare_dataset.py, D-DATA-7): organisations, sensitivity
labels and opt-out Consents added. --src data/synthea/<ds>/fhir loads raw Synthea output instead.

Order (Synthea wiki "FHIR-Transaction-Bundles"): hospitalInformation*.json, then
practitionerInformation*.json (both BATCH bundles, sequential), then patient TRANSACTION bundles in
parallel. Every entry's response status is checked (a batch returns HTTP 200 even if entries fail).
Failed bundles are NOT retried (a retried transaction could duplicate resources); they are reported.

Safety: refuses to run if the running Postgres container is not on fhirbench_pg_<dataset>, or if the
server already contains Patients.

Outputs: results/<host>/load/<dataset>-load.json, results/<host>/load/<dataset>-bundles.csv,
         one row appended to results/<host>/load/summary.csv. Stdlib only (D-LOAD-1, D-HOST-2).
"""
import argparse
import concurrent.futures as cf
import csv
import datetime as dt
import json
import pathlib
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from hostctx import results_dir  # noqa: E402
PG = "fhirbench-postgres-1"
COUNT_TYPES = ["Patient", "Observation", "Encounter", "Organization", "Practitioner", "Location", "Consent"]
N_BY_DS = {"p100": 100, "p1000": 1000, "p5000": 5000}


def http(method, url, body=None, timeout=900):
    req = urllib.request.Request(url, data=body, method=method, headers={
        "Content-Type": "application/fhir+json", "Accept": "application/fhir+json",
        "Prefer": "return=minimal"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.status, r.read()


def fhir_count(base, rtype):
    _, b = http("GET", f"{base}/{rtype}?_summary=count")
    return json.loads(b)["total"]


def psql(sql):
    r = subprocess.run(["docker", "exec", PG, "psql", "-U", "hapi", "-d", "hapi", "-v", "ON_ERROR_STOP=1",
                        "-Atc", sql], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(f"psql failed ({r.returncode}) for {sql!r}: {r.stderr.strip()}")
    return r.stdout.strip()


def attached_volume():
    out = subprocess.run(["docker", "inspect", PG, "--format",
                          '{{range .Mounts}}{{if eq .Destination "/var/lib/postgresql/data"}}{{.Name}}{{end}}{{end}}'],
                         check=True, capture_output=True, text=True).stdout.strip()
    return out


def post_bundle(base, path, phase):
    raw = path.read_bytes()
    n_entries = len(json.loads(raw).get("entry", []))
    t0 = time.perf_counter()
    row = {"file": path.name, "phase": phase, "bytes": len(raw), "entries": n_entries}
    try:
        status, body = http("POST", base, raw)
        resp = json.loads(body)
        bad = [e.get("response", {}).get("status", "?") for e in resp.get("entry", [])
               if not str(e.get("response", {}).get("status", "")).startswith("2")]
        row.update(http_status=status, failed_entries=len(bad),
                   error=(f"entry statuses: {sorted(set(bad))[:5]}" if bad else ""))
    except urllib.error.HTTPError as e:
        detail = e.read().decode(errors="replace")[:500]
        row.update(http_status=e.code, failed_entries=n_entries, error=detail)
    except Exception as e:  # connection reset, timeout, ...
        row.update(http_status=0, failed_entries=n_entries, error=repr(e)[:500])
    row["seconds"] = round(time.perf_counter() - t0, 3)
    return row


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dataset", choices=N_BY_DS)
    ap.add_argument("--src", default=None)
    ap.add_argument("--base", default="http://127.0.0.1:18080/fhir")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--tag", default="", help="label appended to output file names")
    ap.add_argument("--post-only", default=None, metavar="hospital=S,practitioner=S,patients=S",
                    help="skip loading; run post-load steps on an already-loaded volume and record the given "
                         "phase timings (recovered from a load log whose post-load step failed)")
    a = ap.parse_args()

    src = pathlib.Path(a.src) if a.src else ROOT / "data/prepared" / a.dataset / "fhir"
    if not src.is_dir():
        sys.exit(f"{src} not found: run scripts/prepare_dataset.py {a.dataset} first (D-DATA-7)")
    files = sorted(src.glob("*.json"))
    hospital = [p for p in files if p.name.startswith("hospitalInformation")]
    practitioner = [p for p in files if p.name.startswith("practitionerInformation")]
    patients = [p for p in files if p not in hospital and p not in practitioner]
    if not hospital or not practitioner or not patients:
        sys.exit(f"expected hospital, practitioner and patient bundles in {src}")

    vol = attached_volume()
    if vol != f"fhirbench_pg_{a.dataset}":
        sys.exit(f"ABORT: postgres is on volume '{vol}', expected fhirbench_pg_{a.dataset}")
    existing = fhir_count(a.base, "Patient")
    if existing and not a.post_only:
        sys.exit(f"ABORT: server already holds {existing} Patients (load into a fresh volume only)")

    stem = a.dataset + (f"-{a.tag}" if a.tag else "")
    out_dir = results_dir("load")
    rows, lock = [], threading.Lock()
    started = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    print(f"== load {a.dataset}: {len(hospital)} hospital, {len(practitioner)} practitioner, "
          f"{len(patients)} patient bundles; workers={a.workers}; volume={vol}")

    t_all = time.perf_counter()
    phase_s = {}
    if a.post_only:
        phase_s = {k: float(v) for k, v in (kv.split("=") for kv in a.post_only.split(","))}
        print(f"  --post-only: recorded phase seconds {phase_s} (from load log)")
    for phase, group in (() if a.post_only else (("hospital", hospital), ("practitioner", practitioner))):
        t0 = time.perf_counter()
        for p in group:
            r = post_bundle(a.base, p, phase)
            rows.append(r)
            print(f"  {phase:<12} {p.name}: {r['entries']} entries in {r['seconds']}s "
                  f"{'FAILED ' + r['error'][:200] if r['failed_entries'] else 'ok'}")
            if r["failed_entries"]:
                sys.exit("ABORT: reference bundle failed; patient bundles would not resolve references")
        phase_s[phase] = round(time.perf_counter() - t0, 2)

    t0 = time.perf_counter()
    done = 0
    with cf.ThreadPoolExecutor(max_workers=a.workers) as ex:
        futs = [] if a.post_only else [ex.submit(post_bundle, a.base, p, "patient") for p in patients]
        for f in cf.as_completed(futs):
            r = f.result()
            with lock:
                rows.append(r)
                done += 1
                if r["failed_entries"]:
                    print(f"  FAILED {r['file']}: HTTP {r['http_status']} {r['error'][:300]}")
                if done % max(1, len(patients) // 20) == 0 or done == len(patients):
                    el = time.perf_counter() - t0
                    eta = el / done * (len(patients) - done)
                    print(f"  patients {done}/{len(patients)}  elapsed {el:7.1f}s  eta {eta:7.1f}s", flush=True)
    if not a.post_only:
        phase_s["patients"] = round(time.perf_counter() - t0, 2)
        load_s = round(time.perf_counter() - t_all, 2)
    else:
        load_s = round(sum(phase_s.values()), 2)

    print("== post-load: counts, VACUUM ANALYZE, size")
    counts_fhir = {t: fhir_count(a.base, t) for t in COUNT_TYPES}
    sql_counts = dict(line.split("|") for line in psql(
        "select res_type, count(*) from hfj_resource where res_deleted_at is null group by 1 order by 1").splitlines())
    t0 = time.perf_counter()
    psql("VACUUM ANALYZE")
    vacuum_s = round(time.perf_counter() - t0, 2)
    db_bytes = int(psql("select pg_database_size('hapi')"))
    vol_kb = int(subprocess.run(["docker", "exec", PG, "du", "-sk", "/var/lib/postgresql/data"],
                                check=True, capture_output=True, text=True).stdout.split()[0])

    failed = [r for r in rows if r["failed_entries"]]
    pat = [r for r in rows if r["phase"] == "patient"] or [{"seconds": 0}]
    entries_loaded = (sum(r["entries"] for r in rows if not r["failed_entries"]) if rows
                      else sum(int(v) for v in sql_counts.values()))
    N = N_BY_DS[a.dataset]
    per_patient_s = phase_s["patients"] / len(patients)
    result = {
        "dataset": a.dataset, "tag": a.tag, "post_only_recovered_timings": bool(a.post_only), "started_utc": started, "workers": a.workers, "volume": vol,
        "bundles": {"hospital": len(hospital), "practitioner": len(practitioner), "patient": len(patients)},
        "failed_bundles": len(failed), "failed_files": [r["file"] for r in failed],
        "seconds": {**phase_s, "load_total": load_s, "vacuum_analyze": vacuum_s},
        "entries_loaded": entries_loaded,
        "entries_per_second": round(entries_loaded / load_s, 1),
        "patient_bundle_seconds": {"mean": round(sum(r["seconds"] for r in pat) / len(pat), 3),
                                   "max": max(r["seconds"] for r in pat)},
        "counts_fhir": counts_fhir, "counts_sql_hfj_resource": {k: int(v) for k, v in sql_counts.items()},
        "db_size_bytes": db_bytes, "db_size_pretty": psql("select pg_size_pretty(pg_database_size('hapi'))"),
        "pgdata_volume_kb": vol_kb,
        "projection_patient_phase_seconds": {f"p{n}": round(per_patient_s * n, 0)
                                             for n in (1000, 5000)},
        "patient_count_matches_N": counts_fhir["Patient"] == N,
    }
    (out_dir / f"{stem}-load.json").write_text(json.dumps(result, indent=2) + "\n")
    with open(out_dir / f"{stem}-bundles.csv", "a" if a.post_only else "w", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["file", "phase", "bytes", "entries", "seconds", "http_status",
                                           "failed_entries", "error"])
        w.writeheader()
        w.writerows(rows)
    summary = out_dir / "summary.csv"
    new = not summary.exists()
    with open(summary, "a", newline="") as fh:
        w = csv.writer(fh)
        if new:
            w.writerow(["started_utc", "dataset", "tag", "workers", "load_seconds", "patient_phase_seconds",
                        "failed_bundles", "patients", "observations", "resources_total", "db_size_bytes"])
        w.writerow([started, a.dataset, a.tag, a.workers, load_s, phase_s["patients"], len(failed),
                    counts_fhir["Patient"], counts_fhir["Observation"],
                    sum(int(v) for v in sql_counts.values()), db_bytes])

    print(json.dumps({k: result[k] for k in ("seconds", "failed_bundles", "entries_per_second", "counts_fhir",
                                             "db_size_pretty", "projection_patient_phase_seconds",
                                             "patient_count_matches_N")}, indent=2))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
