"""Step 25: promotion report. Beat live by 3 points net over 6 months, worst fall at most 1 point deeper, beat
both controls, then win again over the next 6 months; bootstrap P(gap > 0) and a family-wise reality check."""
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from market_pulse.rulebook.challengers import promotion as PR  # noqa: E402


def weekdays(start, n):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


S = weekdays(date(2024, 1, 1), 300)        # about 14 months


def book(live, drift):
    return live * np.exp(drift * np.arange(len(live)))


def market(seed=0):
    rng = np.random.default_rng(seed)
    live = 1e6 * np.exp(np.cumsum(rng.normal(0.0003, 0.006, len(S))))
    live[0] = 1e6
    return {"live": live, "C2_neither": book(live, -0.0002), "C2_leaders_without_resilience": book(live, -0.0001)}


class Windows(unittest.TestCase):
    def test_add_months_clamps_month_end(self):
        self.assertEqual(PR.add_months(date(2024, 8, 31), 6), date(2025, 2, 28))
        self.assertEqual(PR.add_months(date(2023, 8, 31), 6), date(2024, 2, 29))
        self.assertEqual(PR.add_months(date(2024, 1, 15), 12), date(2025, 1, 15))

    def test_window_ends_before_six_months(self):
        a, b = PR.window(S, 0)
        self.assertEqual(S[b], date(2024, 6, 28))
        self.assertIsNone(PR.window(S[:100], 0))

    def test_net_return_and_worst_fall(self):
        c = np.array([100, 110, 99, 120, 108.0])
        self.assertAlmostEqual(PR.net_return(c, 0, 4), 0.08)
        self.assertAlmostEqual(PR.worst_fall(c, 0, 4), 0.1)
        self.assertAlmostEqual(PR.worst_fall(c, 2, 4), 0.1)


class Rule(unittest.TestCase):
    def test_steady_winner_is_promoted(self):
        cv = market()
        cv["C5"] = book(cv["live"], 0.0004)
        v = PR.verdict(cv, S, "C5")
        self.assertEqual(v["status"], "promote: won both windows")
        self.assertEqual(len(v["windows"]), 2)
        w = v["windows"][0]
        self.assertTrue(w.beat_live and w.fall_ok and w.beat_controls)
        self.assertGreater(w.p_gap_positive, 0.99)
        self.assertEqual(v["windows"][1].start, v["windows"][0].end)

    def test_gap_boundary(self):
        cv = market(1)
        a, b = PR.window(S, 0)
        for gap, want in ((0.0301, True), (0.0299, False)):
            # scale the challenger so its window return is exactly the live return plus `gap`
            rl = cv["live"][b] / cv["live"][a] - 1
            drift = np.log((1 + rl + gap) / (1 + rl)) / (b - a)
            cv["C7"] = book(cv["live"], drift)
            w = PR.judge(cv, S, "C7", a, b)
            self.assertAlmostEqual(w.gap, gap, places=9)
            self.assertEqual(w.beat_live, want, gap)

    def test_deeper_fall_fails(self):
        cv = market(2)
        c = book(cv["live"], 0.0006)
        c[60:70] *= np.linspace(1, 0.85, 10)          # a sharp fall that recovers
        cv["C1"] = c
        v = PR.verdict(cv, S, "C1")
        w = v["windows"][0]
        self.assertTrue(w.beat_live)
        self.assertGreater(w.deeper_by, 0.01)
        self.assertFalse(w.fall_ok)
        self.assertEqual(v["status"], "failed the first window")

    def test_must_beat_both_controls(self):
        cv = market(3)
        cv["C2_neither"] = book(cv["live"], 0.0009)   # a control that does better still
        cv["C9"] = book(cv["live"], 0.0005)
        v = PR.verdict(cv, S, "C9")
        self.assertFalse(v["windows"][0].beat_controls)
        self.assertEqual(v["status"], "failed the first window")

    def test_first_window_win_is_not_enough(self):
        cv = market(4)
        drift = np.where(np.arange(len(S)) < 125, 0.0005, -0.0005)
        cv["C6"] = cv["live"] * np.exp(np.cumsum(np.r_[0, drift[1:]]))
        v = PR.verdict(cv, S, "C6")
        self.assertEqual(v["status"], "won the first window; failed the second")

    def test_short_history_and_unknowns(self):
        cv = market(5)
        cv["C5"] = book(cv["live"], 0.0004)
        short = {k: v[:200] for k, v in cv.items()}
        self.assertEqual(PR.verdict(short, S[:200], "C5")["status"], "won the first window; second not complete")
        self.assertEqual(PR.verdict({k: v[:100] for k, v in cv.items()}, S[:100], "C5")["status"],
                         "first window not complete")
        cv["C5"] = cv["C5"].copy()
        cv["C5"][40] = np.nan
        self.assertTrue(PR.verdict(cv, S, "C5")["status"].startswith("unknown"))
        del cv["C2_neither"]
        cv["C9"] = book(cv["live"], 0.0004)
        self.assertTrue(PR.verdict(cv, S, "C9")["status"].startswith("unknown"))

    def test_late_start_judged_from_its_start(self):
        cv = market(6)
        cv["C8"] = cv["live"].copy()
        k = 60
        cv["C8"][:k] = cv["live"][0]                         # cash until free float appears
        cv["C8"][k:] = cv["live"][0] * book(cv["live"][k:] / cv["live"][k], 0.0005)
        rep = PR.report(cv, S[:len(cv["live"])], started={"C8": S[k]}, draws=300)
        v = next(r for r in rep["verdicts"] if r["book"] == "C8")
        self.assertEqual(v["judged_from"], str(S[k]))
        self.assertEqual(v["windows"][0].start, S[k])
        rep = PR.report(cv, S, started={"C8": None}, draws=300)
        self.assertEqual(next(r for r in rep["verdicts"] if r["book"] == "C8")["status"], "not started")
        self.assertNotIn("C8", rep["family_check"]["books"])

    def test_a_book_that_held_no_stock_is_no_evidence(self):
        """A cash book "beats" live in a falling window; with no stock held the window says nothing."""
        cv = market(4)
        cv["live"] = cv["live"] * np.exp(-0.001 * np.arange(len(S)))       # live loses steadily
        cv["C2_neither"] = book(cv["live"], -0.0002)
        cv["C2_leaders_without_resilience"] = book(cv["live"], -0.0001)
        cv["C6"] = np.full(len(S), 1e6)                                      # never bought: inputs unknown
        exp = {"C6": np.zeros(len(S)), "live": np.full(len(S), 0.8)}
        self.assertTrue(PR.verdict(cv, S, "C6")["status"].startswith("won the first window"))  # the flaw, unguarded
        self.assertEqual(PR.verdict(cv, S, "C6", exposure=exp)["status"], PR.NO_STOCK)
        rep = PR.report(cv, S, draws=100, exposure=exp)
        self.assertNotIn("C6", rep["family_check"]["books"])
        exp["C6"] = np.r_[np.zeros(10), np.full(len(S) - 10, 0.5)]           # held stock after 10 sessions: judged
        self.assertNotEqual(PR.verdict(cv, S, "C6", exposure=exp)["status"], PR.NO_STOCK)


