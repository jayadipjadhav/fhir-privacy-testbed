#!/usr/bin/env python3
"""Statistics per scope.md §12 for one host (D-ANA-1..4).

    python3 -I scripts/analysis/stats.py <host> [--campaign full] [--boot 5000]

Needs runs.json (load.py). Writes to results/<host>/analysis/:
  cells.tsv         per configuration: number of runs and the median over runs of every key metric; for the
                    metrics in SPREAD_METRICS also the mean and sample SD over runs (<metric>_avg, <metric>_sd)
  art.tsv           ART ANOVA tables (one row per analysis and effect): F, df, p, partial eta^2 of the ranks
  headline.tsv      exact Mann-Whitney U, Holm-adjusted p, A12 with 95% bootstrap CI for the headline pairs, on the
                    p95 of all requests and (ids ending /allowed) on the p95 of allowed requests only (D-ANA-7)
  correctness.tsv   oracle totals per variant and experiment (H6)
  stats.json        all of the above, read by hypotheses.py and crosshost.py

Unit of analysis: one run. ART uses blocks 1-3 only (every configuration exactly three times, so the design is
balanced, D-ANA-2); the headline tests use all ten repetitions of the 16 headline configurations.
"""
import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import fbstats as fs  # noqa: E402
from common import analysis_dir, load_runs, ok_runs, write_tsv  # noqa: E402

CELL_METRICS = ["p50", "p95", "p99", "mean", "allowed_p95", "rps", "st_tok_mean", "st_dec_med", "st_dec_mean",
                "st_dec_p95", "st_up_med", "st_up_mean", "st_post_mean", "st_post_p95", "st_chk_mean", "st_chk_med",
                "dec_ms_mean", "chk_passes_med", "cpu1k_path", "cpu1k_gateway", "cpu1k_hapi", "cpu1k_opa",
                "cpu1k_postgres", "cpu1k_k6", "mem_opa", "opa_mem_max", "mem_gateway", "mem_hapi", "k6_util"]

# Reported as mean +- SD over runs next to the median (supervisor's request for the results tables, D-ANA-8).
SPREAD_METRICS = ["p50", "p95", "p99", "allowed_p95", "rps", "dec_ms_mean", "st_post_mean", "cpu1k_path",
                  "mem_opa"]

E1 = ["variant", "dataset", "vus", "workload"]
E2 = ["variant", "size", "complexity"]

# (name, experiment, factors, filter, metric). D-ANA-2: what each hypothesis is tested with.
ART_ANALYSES = [
    ("e1-p95", "e1", E1, {}, "p95"),
    ("e1-rps", "e1", E1, {}, "rps"),
    ("h1-v0v1-p95", "e1", E1, {"variant": ["v0", "v1"]}, "p95"),
    ("h2-v1v2-p95", "e1", E1, {"variant": ["v1", "v2"]}, "p95"),
    ("h3-v2v3-p95", "e1", E1, {"variant": ["v2", "v3"]}, "p95"),
    ("h4-v3v4-p95", "e1", E1, {"variant": ["v3", "v4"]}, "p95"),
    ("h5-v2v5-p95", "e1", E1, {"variant": ["v2", "v5"]}, "p95"),
    ("h9-v0-p95", "e1", ["dataset", "vus", "workload"], {"variant": ["v0"]}, "p95"),
    ("h9-v1v3-p95", "e1", E1, {"variant": ["v1", "v3"]}, "p95"),
    ("h9-v1v4-p95", "e1", E1, {"variant": ["v1", "v4"]}, "p95"),
    ("h9-v0v5-p95", "e1", E1, {"variant": ["v0", "v5"]}, "p95"),
] + [(f"{h}-allowed", "e1", E1, {"variant": vs}, "allowed_p95")  # D-ANA-7: allowed requests only, H1-H5
       for h, vs in [("h1-v0v1", ["v0", "v1"]), ("h2-v1v2", ["v1", "v2"]), ("h3-v2v3", ["v2", "v3"]),
                     ("h4-v3v4", ["v3", "v4"]), ("h5-v2v5", ["v2", "v5"])]] + [
    ("e2-p95", "e2", E2, {}, "p95"),
    ("e2-dec", "e2", E2, {}, "dec_ms_mean"),
] + [(f"h7h8-{v}-dec", "e2", ["size", "complexity"], {"variant": [v]}, "dec_ms_mean")
     for v in ["v2", "v3", "v4", "v5"]] + [
    ("e2-opa-mem", "e2", ["variant", "size", "complexity"], {"variant": ["v3", "v4"]}, "mem_opa"),
]

