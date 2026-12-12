"""Step 23: challenger and control books C1 to C10. Same engine, costs and fills as the live book; fixed seed."""
import dataclasses
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from test_rulebook_replay import market, prepared  # noqa: E402
from market_pulse.rulebook import replay  # noqa: E402
from market_pulse.rulebook.challengers import books as B  # noqa: E402
from market_pulse.rulebook.lenses import delivery as D, oi as O  # noqa: E402
from market_pulse.rulebook.live import lanes as LN  # noqa: E402

WINDOW = 140


def build(seed_panel=3):
    p, tax = market(seed=seed_panel)
    rng = np.random.default_rng(11)
    p.raw["delivery_qty"] = p.raw["volume"] * rng.uniform(0.3, 0.7, p.raw["volume"].shape)
    p.index_close["Nifty 50"] = p.index_close["Nifty 500"] * np.exp(rng.normal(0, 0.002, p.T).cumsum())
    inp = prepared(p, tax)
    T, N = p.T, p.N
    fno = np.zeros((T, N), bool)
    fno[:, ::2] = True
    oi = np.where(fno, 1e6 * np.exp(np.cumsum(rng.normal(0.001, 0.03, (T, N)), axis=0)), np.nan)
    ex = tuple(p.sessions[k] for k in range(20, T, 21))
    fut = O.Futures(oi, oi * 0.3, np.where(fno, 1e5, np.nan), np.full((T, N), 500.0), np.full((T, N), 30.0),
                    np.zeros((T, N), bool), ex)
    dl = D.measure(p, free_float=np.full((T, N), 5e7))
    x = B.prepare_extras(inp, oi=(fut, O.measure(p, fut)), delivery=dl)
    return p, tax, inp, x


