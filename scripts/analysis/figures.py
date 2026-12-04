#!/usr/bin/env python3
"""Thesis figures as SVG, written directly (no plotting library; D-ANA-5).

    python3 -I scripts/analysis/figures.py <host> [--campaign full]

Needs stats.json (stats.py). Writes results/<host>/analysis/figures/:
  e1-p95-<workload>.svg         p95 latency by variant × users, one panel per dataset (log y; median over runs,
                                whisker = min-max over runs)
  e1-rps-<workload>.svg         throughput, same layout
  components-<workload>.svg     stacked mean component times per variant (1,000 patients), one panel per user level;
                                "other" = client mean minus the components (network, body transfer, client)
  e2-decision.svg               decision time vs policy size (log x, log y) per variant, one panel per complexity
  e2-p95.svg                    p95 vs policy size per variant, V0/V1 as dashed reference lines (scope.md §8)
  e2-opa-memory.svg             OPA memory vs policy size, V3 and V4, one line per complexity
  correctness.svg               H6 table
Colours: validated categorical palette, fixed order V0..V5; every line also has its own marker shape and a direct
label, so identity never rests on colour alone. Each mark carries a <title> tooltip.
"""
import argparse
import json
import math
import pathlib
import sys
from xml.sax.saxutils import escape

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from common import DATASETS, LABEL, USERS, VARIANTS, WORKLOADS, analysis_dir  # noqa: E402

COLOR = {"v0": "#2a78d6", "v1": "#eb6834", "v2": "#1baf7a", "v3": "#eda100", "v4": "#e87ba4", "v5": "#008300"}
MARKER = {"v0": "circle", "v1": "square", "v2": "diamond", "v3": "triangle", "v4": "tri-down", "v5": "cross"}
COMP = [("tok", "token", "#2a78d6"), ("dec", "decision", "#eb6834"), ("chk", "V5 per-resource checks", "#e87ba4"),
        ("up", "upstream FHIR", "#1baf7a"), ("post", "post-processing", "#eda100"), ("rest", "other", "#c3c2b7")]
CPLX_RAMP = {"low": "#86b6ef", "medium": "#3987e5", "high": "#184f95"}
INK, INK2, GRID, SURF = "#1f1f1e", "#5f5e58", "#e6e5e0", "#ffffff"
FONT = "font-family='Helvetica, Arial, sans-serif'"


def t(x, y, s, size=11, anchor="start", color=INK, weight="normal", extra=""):
    return (f"<text x='{x:.1f}' y='{y:.1f}' font-size='{size}' text-anchor='{anchor}' fill='{color}' "
            f"font-weight='{weight}' {extra}>{escape(str(s))}</text>")


def marker(kind, x, y, color, tip, r=4.5):
    title = f"<title>{escape(tip)}</title>"
    st = f"fill='{color}' stroke='{SURF}' stroke-width='1.5'"
    if kind == "circle":
        return f"<circle cx='{x:.1f}' cy='{y:.1f}' r='{r}' {st}>{title}</circle>"
    if kind == "square":
        return f"<rect x='{x - r:.1f}' y='{y - r:.1f}' width='{2 * r}' height='{2 * r}' rx='1' {st}>{title}</rect>"
    if kind == "diamond":
        r *= 1.3
        pts = [(x, y - r), (x + r, y), (x, y + r), (x - r, y)]
    elif kind == "triangle":
        r *= 1.2
        pts = [(x, y - r), (x + r, y + r * 0.8), (x - r, y + r * 0.8)]
    elif kind == "tri-down":
        r *= 1.2
        pts = [(x, y + r), (x + r, y - r * 0.8), (x - r, y - r * 0.8)]
    else:  # cross
        a, b = r * 1.1, r * 0.4
        pts = [(x - b, y - a), (x + b, y - a), (x + b, y - b), (x + a, y - b), (x + a, y + b), (x + b, y + b),
               (x + b, y + a), (x - b, y + a), (x - b, y + b), (x - a, y + b), (x - a, y - b), (x - b, y - b)]
    return (f"<polygon points='{' '.join(f'{px:.1f},{py:.1f}' for px, py in pts)}' {st}>{title}</polygon>")


class Scale:
    def __init__(self, lo, hi, a, b, log=False):
        self.log, self.a, self.b = log, a, b
        if log:
            lo, hi = math.log10(lo), math.log10(hi)
        if hi == lo:
            hi = lo + 1
        self.lo, self.hi = lo, hi

    def __call__(self, v):
        if self.log:
            v = math.log10(v)
        return self.a + (v - self.lo) / (self.hi - self.lo) * (self.b - self.a)


