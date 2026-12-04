#!/usr/bin/env python3
"""Per-hypothesis summary (H1-H9, scope.md §10) generated from the data, with the verdict rules of D-ANA-4.

    python3 -I scripts/analysis/hypotheses.py <host> [--campaign full]

Needs stats.json (stats.py). Writes results/<host>/analysis/hypotheses.{md,json}.

Verdicts are mechanical: each hypothesis has a stated rule (printed with it) over the headline tests (exact
Mann-Whitney, Holm-adjusted, alpha 0.05), the ART effects (alpha 0.05) and the per-configuration medians. A
verdict is one of: supported, partly supported, not supported, reversed (significant in the opposite direction).
The rules' thresholds are analysis choices (D-ANA-4), not part of scope.md.
"""
import argparse
import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import fbstats as fs  # noqa: E402
from common import DATASETS, LABEL, USERS, WORKLOADS, analysis_dir  # noqa: E402

ALPHA = 0.05
LITTLE = 0.05   # H2: "little" = median p95 within 5% of V1's
FLAT = 0.20     # H7: "nearly flat" = decision time at 1,000 rules within +-20% of 10 rules
GROWS = 1.5     # H7: "grows" = at least x1.5 from 10 to 1,000 rules
CPLX = 1.10     # H8: complexity "increases" decision time = high/low >= 1.1
INDEP = 0.05    # H9: overhead "independent" of dataset = change p100 -> p5000 within 5% of the baseline p95


class Ctx:
    def __init__(self, st):
        self.st = st
        self.cell = {}
        for c in st["cells"]:
            self.cell[(c["exp"], c["variant"], c["dataset"], c["workload"], c["vus"], c["policy"])] = c
        self.art = {(a["analysis"], a["effect"]): a for a in st["art"]}
        self.head = {h["id"]: h for h in st["headline"]}
        self.mode("p95")

    def mode(self, m):
        """Latency measure for H1-H5: "p95" (all requests) or "allowed_p95" (allowed requests only, D-ANA-7)."""
        self.m = m
        self.sfx = "" if m == "p95" else "/allowed"
        return self

    def an(self, analysis):
        """ART analysis name for the current measure."""
        if self.m != "p95" and analysis[:3] in ("h1-", "h2-", "h3-", "h4-", "h5-") and analysis.endswith("-p95"):
            return analysis[:-4] + "-allowed"
        return analysis

    def e1(self, v, ds, wl, u, m=None):
        c = self.cell.get(("e1", v, ds, wl, u, "10-medium"))
        return c and c.get(m or self.m)

    def e2(self, v, pol, m):
        c = self.cell.get(("e2", v, "p1000", "obs-search", 10, pol))
        return c and c.get(m)

    def sig(self, hid):
        """+1 significant in the hypothesised direction, -1 significant against it, 0 not significant."""
        h = self.head.get(hid + self.sfx)
        if not h:
            return None
        if h["p_holm"] >= ALPHA:
            return 0
        return 1 if h["a12"] > 0.5 else -1


def fmt(x, nd=3):
    if x is None:
        return "–"
    if isinstance(x, float):
        if x != 0 and (abs(x) < 10 ** -nd or abs(x) >= 1e5):
            return f"{x:.2e}"
        return f"{x:.{nd}g}" if abs(x) < 1 else f"{x:.{max(nd, len(str(int(abs(x)))))}g}"
    return str(x)


def head_line(c, hid):
    hid = hid + c.sfx
    h = c.head.get(hid)
    if not h:
        return f"- {hid}: no data"
    what = "p95" if h.get("metric", "p95") == "p95" else "allowed-only p95"
    return (f"- {hid}: {h['a']} vs {h['b']} at {h['vus']} users (n = {h['n_a']}/{h['n_b']}): median {what} "
            f"{fmt(h['med_a'])} vs {fmt(h['med_b'])} ms ({h['diff_ms']:+.3g} ms, x{h['ratio']:.3f}), "
            f"A12 = {h['a12']:.2f} [{h['a12_lo']:.2f}, {h['a12_hi']:.2f}], p = {fmt(h['p'])}, "
            f"Holm p = {fmt(h['p_holm'])}")