# Headline pairs (scope.md §9): (id, hypothesis, a, b) with a expected to be slower (higher p95) under the
# hypothesis, so A12 > 0.5 means "in the hypothesised direction".
HEADLINE = []
for u in (1, 50):
    base = dict(exp="e1", dataset="p1000", workload="obs-search", vus=u)
    HEADLINE += [
        (f"H1-u{u}", "H1", dict(base, variant="v1"), dict(base, variant="v0")),
        (f"H2-u{u}", "H2", dict(base, variant="v2"), dict(base, variant="v1")),
        (f"H3-u{u}", "H3", dict(base, variant="v3"), dict(base, variant="v2")),
        (f"H4-u{u}", "H4", dict(base, variant="v4"), dict(base, variant="v3")),
        (f"H5-u{u}", "H5", dict(base, variant="v2"), dict(base, variant="v5")),
    ]
for v in ("v2", "v3"):
    HEADLINE.append((f"H7-{v}-size", "H7", dict(exp="e2", variant=v, policy="1000-high"),
                     dict(exp="e2", variant=v, policy="10-high")))
for pol in ("10-high", "1000-high"):
    HEADLINE.append((f"H3-e2-{pol}", "H3", dict(exp="e2", variant="v3", policy=pol),
                     dict(exp="e2", variant="v2", policy=pol)))


def cell_key(r):
    return (r["exp"], r["variant"], r["dataset"], r["workload"], r["vus"], r["policy"])


def cells(runs):
    groups = {}
    for r in runs:
        if r["status"] == "ok":
            groups.setdefault(cell_key(r), []).append(r)
    out = []
    for k, rs in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1], kv[0][2], kv[0][3], kv[0][4],
                                                        kv[1][0]["size"], kv[1][0]["complexity"])):
        c = dict(exp=k[0], variant=k[1], dataset=k[2], workload=k[3], vus=k[4], policy=k[5], size=rs[0]["size"],
                 complexity=rs[0]["complexity"], patients=rs[0]["patients"], n=len(rs),
                 headline=rs[0]["headline"])
        for m in CELL_METRICS:
            c[m] = fs.median([r.get(m) for r in rs])
        for m in SPREAD_METRICS:
            c[m + "_avg"] = fs.mean([r.get(m) for r in rs])
            c[m + "_sd"] = fs.sd([r.get(m) for r in rs])
        c["p95_min"] = min(r["p95"] for r in rs)
        c["p95_max"] = max(r["p95"] for r in rs)
        out.append(c)
    return out


def run_art(runs):
    out = []
    for name, exp, factors, flt, metric in ART_ANALYSES:
        rows = [r for r in ok_runs(runs, exp=exp) if r["block"] <= 3 and all(r[k] in v for k, v in flt.items())]
        rows = [r for r in rows if r.get(metric) is not None]
        if not rows:
            continue
        try:
            tab = fs.art_anova(rows, factors, metric)
        except ValueError as e:
            print(f"  ART {name}: skipped ({e})")
            continue
        for eff, v in tab.items():
            out.append(dict(analysis=name, metric=metric, n=len(rows), effect=eff, F=v["F"], df=v["df"],
                            df_err=v["df_err"], p=v["p"], eta2p=v["eta2p"],
                            check_other_F=v["other_effects_max_F_aligned"]))
    return out


