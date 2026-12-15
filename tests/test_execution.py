"""Plan B3: the evening plan, the morning execution record and expectancy.

Acceptance: no evening field uses a later price (proved by computing the plan from inputs cut at the signal day and
from the full history); close 100, stop 95, target 110, open 108 gives 0.154R at execution and the rule skips it;
expectancy is mean R per filled trade and per signal, keeping time exits, gaps and no-fills, with date-block
resampling; net expectancy deducts dated costs in the backtest only."""
import copy
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path

import duckdb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from market_pulse import journal  # noqa: E402
from market_pulse.backtest import costs, expectancy as BX  # noqa: E402
from market_pulse.nse import engine as E, execution as X, pipeline, strategy  # noqa: E402
from market_pulse.nse.common import cfg  # noqa: E402

D1, D2, D3 = pd.Timestamp("2026-12-14"), pd.Timestamp("2026-12-15"), pd.Timestamp("2026-12-16")


def plan(close=100.0, stop=95.0, target=110.0, side="long"):
    return {"signal_date": D1, "symbol": "AAA", "side": side, "playbook": "coiled_breakout", "signal_close": close,
            "stop": stop, "target": target, "time_stop_sessions": 10}


def bar(o, day=D2):
    return {"trade_date": day, "open": o}


class Rule(unittest.TestCase):
    c = cfg()

    def test_the_plan_example_is_skipped(self):
        rec = X.execute(plan(), bar(108.0), self.c)
        self.assertAlmostEqual(rec["rr_at_entry"], 2 / 13)
        self.assertEqual(round(rec["rr_at_entry"], 3), 0.154)
        self.assertFalse(rec["filled"])
        self.assertEqual(rec["reason"], "reward to risk at the open 0.154 is below 1")
        self.assertIsNone(rec["entry"])
        self.assertEqual(rec["rule"], self.c["execution"]["rule"])

    def test_a_good_open_fills_at_the_open(self):
        rec = X.execute(plan(), bar(101.0), self.c)
        self.assertTrue(rec["filled"])
        self.assertEqual((rec["entry"], rec["risk_per_share"], rec["execution_date"]), (101.0, 6.0, D2))
        self.assertAlmostEqual(rec["rr_at_entry"], 9 / 6)

    def test_no_open_price(self):
        for o in (None, np.nan, pd.NA, 0.0):
            self.assertEqual(X.execute(plan(), bar(o), self.c)["reason"], "no open price", o)

    def test_gap_through_the_stop_or_beyond_the_target(self):
        for o in (95.0, 90.0):
            self.assertEqual(X.execute(plan(), bar(o), self.c)["reason"], "the open is at or through the stop")
        for o in (110.0, 115.0):
            self.assertEqual(X.execute(plan(), bar(o), self.c)["reason"], "the open is at or beyond the target")

    def test_a_short_mirrors(self):
        rec = X.execute(plan(stop=105.0, target=90.0, side="short"), bar(92.0), self.c)
        self.assertAlmostEqual(rec["rr_at_entry"], 2 / 13)
        self.assertFalse(rec["filled"])
        rec = X.execute(plan(stop=105.0, target=90.0, side="short"), bar(99.0), self.c)
        self.assertEqual((rec["filled"], rec["risk_per_share"]), (True, 6.0))

    def test_pending_until_the_next_session(self):
        rec = X.execute(plan(), None, self.c)
        self.assertEqual((rec["filled"], rec["execution_date"]), (False, None))
        self.assertTrue(rec["reason"].startswith("pending"))

    def test_the_threshold_is_the_config(self):
        c = copy.deepcopy(self.c)
        c["execution"]["min_rr_at_entry"] = 0.1
        self.assertTrue(X.execute(plan(), bar(108.0), c)["filled"])

    def test_the_bar_is_the_first_market_session_only(self):
        after = pd.DataFrame([{"trade_date": D3, "open": 101.0}])           # the stock has no bar on D2
        self.assertEqual(X.morning_bar(after, D2)["open"], None)
        self.assertEqual(X.morning_bar(after, D3)["open"], 101.0)
        self.assertIsNone(X.morning_bar(after, None))
        self.assertEqual(X.next_sessions([D3, D1, D2, D2]), {D1: D2, D2: D3})

    def test_evening_plan_fields(self):
        k = {"trade_date": D1, "symbol": "AAA", "side": "long", "playbook": "coiled_breakout", "entry": 100.0,
             "stop": 95.0, "target1": 110.0, "time_stop_sessions": 10}
        p = X.evening_plan(k)
        self.assertEqual(p, {**plan(), "rr_at_close": 2.0})