class Books(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.p, cls.tax, cls.inp, cls.x = build()
        # the first universe refresh with 500 sessions of gap history (row 520): before it no stock can be sized
        cls.start = max(replay.first_row(cls.inp), 520)
        cls.end = cls.start + WINDOW
        cls.runner = B.Runner(cls.inp, cls.x, 1e7, cls.start, cls.end)
        cls.out = cls.runner.run()

    def test_live_book_is_the_replay(self):
        res = replay.walk(self.inp, 1e7, self.start, self.end)
        np.testing.assert_allclose(self.runner.books["live"].equity, res.equity, rtol=0, atol=1e-6)

    def test_every_book_reports(self):
        for name in ("live", "C1", "C2_neither", "C2_leaders_without_resilience", "C3", "C4", "C5", "C6", "C7",
                     "C8", "C9", "C10"):
            s = self.out["books"][name]
            self.assertIsNotNone(s["cagr"], name)
            self.assertLessEqual(s["max_drawdown"], 1.0)

    def test_c1_has_no_stress_or_drawdown_cap(self):
        self.assertFalse({"stress", "drawdown"} & set(self.runner.books["C1"].binding))
        self.assertEqual(self.runner.books["C1"].engine.ladder.level, 0)

    def test_controls_pick_from_their_pools(self):
        cat = LN.category(self.inp.lead.state, self.inp.res.state)
        col = self.runner.col
        for name, want in (("C2_neither", "neither"), ("C2_leaders_without_resilience", "l_only")):
            picks = self.runner.books[name].picks
            self.assertTrue(picks, name)
            for t, i in picks:
                self.assertEqual(cat[t, col[i]], want)
                self.assertTrue(self.inp.uni.member[t, col[i]])

    def test_fixed_seed_reproduces_controls_and_another_seed_differs(self):
        names = ("C2_neither",)
        a = B.Runner(self.inp, self.x, 1e7, self.start, self.start + 40, books=names)
        b = B.Runner(self.inp, self.x, 1e7, self.start, self.start + 40, books=names)
        c = B.Runner(self.inp, self.x, 1e7, self.start, self.start + 40, books=names, seed=1)
        a.run(), b.run(), c.run()
        self.assertEqual(a.books["C2_neither"].picks, b.books["C2_neither"].picks)
        self.assertNotEqual(a.books["C2_neither"].picks, c.books["C2_neither"].picks)

    def test_ranked_books_hold_only_their_pool(self):
        col, x = self.runner.col, self.x
        for t, i in self.runner.books["C6"].picks:
            self.assertTrue(x.fno[t, col[i]] and np.isfinite(x.oi_only[t, col[i]]))
        for t, i in self.runner.books["C9"].picks:
            self.assertTrue(x.fno[t, col[i]] and x.sm[t, col[i]] > 0)
        for t, i in self.runner.books["C7"].picks:
            self.assertTrue(x.sector_ok[t, col[i]])
        for t, i in self.runner.books["C8"].picks:
            j = col[i]
            uni = self.inp.uni.member[t] & np.isfinite(x.cr[t])
            self.assertLess(x.cr[t, j], np.median(x.cr[t][uni]))
            self.assertTrue(np.isfinite(x.ed20[t, j]))
        for book in ("C5", "C6", "C7", "C8", "C9"):
            for t, i in self.runner.books[book].picks:
                self.assertEqual(self.inp.res.state[t, col[i]], "positive", book)

    def test_breakout_entries_follow_a_live_buy(self):
        r = self.runner
        live = r.books["live"].picks
        c10 = r.books["C10"].picks
        self.assertTrue(c10)
        for t, i in c10:
            j = r.col[i]
            ok = False
            for s, k in live:
                if k == i and 0 < t - s <= B.BREAKOUT_WAIT:
                    level = r.high_bf[s - B.BREAKOUT_LOOKBACK + 1:s + 1, j].max()
                    ok = ok or r.close_bf[t, j] > level
            self.assertTrue(ok, (t, i))


class Pieces(unittest.TestCase):
    def test_rerank_keeps_live_rank_on_ties_and_drops_unknown(self):
        cands = [LN.Candidate(k, f"S{k}", f"S{k}", "A", None, 0.0, 1.0, 5) for k in range(1, 5)]
        col = {f"S{k}": k - 1 for k in range(1, 5)}
        score = np.array([[1.0, 3.0, np.nan, 3.0]])
        out = B._rerank(cands, col, score, 0)
        self.assertEqual([c.security_id for c in out], ["S2", "S4", "S1"])
        self.assertEqual([c.rank for c in out], [1, 2, 3])

    def test_no_ed20_means_c8_never_starts(self):
        p, tax, inp, x = build()
        x = dataclasses.replace(x, ed20=np.full_like(x.ed20, np.nan))
        s = replay.first_row(inp)
        r = B.Runner(inp, x, 1e7, s, s + 30, books=("live", "C8"))
        out = r.run()
        self.assertEqual(r.books["C8"].picks, [])
        self.assertIn("C8 did not start: no ED20 in this window", out["notes"])

    def test_hedged_formula(self):
        r = object.__new__(B.Runner)
        p, _ = market(T=40)
        live = B.Book("live", None, equity=[100.0, 101.0, 99.0], exposure=[0.5, 0.6, 0.6], betas=[1.2, 1.0, 1.0])
        r.books, r.start, r.capital = {"live": live}, 10, 1.0
        n50 = np.full(p.T, np.nan)
        n50[10:13] = [1000.0, 1010.0, 1000.0]
        r.x = B.Extras(*([None] * 8), nifty50=n50)
        r.inp = type("I", (), {"panel": p})()
        h = r.hedged()
        e1 = 1 * (1 + 0.01 - 1.2 * 0.5 * 0.01)
        e2 = e1 * (1 + (99 / 101 - 1) - 1.0 * 0.6 * (1000 / 1010 - 1))
        np.testing.assert_allclose(h, [1, e1, e2])


if __name__ == "__main__":
    unittest.main()
