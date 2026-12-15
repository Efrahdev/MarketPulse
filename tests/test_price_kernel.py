"""Plan step A2: one price kernel (market_pulse/price_kernel.py) for every daily return in the app.

Acceptance: TECHM's ex-date is +4.8% and POLICYBZR's real -36% stays. Consecutive actions, raw and adjusted
previous-close sources, unknown actions, missing sessions, a Muhurat session, demergers, quantity and OI
restatement and cut-offs are each tested. Rotation, Atlas, the end-of-day strategy, the dashboard's daily rows and
the live (provisional) row give the same value for the same stock-day.
"""
from datetime import date, datetime, timedelta
import math
from pathlib import Path
import sys
from unittest import TestCase
from unittest.mock import patch

import duckdb
import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse import price_kernel as K  # noqa: E402
from market_pulse.intelligence import panel as panel_mod, validated_returns  # noqa: E402
from market_pulse.intelligence.corporate_actions import Event, Registry  # noqa: E402
from market_pulse.nse import adjust, readings, settings as nse_settings, signals  # noqa: E402
from market_pulse.nse.common import cfg  # noqa: E402

EVIDENCE = ("https://example.org/circular",)


# ----------------------------------------------------------------------------- the real register's two cases
class RealRegister(TestCase):
    """The register in config/: TECHM split 1:2 on 30 Nov 2026, POLICYBZR's corroborated crash on 24 Sep 2026."""

    def one(self, symbol, days, close, previous):
        c, p = np.array(close, float)[:, None], np.array(previous, float)[:, None]
        return K.compute(days, days, (symbol,), c, c * 1.01, c * 0.99, c, p, np.ones_like(c), K.register())

    def test_techm_ex_date_is_plus_4_8_percent_on_either_previous_close_basis(self):
        days = (date(2026, 11, 27), date(2026, 11, 30), date(2026, 12, 1))
        for basis, previous in (("raw", 1813.9), ("adjusted", 906.95)):
            with self.subTest(basis=basis):
                r = self.one("TECHM", days, [1813.9, 950.5, 960.0], [1800.0, previous, 950.5])
                self.assertAlmostEqual(r.ret[1, 0], 950.5 / 906.95 - 1)          # +4.80%, not -47.6%
                self.assertAlmostEqual(100 * r.ret[1, 0], 4.80, places=2)
                self.assertAlmostEqual(r.reference[1, 0], 906.95)
                self.assertEqual(r.reason[1, 0], "accepted")
                self.assertFalse(r.breaks.any())

    def test_policybzr_real_minus_36_percent_stays(self):
        days = (date(2026, 9, 23), date(2026, 9, 24), date(2026, 9, 25))
        r = self.one("POLICYBZR", days, [1886.3, 1207.2, 1210.0], [1880.0, 1886.3, 1207.2])
        self.assertAlmostEqual(r.ret[1, 0], 1207.2 / 1886.3 - 1)
        self.assertAlmostEqual(100 * r.ret[1, 0], -36.0, places=1)
        self.assertAlmostEqual(r.move[1, 0], r.ret[1, 0])

    def test_a_move_the_register_does_not_bind_to_these_prices_is_blocked(self):
        days = (date(2026, 9, 23), date(2026, 9, 24), date(2026, 9, 25))
        r = self.one("POLICYBZR", days, [1886.3, 1100.0, 1110.0], [1880.0, 1886.3, 1100.0])
        self.assertTrue(np.isnan(r.ret[1, 0]))
        self.assertEqual(r.reason[1, 0], "extreme_evidence_mismatch")
        self.assertTrue(r.breaks[1, 0])


# ----------------------------------------------------------------------------- a stored database with every case
SYMBOLS = ("PLAIN", "SPLT", "ADJD", "CONS", "CRSH", "WILD", "UNKN", "DMRG", "GAPP")
REGULAR = [date(2026, 10, 26) + timedelta(days=k) for k in range(42)
           if (date(2026, 10, 26) + timedelta(days=k)).weekday() < 5]