def bars(rows):
    """Daily bars: (day, symbol, open, high, low, close)."""
    return pd.DataFrame([{"trade_date": pd.Timestamp(d), "symbol": s, "open": o, "high": h, "low": lo, "close": c}
                         for d, s, o, h, lo, c in rows])


def trig(symbol="AAA", day=D1, **kw):
    row = {"trade_date": day, "symbol": symbol, "side": "long", "playbook": "coiled_breakout", "tide": "neutral",
           "conviction": 70.0, "entry": 100.0, "stop": 95.0, "target1": 110.0, "time_stop_sessions": 3}
    row.update(kw)
    return row


class PlayForward(unittest.TestCase):
    """Past cases follow the same rule as tomorrow's plans."""
    c = cfg()

    def test_the_plan_example_is_a_no_fill_not_a_trade(self):
        f = bars([(D1, "AAA", 99, 101, 98, 100), (D2, "AAA", 108, 112, 107, 111), (D3, "AAA", 111, 112, 110, 111)])
        r = E.play_forward(pd.DataFrame([trig()]), f, self.c).iloc[0]
        self.assertEqual(r["result"], "unfilled")       # main entered at 108 with 13 of risk for 2 of reward
        self.assertTrue(pd.isna(r["entry"]) and pd.isna(r["r_multiple"]))
        self.assertEqual((r["execution_date"], r["exit_date"]), (D2, D2))
        self.assertAlmostEqual(r["rr_at_entry"], 2 / 13)
        self.assertIn("0.154", r["skip_reason"])

    def test_a_fill_is_followed_from_the_open(self):
        f = bars([(D1, "AAA", 99, 101, 98, 100), (D2, "AAA", 101, 104, 100, 103), (D3, "AAA", 104, 111, 103, 110)])
        r = E.play_forward(pd.DataFrame([trig()]), f, self.c).iloc[0]
        self.assertEqual((r["result"], r["entry"], r["exit_price"]), ("win", 101.0, 110.0))
        self.assertAlmostEqual(r["r_multiple"], 9 / 6)
        self.assertIsNone(r["skip_reason"])

    def test_a_missing_bar_on_the_next_session_is_no_fill(self):
        f = bars([(D1, "AAA", 99, 101, 98, 100), (D1, "BBB", 50, 51, 49, 50), (D2, "BBB", 50, 51, 49, 50),
                  (D3, "AAA", 101, 104, 100, 103), (D3, "BBB", 50, 51, 49, 50)])
        r = E.play_forward(pd.DataFrame([trig()]), f, self.c).iloc[0]
        self.assertEqual((r["result"], r["skip_reason"], r["execution_date"]), ("unfilled", "no open price", D2))

    def test_a_signal_on_the_last_session_stays_open(self):
        f = bars([(D1, "AAA", 99, 101, 98, 100)])
        self.assertEqual(E.play_forward(pd.DataFrame([trig()]), f, self.c).iloc[0]["result"], "open")


def case(start, end, result, r, side="long"):
    return {"signal_date": pd.Timestamp(date(2026, 1, 1) + timedelta(days=start)),
            "exit_date": pd.Timestamp(date(2026, 1, 1) + timedelta(days=end)), "result": result, "r_multiple": r,
            "playbook": "coiled_breakout", "side": side}


