#!/usr/bin/env python3
"""Build one tidy table per host and campaign: one row per run (D-ANA-1).

    python3 -I scripts/analysis/load.py <host> [--campaign full]

Reads results/<host>/campaigns/<campaign>/{plan.json, ledger.jsonl, runs/*/{*-summary.json, resources.json,
logs.jsonl}} and writes results/<host>/analysis/runs.{tsv,json}. Only the latest attempt of each seq is kept.

Columns (times in ms):
  config fields     exp variant dataset patients workload vus policy size complexity headline block rep
  latency           p50 p95 p99 p999 mean (all measured requests; the k6 headline numbers), allowed_p95,
                    allowed_mean, denied_p95
  throughput        requests rps
  oracle            decision_errors false_allow false_deny other_status policy_deny policy_deny_rejected
                    rejection_rate decision_correctness inspected exposed_resources exposed_elements exposure_rate
  Server-Timing     st_<t>_{med,p95,mean,n} for t in tok dec up post chk (absent: empty); chk_passes_med (V5)
  decision          dec_ms_mean = per-request mean decision time: dec, plus V5's per-resource checks
                    (chk mean x chk count / dec count), D-ANA-2
  resources         cpu1k_<c> = CPU-seconds per 1,000 requests for gateway hapi opa postgres k6, cpu1k_path = sum
                    of gateway+hapi+opa+postgres; cores_<c>; mem_<c> (MiB, mean) for the same; opa_mem_max;
                    k6_util (share of k6's CPU limit)
  logs              log_errors (ERROR lines over all services), bind_exceptions
  run               seconds (whole procedure), commit
"""
import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import PATIENTS, analysis_dir, campaign_dir, write_tsv  # noqa: E402

TIMERS = ["tok", "dec", "up", "post", "chk"]
CONTAINERS = {"gateway": "fhirbench-gateway-1", "hapi": "fhirbench-hapi-1", "opa": "fhirbench-opa-1",
              "postgres": "fhirbench-postgres-1", "k6": "fhirbench-k6-run"}


def pct(d, k):
    return None if not d else d.get(k)


def row_for(plan_run, entry, host, cdir):
    r = dict(host=host, seq=plan_run["seq"], block=plan_run["block"], config=plan_run["config"], exp=plan_run["exp"],
             variant=plan_run["variant"], dataset=plan_run["dataset"], patients=PATIENTS[plan_run["dataset"]],
             workload=plan_run["workload"], vus=plan_run["vus"], policy=plan_run["policy"],
             size=int(plan_run["policy"].split("-")[0]), complexity=plan_run["policy"].split("-")[1],
             headline=plan_run["headline"], status=entry["status"] if entry else "missing",
             attempt=entry and entry.get("attempt"), seconds=entry and entry.get("seconds"),
             commit=entry and entry.get("commit"))
    if not entry or entry["status"] not in ("ok", "anomaly"):
        return r
    run = cdir.parent.parent / entry["dir"]
    s = json.loads(next(run.glob("*-summary.json")).read_text())
    m, o = s["measured"], s["oracle"]
    lat, la, ld = m.get("latency_ms") or {}, m.get("latency_allowed_ms"), m.get("latency_denied_ms")
    r.update(requests=m["requests"], rps=m["rps"], p50=lat.get("med"), p95=lat.get("p(95)"), p99=lat.get("p(99)"),
             p999=lat.get("p(99.9)"), mean=lat.get("avg"), allowed_p95=pct(la, "p(95)"), allowed_mean=pct(la, "avg"),
             denied_p95=pct(ld, "p(95)"))
    for k in ["decision_errors", "false_allow", "false_deny", "other_status", "policy_deny", "policy_deny_rejected",
              "rejection_rate", "decision_correctness", "exposed_resources", "exposed_elements", "exposure_rate"]:
        r[k] = o.get(k)
    r["inspected"] = o.get("inspected_resources")
    st = m.get("server_timing_ms") or {}
    for t in TIMERS:
        d = st.get(t)
        r[f"st_{t}_med"], r[f"st_{t}_p95"] = pct(d, "med"), pct(d, "p(95)")
        r[f"st_{t}_mean"], r[f"st_{t}_n"] = pct(d, "avg"), pct(d, "count")
    r["chk_passes_med"] = pct(m.get("chk_passes"), "med")
    if r["st_dec_mean"] is not None:
        extra = (r["st_chk_mean"] or 0) * (r["st_chk_n"] or 0) / r["st_dec_n"] if r["st_dec_n"] else 0
        r["dec_ms_mean"] = r["st_dec_mean"] + extra
    else:
        r["dec_ms_mean"] = None
    rp = run / "resources.json"
    res = json.loads(rp.read_text()) if rp.is_file() else {}
    cont = res.get("containers", {})
    path = 0.0
    for short, name in CONTAINERS.items():
        c = cont.get(name)
        r[f"cpu1k_{short}"] = c and c.get("cpu_s_per_1k_requests")
        r[f"cores_{short}"] = c and c.get("cores")
        r[f"mem_{short}"] = c and c.get("mem_mib_mean")
        if c and short != "k6":
            path += c.get("cpu_s_per_1k_requests") or 0
    r["cpu1k_path"] = path if cont else None
    r["opa_mem_max"] = cont.get(CONTAINERS["opa"], {}).get("mem_mib_max")
    r["k6_util"] = res.get("k6_utilisation")
    errs = binds = 0
    lp = run / "logs.jsonl"
    if lp.is_file():
        for line in lp.read_text().splitlines():
            for v in json.loads(line).values():
                errs += v.get("error", 0)
                binds += v.get("bind_exception", 0)
    r["log_errors"], r["bind_exceptions"] = errs, binds
    return r


def build(host, campaign="full"):
    cdir = campaign_dir(host, campaign)
    if not (cdir / "plan.json").is_file():
        sys.exit(f"no campaign at {cdir}")
    plan = json.loads((cdir / "plan.json").read_text())
    latest = {}
    for line in (cdir / "ledger.jsonl").read_text().splitlines():
        if line.strip():
            e = json.loads(line)
            latest[e["seq"]] = e
    rows = [row_for(p, latest.get(p["seq"]), host, cdir) for p in plan["runs"]]
    # repetition index within each configuration, in run order
    seen = {}
    for r in sorted(rows, key=lambda x: x["seq"]):
        seen[r["config"]] = seen.get(r["config"], 0) + 1
        r["rep"] = seen[r["config"]]
    return plan, rows


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("host")
    ap.add_argument("--campaign", default="full")
    a = ap.parse_args()
    plan, rows = build(a.host, a.campaign)
    out = analysis_dir(a.host, a.campaign)
    cols = []
    for r in rows:
        cols += [k for k in r if k not in cols]
    write_tsv(out / "runs.tsv", rows, cols)
    meta = {k: plan[k] for k in ("campaign", "host", "seed", "reps", "headline_reps", "warmup", "duration", "commit")}
    (out / "runs.json").write_text(json.dumps(dict(meta=meta, runs=rows), indent=1) + "\n")
    st = {}
    for r in rows:
        st[r["status"]] = st.get(r["status"], 0) + 1
    print(f"{a.host}/{a.campaign}: {len(rows)} runs {st} -> {out.relative_to(out.parents[2])}/runs.{{tsv,json}}")


if __name__ == "__main__":
    main()
