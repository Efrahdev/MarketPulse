"""Plan B2: candidate states and cash eligibility. Cash is the execution instrument; futures data is evidence only.

Four nested states (observed, qualified, hypothetical, authorised); the F&O ban and futures turnover are futures
flags, never cash vetoes; whole-share cash sizing applies only to hypothetical execution; no candidate disappears
because of lot size or portfolio limits; a banned stock with valid cash data stays observed."""
import copy
import json
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

import duckdb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from market_pulse.nse import engine as E, pipeline, signals  # noqa: E402
from market_pulse.nse.common import cfg  # noqa: E402

D0 = date(2026, 6, 1)
DAY = pd.Timestamp("2026-12-15")
SECTORS = iter(f"Sector {i}" for i in range(1000))


def history(n, win_every, spacing=10, hold=5):
    return pd.DataFrame([{"signal_date": pd.Timestamp(D0 + timedelta(days=i * spacing)),
                          "exit_date": pd.Timestamp(D0 + timedelta(days=i * spacing + hold)),
                          "result": "win" if i % win_every else "loss", "playbook": "coiled_breakout", "side": side,
                          "tide": "neutral", "score_band": "60-70"}
                         for side in ("long", "short") for i in range(n)])


def frow(symbol, **kw):
    """One stock-day of the signals frame with every column the gate reads: a clean, liquid, strong long."""
    r = {"trade_date": DAY, "symbol": symbol, "rvol_20": 1.2, "deliv_rvol_20": 1.1, "ret_5d_pct": 2.0,
         "atr_14_pct": 2.0, "deliv_pct_falling": False, "fut_turnover_rank": 60.0, "cash_turnover_rank": 60.0,
         "in_ban_next": False, "in_ban": False, "fut_turnover_avg_cr": 200.0, "conviction_long": 70.0,
         "conviction_short": 20.0, "absorption_long": 50.0, "absorption_short": 20.0, "rs_rank_all": 50.0,
         "weekly_category": "Neutral", "arbitrage_day": False, "conviction_rank_long": 80.0,
         "conviction_rank_short": 80.0, "conviction_raw_long": 60.0, "conviction_raw_short": 60.0,
         "phase": "markup", "tv_sector": next(SECTORS), "lot_size": 100}
    for ing in E.INGREDIENTS:
        r[f"{ing}_long"], r[f"{ing}_short"] = 60.0, 20.0
    r.update(kw)
    return r


def cand(symbol, side="long", entry=100.0, stop=95.0, target=110.0):
    if side == "short":
        stop, target = 2 * entry - stop, 2 * entry - target
    return {"trade_date": DAY, "symbol": symbol, "side": side, "playbook": "coiled_breakout", "stage": "triggered",
            "entry": entry, "stop": stop, "target1": target, "target2": None, "time_stop_sessions": 10,
            "trigger_text": None, "flags": "{}", "atr": 2.0}


class Base(unittest.TestCase):
    def setUp(self):
        self.c = cfg()
        self.odds = E.odds_table(history(90, 10), D0 + timedelta(days=2000), self.c)  # every test but act passes

    def run_day(self, rows, cands, c=None, open_trades=()):
        c = c or self.c
        f = pd.DataFrame(rows)
        tide = pd.DataFrame([{"trade_date": DAY, "tide": "neutral", "long_threshold": 60.0, "short_threshold": 60.0}])
        g = E.gate(pd.DataFrame(cands), f, tide, c, None)
        return g, E.decide(g, self.odds, list(open_trades), c).set_index("symbol")