class Expectancy(unittest.TestCase):
    def test_per_trade_and_per_signal(self):
        g = pd.DataFrame([case(0, 3, "win", 2.0), case(10, 12, "loss", -1.6),       # a gap through the stop
                          case(20, 30, "timeout", 0.3), case(40, 41, "unfilled", None),
                          case(50, 51, "open", None)])                              # not known yet: left out
        x = X.expectancy(g)
        self.assertEqual((x["signals"], x["filled"], x["blocks"]), (4, 3, 4))
        self.assertAlmostEqual(x["per_trade"], (2.0 - 1.6 + 0.3) / 3)
        self.assertAlmostEqual(x["per_signal"], (2.0 - 1.6 + 0.3) / 4)

    def test_nothing_known(self):
        self.assertIsNone(X.expectancy(pd.DataFrame([case(0, 3, "open", None)]))["per_signal"])
        self.assertIsNone(X.expectancy(pd.DataFrame())["per_trade"])

    def test_one_block_has_no_interval(self):
        x = X.expectancy(pd.DataFrame([case(0, 5, "win", 1.0), case(2, 8, "loss", -1.0)]))
        self.assertEqual(x["blocks"], 1)
        self.assertIsNone(x["low"])

    def test_overlapping_trades_are_resampled_together(self):
        """Five trades that rode one move (+1R each) and five that rode another (-1R each). Drawn by block, a
        resample is all of one, all of the other or half and half: means of +1, 0 or -1 only. Drawn trade by trade,
        means like 0.2 would appear and the interval would be far too narrow."""
        g = pd.DataFrame([case(i, 10, "win", 1.0) for i in range(5)] + [case(20 + i, 30, "loss", -1.0) for i in range(5)])
        x = X.expectancy(g, level=0.90)
        self.assertEqual(x["blocks"], 2)
        self.assertEqual((x["low"], x["high"]), (-1.0, 1.0))
        self.assertEqual(X.expectancy(g, seed=7), x)                                # deterministic

    def test_blocks_are_the_independent_cases(self):
        rng = np.random.default_rng(3)
        rows = []
        for i in range(60):
            s = int(rng.integers(0, 400))
            rows.append(case(s, s + int(rng.integers(1, 15)), "win" if rng.random() < 0.5 else "loss", 1.0))
        g = pd.DataFrame(rows)
        self.assertEqual(int(X.blocks(g).max()) + 1, E.independent(g)[0])


class TruncatedHistory(unittest.TestCase):
    """No evening field uses a later price: on the synthetic market, everything the evening plan of 17 Nov 2026 is
    built from (every column of the signals frame that day, the playbook rows and the gate) is computed twice, from
    the full history to 4 Dec and from inputs cut at 17 Nov, and must be identical."""

    DAY = pd.Timestamp("2026-11-17")

    @staticmethod
    def chain(db, day, c):
        from market_pulse.nse import signals, weekly
        sg = signals.build(db)
        f, tide = sg["frame"], sg["tide"]
        f = f[f.symbol.isin(set(f.loc[f.is_fno, "symbol"]))].sort_values(["symbol", "trade_date"]).reset_index(drop=True)
        sb = E.steady_inputs(db)
        R = E.readings(f, c, sb)
        f = E.phases(E.score(f, c, R), c)
        wk = weekly.build(f, c, sb)
        wk["trade_date"] = pd.to_datetime(wk["trade_date"])
        f = f.assign(trade_date=pd.to_datetime(f["trade_date"])).merge(
            wk[["trade_date", "symbol", "weekly_score", "weekly_category"]], on=["trade_date", "symbol"], how="left")
        pb = E.gate(E.playbook_rows(f, c, only_date=day), f, tide, c, None)
        return (f[f.trade_date == day].sort_values("symbol").reset_index(drop=True),
                pb[pb.trade_date == day].sort_values(["symbol", "side", "playbook"]).reset_index(drop=True))

    def test_the_evening_plan_is_the_same_from_cut_inputs(self):
        import rotation_fixture as fixture
        c = cfg()
        db = fixture.database(count=60)
        pipeline.init(db)
        db.execute("""INSERT INTO ref.instrument (symbol, is_fno, is_nifty500, excluded, tv_sector, tv_industry)
                      SELECT symbol, bool_or(symbol IN (SELECT symbol FROM clean.fno_stock_1d)), true, false,
                             'Information Technology', 'IT - Software'
                      FROM clean.stock_eod_1d GROUP BY symbol""")
        frame_full, plans_full = self.chain(db, self.DAY, c)
        tables = db.execute("""SELECT DISTINCT table_schema || '.' || table_name FROM information_schema.columns
                               WHERE column_name = 'trade_date' AND table_schema IN ('clean', 'ref')""").fetchall()
        later = sum(db.execute(f"SELECT count(*) FROM {t} WHERE trade_date > ?", [self.DAY.date()]).fetchone()[0]
                    for (t,) in tables)
        self.assertGreater(later, 0)
        for (t,) in tables:
            db.execute(f"DELETE FROM {t} WHERE trade_date > ?", [self.DAY.date()])
        frame_cut, plans_cut = self.chain(db, self.DAY, c)
        self.assertGreater((plans_full.stage == "triggered").sum(), 0)          # not a vacuous comparison
        pd.testing.assert_frame_equal(frame_full, frame_cut[frame_full.columns], check_exact=False, rtol=0, atol=1e-9)
        pd.testing.assert_frame_equal(plans_full, plans_cut, check_exact=False, rtol=0, atol=1e-9)
        evening = [X.evening_plan(k) for _, k in plans_full[plans_full.stage == "triggered"].iterrows()]
        self.assertEqual(evening, [X.evening_plan(k) for _, k in plans_cut[plans_cut.stage == "triggered"].iterrows()])