def nice_ticks(lo, hi, log, n=5):
    if log:
        ticks = []
        for e in range(math.floor(math.log10(lo)), math.ceil(math.log10(hi)) + 1):
            for m in (1, 2, 5):
                v = m * 10 ** e
                if lo <= v <= hi:
                    ticks.append(v)
        if len(ticks) > 7:
            ticks = [v for v in ticks if str(v).lstrip("0.").startswith("1")]
        return ticks
    step = 10 ** math.floor(math.log10((hi - lo) / n or 1))
    for m in (1, 2, 2.5, 5, 10):
        if (hi - lo) / (step * m) <= n:
            step *= m
            break
    v = math.ceil(lo / step) * step
    out = []
    while v <= hi + 1e-12:
        out.append(round(v, 10))
        v += step
    return out


def fmt_tick(v):
    if v == 0:
        return "0"
    if abs(v) >= 1000:
        return f"{v:,.0f}"
    if abs(v) >= 1:
        return f"{v:g}"
    return f"{v:.3g}"


def spread(labels, gap=11):
    """Push direct labels apart vertically (labels: list of [y, ...]); keeps order."""
    labels.sort(key=lambda l: l[0])
    before = sum(l[0] for l in labels)
    for i in range(1, len(labels)):
        if labels[i][0] - labels[i - 1][0] < gap:
            labels[i][0] = labels[i - 1][0] + gap
    shift = (sum(l[0] for l in labels) - before) / len(labels) if labels else 0
    for l in labels:  # re-centre the stack on the lines it labels
        l[0] -= shift
    return labels


def line_panel(x0, y0, w, h, title, xs, xlog, series, ylog, ylabel, xlabel, ylim=None, refs=(), xticks=None):
    """series: list of dict(key, label, color, marker, points=[(x, y, lo, hi, tip)], dash). Returns SVG parts."""
    ys = [p[k] for s in series for p in s["points"] for k in (1, 2, 3) if p[k] is not None]
    ys += [r["y"] for r in refs]
    if not ys:
        return [t(x0 + w / 2, y0 + h / 2, "no data", anchor="middle", color=INK2)]
    lo, hi = ylim or (min(ys), max(ys))
    if ylog:
        lo, hi = lo / 1.25, hi * 1.25
    else:
        pad = (hi - lo) * 0.08 or 1
        lo, hi = max(0, lo - pad) if lo >= 0 else lo - pad, hi + pad
    pl, pr, pt, pb = 52, 82, 24, 38
    X = Scale(min(xs), max(xs), x0 + pl + 10, x0 + w - pr, xlog)
    Y = Scale(lo, hi, y0 + h - pb, y0 + pt, ylog)
    o = [t(x0 + pl, y0 + 14, title, 12, weight="bold")]
    for v in nice_ticks(lo, hi, ylog):
        yy = Y(v)
        o.append(f"<line x1='{x0 + pl}' x2='{x0 + w - pr + 6}' y1='{yy:.1f}' y2='{yy:.1f}' stroke='{GRID}'/>")
        o.append(t(x0 + pl - 6, yy + 3.5, fmt_tick(v), 10, "end", INK2))
    for v in (xticks or xs):
        o.append(t(X(v), y0 + h - pb + 15, fmt_tick(v), 10, "middle", INK2))
    o.append(f"<line x1='{x0 + pl}' x2='{x0 + w - pr + 6}' y1='{y0 + h - pb}' y2='{y0 + h - pb}' stroke='{INK2}'/>")
    o.append(t(x0 + pl + (w - pl - pr) / 2, y0 + h - 6, xlabel, 10, "middle", INK2))
    o.append(t(x0 + 12, y0 + pt + (h - pt - pb) / 2, ylabel, 10, "middle", INK2,
               extra=f"transform='rotate(-90 {x0 + 12} {y0 + pt + (h - pt - pb) / 2:.1f})'"))
    labels = []
    for r in refs:
        yy = Y(r["y"])
        o.append(f"<line x1='{x0 + pl}' x2='{x0 + w - pr}' y1='{yy:.1f}' y2='{yy:.1f}' stroke='{r['color']}' "
                 f"stroke-width='1.5' stroke-dasharray='5 4'><title>{escape(r['tip'])}</title></line>")
        labels.append([yy + 3.5, r["label"], x0 + w - pr + 4])
    for s in series:
        pts = [p for p in s["points"] if p[1] is not None]
        if not pts:
            continue
        for p in pts:
            if p[2] is not None and p[3] is not None and p[3] > p[2]:
                o.append(f"<line x1='{X(p[0]):.1f}' x2='{X(p[0]):.1f}' y1='{Y(p[2]):.1f}' y2='{Y(p[3]):.1f}' "
                         f"stroke='{s['color']}' stroke-width='1' opacity='0.7'/>")
        d = " ".join(f"{'M' if i == 0 else 'L'}{X(p[0]):.1f},{Y(p[1]):.1f}" for i, p in enumerate(pts))
        dash = " stroke-dasharray='5 4'" if s.get("dash") else ""
        o.append(f"<path d='{d}' fill='none' stroke='{s['color']}' stroke-width='2'{dash} stroke-linejoin='round'/>")
        for p in pts:
            o.append(marker(s["marker"], X(p[0]), Y(p[1]), s["color"], p[4]))
        labels.append([Y(pts[-1][1]) + 3.5, s["label"], X(pts[-1][0]) + 9])
    for yy, lab, xx in spread(labels):
        o.append(t(xx, yy, lab, 10, color=INK))
    return o