def art_line(c, analysis, effect):
    analysis = c.an(analysis)
    a = c.art.get((analysis, effect))
    if not a:
        return f"ART {analysis} {effect}: no data"
    return (f"ART ({analysis}) {effect}: F({a['df']}, {a['df_err']}) = {a['F']:.2f}, p = {fmt(a['p'])}, "
            f"partial eta² = {a['eta2p']:.2f}")


def art_p(c, analysis, effect):
    a = c.art.get((c.an(analysis), effect))
    return a and a["p"]


def pair_table(c, a, b, metric=None):
    """Markdown table: per E1 cell, median of a, b, difference and ratio."""
    lines = ["| workload | users | dataset | " + f"{a} | {b} | diff (ms) | ratio |", "|---|---|---|---|---|---|---|"]
    n_pos = n = 0
    for wl in WORKLOADS:
        for u in USERS:
            for ds in DATASETS:
                x, y = c.e1(a, ds, wl, u, metric), c.e1(b, ds, wl, u, metric)
                if x is None or y is None:
                    continue
                n += 1
                n_pos += x > y
                lines.append(f"| {LABEL[wl]} | {u} | {ds} | {fmt(x)} | {fmt(y)} | {x - y:+.3g} | {x / y:.3f} |")
    return lines, n_pos, n


def by_workload(c, a, b):
    """'Patient read k/9, Observation search k/9': cells where a's median p95 is above b's."""
    parts = []
    for wl in WORKLOADS:
        xs = [(c.e1(a, ds, wl, u), c.e1(b, ds, wl, u)) for u in USERS for ds in DATASETS]
        xs = [(x, y) for x, y in xs if x is not None and y is not None]
        parts.append(f"{LABEL[wl]} {sum(x > y for x, y in xs)}/{len(xs)}")
    return ", ".join(parts)


def both(sigs):
    if any(s is None for s in sigs):
        return None
    if all(s == 1 for s in sigs):
        return "all"
    if all(s == -1 for s in sigs):
        return "reversed"
    if any(s == 1 for s in sigs):
        return "some"
    return "none"


def h1(c):
    s = both([c.sig("H1-u1"), c.sig("H1-u50")])
    tab, npos, n = pair_table(c, "v1", "v0")
    verdict = {"all": "supported", "reversed": "reversed", "some": "partly supported"}.get(s, "not supported")
    return dict(id="H1", verdict=verdict,
                rule="V1 significantly slower (p95) than V0 in both headline cells (1 and 50 users, 1,000 patients, "
                     "Observation search); reversed if significantly faster in both.",
                evidence=[head_line(c, "H1-u1"), head_line(c, "H1-u50"),
                          f"- V1 p95 above V0 in {npos} of {n} Experiment 1 cells (medians): {by_workload(c, 'v1', 'v0')}. "
                          "The headline cells are Observation search only.",
                          "- " + art_line(c, "h1-v0v1-p95", "variant"),
                          "- " + art_line(c, "h1-v0v1-p95", "variant:workload"),
                          "- " + art_line(c, "h1-v0v1-p95", "variant:vus")],
                table=tab)


def h2(c):
    sigs = [c.sig("H2-u1"), c.sig("H2-u50")]
    ratios = [c.head[h + c.sfx]["ratio"] for h in ("H2-u1", "H2-u50") if h + c.sfx in c.head]
    small = ratios and all(abs(r - 1) <= LITTLE for r in ratios)
    tab, npos, n = pair_table(c, "v2", "v1")
    cells = [(c.e1("v2", ds, wl, u), c.e1("v1", ds, wl, u)) for wl in WORKLOADS for u in USERS for ds in DATASETS]
    within = sum(1 for x, y in cells if x and y and abs(x / y - 1) <= LITTLE)
    decs = [c.e1("v2", ds, wl, u, "st_dec_mean") for wl in WORKLOADS for u in USERS for ds in DATASETS]
    decs = [d for d in decs if d is not None]
    ok = not any(s == 1 for s in sigs if s is not None) and small
    return dict(id="H2", verdict="supported" if ok else "not supported",
                rule=f"V2 not significantly slower than V1 in either headline cell, and both headline median p95 "
                     f"ratios within ±{LITTLE:.0%}.",
                evidence=[head_line(c, "H2-u1"), head_line(c, "H2-u50"),
                          f"- V2/V1 median p95 within ±{LITTLE:.0%} in {within} of {len(cells)} Experiment 1 cells; "
                          f"V2 above V1 in {npos} of {n}.",
                          f"- V2 decision time (Server-Timing dec, mean per request): {fmt(min(decs) * 1000)}–"
                          f"{fmt(max(decs) * 1000)} µs over all Experiment 1 cells." if decs else "- no dec timings",
                          "- " + art_line(c, "h2-v1v2-p95", "variant")],
                table=tab)