class Evidence(unittest.TestCase):
    def test_p_gap_tracks_the_edge(self):
        cv = market(7)
        a, b = PR.window(S, 0)
        rng = np.random.default_rng(1)
        noise = cv["live"] * np.exp(np.cumsum(rng.normal(0, 0.004, len(S))))
        self.assertGreater(PR.p_gap_positive(book(cv["live"], 0.001), cv["live"], a, b), 0.99)
        p = PR.p_gap_positive(noise, cv["live"], a, b)
        self.assertTrue(0.01 < p < 0.99, p)

    def test_reality_check(self):
        cv = market(8)
        rng = np.random.default_rng(2)
        names = []
        for k in range(10):
            cv[f"N{k}"] = cv["live"] * np.exp(np.cumsum(rng.normal(0, 0.003, len(S))))
            names.append(f"N{k}")
        a, b = PR.window(S, 0)
        luck = PR.reality_check(cv, S, names, a, b, draws=1000)
        self.assertGreater(luck["p"], 0.05)
        cv["edge"] = cv["live"] * np.exp(np.cumsum(rng.normal(0.002, 0.003, len(S))))
        real = PR.reality_check(cv, S, names + ["edge"], a, b, draws=1000)
        self.assertEqual(real["best"], "edge")
        self.assertLess(real["p"], 0.01)

    def test_report_shape_and_json(self):
        import json
        cv = market(9)
        cv["C5"] = book(cv["live"], 0.0004)
        cv["C3"] = cv["live"] * 1.1
        rep = PR.report(cv, S, draws=200)
        self.assertEqual([v["book"] for v in rep["verdicts"]], ["C5"])
        self.assertEqual(rep["family_check"]["books"], ["C5"])
        json.dumps(PR.to_json(rep), default=str)


class WithBooks(unittest.TestCase):
    def test_runner_curves_feed_the_report(self):
        from test_rulebook_challengers import build, WINDOW
        from market_pulse.rulebook.challengers import books as B
        p, tax, inp, x = build()
        r = B.Runner(inp, x, 1e7, start=p.T - WINDOW, end=p.T - 1)
        r.run()
        cv = r.curves()
        self.assertTrue({"live", "C3", "C2_neither", "C5"} <= set(cv))
        self.assertTrue(all(len(v) == WINDOW for v in cv.values()))
        self.assertEqual(set(r.started()), {"C8"})
        ex = r.exposures()
        self.assertEqual(set(ex), set(r.books) | {"C4"})
        self.assertTrue(all(len(v) == WINDOW for v in ex.values()))
        rep = PR.report(cv, list(p.sessions[r.start:r.end + 1]), r.started(), draws=200, exposure=ex)
        known = ("promote: won both windows", "won the first window; second not complete",
                 "won the first window; failed the second", "failed the first window", "first window not complete",
                 "not started", PR.NO_STOCK)
        self.assertTrue(all(v["status"] in known for v in rep["verdicts"]), rep["verdicts"])
        self.assertEqual({v["book"] for v in rep["verdicts"]}, set(cv) - {"live", "C3", *PR.CONTROLS})


if __name__ == "__main__":
    unittest.main()