MUHURAT = date(2026, 11, 8)                       # a Sunday evening session, not an analysis day
EXCHANGE = sorted(REGULAR + [MUHURAT])
ANALYSIS = REGULAR
S = REGULAR[12]         # SPLT 1:2 split, NSE previous close raw (as TECHM's was)
A = REGULAR[14]         # ADJD 1:5 split, NSE previous close already adjusted
C1, C2 = REGULAR[16], REGULAR[17]   # CONS: a 1:1 bonus, then a 1:5 split the next day
X = REGULAR[18]         # CRSH: a crash the register verifies
W = REGULAR[19]         # WILD: a 40% fall nobody recorded
U = REGULAR[20]         # UNKN: NSE's previous close re-based with no register entry
D = REGULAR[21]         # DMRG: a demerger
G = REGULAR[22]         # GAPP: no row this session
FACTOR = {("SPLT", S): 0.5, ("ADJD", A): 0.2, ("CONS", C1): 0.5, ("CONS", C2): 0.2}


def economic(j):
    """The true price path of stock j on the exchange axis (a share bought at the start, no actions)."""
    out, p = [], 100.0
    for k, _ in enumerate(EXCHANGE):
        if k:
            p *= 1 + 0.01 * math.sin(k + j)
        out.append(p)
    return out


def build():
    """Rows exactly as NSE states them, the register that explains them, and the true returns."""
    rows, truth = [], {}
    crash = {}
    for j, symbol in enumerate(SYMBOLS):
        true = economic(j)
        if symbol in ("CRSH", "WILD", "DMRG"):
            day = {"CRSH": X, "WILD": W, "DMRG": D}[symbol]
            k0 = EXCHANGE.index(day)
            cut = {"CRSH": 0.64, "WILD": 0.60, "DMRG": 0.70}[symbol]
            true = [p * (cut if k >= k0 else 1.0) for k, p in enumerate(true)]
        basis, previous_raw = 1.0, None
        for k, day in enumerate(EXCHANGE):
            factor = FACTOR.get((symbol, day), 1.0)
            basis *= factor
            close = round(true[k] * basis, 2)
            if symbol == "UNKN" and day >= U:
                close = round(true[k] * 0.7, 2)          # the market price after an unannounced adjustment
            stated = previous_raw
            if symbol == "ADJD" and day == A:
                stated = round(previous_raw * factor, 2)  # NSE adjusted the previous close itself
            if symbol == "UNKN" and day == U:
                stated = round(previous_raw * 0.7, 2)     # NSE re-based it; the register knows nothing
            if symbol == "GAPP" and day == G:
                continue                                  # suspended: no row
            if previous_raw is not None:
                truth[symbol, day] = close / (previous_raw * factor) - 1
            rows.append({"trade_date": day, "symbol": symbol, "series": "EQ", "open": close, "high": close * 1.01,
                         "low": close * 0.99, "close": close, "last": close, "prev_close": stated, "vwap": close,
                         "volume": round(1000 / basis), "turnover_rs": 1e7, "trades": 10,
                         "delivery_qty": round(500 / basis), "delivery_pct": 50.0, "is_fno": True,
                         "adj_factor": 1.0})
            if symbol == "CRSH" and day in (EXCHANGE[EXCHANGE.index(X) - 1], X):
                crash[day] = close
            previous_raw = close
    registry = Registry((
        Event("SPLT", S, "share_count", EVIDENCE, 1, 2),
        Event("ADJD", A, "share_count", EVIDENCE, 1, 5),
        Event("CONS", C1, "share_count", EVIDENCE, 1, 2),
        Event("CONS", C2, "share_count", EVIDENCE, 1, 5),
        Event("CRSH", X, "verified_extreme", EVIDENCE, prior_close=crash[EXCHANGE[EXCHANGE.index(X) - 1]],
              close=crash[X]),
        Event("DMRG", D, "complex", EVIDENCE),
    ))
    return pd.DataFrame(rows), registry, truth