def h3(c):
    s = both([c.sig("H3-u1"), c.sig("H3-u50")])
    widen = []
    lines = ["| workload | dataset | gap 1 user | gap 10 | gap 50 | V3 dec 1 / 10 / 50 users (ms) |",
             "|---|---|---|---|---|---|"]
    for wl in WORKLOADS:
        for ds in DATASETS:
            g = [(c.e1("v3", ds, wl, u) or 0) - (c.e1("v2", ds, wl, u) or 0) for u in USERS]
            d = [c.e1("v3", ds, wl, u, "st_dec_mean") for u in USERS]
            widen.append(g[0] < g[1] < g[2])
            lines.append(f"| {LABEL[wl]} | {ds} | " + " | ".join(f"{x:+.3g}" for x in g) + " | "
                         + " / ".join(fmt(x) for x in d) + " |")
    p_int = art_p(c, "h3-v2v3-p95", "variant:vus")
    gap_ok = all(widen) and p_int is not None and p_int < ALPHA
    if s == "all" and gap_ok:
        verdict = "supported"
    elif s in ("all", "some") or gap_ok:
        verdict = "partly supported"
    elif s == "reversed":
        verdict = "reversed"
    else:
        verdict = "not supported"
    return dict(id="H3", verdict=verdict,
                rule="V3 significantly slower than V2 in both headline cells, and the gap (median p95 V3 − V2) "
                     "grows from 1 to 10 to 50 users in every workload × dataset, with a significant ART "
                     "variant × users interaction.",
                evidence=[head_line(c, "H3-u1"), head_line(c, "H3-u50"), head_line(c, "H3-e2-10-high"),
                          head_line(c, "H3-e2-1000-high"),
                          f"- Gap widens with users in {sum(widen)} of {len(widen)} workload × dataset groups.",
                          "- " + art_line(c, "h3-v2v3-p95", "variant"),
                          "- " + art_line(c, "h3-v2v3-p95", "variant:vus")],
                table=lines)


def h4(c):
    gaps = {}
    lines = ["| workload | users | dataset | V4 − V3 p95 (ms) | V4 post mean / p95 (ms) |", "|---|---|---|---|---|"]
    for wl in WORKLOADS:
        gaps[wl] = []
        for u in USERS:
            for ds in DATASETS:
                a, b = c.e1("v4", ds, wl, u), c.e1("v3", ds, wl, u)
                if a is None or b is None:
                    continue
                gaps[wl].append(a - b)
                lines.append(f"| {LABEL[wl]} | {u} | {ds} | {a - b:+.3g} | "
                             f"{fmt(c.e1('v4', ds, wl, u, 'st_post_mean'))} / "
                             f"{fmt(c.e1('v4', ds, wl, u, 'st_post_p95'))} |")
    g_obs, g_read = fs.median(gaps["obs-search"]), fs.median(gaps["patient-read"])
    p_int = art_p(c, "h4-v3v4-p95", "variant:workload")
    p_var = art_p(c, "h4-v3v4-p95", "variant")
    post = {wl: [c.e1("v4", ds, wl, u, "st_post_p95") for u in USERS for ds in DATASETS] for wl in WORKLOADS}
    post = {wl: [x for x in v if x is not None] for wl, v in post.items()}
    post_txt = ", ".join(f"{LABEL[wl]} {fmt(min(v))}–{fmt(max(v))} ms" for wl, v in post.items() if v)
    head_slower = any(s_ == 1 for s_ in (c.sig("H4-u1"), c.sig("H4-u50")))
    if p_int is not None and p_int < ALPHA and g_obs > g_read and p_var < ALPHA:
        verdict, note = "supported", ""
    elif head_slower:
        verdict, note = "not supported", "V4 slower end to end, but not more for search"
    else:
        verdict, note = "not supported", "redaction cost visible in its own timer, too small to detect end to end"
    return dict(id="H4", verdict=verdict, note=note,
                rule="Supported if V4 is slower than V3 (ART variant effect) and the gap is larger for Observation "
                     "search than Patient read (median gap over cells, significant ART variant × workload "
                     "interaction). Otherwise not supported, described as 'V4 slower end to end, but not more for "
                     "search' when a headline test finds V4 significantly slower, else 'redaction cost visible in "
                     "its own timer, too small to detect end to end' (D-ANA-4, revised 2026-11-29).",
                evidence=[f"- Redaction time in its own timer (V4 `post` p95 over cells): {post_txt}.",
                          head_line(c, "H4-u1"), head_line(c, "H4-u50"),
                          f"- Median V4 − V3 p95 gap: Observation search {g_obs:+.3g} ms, Patient read "
                          f"{g_read:+.3g} ms.",
                          "- " + art_line(c, "h4-v3v4-p95", "variant"),
                          "- " + art_line(c, "h4-v3v4-p95", "variant:workload"),
                          "- Note: redaction applies to ~20% of requests, so `post` has median 0; use mean/p95."],
                table=lines)


