"""Statistics for the thesis analysis (scope.md §12), Python stdlib only (D-ANA-3).

  ranks             mid-ranks (ties get the mean rank)
  anova_balanced    fixed-effects full-factorial ANOVA for a balanced design (equal n per cell)
  art_anova         aligned rank transform ANOVA (Wobbrock et al. 2011) on top of it
  f_sf              upper tail of the F distribution (regularised incomplete beta)
  mann_whitney      exact two-sided Mann-Whitney U / Wilcoxon rank-sum test, exact also with ties
  holm              Holm-Bonferroni adjusted p-values
  a12, a12_ci       Vargha-Delaney A12 and a percentile bootstrap CI

The ANOVA uses the balanced-design decomposition: for a set S of factors the effect at a cell is the
inclusion-exclusion sum of marginal means, sum over T subset of S of (-1)^(|S|-|T|) mean_T. In a balanced
full factorial these effects are orthogonal, so their sums of squares are the Type I = Type III sums of squares an
OLS fit would give (checked in tests/test_fbstats.py against an independent OLS fit by normal equations).
"""
import itertools
import math
import random


# ---------------------------------------------------------------- ranks

def ranks(xs):
    """Mid-ranks, 1-based."""
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    r = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        mid = (i + j) / 2 + 1
        for k in range(i, j + 1):
            r[order[k]] = mid
        i = j + 1
    return r


# ---------------------------------------------------------------- F distribution

def _betacf(a, b, x):
    # continued fraction for the incomplete beta function (modified Lentz)
    tiny = 1e-300
    qab, qap, qam = a + b, a + 1, a - 1
    c, d = 1.0, 1 - qab * x / qap
    d = 1 / (d if abs(d) > tiny else tiny)
    h = d
    for m in range(1, 500):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1 + aa * d
        d = 1 / (d if abs(d) > tiny else tiny)
        c = 1 + aa / c
        c = c if abs(c) > tiny else tiny
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1 + aa * d
        d = 1 / (d if abs(d) > tiny else tiny)
        c = 1 + aa / c
        c = c if abs(c) > tiny else tiny
        dl = d * c
        h *= dl
        if abs(dl - 1) < 1e-15:
            break
    return h


def betainc(a, b, x):
    """Regularised incomplete beta I_x(a, b)."""
    if x <= 0:
        return 0.0
    if x >= 1:
        return 1.0
    lbt = math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)
    if x < (a + 1) / (a + b + 2):
        return math.exp(lbt) * _betacf(a, b, x) / a
    return 1 - math.exp(lbt) * _betacf(b, a, 1 - x) / b


def f_sf(f, d1, d2):
    """P(F > f) for F(d1, d2)."""
    if f <= 0 or math.isnan(f):
        return 1.0
    if math.isinf(f):
        return 0.0
    return betainc(d2 / 2, d1 / 2, d2 / (d2 + d1 * f))


# ---------------------------------------------------------------- balanced factorial ANOVA

def _effects(rows, factors, y):
    """Per-row effect estimates for every non-empty subset of factors, the cell means and checks."""
    n = len(rows)
    grand = sum(r[y] for r in rows) / n
    means = {(): {(): grand}}
    for k in range(1, len(factors) + 1):
        for S in itertools.combinations(range(len(factors)), k):
            acc = {}
            for r in rows:
                key = tuple(r[factors[i]] for i in S)
                s = acc.setdefault(key, [0.0, 0])
                s[0] += r[y]
                s[1] += 1
            means[S] = {k2: v[0] / v[1] for k2, v in acc.items()}
    eff = {}
    for k in range(1, len(factors) + 1):
        for S in itertools.combinations(range(len(factors)), k):
            col = []
            for r in rows:
                e = 0.0
                for j in range(len(S) + 1):
                    for T in itertools.combinations(S, j):
                        e += (-1) ** (len(S) - len(T)) * means[T][tuple(r[factors[i]] for i in T)]
                col.append(e)
            eff[S] = col
    full = tuple(range(len(factors)))
    cell = [means[full][tuple(r[f] for f in factors)] for r in rows]
    return eff, cell


def check_balanced(rows, factors):
    levels = [sorted({r[f] for r in rows}) for f in factors]
    counts = {}
    for r in rows:
        k = tuple(r[f] for f in factors)
        counts[k] = counts.get(k, 0) + 1
    ncell = math.prod(len(lv) for lv in levels)
    if len(counts) != ncell or len(set(counts.values())) != 1:
        raise ValueError(f"design not balanced: {len(counts)} of {ncell} cells, n per cell {sorted(set(counts.values()))}")
    return levels, next(iter(counts.values()))


def _name(factors, S):
    return ":".join(factors[i] for i in S)


def anova_balanced(rows, factors, y):
    """Full-factorial fixed-effects ANOVA. Returns {effect: dict(ss, df, F, p)} and the error term."""
    levels, _ = check_balanced(rows, factors)
    eff, cell = _effects(rows, factors, y)
    ss_err = sum((r[y] - c) ** 2 for r, c in zip(rows, cell))
    df_err = len(rows) - math.prod(len(lv) for lv in levels)
    ms_err = ss_err / df_err if df_err else float("nan")
    out = {}
    for S, col in eff.items():
        ss = sum(e * e for e in col)
        df = math.prod(len(levels[i]) - 1 for i in S)
        F = (ss / df) / ms_err if ms_err > 0 else float("inf")
        out[_name(factors, S)] = dict(ss=ss, df=df, F=F, p=f_sf(F, df, df_err))
    return out, dict(ss=ss_err, df=df_err)