class FuturesFlags(Base):
    def test_a_banned_stock_with_valid_cash_data_stays(self):
        g, d = self.run_day([frow("BAN", in_ban_next=True, in_ban=True)], [cand("BAN")])
        self.assertIsNone(g.veto.iloc[0])
        self.assertEqual(g.futures_flags.iloc[0], "fno_ban")
        self.assertIn(d.loc["BAN", "state"], ("qualified", "hypothetical"))
        self.assertEqual(d.loc["BAN", "decision"], "frozen")         # on the watch list, not rejected
        self.assertNotIn("ban", d.loc["BAN", "reject_reason"].lower())

    def test_thin_futures_is_a_flag_not_a_veto(self):
        g, d = self.run_day([frow("THIN", fut_turnover_avg_cr=3.0, fut_turnover_rank=1.0)], [cand("THIN")])
        self.assertIsNone(g.veto.iloc[0])
        self.assertEqual(g.futures_flags.iloc[0], "thin_futures")
        self.assertEqual(d.loc["THIN", "decision"], "frozen")
        g, _ = self.run_day([frow("NONE", fut_turnover_avg_cr=np.nan)], [cand("NONE")])
        self.assertEqual(g.futures_flags.iloc[0], "thin_futures")

    def test_flag_text(self):
        text = E.futures_flag_text("fno_ban,thin_futures", self.c)
        self.assertEqual(len(text), 2)
        self.assertIn(f"Rs {self.c['vetoes']['min_avg_futures_turnover_cr']} cr", text[1])
        self.assertEqual(E.futures_flag_text(None, self.c), [])

    def test_cash_vetoes_stay(self):
        g, d = self.run_day([frow("COOK", rvol_20=5.0, deliv_rvol_20=0.5)], [cand("COOK")])
        self.assertIn("cooked data", g.veto.iloc[0])
        self.assertEqual((d.loc["COOK", "state"], d.loc["COOK", "decision"]), ("observed", "rejected"))

    def test_the_pump_test_reads_cash_turnover_not_futures(self):
        pump = dict(ret_5d_pct=10.0, atr_14_pct=2.0, deliv_pct_falling=True)
        g, _ = self.run_day([frow("FUT", fut_turnover_rank=5.0, cash_turnover_rank=80.0, **pump)], [cand("FUT")])
        self.assertIsNone(g.veto.iloc[0])                            # thin futures, liquid cash: no pump veto
        g, _ = self.run_day([frow("CASH", fut_turnover_rank=80.0, cash_turnover_rank=5.0, **pump)], [cand("CASH")])
        self.assertIn("thin stock", g.veto.iloc[0])
        g, _ = self.run_day([frow("UNK", cash_turnover_rank=np.nan, **pump)], [cand("UNK")])
        self.assertIsNone(g.veto.iloc[0])                            # unknown turnover is not "thin"


