#!/usr/bin/env python3
"""Checks for scripts/analysis/fbstats.py (D-ANA-3). Run: python3 -I tests/test_fbstats.py

Each statistic is checked against an independent computation:
  F tail          numerical integration of the F density (Simpson)
  ANOVA           OLS fits by normal equations with sum-to-zero coding: SS(effect) = RSS(model without the
                  effect's columns) - RSS(full model), i.e. Type III; equal to Type I here because the design is
                  balanced
  ART             one factor: ART = ANOVA on ranks of y (alignment reduces to y - grand mean); two and three
                  factors: aligned responses carry only their own effect (ARTool's check, F of others ~ 0) and
                  the aligned ANOVA's effect SS equals the raw data's
  Mann-Whitney    brute-force enumeration of all splits, with and without ties; complete separation at 10 vs 10
                  gives p = 2 / C(20, 10)
  Holm, A12       small hand examples
"""
import itertools
import math
import pathlib
import random
import sys
import unittest

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "analysis"))
import fbstats as fs  # noqa: E402


def f_pdf(x, d1, d2):
    return math.exp(0.5 * d1 * math.log(d1 * x) + 0.5 * d2 * math.log(d2) - 0.5 * (d1 + d2) * math.log(d1 * x + d2)
                    - (math.lgamma(d1 / 2) + math.lgamma(d2 / 2) - math.lgamma((d1 + d2) / 2))) / x


def simpson(f, a, b, n=20000):
    h = (b - a) / n
    return h / 3 * (f(a) + f(b) + sum((4 if i % 2 else 2) * f(a + i * h) for i in range(1, n)))


def solve(A, b):
    n = len(A)
    M = [row[:] + [v] for row, v in zip(A, b)]
    for c in range(n):
        p = max(range(c, n), key=lambda r: abs(M[r][c]))
        M[c], M[p] = M[p], M[c]
        for r in range(n):
            if r != c and M[r][c]:
                f = M[r][c] / M[c][c]
                M[r] = [a - f * b2 for a, b2 in zip(M[r], M[c])]
    return [M[i][n] / M[i][i] for i in range(n)]


def ols_rss(X, y):
    k = len(X[0])
    XtX = [[sum(r[i] * r[j] for r in X) for j in range(k)] for i in range(k)]
    Xty = [sum(r[i] * v for r, v in zip(X, y)) for i in range(k)]
    beta = solve(XtX, Xty)
    return sum((v - sum(b * x for b, x in zip(beta, r))) ** 2 for r, v in zip(X, y))


def design(rows, factors, drop=None):
    """Sum-to-zero coded design matrix with all interactions, optionally without one effect's columns."""
    levels = [sorted({r[f] for r in rows}) for f in factors]

    def codes(i, v):
        lv = levels[i]
        return [(1.0 if v == l else -1.0 if v == lv[-1] else 0.0) for l in lv[:-1]]

    X = []
    for r in rows:
        row = [1.0]
        for k in range(1, len(factors) + 1):
            for S in itertools.combinations(range(len(factors)), k):
                if S == drop:
                    continue
                for combo in itertools.product(*[codes(i, r[factors[i]]) for i in S]):
                    row.append(math.prod(combo))
        X.append(row)
    return X


def make_rows(levels, n, gen, seed=1):
    rnd = random.Random(seed)
    names = list(levels)
    rows = []
    for cell in itertools.product(*levels.values()):
        for _ in range(n):
            r = dict(zip(names, cell))
            r["y"] = gen(r, rnd)
            rows.append(r)
    return rows


class TestF(unittest.TestCase):
    def test_tail(self):
        for d1, d2, f in [(1, 10, 4.0), (2, 294, 3.0), (3, 24, 1.5), (9, 24, 5.0), (8, 100, 0.7)]:
            num = 1 - simpson(lambda x: f_pdf(x, d1, d2), 1e-12, f) if d1 > 2 else None
            if d1 <= 2:  # density has a singularity at 0 for d1 = 1: integrate the upper tail instead
                num = simpson(lambda x: f_pdf(x, d1, d2), f, 400, 200000)
            self.assertAlmostEqual(fs.f_sf(f, d1, d2), num, places=5, msg=(d1, d2, f))


class TestAnova(unittest.TestCase):
    def check(self, levels, n, gen):
        rows = make_rows(levels, n, gen)
        factors = list(levels)
        tab, err = fs.anova_balanced(rows, factors, "y")
        y = [r["y"] for r in rows]
        rss_full = ols_rss(design(rows, factors), y)
        self.assertAlmostEqual(err["ss"], rss_full, places=6)
        for k in range(1, len(factors) + 1):
            for S in itertools.combinations(range(len(factors)), k):
                name = ":".join(factors[i] for i in S)
                ss = ols_rss(design(rows, factors, drop=S), y) - rss_full
                self.assertAlmostEqual(tab[name]["ss"], ss, places=6, msg=name)

    def test_two_way(self):
        self.check({"a": ["x", "y", "z"], "b": ["p", "q"]}, 3,
                   lambda r, rnd: {"x": 0, "y": 1, "z": 3}[r["a"]] * (2 if r["b"] == "q" else 1) + rnd.gauss(0, 1))

    def test_three_way(self):
        self.check({"a": [1, 2], "b": [1, 2, 3], "c": [1, 2]}, 2,
                   lambda r, rnd: r["a"] * r["b"] + (r["c"] == 2) * r["b"] ** 2 + rnd.expovariate(1))

    def test_unbalanced_refused(self):
        rows = make_rows({"a": [1, 2]}, 3, lambda r, rnd: rnd.random())[:-1]
        with self.assertRaises(ValueError):
            fs.anova_balanced(rows, ["a"], "y")