class MorningRecord(unittest.TestCase):
    """The nightly run executes the previous evening's hypothetical plans at this session's open, journals each as
    an outcome of the decision that made it, and the day's filled and unfilled counts reconcile with the reply."""

    def setUp(self):
        self.c = cfg()
        self.db = duckdb.connect()
        pipeline.init(self.db)
        db = self.db
        db.execute("INSERT INTO strategy.run_log VALUES (1, now(), now(), ?, 'ok', '', 'v'), "
                   "(2, now(), now(), ?, 'failed', '', 'v')", [D1.date(), D1.date()])
        plans = [("AAA", "hypothetical"), ("BBB", "hypothetical"), ("CCC", "qualified"), ("DDD", "hypothetical")]
        for sym, state in plans:
            db.execute("""INSERT INTO strategy.trade_plan (run_id, as_of, symbol, side, playbook, entry, stop, target1,
                          time_stop_sessions) VALUES (1, ?, ?, 'long', 'coiled_breakout', 100, 95, 110, 10)""",
                       [D1.date(), sym])
            db.execute("INSERT INTO strategy.candidate_state (run_id, as_of, symbol, side, playbook, state) "
                       "VALUES (1, ?, ?, 'long', 'coiled_breakout', ?)", [D1.date(), sym, state])
        cands = [{"symbol": s, "side": "long", "detail": "coiled_breakout", "stage": "selected", "state": st}
                 for s, st in plans]
        self.prev = journal.record(db, product="strategy", session=D1.date(), decided_at=pd.Timestamp("2026-12-14 19:00"),
                                   candidates=cands, decision_key=["strategy", str(D1.date()), 1], executions=[],
                                   screen_counts={"selected": 4, "rejected": 0, "vetoed": 0, "pending": 0,
                                                  "filled": 0, "unfilled": 0})
        # D2: AAA opens at 108 (the plan example), BBB at 101, CCC at 101, DDD has no bar
        self.f = bars([(D1, s, 99, 101, 98, 100) for s in ("AAA", "BBB", "CCC", "DDD")]
                      + [(D2, "AAA", 108, 109, 107, 108), (D2, "BBB", 101, 103, 100, 102),
                         (D2, "CCC", 101, 103, 100, 102)])

    def test_execution_records_and_journal(self):
        ex = strategy.execute_previous(self.db, self.f, D2, self.c)
        got = {e["symbol"]: (e["filled"], e["reason"], e["entry"]) for e in ex}
        self.assertEqual(got, {"AAA": (False, "reward to risk at the open 0.154 is below 1", None),
                               "BBB": (True, None, 101.0), "DDD": (False, "no open price", None)})   # CCC: qualified
        rows = self.db.execute("SELECT symbol, kind, value FROM journal.outcome WHERE decision_id = ? ORDER BY 1",
                               [self.prev]).fetchall()
        self.assertEqual(rows, [("AAA", "execution", None), ("BBB", "execution", 101.0), ("DDD", "execution", None)])
        strategy.execute_previous(self.db, self.f, D2, self.c)                     # a second run the same evening
        self.assertEqual(self.db.execute("SELECT count(*) FROM journal.outcome").fetchone()[0], 3)
        snap = {"act": [], "watch": [], "rejected": [], "executions": ex}
        self.assertEqual(journal.strategy_screen_counts(snap)["filled"], 1)
        self.assertEqual(journal.counts_of([], ex), journal.strategy_screen_counts(snap))
        self.assertEqual(journal.counts_of([], ex)["unfilled"], 2)

    def test_nothing_before_the_next_session(self):
        self.assertEqual(strategy.execute_previous(self.db, self.f[self.f.trade_date == D1], D2, self.c), [])
        self.assertEqual(strategy.execute_previous(self.db, self.f, D1, self.c), [])  # no run before D1