class States(Base):
    def test_lot_size_never_removes_a_candidate(self):
        _, d = self.run_day([frow("BIG", lot_size=50000)], [cand("BIG")])
        self.assertEqual(d.loc["BIG", "state"], "hypothetical")
        self.assertTrue(pd.isna(d.loc["BIG", "lots"]))
        self.assertGreater(d.loc["BIG", "shares"], 0)

    def test_whole_shares_inside_risk_and_capital(self):
        sz = self.c["sizing"]
        cap = sz["capital_rupees"]
        _, d = self.run_day([frow("A")], [cand("A", entry=1234.5, stop=1200.0, target=1400.0)])
        k = d.loc["A"]
        lo = self.c["odds"]["min_expected_value_r"]
        scale = sz["swing_scale_min"] + (k["ev_r"] - lo) / (sz["swing_ev_for_max_scale"] - lo) * (
            sz["swing_scale_max"] - sz["swing_scale_min"])
        scale = min(max(scale, sz["swing_scale_min"]), sz["swing_scale_max"])
        budget = cap * min(sz["swing_risk_pct"] * scale, sz["swing_risk_cap_pct"]) / 100
        self.assertEqual(k["shares"], int(budget // 34.5))           # whole shares, the most the risk budget allows
        self.assertLessEqual(k["risk_rupees"], budget)
        self.assertGreater((k["shares"] + 1) * 34.5, budget)
        self.assertAlmostEqual(k["risk_rupees"], k["shares"] * 34.5)
        self.assertAlmostEqual(k["notional_rupees"], k["shares"] * 1234.5)
        self.assertLessEqual(k["notional_rupees"], cap)

    def test_portfolio_limits_keep_the_candidate_qualified(self):
        sector = "Information Technology"
        rows = [frow(s, tv_sector=sector) for s in ("IT1", "IT2", "IT3")]
        _, d = self.run_day(rows, [cand(s) for s in ("IT1", "IT2", "IT3")])
        self.assertEqual(sorted(d.state), ["hypothetical", "hypothetical", "qualified"])
        left = d[d.state == "qualified"].iloc[0]
        self.assertIn(f"already {self.c['sizing']['max_per_sector']} stocks", left["not_executed"])
        self.assertEqual(left["decision"], "frozen")
        self.assertTrue(pd.isna(left["shares"]))

    def test_capital_runs_out_without_dropping_anyone(self):
        c = copy.deepcopy(self.c)
        c["sizing"]["capital_rupees"] = 100000.0
        c["sizing"]["total_open_risk_cap_pct"] = 100.0
        names = [f"S{i}" for i in range(6)]
        _, d = self.run_day([frow(s) for s in names], [cand(s, entry=4000.0, stop=3990.0, target=4100.0) for s in names], c)
        self.assertEqual(len(d), 6)
        sized = d[d.state == "hypothetical"]
        self.assertLessEqual(sized.notional_rupees.sum(), 100000.0)
        self.assertTrue((d.loc[d.state == "qualified", "not_executed"].str.contains("no capital left")).any())
        self.assertTrue((d.decision == "frozen").all())

    def test_one_share_too_risky(self):
        _, d = self.run_day([frow("WIDE")], [cand("WIDE", entry=50000.0, stop=45000.0, target=70000.0)])
        self.assertEqual(d.loc["WIDE", "state"], "qualified")
        self.assertIn("one share already breaks the risk limit", d.loc["WIDE", "not_executed"])

    def test_a_short_is_qualified_but_not_sized(self):
        _, d = self.run_day([frow("SH")], [cand("SH", side="short")])
        self.assertEqual(d.loc["SH", "state"], "qualified")
        self.assertIn("cash short cannot be held overnight", d.loc["SH", "not_executed"])
        self.assertTrue(pd.isna(d.loc["SH", "shares"]))

    def test_no_capital_no_size(self):
        c = copy.deepcopy(self.c)
        c["sizing"]["capital_rupees"] = None
        _, d = self.run_day([frow("A")], [cand("A")], c)
        self.assertEqual((d.loc["A", "state"], d.loc["A", "not_executed"]), ("qualified", "not sized: set capital"))

    def test_authorised_is_empty_while_act_is_frozen(self):
        self.assertTrue(self.c["odds"]["act_frozen"])
        _, d = self.run_day([frow("A"), frow("B")], [cand("A"), cand("B", side="short")])
        self.assertNotIn("authorised", set(d.state))
        self.assertNotIn("act", set(d.decision))

    def test_unfrozen_hypothetical_becomes_authorised(self):
        c = copy.deepcopy(self.c)
        c["odds"]["act_frozen"] = False
        _, d = self.run_day([frow("A"), frow("B")], [cand("A"), cand("B", side="short")], c)
        self.assertEqual((d.loc["A", "state"], d.loc["A", "decision"]), ("authorised", "act"))
        self.assertEqual((d.loc["B", "state"], d.loc["B", "decision"]), ("qualified", "watch"))
        self.assertEqual(d.loc["B", "reject_reason"], d.loc["B", "not_executed"])

    def test_every_candidate_keeps_exactly_one_state(self):
        rows = [frow("OK"), frow("LOW", conviction_rank_long=10.0), frow("BAN", in_ban_next=True),
                frow("COOK", rvol_20=5.0, deliv_rvol_20=0.5), frow("BIG", lot_size=90000), frow("SH")]
        cands = [cand(r["symbol"], side="short" if r["symbol"] == "SH" else "long") for r in rows]
        _, d = self.run_day(rows, cands)
        self.assertEqual(sorted(d.index), sorted(r["symbol"] for r in rows))
        self.assertTrue(set(d.state) <= set(E.STATES))
        self.assertEqual((d.state == "observed").sum(), (d.decision == "rejected").sum())
        self.assertEqual(d.loc["LOW", "state"], "observed")
        self.assertIn("conviction", d.loc["LOW", "reject_reason"])
        self.assertTrue(d.loc[d.state != "hypothetical", "shares"].isna().all())


class CashTurnover(unittest.TestCase):
    def test_rank_among_fno_stocks_from_cash_traded_value(self):
        c = cfg()
        days = pd.date_range("2026-11-02", periods=8, freq="B")
        rows = []
        for i, d in enumerate(days):
            for sym, value, fno in (("A", 10e7, True), ("B", 30e7, True), ("C", 50e7, True), ("X", 1e7, False)):
                rows.append({"trade_date": d, "symbol": sym, "volume": 1000, "delivery_qty": 500, "delivery_pct": 50.0,
                             "close": 100.0, "ret_1d_pct": 0.5 if i % 2 else -0.5, "atr_14_pct": 2.0,
                             "close_location": 0.5, "turnover_rs": value, "is_fno": fno})
        out = signals.volume_signals(pd.DataFrame(rows), c).set_index(["trade_date", "symbol"])
        last = out.loc[days[-1]]
        self.assertAlmostEqual(last.loc["B", "cash_turnover_avg_cr"], 30.0)
        self.assertTrue(np.isnan(last.loc["X", "cash_turnover_rank"]))      # ranked among F&O stocks only
        self.assertAlmostEqual(last.loc["A", "cash_turnover_rank"], 100 / 3)
        self.assertAlmostEqual(last.loc["C", "cash_turnover_rank"], 100.0)
        first = out.loc[days[3]]
        self.assertTrue(np.isnan(first.loc["A", "cash_turnover_avg_cr"]))   # needs five sessions


class Rotation(unittest.TestCase):
    def test_a_banned_stock_keeps_its_bucket_risk_and_shortlist_place(self):
        import rotation_fixture as F
        from market_pulse.intelligence import compute, opportunities, selection
        db = F.database()
        cfg_ = selection.config()

        def evaluate():
            res = compute.run(compute.load_inputs(db, F.END))
            t = res.inputs.panel.T - 1
            seen = {}
            real = opportunities.rank
            with mock.patch.object(opportunities, "rank", lambda *a, **k: seen.setdefault("out", real(*a, **k))):
                out = selection.evaluate(res, t, cfg_)
            return res, t, out, seen["out"]

        res, t, before, opp_before = evaluate()
        names = lambda o: [x if isinstance(x, str) else x["symbol"] for x in o["shortlist"]]
        sym = names(before)[0]
        j = res.inputs.panel.symbols.index(sym)
        db.execute("UPDATE clean.fno_stock_1d SET in_ban = true WHERE symbol = ? AND trade_date = ?",
                   [sym, res.inputs.panel.sessions[t]])
        res, t, after, opp_after = evaluate()
        self.assertTrue(res.inputs.panel.in_ban[t, j])
        rb = next(r for r in before["rows"] if r["symbol"] == sym)
        ra = next(r for r in after["rows"] if r["symbol"] == sym)
        self.assertEqual((ra["bucket"], ra["risk"], ra["momentum"]), (rb["bucket"], rb["risk"], rb["momentum"]))
        self.assertEqual(names(after), names(before))
        self.assertEqual(set(ra["reasons"]) - set(rb["reasons"]), {"futures_flag_fno_ban"})
        self.assertEqual(opp_after[j]["gate"], opp_before[j]["gate"])
        self.assertEqual([x["count"] for x in after["funnel"]], [x["count"] for x in before["funnel"]])


class Schema(unittest.TestCase):
    def test_earlier_tables_keep_their_columns(self):
        """A rollback runs the earlier release's positional inserts against these two tables: their columns stay."""
        db = duckdb.connect(":memory:")
        pipeline.init(db)
        pipeline.init(db)
        cols = lambda t: [r[0] for r in db.execute("SELECT column_name FROM information_schema.columns WHERE "
                                                     "table_schema = 'strategy' AND table_name = ? ORDER BY ordinal_position",
                                                     [t]).fetchall()]
        self.assertEqual(len(cols("candidate")), 19)
        self.assertEqual(cols("trade_plan")[-8:], ["passes", "decision", "lot_size", "lots", "risk_rupees", "sector",
                                                   "provisional", "why"])
        self.assertEqual(cols("candidate_state"), ["run_id", "as_of", "symbol", "side", "playbook", "state",
                                                   "futures_flags", "shares", "notional_rupees", "risk_rupees",
                                                   "not_executed"])


class EndToEnd(unittest.TestCase):
    """The whole nightly run on the synthetic fixture with every F&O stock in the ban on every day."""

    @classmethod
    def setUpClass(cls):
        import rotation_fixture as F
        from market_pulse.nse import settings as S, strategy
        cls.tmp = tempfile.TemporaryDirectory()
        state = Path(cls.tmp.name)
        real_path = S.path
        cls.db = db = F.database(count=60)
        pipeline.init(db)
        db.execute("""INSERT INTO ref.instrument (symbol, is_fno, is_nifty500, excluded, tv_sector, tv_industry)
                      SELECT symbol, bool_or(symbol IN (SELECT symbol FROM clean.fno_stock_1d)), true, false,
                             'Information Technology', 'IT - Software'
                      FROM clean.stock_eod_1d GROUP BY symbol""")
        db.execute("UPDATE clean.fno_stock_1d SET in_ban = true")
        with mock.patch.object(S, "path", lambda key: state / key if key == "pipeline_state" else real_path(key)):
            cls.rc = strategy.run(db)
        cls.snap = json.loads((state / "pipeline_state" / "strategy_latest.json").read_text(encoding="utf-8"))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_banned_stocks_are_still_candidates_and_cases(self):
        self.assertEqual(self.rc, 0)
        rows = self.db.execute("SELECT c.symbol, c.reject_reason, s.state, s.futures_flags FROM strategy.candidate c "
                               "JOIN strategy.candidate_state s USING (run_id, symbol, side, playbook)").fetchall()
        self.assertTrue(rows)
        self.assertFalse([r for r in rows if r[1] and "ban" in r[1].lower()])
        self.assertTrue(all("fno_ban" in (r[3] or "") for r in rows))
        # past cases come from banned stocks too: the ban used to veto every one of them
        self.assertGreater(self.db.execute("SELECT count(*) FROM strategy.outcome").fetchone()[0], 0)

    def test_states_reconcile(self):
        n = self.db.execute("SELECT count(*) FROM strategy.candidate").fetchone()[0]
        m = self.db.execute("SELECT count(*) FROM strategy.candidate_state").fetchone()[0]
        self.assertEqual(n, m)
        self.assertEqual(sum(self.snap["states"].values()), n)
        self.assertEqual(list(self.snap["states"]), list(E.STATES))
        self.assertEqual(self.snap["states"]["authorised"], 0)
        by_state = dict(self.db.execute("SELECT state, count(*) FROM strategy.candidate_state GROUP BY 1").fetchall())
        self.assertEqual({k: v for k, v in self.snap["states"].items() if v}, by_state)
        log = self.db.execute("SELECT detail FROM strategy.run_log ORDER BY run_id DESC LIMIT 1").fetchone()[0]
        self.assertIn("observed=", log)

    def test_cards_carry_state_and_flag_text(self):
        cards = self.snap["watch"] + self.snap["rejected"] + self.snap["act"]
        self.assertTrue(cards)
        for k in cards:
            self.assertIn(k["state"], E.STATES)
            self.assertTrue(any("F&O ban" in x for x in k["futures_flags"]))
        self.assertTrue(any("Cash is the execution instrument" in g for g in self.snap["data_gaps"]))


if __name__ == "__main__":
    unittest.main()
