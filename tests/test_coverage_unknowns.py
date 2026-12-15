"""Plan B4 (strategy side): coverage and unknowns.

Conviction ranks over a fixed 60 sessions and stores its coverage and real weights; incomplete scores are flagged,
not treated as equal. Events have three states: detected, verified none, coverage unknown.
Acceptance: a one-ingredient score shows 25% coverage and cannot pass a gate that needs full coverage; an empty
results file gives "coverage unknown" for every stock."""
import copy
import json
import sys
import tempfile
import unittest

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from market_pulse import journal  # noqa: E402
from market_pulse.nse import engine as E, strategy  # noqa: E402
from market_pulse.nse.common import cfg  # noqa: E402
from test_cash_candidates import DAY, Base, cand, frow  # noqa: E402


def readings_frame(values_by_day, complete_by_day=None):
    """A frame and readings where each stock-day's energy reading is the given value and the other three
    ingredients are present (complete) or missing (incomplete). values_by_day: {day: [values]}."""
    rows, parts = [], {"energy": [], "absorption": [], "sponsorship": [], "ignition": []}
    for d, vals in values_by_day.items():
        flags = (complete_by_day or {}).get(d, [True] * len(vals))
        for i, (x, ok) in enumerate(zip(vals, flags)):
            rows.append({"trade_date": pd.Timestamp(d), "symbol": f"S{i}", "eligible": True,
                         "_first_long": False, "_first_short": False})
            parts["energy"].append(x)
            for ing in ("absorption", "sponsorship", "ignition"):
                parts[ing].append(x if ok else np.nan)
    f = pd.DataFrame(rows)
    one = {"energy": "atr_rank", "absorption": "excess_delivery", "sponsorship": "relative_strength",
           "ignition": "delivery_spike"}
    R = {side: {ing: {one[ing]: pd.Series(parts[ing], index=f.index, dtype=float)} for ing in one}
         for side in E.SIDES}
    return f, R


class Coverage(unittest.TestCase):
    def setUp(self):
        self.c = cfg()

    def test_a_one_ingredient_score_shows_25_percent(self):
        f, R = readings_frame({"2026-12-15": [80.0, 40.0]}, {"2026-12-15": [False, True]})
        f = E.score(f, self.c, R)
        self.assertAlmostEqual(f.loc[0, "conviction_coverage_long"], 0.25)
        self.assertAlmostEqual(f.loc[1, "conviction_coverage_long"], 1.0)
        self.assertEqual(E.real_weights(f.loc[0].to_dict(), "long", self.c),
                         {"energy": 1.0, "absorption": 0.0, "sponsorship": 0.0, "ignition": 0.0})
        self.assertEqual(E.real_weights(f.loc[1].to_dict(), "long", self.c),
                         {"energy": 0.25, "absorption": 0.25, "sponsorship": 0.25, "ignition": 0.25})

    def test_it_cannot_pass_a_gate_that_needs_full_coverage(self):
        b = Base()
        b.setUp()
        g, d = b.run_day([frow("ONE", conviction_coverage_long=0.25)], [cand("ONE")])
        self.assertIn("incomplete conviction: its scores cover 25% of the ingredients (a decision needs 100%)",
                      g.veto.iloc[0])
        self.assertEqual((d.loc["ONE", "state"], d.loc["ONE", "decision"]), ("observed", "rejected"))
        self.assertAlmostEqual(g.conviction_coverage.iloc[0], 0.25)
        c = copy.deepcopy(self.c)
        c["vetoes"]["min_conviction_coverage"] = 0.25                      # the gate, not the score, decides
        g, _ = b.run_day([frow("ONE", conviction_coverage_long=0.25)], [cand("ONE")], c)
        self.assertIsNone(g.veto.iloc[0])

    def test_incomplete_scores_are_ranked_against_complete_ones_only(self):
        day = "2026-12-15"
        f, R = readings_frame({day: [10.0, 20.0, 30.0, 95.0]}, {day: [True, True, True, False]})
        ranked = E.score(f, self.c, R)
        f2, R2 = readings_frame({day: [10.0, 20.0, 30.0]})
        alone = E.score(f2, self.c, R2)
        np.testing.assert_allclose(ranked.conviction_rank_long[:3], alone.conviction_rank_long)   # not moved
        self.assertEqual(ranked.conviction_rank_long.iloc[3], 100.0)       # ranked, flagged, never in the pool
        self.assertLess(ranked.conviction_coverage_long.iloc[3], 1.0)

    def test_the_rank_window_is_a_fixed_60_sessions(self):
        days = pd.bdate_range("2026-06-01", periods=61)
        f, R = readings_frame({d: [100.0 if i == 0 else 1.0] for i, d in enumerate(days)})
        r = E.score(f, self.c, R).conviction_rank_long
        self.assertAlmostEqual(r.iloc[-1], 50.0 * 61 / 60)                # day 1's 100 has left the pool
        self.assertAlmostEqual(r.iloc[-2], 50.0 * 60 / 60)                 # 60 sessions back it still counts
        self.assertEqual(self.c["percentile"]["conviction_rank_sessions"], 60)