class NetExpectancy(unittest.TestCase):
    """Costs belong to the backtest: net R deducts dated delivery charges per leg and slippage."""

    def trade(self, entry_day="2026-06-01", exit_day="2026-06-10", exit_price=110.0, side="long", result="win"):
        return {"symbol": "ABC", "signal_date": pd.Timestamp(entry_day) - pd.Timedelta(days=1),
                "execution_date": pd.Timestamp(entry_day),
                "exit_date": pd.Timestamp(exit_day), "entry": 100.0, "stop": 95.0, "exit_price": exit_price,
                "r_multiple": (exit_price - 100.0) / 5.0, "result": result, "side": side, "playbook": "coiled_breakout"}

    def test_one_trade(self):
        r = BX.net_r(self.trade(), notional_rupees=100000, slippage_bps=0)
        rt = costs.round_trip("delivery", 100.0, 110.0, 1000, day=date(2026, 6, 1))    # one era: same total
        self.assertEqual(r["shares"], 1000)
        self.assertAlmostEqual(r["charges"], rt.total)
        self.assertAlmostEqual(r["net_r"], 2.0 - rt.total / (1000 * 5.0))
        self.assertEqual(r["slippage_model"], "fixed 0 bps")
        self.assertTrue(r["verified"])

    def test_by_default_each_leg_pays_slippage_by_its_order_size(self):
        t = {**self.trade(), "adv_rupees": 5e8, "daily_vol_pct": 2.0}
        r = BX.net_r(t, notional_rupees=100000)
        legs = [costs.slippage(v, adv_rupees=5e8, daily_vol_pct=2.0) for v in (100_000.0, 110_000.0)]
        self.assertAlmostEqual(r["slippage"], legs[0].rupees + legs[1].rupees)
        self.assertEqual(r["slippage_model"], "spread + impact")
        rt = costs.round_trip("delivery", 100.0, 110.0, 1000, day=date(2026, 6, 1))
        self.assertAlmostEqual(r["net_r"], 2.0 - (rt.total + r["slippage"]) / (1000 * 5.0))
        thin = BX.net_r({**t, "adv_rupees": 5e6}, notional_rupees=100000)            # the order is 2% of a day
        self.assertGreater(thin["slippage"], r["slippage"])
        bare = BX.net_r(self.trade(), notional_rupees=100000)                          # no liquidity known
        self.assertEqual(bare["slippage_model"], "half spread only")
        self.assertAlmostEqual(bare["slippage"], 3 / 1e4 * 210_000)

    def test_each_leg_uses_its_own_era(self):
        r = BX.net_r(self.trade("2026-03-30", "2026-04-02"), notional_rupees=100000)
        self.assertEqual(r["eras"], ["2024-10-01", "2026-04-01"])
        self.assertTrue(r["verified"])                                              # plan B7: both eras checked
        buy = costs.charges("delivery", 100000.0, 0.0, day=date(2026, 3, 30))
        sell = costs.charges("delivery", 0.0, 110000.0, day=date(2026, 4, 2))
        self.assertAlmostEqual(r["charges"], buy.total + sell.total)

    def test_size_and_slippage_are_stated(self):
        small = BX.net_r(self.trade(), notional_rupees=10000)["net_r"]
        big = BX.net_r(self.trade(), notional_rupees=1000000)["net_r"]
        self.assertLess(small, big)                                                 # the DP charge is fixed
        base = BX.net_r(self.trade(), notional_rupees=100000, slippage_bps=0)["net_r"]
        slip = BX.net_r(self.trade(), notional_rupees=100000, slippage_bps=10)["net_r"]
        self.assertAlmostEqual(base - slip, 0.001 * (100 + 110) / 5.0)

    def test_not_costed(self):
        self.assertEqual(BX.net_r(self.trade(), notional_rupees=50)["reason"], "the notional buys no whole share")
        self.assertIn("No Zerodha rate era covers",
                      BX.net_r(self.trade("2024-01-02", "2024-01-09"), notional_rupees=100000)["reason"])

    def test_gross_and_net_over_the_same_cases(self):
        g = pd.DataFrame([self.trade(), self.trade("2026-07-01", "2026-07-08", 92.0, result="loss"),
                          {**self.trade("2026-08-03", "2026-08-03"), "result": "unfilled", "entry": None,
                           "r_multiple": None, "exit_price": None},
                          self.trade("2026-09-01", "2026-09-04", side="short"),
                          self.trade("2024-01-02", "2024-01-09")])
        x = BX.expectancy_net(g, notional_rupees=100000)
        self.assertEqual((x["shorts_left_out"], x["costed"], x["unverified"]), (1, 2, 0))
        self.assertEqual(sum(x["not_costed"].values()), 1)
        self.assertEqual((x["gross"]["signals"], x["net"]["signals"]), (3, 3))
        self.assertAlmostEqual(x["gross"]["per_signal"], (2.0 - 1.6) / 3)
        self.assertLess(x["net"]["per_signal"], x["gross"]["per_signal"])
        self.assertLess(x["net"]["per_trade"], x["gross"]["per_trade"])
        self.assertEqual((x["slippage"], x["slippage_verified"], x["half_spread_only"]), ("order-size model", False, 2))
        liq = pd.DataFrame({"symbol": ["ABC"], "signal_date": [pd.Timestamp("2026-05-31")], "adv_rupees": [5e6],
                            "daily_vol_pct": [3.0]})
        y = BX.expectancy_net(g, notional_rupees=100000, liquidity=liq)
        self.assertEqual(y["half_spread_only"], 1)                                  # the June trade is now modelled
        self.assertLess(y["net"]["per_signal"], x["net"]["per_signal"])
        self.assertEqual(y["gross"], x["gross"])
        z = BX.expectancy_net(g, notional_rupees=100000, slippage_bps=0)
        self.assertEqual((z["slippage"], z["slippage_verified"]), ("fixed 0 bps", None))
        self.assertGreater(z["net"]["per_signal"], x["net"]["per_signal"])

    def test_liquidity_is_known_at_the_signal_close(self):
        days = pd.bdate_range("2026-01-01", periods=30)
        rets = [((i * 7) % 5 - 2) * 0.8 for i in range(30)]
        f = pd.DataFrame({"symbol": "ABC", "trade_date": days, "ret_1d_pct": rets, "cash_turnover_avg_cr": 12.5})
        liq = BX.liquidity(f)
        self.assertTrue((liq["adv_rupees"] == 12.5e7).all())
        self.assertTrue(liq["daily_vol_pct"].iloc[:9].isna().all())                 # fewer than 10 returns
        cut = BX.liquidity(f[f.trade_date <= days[24]])
        self.assertAlmostEqual(cut["daily_vol_pct"].iloc[-1], liq["daily_vol_pct"].iloc[24])
        self.assertAlmostEqual(liq["daily_vol_pct"].iloc[24], pd.Series(rets[5:25]).std())


if __name__ == "__main__":
    unittest.main()