def h5(c):
    s = both([c.sig("H5-u1"), c.sig("H5-u50")])
    tab, npos, n = pair_table(c, "v5", "v2")
    tab0, npos0, n0 = pair_table(c, "v5", "v0")
    verdict = {"all": "supported", "reversed": "reversed", "some": "partly supported"}.get(s, "not supported")
    ratios = [c.e1("v5", ds, wl, u) / c.e1("v0", ds, wl, u) for wl in WORKLOADS for u in USERS for ds in DATASETS
              if c.e1("v5", ds, wl, u) and c.e1("v0", ds, wl, u)]
    return dict(id="H5", verdict=verdict,
                rule="V5 significantly faster (p95) than V2 in both headline cells; reversed if significantly "
                     "slower in both.",
                evidence=[head_line(c, "H5-u1"), head_line(c, "H5-u50"),
                          f"- V5 p95 above V2 in {npos} of {n} Experiment 1 cells: {by_workload(c, 'v5', 'v2')}.",
                          f"- V5/V0 median p95 ratio over Experiment 1 cells: {fmt(min(ratios))}–{fmt(max(ratios))} "
                          f"(median {fmt(fs.median(ratios))}): V5 runs at V0's speed; the V5 − V2 gap is the "
                          "direct-HAPI path (D-HAPI-6), not the enforcement." if ratios else "",
                          "- " + art_line(c, "h5-v2v5-p95", "variant"),
                          "- " + art_line(c, "h5-v2v5-p95", "variant:vus")],
                table=tab)


def h6(c):
    rows = c.st["correctness"]
    enf = [r for r in rows if r["variant"] in ("v2", "v3", "v4", "v5")]
    ok = all(r["min_run_rejection"] == 1 and r["decision_errors"] == 0 and r["false_allow"] == 0
             and r["false_deny"] == 0 and r["other_status"] == 0 and r["runs_not_ok"] == 0 for r in enf)
    v4 = [r for r in rows if r["variant"] == "v4"]
    ok = ok and all(r["exposed_resources"] == 0 and r["exposed_elements"] == 0 and r["inspected"] > 0 for r in v4)
    lines = ["| exp | variant | runs | unauthorised | rejected | min run rejection | decision errors | inspected | "
             "exposed |", "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        lines.append(f"| {r['exp']} | {r['variant']} | {r['runs']} | {r['unauthorised']} | {r['rejected']} | "
                     f"{fmt(r['min_run_rejection'])} | {r['decision_errors']} | {r['inspected']} | "
                     f"{r['exposed_resources']} |")
    return dict(id="H6", verdict="supported" if ok else "not supported",
                rule="Every run of V2–V5 rejects 100% of the unauthorised share, with no decision errors (false "
                     "allow, false deny, other status) and no failed runs; V4 exposes no redacted element in any "
                     "inspected resource.",
                evidence=["- V0/V1 serve the unauthorised share by design (no enforcement)."], table=lines)


def ratio(c, v, num, den, m="dec_ms_mean"):
    """Median over runs-medians: at policy `num` vs `den` (lists of policies), pooled by median of cell medians."""
    a = fs.median([c.e2(v, p, m) for p in num])
    b = fs.median([c.e2(v, p, m) for p in den])
    return a, b, (a / b if a and b else None)


def size_pols(s):
    return [f"{s}-{x}" for x in ("low", "medium", "high")]


def cplx_pols(x):
    return [f"{s}-{x}" for s in (10, 100, 1000)]