def art_anova(rows, factors, y):
    """Aligned rank transform ANOVA: for each effect, align (residual + that effect's estimate), rank, run the
    full-factorial ANOVA on the ranks and keep only that effect's F. Also returns ARTool's sanity check: in the
    ANOVA of the (unranked) aligned responses, all other effects should have F ~ 0; the largest such F is reported
    per effect."""
    levels, _ = check_balanced(rows, factors)
    eff, cell = _effects(rows, factors, y)
    res = [r[y] - c for r, c in zip(rows, cell)]
    out = {}
    for S, col in eff.items():
        name = _name(factors, S)
        aligned = [a + b for a, b in zip(res, col)]
        tmp = [dict(r, _al=a) for r, a in zip(rows, aligned)]
        al_tab, _ = anova_balanced(tmp, factors, "_al")
        other = max((v["F"] for k, v in al_tab.items() if k != name), default=0.0)
        # Aligned values that are equal in exact arithmetic can differ in the last bits (sums of means taken in a
        # different order); rank them as ties, as R's ARTool does (cross-check, D-ANA-3).
        scale = max((abs(v) for v in aligned), default=0.0) or 1.0
        rk = ranks([round(v / scale, 10) for v in aligned])
        tmp = [dict(r, _rk=v) for r, v in zip(rows, rk)]
        tab, err = anova_balanced(tmp, factors, "_rk")
        ss = tab[name]["ss"]
        out[name] = dict(tab[name], df_err=err["df"], eta2p=ss / (ss + err["ss"]) if ss + err["ss"] else 0.0,
                         other_effects_max_F_aligned=other)
    return out


# ---------------------------------------------------------------- Mann-Whitney, Holm, A12

def mann_whitney(x, y):
    """Exact two-sided test: the null distribution of the rank sum of x over all C(n, m) splits of the pooled
    mid-ranks, so it stays exact with ties. Returns U (for x), p, and A12 (= U / (n m))."""
    n, m = len(x), len(y)
    rk = ranks(list(x) + list(y))
    r2 = [int(round(2 * v)) for v in rk]  # mid-ranks are multiples of 0.5
    obs = sum(r2[:n])
    # dist[k][s] = number of subsets of size k with doubled rank sum s
    dist = [dict() for _ in range(n + 1)]
    dist[0][0] = 1
    for v in r2:
        for k in range(min(n, len(r2)) - 1, -1, -1):
            for s, c in dist[k].items():
                dist[k + 1][s + v] = dist[k + 1].get(s + v, 0) + c
    tot = math.comb(n + m, n)
    mean2 = n * (n + m + 1)  # doubled mean rank sum
    dev = abs(obs - mean2)
    extreme = sum(c for s, c in dist[n].items() if abs(s - mean2) >= dev - 1e-9)
    U = obs / 2 - n * (n + 1) / 2
    return dict(U=U, p=min(1.0, extreme / tot), a12=U / (n * m), n=n, m=m)


def holm(ps):
    """Holm-Bonferroni adjusted p-values, same order as given."""
    k = len(ps)
    order = sorted(range(k), key=lambda i: ps[i])
    adj = [0.0] * k
    run = 0.0
    for rank_, i in enumerate(order):
        run = max(run, (k - rank_) * ps[i])
        adj[i] = min(1.0, run)
    return adj


def a12(x, y):
    """Vargha-Delaney A12 = P(X > Y) + 0.5 P(X = Y)."""
    gt = sum(1 for a in x for b in y if a > b)
    eq = sum(1 for a in x for b in y if a == b)
    return (gt + 0.5 * eq) / (len(x) * len(y))


def a12_ci(x, y, n_boot=5000, level=0.95, seed=20261126):
    """Percentile bootstrap CI for A12, resampling each group with replacement on its own."""
    rnd = random.Random(seed)
    vals = sorted(a12([rnd.choice(x) for _ in x], [rnd.choice(y) for _ in y]) for _ in range(n_boot))
    lo = vals[int(math.floor((1 - level) / 2 * n_boot))]
    hi = vals[min(n_boot - 1, int(math.ceil((1 + level) / 2 * n_boot)) - 1)]
    return lo, hi


# ---------------------------------------------------------------- small helpers

def median(xs):
    xs = sorted(v for v in xs if v is not None)
    if not xs:
        return None
    k = len(xs)
    return xs[k // 2] if k % 2 else (xs[k // 2 - 1] + xs[k // 2]) / 2


def mean(xs):
    xs = [v for v in xs if v is not None]
    return sum(xs) / len(xs) if xs else None


def sd(xs):
    """Sample standard deviation (n - 1); None for fewer than two values."""
    xs = [v for v in xs if v is not None]
    if len(xs) < 2:
        return None
    m = sum(xs) / len(xs)
    return math.sqrt(sum((v - m) ** 2 for v in xs) / (len(xs) - 1))


def spearman(x, y):
    rx, ry = ranks(x), ranks(y)
    mx, my = mean(rx), mean(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = math.sqrt(sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry))
    return num / den if den else float("nan")