class TestArt(unittest.TestCase):
    def test_one_factor_is_rank_anova(self):
        rows = make_rows({"a": [1, 2, 3, 4]}, 5, lambda r, rnd: r["a"] * 0.5 + rnd.lognormvariate(0, 1))
        art = fs.art_anova(rows, ["a"], "y")
        rk = fs.ranks([r["y"] for r in rows])
        tab, _ = fs.anova_balanced([dict(r, rk=v) for r, v in zip(rows, rk)], ["a"], "rk")
        self.assertAlmostEqual(art["a"]["F"], tab["a"]["F"], places=9)

    def test_alignment(self):
        levels = {"v": [0, 1, 2], "u": [1, 10, 50], "w": ["r", "s"]}
        rows = make_rows(levels, 3, lambda r, rnd: (1 + r["v"]) * math.log(r["u"]) + rnd.lognormvariate(0, 0.5))
        factors = list(levels)
        raw, _ = fs.anova_balanced(rows, factors, "y")
        art = fs.art_anova(rows, factors, "y")
        for name, v in art.items():
            self.assertLess(v["other_effects_max_F_aligned"], 1e-9, name)
        # aligned responses keep the effect's own SS
        eff, cell = fs._effects(rows, factors, "y")
        for S, col in eff.items():
            name = ":".join(factors[i] for i in S)
            al = [dict(r, z=r["y"] - c + e) for r, c, e in zip(rows, cell, col)]
            t, _ = fs.anova_balanced(al, factors, "z")
            self.assertAlmostEqual(t[name]["ss"], raw[name]["ss"], places=6)
        # true model has no w effect: ART should not find one; v, u and v:u are strong
        self.assertGreater(art["w"]["p"], 0.01)
        self.assertLess(art["v"]["p"], 1e-6)
        self.assertLess(art["v:u"]["p"], 1e-3)


class TestMannWhitney(unittest.TestCase):
    def brute(self, x, y):
        pool = list(x) + list(y)
        rk = fs.ranks(pool)
        n = len(x)
        mean = n * (len(pool) + 1) / 2
        obs = abs(sum(rk[:n]) - mean)
        tot = ext = 0
        for idx in itertools.combinations(range(len(pool)), n):
            tot += 1
            if abs(sum(rk[i] for i in idx) - mean) >= obs - 1e-9:
                ext += 1
        return ext / tot

    def test_against_enumeration(self):
        rnd = random.Random(7)
        for trial in range(30):
            n, m = rnd.randint(2, 7), rnd.randint(2, 7)
            ties = trial % 2
            g = (lambda: rnd.randint(0, 4)) if ties else rnd.random
            x, y = [g() for _ in range(n)], [g() for _ in range(m)]
            r = fs.mann_whitney(x, y)
            self.assertAlmostEqual(r["p"], self.brute(x, y), places=12)
            self.assertAlmostEqual(r["a12"], fs.a12(x, y), places=12)

    def test_separation(self):
        r = fs.mann_whitney(list(range(10, 20)), list(range(10)))
        self.assertAlmostEqual(r["p"], 2 / math.comb(20, 10), places=15)
        self.assertEqual(r["a12"], 1.0)


class TestSmall(unittest.TestCase):
    def test_holm(self):
        self.assertEqual([round(v, 10) for v in fs.holm([0.01, 0.04, 0.03])], [0.03, 0.06, 0.06])

    def test_ranks(self):
        self.assertEqual(fs.ranks([3, 1, 3, 2]), [3.5, 1, 3.5, 2])

    def test_a12_ci(self):
        lo, hi = fs.a12_ci([1, 2, 3, 4, 5], [3, 4, 5, 6, 7], n_boot=2000)
        self.assertLessEqual(lo, fs.a12([1, 2, 3, 4, 5], [3, 4, 5, 6, 7]))
        self.assertGreaterEqual(hi, fs.a12([1, 2, 3, 4, 5], [3, 4, 5, 6, 7]))
        self.assertEqual(fs.a12_ci([5] * 4, [1] * 4), (1.0, 1.0))

    def test_sd(self):
        self.assertAlmostEqual(fs.sd([2, 4, 4, 4, 5, 5, 7, 9]), (32 / 7) ** 0.5)  # sample SD, n - 1
        self.assertIsNone(fs.sd([3]))
        self.assertAlmostEqual(fs.sd([1, None, 3]), 2 ** 0.5)


if __name__ == "__main__":
    unittest.main()