def legend(x, y, items):
    """items: (label, color, marker or 'rect' or 'dash')."""
    o, cx = [], x
    for lab, col, mk in items:
        if mk == "rect":
            o.append(f"<rect x='{cx}' y='{y - 9}' width='12' height='10' rx='2' fill='{col}'/>")
        elif mk == "dash":
            o.append(f"<line x1='{cx}' x2='{cx + 14}' y1='{y - 4}' y2='{y - 4}' stroke='{col}' stroke-width='2' "
                     f"stroke-dasharray='4 3'/>")
        else:
            o.append(f"<line x1='{cx - 2}' x2='{cx + 14}' y1='{y - 4}' y2='{y - 4}' stroke='{col}' stroke-width='2'/>")
            o.append(marker(mk, cx + 6, y - 4, col, lab, 4))
        o.append(t(cx + 18, y, lab, 11))
        cx += 26 + 6.2 * len(lab)
    return o


def svg(w, h, parts, title, desc):
    return (f"<svg xmlns='http://www.w3.org/2000/svg' width='{w}' height='{h}' viewBox='0 0 {w} {h}' {FONT}>"
            f"<title>{escape(title)}</title><desc>{escape(desc)}</desc>"
            f"<rect width='{w}' height='{h}' fill='{SURF}'/>" + "".join(parts) + "</svg>\n")


class Cells:
    def __init__(self, st):
        self.c = {(c["exp"], c["variant"], c["dataset"], c["workload"], c["vus"], c["policy"]): c for c in st["cells"]}

    def e1(self, v, ds, wl, u):
        return self.c.get(("e1", v, ds, wl, u, "10-medium"))

    def e2(self, v, pol):
        return self.c.get(("e2", v, "p1000", "obs-search", 10, pol))


def fig_e1(C, wl, metric, host):
    W, H = 1080, 400
    parts = []
    ylab = "p95 latency (ms, log)" if metric == "p95" else "throughput (req/s)"
    for i, ds in enumerate(DATASETS):
        series = []
        for v in VARIANTS:
            pts = []
            for u in USERS:
                c = C.e1(v, ds, wl, u)
                if not c:
                    continue
                y = c[metric]
                lo, hi = (c["p95_min"], c["p95_max"]) if metric == "p95" else (None, None)
                tip = f"{LABEL[v]}, {ds}, {u} users: {metric} {y:.4g}" + (f" (runs {lo:.4g}–{hi:.4g}, n={c['n']})"
                                                                         if lo is not None else f" (n={c['n']})")
                pts.append((u, y, lo, hi, tip))
            series.append(dict(key=v, label=v.upper(), color=COLOR[v], marker=MARKER[v], points=pts))
        parts += line_panel(i * W / 3, 30, W / 3, H - 40, f"{int(ds[1:]):,} patients", USERS, True, series,
                            metric == "p95", ylab, "concurrent users (log)")
    parts += legend(60, 18, [(LABEL[v], COLOR[v], MARKER[v]) for v in VARIANTS])
    what = "p95 latency" if metric == "p95" else "throughput"
    return svg(W, H, parts, f"Experiment 1: {what}, {LABEL[wl]} ({host})",
               f"Median over runs of each run's {what}; whiskers show min to max over runs.")