def futures(frame):
    out = []
    for row in frame[frame.symbol == "SPLT"].itertuples():
        out.append({"trade_date": row.trade_date, "symbol": "SPLT", "lot_size": 500,
                    "fut_oi_shares": 10 * row.volume, "fut_oi_change_shares": 0, "fut_volume_shares": row.volume,
                    "near_close": row.close, "in_ban": False})
    frame = pd.DataFrame(out)
    # on the ex-date NSE's change is against the old share count: the whole doubling
    frame.loc[frame.trade_date == S, "fut_oi_change_shares"] = 10 * 2000 - 10 * 1000
    return frame


def database(frame, fno=None):
    db = duckdb.connect()
    db.execute(nse_settings.path("schema_sql").read_text(encoding="utf-8"))
    db.register("_p", frame)
    db.execute("INSERT INTO clean.stock_eod_1d BY NAME SELECT * FROM _p")
    db.unregister("_p")
    if fno is not None:
        db.register("_f", fno)
        db.execute("INSERT INTO clean.fno_stock_1d BY NAME SELECT * FROM _f")
        db.unregister("_f")
    for day in EXCHANGE:
        db.execute("INSERT INTO ref.trading_day (trade_date, session_type, use_in_analysis) VALUES (?, ?, ?)",
                   [day, "muhurat" if day == MUHURAT else "regular", day != MUHURAT])
    db.execute("INSERT INTO ref.instrument (symbol, is_fno, is_nifty500, tv_sector, tv_industry) "
               "SELECT unnest(?::VARCHAR[]), true, true, 'Sector', 'Industry'", [list(SYMBOLS)])
    return db


