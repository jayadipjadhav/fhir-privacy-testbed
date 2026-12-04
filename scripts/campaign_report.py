#!/usr/bin/env python3
"""One line per completed run of a campaign, plus the checks the pilot is for (scope.md §4 "validated in the pilot").

    python3 -I scripts/campaign_report.py <campaign> [<campaign> ...] [--tsv out.tsv]

Per run: throughput, p50/p95/p99, oracle (errors, rejected/denied, exposed/inspected), Server-Timing p95s,
cores per container and k6's CPU use, run time. Then:
  warm-up   p95 of each 10 s window relative to the measured phase's p95 (last warm-up window and first measured
            window should be close to 1.0 if the warm-up is long enough), and drift inside the measured phase
            (last window vs first)
  k6        runs where k6 used >= 70% of its CPU
  errors    any status other than 200/403, decision error, exposure, BindException
  logs      ERROR lines (HAPI pool timeouts show up here)
  timing    seconds per run (whole procedure) by configuration group
Stdlib only.
"""
import json
import os
import pathlib
import statistics
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent


def load(campaign):
    host = os.environ.get("FHIRBENCH_HOST") or (ROOT / ".host").read_text().strip()
    d = ROOT / "results" / host / "campaigns" / campaign
    ledger = [json.loads(x) for x in (d / "ledger.jsonl").read_text().splitlines() if x.strip()]
    plan = {r["seq"]: r for r in json.loads((d / "plan.json").read_text())["runs"]}
    rows = []
    for e in ledger:
        if e["status"] not in ("ok", "anomaly"):
            rows.append(dict(e=e, r=plan[e["seq"]], s=None, res=None, logs={}))
            continue
        run = ROOT / "results" / host / e["dir"]
        s = json.loads(next(run.glob("*-summary.json")).read_text())
        res = json.loads((run / "resources.json").read_text()) if (run / "resources.json").is_file() else None
        logs = {}
        if (run / "logs.jsonl").is_file():
            for line in (run / "logs.jsonl").read_text().splitlines():
                logs.update(json.loads(line))
        rows.append(dict(e=e, r=plan[e["seq"]], s=s, res=res, logs=logs))
    return rows


def short(name):
    return name.replace("fhirbench-", "").replace("-1", "").replace("-run", "")


def main():
    args = sys.argv[1:]
    tsv = None
    if "--tsv" in args:
        i = args.index("--tsv")
        tsv = args[i + 1]
        del args[i:i + 2]
    rows = [x for c in args for x in load(c)]
    lines = []
    hdr = ["config", "status", "rps", "p50", "p95", "p99", "err", "rej", "exp", "st_p95", "cores", "k6", "secs"]
    lines.append(hdr)
    for x in rows:
        e, s, res = x["e"], x["s"], x["res"]
        if s is None:
            lines.append([e["config"], e["status"], "", "", "", "", "", "", "", "", "", "", str(e["seconds"])])
            continue
        m, o = s["measured"], s["oracle"]
        lat = m["latency_ms"] or {}
        st = " ".join(f"{k}={v['p(95)']}" for k, v in (m.get("server_timing_ms") or {}).items())
        cores = res and " ".join(f"{short(n)}={c['cores']}" for n, c in res["containers"].items()
                                 if c.get("cores") and short(n) not in ("keycloak", "sampler", "k6"))
        lines.append([e["config"], e["status"], f"{m['rps']:.0f}", str(lat.get("med")), str(lat.get("p(95)")),
                      str(lat.get("p(99)")), str(o["decision_errors"]), f"{o['policy_deny_rejected']}/{o['policy_deny']}",
                      f"{o['exposed_resources']}/{o['inspected_resources']}", st, cores or "",
                      str(res and res.get("k6_utilisation")), f"{e['seconds']:.0f}"])
    if tsv:
        pathlib.Path(tsv).write_text("\n".join("\t".join(l) for l in lines) + "\n")
    for l in lines:
        print("  ".join(l))

    ok = [x for x in rows if x["s"]]
    print("\n== warm-up and drift: window p95 / measured p95 (warm-up windows w0.., measured m0..)")
    worst = []
    for x in ok:
        s = x["s"]
        p95 = (s["measured"]["latency_ms"] or {}).get("p(95)")
        wins = [w for w in s.get("windows", []) if w["requests"] >= 50]
        if not p95 or not wins:
            continue
        ratios = [(("w" if w["phase"] == "warmup" else "m") + str(w["win"]), w["p95"] / p95, w["rps"]) for w in wins]
        mw = [r for r in ratios if r[0].startswith("m")]
        ww = [r for r in ratios if r[0].startswith("w")]
        drift = mw[-1][1] / mw[0][1] if len(mw) > 1 else 1
        worst.append((max(abs(mw[0][1] - 1), abs(drift - 1)), x["e"]["config"], ratios))
    worst.sort(reverse=True)
    for score, cfg, ratios in worst[:12]:
        print(f"  {cfg:44s} " + " ".join(f"{n}:{r:.2f}" for n, r, _ in ratios))
    print("\n== k6 CPU >= 70% of its limit")
    for x in ok:
        u = x["res"] and x["res"].get("k6_utilisation")
        if u is not None and u >= 0.7:
            print(f"  {x['e']['config']:44s} k6 {u:.0%}  {x['s']['measured']['rps']:.0f} req/s")
    print("\n== errors, exposure, anomalies")
    for x in rows:
        if x["e"]["status"] != "ok":
            print(f"  {x['e']['config']:44s} {x['e']['status']}: {'; '.join(x['e']['notes'])}")
    print("\n== ERROR log lines by service")
    for x in ok:
        errs = {k: v["error"] for k, v in x["logs"].items() if v.get("error")}
        if errs:
            print(f"  {x['e']['config']:44s} {errs}")
    print("\n== seconds per run (whole procedure)")
    secs = [x["e"]["seconds"] for x in rows]
    if secs:
        print(f"  mean {statistics.mean(secs):.0f} s, min {min(secs):.0f}, max {max(secs):.0f}; "
              f"544 runs at the mean: {544 * statistics.mean(secs) / 3600:.1f} h")
        by_ds = {}
        for x in rows:
            by_ds.setdefault(x["r"]["dataset"], []).append(x["e"]["seconds"])
        print("  by dataset: " + ", ".join(f"{d} {statistics.mean(v):.0f} s" for d, v in sorted(by_ds.items())))


if __name__ == "__main__":
    main()