# metric -> suffix of the test id. Each metric is its own Holm family of the same 14 tests (D-ANA-7).
HEADLINE_METRICS = {"p95": "", "allowed_p95": "/allowed"}


def run_headline(runs, boot):
    out = []
    for metric, sfx in HEADLINE_METRICS.items():
        fam = []
        for hid, hyp, a, b in HEADLINE:
            xa = [r[metric] for r in ok_runs(runs, **a) if r.get(metric) is not None]
            xb = [r[metric] for r in ok_runs(runs, **b) if r.get(metric) is not None]
            if len(xa) < 2 or len(xb) < 2:
                continue
            t = fs.mann_whitney(xa, xb)
            lo, hi = fs.a12_ci(xa, xb, n_boot=boot)
            ma, mb = fs.median(xa), fs.median(xb)
            fam.append(dict(id=hid + sfx, hypothesis=hyp, metric=metric,
                            a=a.get("variant") + ("/" + a["policy"] if "policy" in a else ""),
                            b=b.get("variant") + ("/" + b["policy"] if "policy" in b else ""), vus=a.get("vus", 10),
                            n_a=len(xa), n_b=len(xb), med_a=ma, med_b=mb, diff_ms=ma - mb, ratio=ma / mb, U=t["U"],
                            p=t["p"], a12=t["a12"], a12_lo=lo, a12_hi=hi))
        for r, p in zip(fam, fs.holm([r["p"] for r in fam])):
            r["p_holm"] = p
        out += fam
    return out


def correctness(runs):
    out = []
    for exp in ("e1", "e2"):
        for v in ["v0", "v1", "v2", "v3", "v4", "v5"]:
            rs = ok_runs(runs, exp=exp, variant=v)
            if not rs:
                continue
            tot = lambda k: sum(r.get(k) or 0 for r in rs)  # noqa: E731
            pd = tot("policy_deny")
            out.append(dict(exp=exp, variant=v, runs=len(rs), requests=tot("requests"), unauthorised=pd,
                            rejected=tot("policy_deny_rejected"),
                            rejection_rate=tot("policy_deny_rejected") / pd if pd else None,
                            min_run_rejection=min(r["rejection_rate"] for r in rs),
                            decision_errors=tot("decision_errors"), false_allow=tot("false_allow"),
                            false_deny=tot("false_deny"), other_status=tot("other_status"),
                            inspected=tot("inspected"), exposed_resources=tot("exposed_resources"),
                            exposed_elements=tot("exposed_elements"),
                            exposure_rate=tot("exposed_resources") / tot("inspected") if tot("inspected") else None,
                            bind_exceptions=tot("bind_exceptions"),
                            runs_not_ok=len([r for r in runs if r["exp"] == exp and r["variant"] == v
                                             and r["status"] != "ok"])))
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("host")
    ap.add_argument("--campaign", default="full")
    ap.add_argument("--boot", type=int, default=5000)
    a = ap.parse_args()
    runs = load_runs(a.host, a.campaign)
    out = analysis_dir(a.host, a.campaign)
    res = dict(host=a.host, campaign=a.campaign, cells=cells(runs), art=run_art(runs),
               headline=run_headline(runs, a.boot), correctness=correctness(runs))
    write_tsv(out / "cells.tsv", res["cells"])
    write_tsv(out / "art.tsv", res["art"])
    write_tsv(out / "headline.tsv", res["headline"])
    write_tsv(out / "correctness.tsv", res["correctness"])
    (out / "stats.json").write_text(json.dumps(res, indent=1) + "\n")
    worst = max((r["check_other_F"] for r in res["art"]), default=0)
    print(f"{a.host}: {len(res['cells'])} cells, {len(res['art'])} ART effects (alignment check max F {worst:.2g}), "
          f"{len(res['headline'])} headline tests -> {out}")


if __name__ == "__main__":
    main()