def h7(c):
    lines = ["| variant | dec mean at 10 / 100 / 1,000 rules (ms) | 1,000 / 10 | ART size p |", "|---|---|---|---|"]
    res = {}
    for v in ("v2", "v3", "v4", "v5"):
        vals = [fs.median([c.e2(v, p, "dec_ms_mean") for p in size_pols(s)]) for s in (10, 100, 1000)]
        r = vals[2] / vals[0] if vals[0] else None
        res[v] = r
        lines.append(f"| {v} | " + " / ".join(fmt(x, 3) for x in vals) + f" | {fmt(r)} | "
                     f"{fmt(art_p(c, f'h7h8-{v}-dec', 'size'))} |")
    grows = all(res[v] and res[v] >= GROWS and (art_p(c, f"h7h8-{v}-dec", "size") or 1) < ALPHA for v in ("v2", "v5"))
    flat = all(res[v] and abs(res[v] - 1) <= FLAT for v in ("v3", "v4"))
    verdict = "supported" if grows and flat else "partly supported" if grows or flat else "not supported"
    mem = [fs.median([c.e2("v3", p, "mem_opa") for p in size_pols(s)]) for s in (10, 100, 1000)]
    return dict(id="H7", verdict=verdict,
                rule=f"Decision time (mean per request; V5 includes its per-resource checks) grows at least "
                     f"x{GROWS} from 10 to 1,000 rules for V2 and V5 with a significant ART size effect, and stays "
                     f"within ±{FLAT:.0%} for V3 and V4. Medians over complexities.",
                evidence=[head_line(c, "H7-v2-size"), head_line(c, "H7-v3-size"),
                          "- The end-to-end p95 headline tests above show whether size reaches the client.",
                          f"- OPA memory (V3, MiB, mean over the run) at 10 / 100 / 1,000 rules: "
                          + " / ".join(fmt(x) for x in mem),
                          "- " + art_line(c, "e2-dec", "variant:size"),
                          "- Timer resolution is 1 µs (Server-Timing in ms with three decimals)."],
                table=lines)


def h8(c):
    lines = ["| variant | high / low | 1,000 / 10 rules | ART complexity p | eta² complexity | eta² size |",
             "|---|---|---|---|---|---|"]
    holds = []
    for v in ("v2", "v3", "v4", "v5"):
        _, _, rc = ratio(c, v, cplx_pols("high"), cplx_pols("low"))
        _, _, rs = ratio(c, v, size_pols(1000), size_pols(10))
        pc = art_p(c, f"h7h8-{v}-dec", "complexity")
        ec = c.art.get((f"h7h8-{v}-dec", "complexity"), {}).get("eta2p")
        es = c.art.get((f"h7h8-{v}-dec", "size"), {}).get("eta2p")
        ok = rc is not None and rc >= CPLX and pc is not None and pc < ALPHA and rc > rs
        holds.append((v, ok))
        lines.append(f"| {v} | {fmt(rc)} | {fmt(rs)} | {fmt(pc)} | {fmt(ec, 2)} | {fmt(es, 2)} |")
    n = sum(ok for _, ok in holds)
    verdict = "supported" if n == 4 else "partly supported" if n else "not supported"
    return dict(id="H8", verdict=verdict,
                rule=f"For each of V2–V5: decision time at high complexity at least x{CPLX} that at low "
                     f"(medians over sizes) with a significant ART complexity effect, and the high/low ratio larger "
                     f"than the 1,000/10-rule ratio. Supported if all four, partly if some.",
                evidence=[f"- Holds for: {', '.join(v for v, ok in holds if ok) or 'none'}.",
                          "- " + art_line(c, "e2-dec", "complexity"), "- " + art_line(c, "e2-dec", "size")],
                table=lines)