class Stored(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.frame, cls.registry, cls.truth = build()
        cls.db = database(cls.frame, futures(cls.frame))
        cls.patch = patch.object(K, "register", return_value=cls.registry)
        cls.patch.start()
        cls.k = K.load(cls.db, SYMBOLS, ANALYSIS[0], ANALYSIS[-1])

    @classmethod
    def tearDownClass(cls):
        cls.patch.stop()
        cls.db.close()

    def ret(self, symbol, day):
        return self.k.at(symbol, day)


class Kernel(Stored):
    def test_axes(self):
        self.assertEqual(self.k.sessions, tuple(ANALYSIS))
        self.assertNotIn(MUHURAT, self.k.sessions)

    def test_raw_and_adjusted_previous_close_both_give_the_true_return(self):
        for symbol, day in (("SPLT", S), ("ADJD", A)):
            ret, move, reason = self.ret(symbol, day)
            self.assertAlmostEqual(ret, self.truth[symbol, day], places=4, msg=symbol)
            self.assertEqual(reason, "accepted")

    def test_consecutive_actions(self):
        for day in (C1, C2):
            ret, _, _ = self.ret("CONS", day)
            self.assertAlmostEqual(ret, self.truth["CONS", day], places=4)
        factor = K.share_factors(["CONS"], ANALYSIS, ANALYSIS[-1])[:, 0]
        self.assertAlmostEqual(factor[ANALYSIS.index(C1) - 1], 0.1)   # both actions restate the rows before C1
        self.assertAlmostEqual(factor[ANALYSIS.index(C1)], 0.2)       # only the split restates C1 itself
        self.assertEqual(factor[ANALYSIS.index(C2)], 1.0)

    def test_a_verified_crash_stays_and_an_unrecorded_one_is_shown_but_not_used(self):
        ret, move, _ = self.ret("CRSH", X)
        self.assertAlmostEqual(ret, self.truth["CRSH", X], places=4)
        self.assertLess(ret, -0.25)
        ret, move, reason = self.ret("WILD", W)
        self.assertIsNone(ret)
        self.assertAlmostEqual(move, self.truth["WILD", W], places=4)   # a display still shows the fall
        self.assertEqual(reason, "unverified_extreme")
        self.assertFalse(self.k.breaks[self.k.row(W), self.k.column("WILD")])   # its basis is known

    def test_an_unknown_basis_is_blocked_and_breaks_the_stock(self):
        ret, move, reason = self.ret("UNKN", U)
        self.assertIsNone(ret)
        self.assertIsNone(move)
        self.assertEqual(reason, "unverified_reference_change")
        self.assertEqual(self.k.break_days()["UNKN"], [U])
        self.assertTrue(np.isnan(self.k.reference[self.k.row(U), self.k.column("UNKN")]))

    def test_a_demerger_is_blocked_and_breaks_the_stock(self):
        ret, move, reason = self.ret("DMRG", D)
        self.assertIsNone(ret)
        self.assertIsNone(move)
        self.assertEqual(reason, "unresolved_corporate_action")
        self.assertEqual(K.restart_dates(ANALYSIS[-1], self.registry, self.k.break_days())["DMRG"], D)

    def test_a_missing_session_has_no_return_across_it(self):
        self.assertIsNone(self.ret("GAPP", G)[0])
        after = REGULAR[REGULAR.index(G) + 1]
        ret, move, reason = self.ret("GAPP", after)
        self.assertIsNone(ret)
        self.assertEqual(reason, "missing_or_invalid_price")
        self.assertIsNotNone(self.ret("GAPP", REGULAR[REGULAR.index(G) + 2])[0])

    def test_the_muhurat_session_folds_into_the_next_analysis_day(self):
        nxt = REGULAR[[d > MUHURAT for d in REGULAR].index(True)]
        ret, _, _ = self.ret("PLAIN", nxt)
        expected = (1 + self.truth["PLAIN", MUHURAT]) * (1 + self.truth["PLAIN", nxt]) - 1
        self.assertAlmostEqual(ret, expected, places=4)

    def test_every_other_day_is_the_true_return(self):
        checked = 0
        for (symbol, day), true in self.truth.items():
            if day not in ANALYSIS or day in (U, D, W, G) or symbol == "GAPP" and day > G \
                    or EXCHANGE[EXCHANGE.index(day) - 1] == MUHURAT:
                continue
            ret, _, _ = self.ret(symbol, day)
            if symbol in ("UNKN", "DMRG") and day > {"UNKN": U, "DMRG": D}[symbol]:
                self.assertAlmostEqual(ret, true, places=4)
            elif day > ANALYSIS[0]:
                self.assertAlmostEqual(ret, true, places=4, msg=f"{symbol} {day}")
            checked += 1
        self.assertGreater(checked, 200)

    def test_a_late_row_does_not_change_an_earlier_return(self):
        early = K.load(self.db, SYMBOLS, ANALYSIS[0], S)
        np.testing.assert_array_equal(early.ret, self.k.ret[: len(early.sessions)])


class CutOffs(Stored):
    def test_an_action_after_the_cut_off_is_not_applied(self):
        before = REGULAR[REGULAR.index(S) - 1]
        self.assertTrue((K.share_factors(["SPLT"], ANALYSIS, before) == 1.0).all())
        self.assertAlmostEqual(K.share_factors(["SPLT"], ANALYSIS, S)[0, 0], 0.5)
        self.assertFalse(K.ex_dates(["SPLT"], ANALYSIS, before).any())
        raw = self.frame[self.frame.symbol == "SPLT"]
        eod, _ = adjust.apply(raw[raw.trade_date <= before], raw.iloc[:0], self.registry)
        np.testing.assert_allclose(eod["close"], raw[raw.trade_date <= before]["close"])

    def test_dashboard_rows_of_a_past_day_show_that_days_prices(self):
        before = REGULAR[REGULAR.index(S) - 1]
        then, _ = readings.daily_readings(self.db, ["SPLT"], ANALYSIS[0], before)
        now, _ = readings.daily_readings(self.db, ["SPLT"], ANALYSIS[0], ANALYSIS[-1])
        stored = float(self.frame[(self.frame.symbol == "SPLT") & (self.frame.trade_date == before)]["close"].iloc[0])
        self.assertAlmostEqual(then["SPLT"][before.isoformat()]["c"], stored)
        self.assertAlmostEqual(now["SPLT"][before.isoformat()]["c"], stored * 0.5)

    def test_a_replay_panel_is_rebased_on_its_own_day(self):
        panel = panel_mod.load_daily(self.db, list(SYMBOLS), ANALYSIS[-1])
        k = ANALYSIS.index(S) - 1
        then = panel.through(k)
        self.assertTrue((then.share_factor[:, panel.symbols.index("SPLT")] == 1.0).all())
        direct = panel_mod.load_daily(self.db, list(SYMBOLS), ANALYSIS[k])
        np.testing.assert_array_equal(then.ret, direct.ret)
        np.testing.assert_allclose(then.share_factor, direct.share_factor)


class Quantities(Stored):
    def test_volume_and_oi_are_in_one_share_basis_and_the_ex_date_oi_change_is_unknown(self):
        panel = panel_mod.load_daily(self.db, list(SYMBOLS), ANALYSIS[-1])
        j = panel.symbols.index("SPLT")
        np.testing.assert_allclose(panel.restated("volume")[:, j], 2000.0)
        np.testing.assert_allclose(panel.restated("fut_oi")[:, j], 20000.0)
        change = panel.restated("fut_oi_change")[:, j]
        self.assertTrue(np.isnan(change[ANALYSIS.index(S)]))
        self.assertTrue((change[np.arange(len(change)) != ANALYSIS.index(S)] == 0).all())
        self.assertEqual(panel.volume[0, j], 1000.0)                 # the stored values stay raw

    def test_strategy_quantities_are_restated(self):
        d = signals.load_inputs(self.db)
        splt = d["eod"][d["eod"].symbol == "SPLT"]
        np.testing.assert_allclose(splt["volume"], 2000.0)
        oi = d["fno"][d["fno"].symbol == "SPLT"]
        np.testing.assert_allclose(oi["fut_oi_shares"], 20000.0)
        self.assertTrue(oi[pd.to_datetime(oi.trade_date).dt.date == S]["fut_oi_change_shares"].isna().all())


class Windows(Stored):
    def test_a_blocked_day_blocks_every_return_window_across_it(self):
        d = signals.load_inputs(self.db)
        p = signals.price_signals(d["eod"], cfg())
        wild = p[p.symbol == "WILD"].set_index(pd.to_datetime(p[p.symbol == "WILD"].trade_date).dt.date)
        k = list(wild.index).index(W)
        self.assertTrue(wild["ret_5d_pct"].iloc[k:k + 5].isna().all())
        self.assertFalse(np.isnan(wild["ret_5d_pct"].iloc[k + 5]))
        panel = panel_mod.load_daily(self.db, list(SYMBOLS), ANALYSIS[-1])
        line = panel.adjusted_close()[:, panel.symbols.index("WILD")]
        self.assertTrue(np.isnan(line[ANALYSIS.index(W)]))
        self.assertTrue(np.isfinite(line[ANALYSIS.index(W) + 1]))

    def test_a_basis_break_restarts_level_history(self):
        d = signals.load_inputs(self.db)
        for symbol, day in (("UNKN", U), ("DMRG", D)):
            days = pd.to_datetime(d["eod"][d["eod"].symbol == symbol].trade_date).dt.date
            self.assertEqual(days.min(), day, symbol)
        rows, _ = readings.daily_readings(self.db, ["UNKN", "DMRG"], ANALYSIS[0], ANALYSIS[-1])
        self.assertEqual(min(rows["UNKN"]), U.isoformat())
        self.assertIsNone(rows["UNKN"][U.isoformat()]["prev_close"])
        self.assertEqual(min(rows["DMRG"]), D.isoformat())


class Checks(Stored):
    def test_the_pipeline_reports_an_unrecorded_move(self):
        self.assertEqual([(s, d) for s, d, _ in adjust.unrecorded_moves(self.db, registry=self.registry)],
                         [("WILD", W)])


class OneValueEverywhere(Stored):
    """Rotation, Atlas, the strategy, the dashboard rows and the live row give one value per stock-day."""

    def test_every_consumer(self):
        panel = panel_mod.load_daily(self.db, list(SYMBOLS), ANALYSIS[-1])
        atlas = validated_returns.load_research(self.db, panel, allow_unverified_history=True,
                                                corporate_actions=self.registry)
        strategy = signals.load_inputs(self.db)["eod"]
        strategy = {(r.symbol, pd.Timestamp(r.trade_date).date()): r.ret for r in strategy.itertuples()}
        rows, _ = readings.daily_readings(self.db, list(SYMBOLS), ANALYSIS[0], ANALYSIS[-1])
        compared = 0
        for t, day in enumerate(ANALYSIS):
            for j, symbol in enumerate(SYMBOLS):
                kernel = self.k.ret[t, j]
                with self.subTest(symbol=symbol, day=day):
                    self.assertTrue(_same(panel.ret[t, panel.symbols.index(symbol)], kernel), "Rotation")
                    self.assertTrue(_same(atlas.analytical[t, atlas.symbols.index(symbol)], kernel), "Atlas")
                    if (symbol, day) in strategy:
                        self.assertTrue(_same(strategy[symbol, day], kernel), "strategy")
                    row = rows[symbol].get(day.isoformat())
                    if row is not None:
                        shown = row["c"] / row["prev_close"] - 1 if row["prev_close"] else np.nan
                        self.assertTrue(_same(shown, self.k.move[t, j]), "dashboard")
                        if np.isfinite(kernel):
                            self.assertAlmostEqual(shown, kernel, places=12)
                compared += np.isfinite(kernel)
        self.assertGreater(compared, 250)

    def test_the_live_row_matches_the_completed_day(self):
        for symbol, day in (("SPLT", S), ("ADJD", A), ("CONS", C2), ("PLAIN", S), ("WILD", W), ("DMRG", D)):
            with self.subTest(symbol=symbol, day=day):
                before = REGULAR[REGULAR.index(day) - 1]
                panel = panel_mod.load_daily(self.db, list(SYMBOLS), before)
                closes = self.frame[self.frame.trade_date == day].set_index("symbol")["close"]
                values = {"close": np.array([closes.get(s, np.nan) for s in panel.symbols], float)}
                live = panel_mod.with_provisional_row(panel, day, datetime(day.year, day.month, day.day, 12), values)
                j = live.symbols.index(symbol)
                self.assertTrue(_same(live.ret[-1, j], self.k.ret[self.k.row(day), self.k.column(symbol)]))
                if symbol == "SPLT":
                    self.assertAlmostEqual(live.share_factor[0, j], 0.5)   # history restated for today's split
                    self.assertTrue(live.ex_date[-1, j])


def _same(a, b):
    a, b = float(a), float(b)
    return (np.isnan(a) and np.isnan(b)) or (np.isfinite(a) and np.isfinite(b) and abs(a - b) < 1e-12)


class LiveReading(TestCase):
    def test_live_on_an_ex_date_and_on_a_complex_action(self):
        registry = Registry((Event("AAA", date(2026, 12, 1), "share_count", EVIDENCE, 1, 2),
                             Event("BBB", date(2026, 12, 1), "complex", EVIDENCE)))
        ret, move, reference = K.live("AAA", date(2026, 12, 1), 200.0, 105.0, registry)
        self.assertAlmostEqual(ret, 0.05)
        self.assertAlmostEqual(reference, 100.0)
        self.assertEqual(K.live("BBB", date(2026, 12, 1), 200.0, 150.0, registry), (None, None, None))
        ret, move, _ = K.live("CCC", date(2026, 12, 1), 200.0, 120.0, registry)
        self.assertIsNone(ret)
        self.assertAlmostEqual(move, -0.4)
        self.assertEqual(K.live_factor("BBB", date(2026, 12, 1), registry), None)
        self.assertEqual(K.live_factor("CCC", date(2026, 12, 1), registry), 1.0)