def fig_components(C, wl, host):
    W, H = 1080, 330
    parts = []
    vs = ["v0", "v1", "v2", "v3", "v4", "v5"]
    pw = W / 3
    for i, u in enumerate(USERS):
        x0, y0 = i * pw, 40
        rows = []
        for v in vs:
            c = C.e1(v, "p1000", wl, u)
            if not c:
                continue
            seg = [(k, c.get(f"st_{k}_mean") or 0) for k, _, _ in COMP if k != "rest"]
            # chk is per allowed request; scale to per request like dec_ms_mean does
            seg = [(k, (c["dec_ms_mean"] - (c["st_dec_mean"] or 0)) if k == "chk" and c.get("dec_ms_mean") is not None
                    else val) for k, val in seg]
            rest = max(0.0, (c["mean"] or 0) - sum(val for _, val in seg))
            rows.append((v, seg + [("rest", rest)], c["mean"]))
        mx = max(r[2] for r in rows) * 1.05
        pl, pr = 44, 46
        X = Scale(0, mx, x0 + pl, x0 + pw - pr)
        parts.append(t(x0 + pl, y0 - 8, f"{u} user{'s' if u > 1 else ''} (1,000 patients)", 12, weight="bold"))
        bh, gap = 26, 9
        for v_ in nice_ticks(0, mx, False, 4):
            xx = X(v_)
            parts.append(f"<line x1='{xx:.1f}' x2='{xx:.1f}' y1='{y0}' y2='{y0 + len(rows) * (bh + gap)}' "
                         f"stroke='{GRID}'/>")
            parts.append(t(xx, y0 + len(rows) * (bh + gap) + 13, fmt_tick(v_), 10, "middle", INK2))
        parts.append(t(x0 + pl + (pw - pl - pr) / 2, y0 + len(rows) * (bh + gap) + 28,
                       "mean time per request (ms)", 10, "middle", INK2))
        for j, (v, seg, total) in enumerate(rows):
            yy = y0 + j * (bh + gap)
            parts.append(t(x0 + pl - 6, yy + bh / 2 + 4, v.upper(), 11, "end"))
            cx = X(0)
            for k, val in seg:
                if val <= 0:
                    continue
                wpx = X(val) - X(0)
                col = dict((a, cc) for a, _, cc in COMP)[k]
                name = dict((a, nn) for a, nn, _ in COMP)[k]
                parts.append(f"<rect x='{cx:.1f}' y='{yy}' width='{max(wpx - 1, 0.8):.1f}' height='{bh}' fill='{col}'>"
                             f"<title>{escape(f'{LABEL[v]}, {u} users: {name} {val:.4g} ms')}</title></rect>")
                cx += wpx
            parts.append(t(cx + 4, yy + bh / 2 + 4, f"{total:.3g}", 10, color=INK2))
    parts += legend(60, 18, [(n, c, "rect") for _, n, c in COMP])
    return svg(W, H, parts, f"Component times, {LABEL[wl]} ({host})",
               "Mean per request from Server-Timing; other = client mean minus the components (network, body "
               "transfer after headers, client). V0 has no timers. V5's dec is the incoming decision and chk its "
               "per-resource passes.")


def fig_e2(C, metric, host, ylog, ylab, title, refs_from_e1=False):
    W, H = 1080, 400
    parts = []
    sizes = [10, 100, 1000]
    for i, cx in enumerate(["low", "medium", "high"]):
        series = []
        for v in ["v2", "v3", "v4", "v5"]:
            pts = []
            for s in sizes:
                c = C.e2(v, f"{s}-{cx}")
                if not c or c.get(metric) is None:
                    continue
                y = c[metric]
                lo, hi = (c["p95_min"], c["p95_max"]) if metric == "p95" else (None, None)
                pts.append((s, y, lo, hi, f"{LABEL[v]}, {s} rules, {cx}: {y:.4g} (n={c['n']})"))
            series.append(dict(key=v, label=v.upper(), color=COLOR[v], marker=MARKER[v], points=pts))
        refs = []
        if refs_from_e1:
            for v in ("v0", "v1"):
                c = C.e1(v, "p1000", "obs-search", 10)
                if c:
                    refs.append(dict(y=c[metric], color=COLOR[v], label=v.upper(),
                                     tip=f"{LABEL[v]} (Experiment 1, same settings): {c[metric]:.4g}"))
        parts += line_panel(i * W / 3, 30, W / 3, H - 40, f"{cx} complexity", sizes, True, series, ylog, ylab,
                            "policy size (rules, log)", refs=refs)
    items = [(LABEL[v], COLOR[v], MARKER[v]) for v in ["v2", "v3", "v4", "v5"]]
    if refs_from_e1:
        items += [(LABEL[v] + " (ref.)", COLOR[v], "dash") for v in ("v0", "v1")]
    parts += legend(60, 18, items)
    return svg(W, H, parts, f"{title} ({host})", "Experiment 2: 1,000 patients, Observation search, 10 users. "
               "Median over runs.")