def h9(c):
    base = {"v2": "v1", "v3": "v1", "v4": "v1", "v5": "v0"}
    lines = ["| variant (baseline) | workload | users | overhead p100 / p1000 / p5000 (ms) | change / baseline p95 |",
             "|---|---|---|---|---|"]
    within = total = 0
    for v, b in base.items():
        for wl in WORKLOADS:
            for u in USERS:
                ov = [(c.e1(v, ds, wl, u) or 0) - (c.e1(b, ds, wl, u) or 0) for ds in DATASETS]
                rel = (ov[2] - ov[0]) / c.e1(b, "p100", wl, u)
                total += 1
                within += abs(rel) <= INDEP
                lines.append(f"| {v} ({b}) | {LABEL[wl]} | {u} | " + " / ".join(f"{x:+.3g}" for x in ov)
                             + f" | {rel:+.1%} |")
    growth = ["| workload | users | V0 p95 p100 / p1000 / p5000 (ms) | p5000 / p100 |", "|---|---|---|---|"]
    grows = []
    for wl in WORKLOADS:
        for u in USERS:
            x = [c.e1("v0", ds, wl, u) for ds in DATASETS]
            grows.append(x[2] > x[0])
            growth.append(f"| {LABEL[wl]} | {u} | " + " / ".join(fmt(y) for y in x) + f" | {x[2] / x[0]:.3f} |")
    indep = within >= 0.8 * total
    pg = art_p(c, "h9-v0-p95", "dataset")
    grow_ok = all(grows) and pg is not None and pg < ALPHA
    verdict = "supported" if indep and grow_ok else "partly supported" if indep or grow_ok else "not supported"
    ev = [f"- (a) Overhead change p100 → p5000 within ±{INDEP:.0%} of the baseline's p95 in {within} of {total} "
          f"variant × workload × users groups (rule: at least 80%).",
          f"- (b) V0 p95 higher at p5000 than p100 in {sum(grows)} of {len(grows)} workload × users groups; "
          + art_line(c, "h9-v0-p95", "dataset")]
    for an in ("h2-v1v2-p95", "h9-v1v3-p95", "h9-v1v4-p95", "h9-v0v5-p95"):
        ev.append("- " + art_line(c, an, "variant:dataset"))
    return dict(id="H9", verdict=verdict,
                rule=f"(a) Enforcement overhead (median p95 minus the baseline's: V1 for V2–V4, V0 for V5) changes "
                     f"by at most ±{INDEP:.0%} of the baseline's p95 from 100 to 5,000 patients in at least 80% of "
                     f"variant × workload × users groups; (b) V0's p95 is higher at 5,000 than at 100 patients in "
                     f"every workload × users group with a significant ART dataset effect. Supported if both.",
                evidence=ev, table=lines + [""] + growth)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("host")
    ap.add_argument("--campaign", default="full")
    a = ap.parse_args()
    out = analysis_dir(a.host, a.campaign)
    st = json.loads((out / "stats.json").read_text())
    c = Ctx(st)
    hs = [f(c) for f in (h1, h2, h3, h4, h5, h6, h7, h8, h9)]
    # D-ANA-7: H1-H5 again on the p95 of allowed requests only
    c.mode("allowed_p95")
    for h, f in zip(hs, (h1, h2, h3, h4, h5)):
        r = f(c)
        h["allowed"] = dict(verdict=r["verdict"], note=r.get("note", ""), evidence=r["evidence"])
    c.mode("p95")

    def show(h):
        return h["verdict"] + (f" ({h['note']})" if h.get("note") else "")

    md = [f"# Hypotheses: {a.host} ({a.campaign})", "",
          "Generated by `scripts/analysis/hypotheses.py` from `stats.json`; do not edit. Verdict rules: D-ANA-4. "
          "Latencies are each run's p95 over all measured requests (ms), summarised as the median over runs. "
          "H1–H5 are also judged on the p95 of allowed requests only (D-ANA-7): the enforcing variants turn "
          "away ~10% of requests quickly, which pulls their all-requests p95 down.", "",
          "| H | verdict (all requests) | verdict (allowed requests only) |", "|---|---|---|"]
    md += [f"| {h['id']} | {show(h)} | {show(h['allowed']) if 'allowed' in h else '–'} |" for h in hs] + [""]
    for h in hs:
        md += [f"## {h['id']}: {show(h)}", "", f"Rule: {h['rule']}", ""] + h["evidence"] + [""] + h["table"] + [""]
        if "allowed" in h:
            md += [f"### {h['id']}, allowed requests only: {show(h['allowed'])}", ""] + h["allowed"]["evidence"] + [""]
    (out / "hypotheses.md").write_text("\n".join(md))
    (out / "hypotheses.json").write_text(json.dumps(dict(host=a.host, hypotheses=hs), indent=1) + "\n")
    for h in hs:
        print(f"  {h['id']}: {show(h)}" + (f"  | allowed only: {show(h['allowed'])}" if "allowed" in h else ""))


if __name__ == "__main__":
    main()