def results(rows):
    return pd.DataFrame(rows, columns=["symbol", "result_date"]).assign(
        result_date=lambda x: pd.to_datetime(x.result_date).dt.date)


class Events(unittest.TestCase):
    def k(self, symbol="AAA"):
        return {"symbol": symbol, "trade_date": DAY, "time_stop_sessions": 10}

    def test_three_states(self):
        cal = results([("AAA", "2026-12-20"), ("BBB", "2027-02-10"), ("CCC", "2026-11-01")])
        self.assertEqual(E.event_state(self.k("AAA"), cal), ("detected", "results on 2026-12-20 inside the holding window"))
        self.assertEqual(E.event_state(self.k("BBB"), cal), ("verified_none", None))
        state, text = E.event_state(self.k("CCC"), cal)                    # only a past result: next one unknown
        self.assertEqual(state, "unknown")
        self.assertIn("no later result date", text)
        self.assertEqual(E.event_state(self.k("DDD"), cal)[0], "unknown")  # not in the calendar at all

    def test_an_empty_results_file_gives_unknown_for_every_stock(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "results_calendar.csv"
            p.write_text("# comments only\nsymbol,result_date\n", encoding="utf-8")
            c = copy.deepcopy(cfg())
            c["vetoes"]["results_calendar_file"] = str(p)
            cal = strategy.results_calendar(c)
        b = Base()
        b.setUp()
        names = [f"S{i}" for i in range(5)]
        g, _ = b.run_day([frow(s) for s in names], [cand(s) for s in names], results=cal)
        self.assertEqual(list(g.event_state), ["unknown"] * 5)
        self.assertTrue(all("results: coverage unknown (the results calendar is empty)" in n for n in g.notes))
        self.assertTrue(g.veto.isna().all())                               # unknown is shown, not a veto

    def test_detected_is_a_veto(self):
        b = Base()
        b.setUp()
        g, d = b.run_day([frow("AAA")], [cand("AAA")], results=results([("AAA", "2026-12-18")]))
        self.assertEqual(g.event_state.iloc[0], "detected")
        self.assertIn("results on 2026-12-18 inside the holding window", g.veto.iloc[0])
        self.assertEqual(d.loc["AAA", "state"], "observed")

    def test_an_unknown_event_is_never_authorised(self):
        b = Base()
        b.setUp()
        c = copy.deepcopy(b.c)
        c["odds"]["act_frozen"] = False
        _, d = b.run_day([frow("A"), frow("B")], [cand("A"), cand("B")], c,
                         results=results([("A", "2027-03-01")]))           # A verified clear, B unknown
        self.assertEqual((d.loc["A", "state"], d.loc["A", "decision"]), ("authorised", "act"))
        self.assertEqual((d.loc["B", "state"], d.loc["B", "decision"]), ("hypothetical", "watch"))
        self.assertEqual(d.loc["B", "not_executed"], "not authorised: results coverage unknown")


class EndToEnd(unittest.TestCase):
    """The nightly fixture run (empty results calendar): every candidate is stored, served and journalled with its
    event state, coverage and real weights."""

    @classmethod
    def setUpClass(cls):
        from strategy_run import banned_run
        cls.db, cls.rc, cls.snap, _ = banned_run()

    def test_stored_served_and_journalled(self):
        rows = self.db.execute("SELECT event_state, conviction_coverage, conviction_weights "
                               "FROM strategy.candidate_state").fetchall()
        self.assertTrue(rows)
        self.assertEqual({r[0] for r in rows}, {"unknown"})
        self.assertTrue(all(r[1] is not None and 0 <= r[1] <= 1 for r in rows))
        self.assertTrue(all(abs(sum(json.loads(r[2]).values()) - 1) < 1e-3 for r in rows if r[1]))
        cards = self.snap["act"] + self.snap["watch"] + self.snap["rejected"]
        self.assertTrue(all(k["event_state"] == "unknown" and "conviction_coverage" in k for k in cards))
        did = self.db.execute("SELECT decision_id FROM journal.decision WHERE product = 'strategy'").fetchone()[0]
        cands = journal.candidates(self.db, did)
        self.assertTrue(all(c["coverage"] is not None for c in cands))
        self.assertTrue(all(c["features"]["event_state"] == "unknown" for c in cands))


if __name__ == "__main__":
    unittest.main()