def fig_opa_mem(C, host):
    W, H = 720, 380
    parts = []
    sizes = [10, 100, 1000]
    for i, v in enumerate(["v3", "v4"]):
        series = []
        for cx in ["low", "medium", "high"]:
            pts = []
            for s in sizes:
                c = C.e2(v, f"{s}-{cx}")
                if c and c.get("mem_opa") is not None:
                    pts.append((s, c["mem_opa"], None, None, f"{LABEL[v]}, {s} rules, {cx}: {c['mem_opa']:.1f} MiB"))
            series.append(dict(key=cx, label=cx, color=CPLX_RAMP[cx], marker="circle", points=pts))
        parts += line_panel(i * W / 2, 30, W / 2, H - 40, LABEL[v], sizes, True, series, False,
                            "OPA memory (MiB, mean over run)", "policy size (rules, log)")
    parts += legend(60, 18, [(f"{cx} complexity", CPLX_RAMP[cx], "circle") for cx in CPLX_RAMP])
    return svg(W, H, parts, f"OPA memory vs policy size ({host})", "cgroup memory of the OPA container, mean over the "
               "measured minute, median over runs.")


def fig_correctness(st, host):
    rows = st["correctness"]
    cols = [("exp", "exp"), ("variant", "variant"), ("runs", "runs"), ("unauthorised", "unauthorised"),
            ("rejected", "rejected"), ("rejection_rate", "rejection"), ("decision_errors", "decision errors"),
            ("inspected", "inspected"), ("exposed_elements", "exposed elements")]
    cw = [50, 64, 50, 104, 90, 80, 112, 100, 120]
    W, rh = sum(cw) + 40, 24
    H = 60 + rh * (len(rows) + 1)
    parts = [t(20, 24, "H6: enforcement correctness (oracle totals over all runs)", 13, weight="bold")]
    y = 52
    x = 20
    for (k, lab), w in zip(cols, cw):
        parts.append(t(x + (w - 8 if k not in ("exp", "variant") else 0), y, lab, 11,
                       "end" if k not in ("exp", "variant") else "start", INK2, "bold"))
        x += w
    parts.append(f"<line x1='20' x2='{W - 20}' y1='{y + 7}' y2='{y + 7}' stroke='{INK2}'/>")
    for r in rows:
        y += rh
        x = 20
        for k, w in zip([c[0] for c in cols], cw):
            v = r.get(k)
            if k == "rejection_rate":
                s = "n/a (no enforcement)" if r["variant"] in ("v0", "v1") else f"{v:.0%}" if v is not None else "–"
                s = "–" if r["variant"] in ("v0", "v1") else s
            elif k == "variant":
                s = v.upper()
            elif isinstance(v, int):
                s = f"{v:,}"
            else:
                s = str(v)
            right = k not in ("exp", "variant")
            parts.append(t(x + (w - 8 if right else 0), y, s, 11, "end" if right else "start"))
            x += w
        parts.append(f"<line x1='20' x2='{W - 20}' y1='{y + 8}' y2='{y + 8}' stroke='{GRID}'/>")
    return svg(W, H + 10, parts, f"Correctness ({host})", "V0/V1 do not enforce: their unauthorised share is served "
               "by design.")


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("host")
    ap.add_argument("--campaign", default="full")
    a = ap.parse_args()
    out = analysis_dir(a.host, a.campaign)
    st = json.loads((out / "stats.json").read_text())
    C = Cells(st)
    fd = out / "figures"
    fd.mkdir(exist_ok=True)
    figs = {}
    for wl in WORKLOADS:
        figs[f"e1-p95-{wl}.svg"] = fig_e1(C, wl, "p95", a.host)
        figs[f"e1-rps-{wl}.svg"] = fig_e1(C, wl, "rps", a.host)
        figs[f"components-{wl}.svg"] = fig_components(C, wl, a.host)
    figs["e2-decision.svg"] = fig_e2(C, "dec_ms_mean", a.host, True, "decision time per request (ms, log)",
                                     "Decision time vs policy size")
    figs["e2-p95.svg"] = fig_e2(C, "p95", a.host, False, "p95 latency (ms)", "p95 latency vs policy size",
                                refs_from_e1=True)
    figs["e2-opa-memory.svg"] = fig_opa_mem(C, a.host)
    figs["correctness.svg"] = fig_correctness(st, a.host)
    for name, s in figs.items():
        (fd / name).write_text(s)
    print(f"{a.host}: {len(figs)} figures -> {fd}")


if __name__ == "__main__":
    main()
