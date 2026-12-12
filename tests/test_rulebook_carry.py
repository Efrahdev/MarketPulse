"""Step 21: carry-adjusted basis, rollover against its own normal, roll cost, arbitrage shadow, and their inputs."""
import dataclasses
import datetime as dt
import math
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from test_rulebook_structure import flat, make  # noqa: E402
from market_pulse.rulebook import carry_inputs as CI, hashing, receipts  # noqa: E402
from market_pulse.rulebook.lenses import carry as C  # noqa: E402

try:
    import duckdb
except ImportError:          # pragma: no cover
    duckdb = None


def panel(T, N=1):
    o, h, l, c = flat(T, N) if N > 1 else flat(T)
    return make(o, h, l, c)


def inputs(p, every=10, near=101.0, nxt=102.0, spot=100.0, rate=0.07, divs=None, oi=None, future=True):
    T, N = p.T, p.N
    ex = [p.sessions[k] for k in range(every - 1, T, every)]
    if future:
        ex.append(p.sessions[-1] + dt.timedelta(days=14))
    full = lambda v: np.broadcast_to(np.asarray(v, float).reshape(-1, 1) if np.ndim(v) else v, (T, N)).astype(float)  # noqa: E731
    o1, o2, o3 = (np.full((T, N), 100.0), np.full((T, N), 20.0), np.zeros((T, N))) if oi is None else oi
    if divs is None:
        divs = CI.Dividends((), ((p.sessions[0], p.sessions[-1] + dt.timedelta(days=60)),))
    return C.CarryInputs(full(near), full(nxt), full(spot), o1, o2, o3, tuple(ex),
                         np.broadcast_to(np.asarray(rate, float), (T,)).astype(float), divs)


class Basis(unittest.TestCase):
    def test_hand_values_and_dividends_inside_and_outside(self):
        p = panel(40)
        s = p.sessions
        exp = s[19]                                            # series 1 runs s[10]..s[19]
        divs = CI.Dividends(((0, s[11], s[15], 2.0),            # known from s[11], ex inside the series
                             (0, s[11], s[25], 3.0),            # ex after the near expiry: not in this basis
                             (0, s[14], s[17], 1.0)),           # not known until s[14]
                            ((s[0], s[-1] + dt.timedelta(60)),))
        m = C.measure(p, inputs(p, divs=divs))
        t = 12
        tau = (exp - s[t]).days
        expect = math.log(1.01) - 0.07 * tau / 365 + math.log(1.02)
        self.assertAlmostEqual(m.basis_log_approx[t, 0], expect, places=12)
        self.assertAlmostEqual(m.basis_ex_dividend[t, 0], math.log(1.01) - 0.07 * tau / 365, places=12)
        pv = 2.0 / (1 + 0.07 * (s[15] - s[t]).days / 365)          # fix 5: F* = (S - PV(Div)) x (1 + r tau)
        self.assertAlmostEqual(m.basis[t, 0], math.log(101.0 / ((100.0 - pv) * (1 + 0.07 * tau / 365))), places=12)
        # on a 2% dividend the old formula is about 4 basis points off: ln(1 + D/S) is not -ln(1 - D/S)
        self.assertAlmostEqual(m.basis[t, 0] - expect, -math.log(0.98) - math.log(1.02), places=4)
        t = 14
        tau = (exp - s[t]).days
        self.assertAlmostEqual(m.basis_log_approx[t, 0], math.log(1.01) - 0.07 * tau / 365 + math.log(1.03),
                               places=12)
        pv = 2.0 / (1 + 0.07 * (s[15] - s[t]).days / 365) + 1.0 / (1 + 0.07 * (s[17] - s[t]).days / 365)
        self.assertAlmostEqual(m.basis[t, 0], math.log(101.0 / ((100.0 - pv) * (1 + 0.07 * tau / 365))), places=12)
        self.assertTrue(m.dividend_inside[14, 0])
        self.assertFalse(m.dividend_inside[18, 0])            # after both ex-dates; the third is past the expiry
        self.assertEqual(m.sessions_left[t], 5)

    def test_unknown_reasons(self):
        p = panel(30)
        rate = np.full(30, 0.07)
        rate[5] = np.nan
        divs = CI.Dividends((), ((p.sessions[0], p.sessions[12]),))
        m = C.measure(p, inputs(p, rate=rate, divs=divs))
        self.assertEqual(m.basis_reason[5, 0], "financing rate unknown")
        self.assertEqual(m.basis_reason[9, 0], "expiry day")
        self.assertTrue(np.isnan(m.basis[9, 0]))
        self.assertEqual(m.basis_reason[11, 0], "dividends not captured")   # spans end before the expiry
        self.assertTrue(np.isfinite(m.basis_ex_dividend[11, 0]))
        self.assertIsNone(m.basis_reason[2, 0])


class Expiry(unittest.TestCase):
    def test_sessions_left_inside_and_past_the_panel(self):
        p = panel(12)
        s = p.sessions                                          # weekdays from Monday 1 January 2024
        ex = (s[4], s[-1] + dt.timedelta(days=7))
        left, sid, tau = C.sessions_to_expiry(s, ex)
        self.assertEqual(list(left[:5]), [4, 3, 2, 1, 0])
        self.assertEqual(left[11], 5)                           # a Tuesday to the next Tuesday
        left2, _, _ = C.sessions_to_expiry(s, ex, holidays=(s[-1] + dt.timedelta(days=2),))
        self.assertEqual(left2[11], 4)
        self.assertEqual(tau[0], (s[4] - s[0]).days)

    def test_buckets(self):
        self.assertEqual(list(C.bucket_of(np.array([-1, 0, 2, 3, 5, 6, 10, 11, 15, 16, 30]))),
                         [-1, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4])


class OwnHistory(unittest.TestCase):
    def test_percentile_uses_only_the_same_bucket(self):
        T = 300
        p = panel(T)
        rng = np.random.default_rng(0)
        near = 100 * np.exp(rng.normal(0.005, 0.002, T))
        m = C.measure(p, inputs(p, near=near))
        b = C.bucket_of(m.sessions_left)
        t = 280
        lo = t - C.HISTORY
        past = m.basis[lo:t, 0][b[lo:t] == b[t]]
        past = past[np.isfinite(past)]
        expect = 100 * ((past < m.basis[t, 0]).sum() + 0.5 * (past == m.basis[t, 0]).sum()) / len(past)
        self.assertAlmostEqual(m.basis_percentile[t, 0], expect)
        self.assertTrue(np.isnan(m.basis_percentile[30, 0]))        # under 20 earlier values in its bucket


class Rollover(unittest.TestCase):
    def test_normal_roll_pattern_is_removed(self):
        T, every = 50, 10
        p = panel(T)
        nextpart = np.array([5, 5, 5, 5, 6, 8, 12, 20, 40, 80] * 5, float)
        oi = (np.full((T, 1), 100.0), nextpart.reshape(T, 1), np.zeros((T, 1)))
        m = C.measure(p, inputs(p, every=every, oi=oi, future=False))
        known = np.isfinite(m.rollover_matched[:, 0])
        self.assertEqual(int(known.sum()), 20)                     # series 3 and 4 have three earlier series
        np.testing.assert_allclose(m.rollover_matched[known, 0], 0.0, atol=1e-12)
        nextpart[46] *= 2
        m2 = C.measure(p, inputs(p, every=every, oi=(oi[0], nextpart.reshape(T, 1), oi[2]), future=False))
        self.assertGreater(m2.rollover_matched[46, 0], 0.0)

    def test_roll_cost(self):
        p = panel(30)
        inp = inputs(p, near=100.0, nxt=101.0)
        m = C.measure(p, inp)
        gap = (inp.expiries[1] - inp.expiries[0]).days
        self.assertAlmostEqual(m.roll_cost[12, 0], math.log(1.01) * 365 / gap)
        self.assertAlmostEqual(m.roll_excess[12, 0], math.log(1.01) * 365 / gap - 0.07)


class Shadow(unittest.TestCase):
    def test_flag_needs_every_part(self):
        T = 305
        p = panel(T)
        near = np.full(T, 100.5)
        near[-1] = 103.0                                            # richest basis in its bucket
        m0 = C.measure(p, inputs(p, near=near))
        a1, a3, dO = np.full((T, 1), 0.2), np.full((T, 1), 0.5), np.full((T, 1), 10.0)
        m = C.measure(p, inputs(p, near=near), a1=a1, a3=a3, oi_change=dO)
        self.assertGreaterEqual(m0.basis_percentile[-1, 0], C.RICH_PCT)
        self.assertEqual(m.arbitrage_shadow[-1, 0], 1.0)
        a3b = a3.copy()
        a3b[-1] = 2.0
        self.assertEqual(C.measure(p, inputs(p, near=near), a1=a1, a3=a3b, oi_change=dO).arbitrage_shadow[-1, 0], 0.0)
        a1b = a1.copy()
        a1b[-1] = np.nan
        self.assertTrue(np.isnan(C.measure(p, inputs(p, near=near), a1=a1b, a3=a3, oi_change=dO).arbitrage_shadow[-1, 0]))


class LookAhead(unittest.TestCase):
    def test_rows_after_t_do_not_change_t(self):
        T = 320
        p = panel(T)
        rng = np.random.default_rng(3)
        near = 100 * np.exp(rng.normal(0.004, 0.002, T))
        nxt = near * np.exp(rng.normal(0.006, 0.001, T))
        oi = (np.full((T, 1), 100.0), rng.uniform(5, 80, (T, 1)), rng.uniform(0, 5, (T, 1)))
        rate = rng.uniform(0.06, 0.07, T)
        a1, a3, dO = rng.normal(0, 1, (T, 1)), rng.uniform(0, 2, (T, 1)), rng.normal(0, 1, (T, 1))
        base = C.measure(p, inputs(p, near=near, nxt=nxt, oi=oi, rate=rate), a1, a3, dO)
        for t in (150, 260, 300):
            n2, x2, r2 = near.copy(), nxt.copy(), rate.copy()
            n2[t + 1:] *= 1.05
            x2[t + 1:] *= 0.9
            r2[t + 1:] = 0.2
            o2 = tuple(x.copy() for x in oi)
            o2[1][t + 1:] *= 3
            b2 = (a1.copy(), a3.copy(), dO.copy())
            for x in b2:
                x[t + 1:] = -x[t + 1:]
            out = C.measure(p, inputs(p, near=n2, nxt=x2, oi=o2, rate=r2), *b2)
            for name in ("basis", "basis_ex_dividend", "basis_percentile", "rollover_matched", "roll_cost",
                         "arbitrage_shadow"):
                np.testing.assert_array_equal(getattr(out, name)[:t + 1], getattr(base, name)[:t + 1], err_msg=name)


@unittest.skipIf(duckdb is None, "duckdb missing")
class Inputs(unittest.TestCase):
    def setUp(self):
        from market_pulse.rulebook import schema
        self.con = duckdb.connect()
        schema.apply(self.con)
        self.p = panel(40)

    def test_dividend_purposes(self):
        self.assertEqual(CI.dividend_amount("Interim Dividend - Rs 5 Per Share"), 5.0)
        self.assertEqual(CI.dividend_amount("Dividend - Re 0.50 Per Share And Special Dividend - Rs 2 Per Share"), 2.5)
        self.assertEqual(CI.dividend_amount("Final Dividend - Rs.11.50 Per Share"), 11.5)
        self.assertIsNone(CI.dividend_amount("Bonus 1:1"))
        self.assertIsNone(CI.dividend_amount("Face Value Split From Rs 10/- To Rs 2/-"))

    def test_corporate_actions_and_coverage(self):
        s = self.p.sessions
        text = ("SYMBOL,COMPANY NAME,SERIES,PURPOSE,FACE VALUE,EX-DATE,RECORD DATE\n"
                f"ABC,Abc Ltd,EQ,Interim Dividend - Rs 4 Per Share,10,{s[20]:%d-%b-%Y},{s[20]:%d-%b-%Y}\n"
                f"XYZ,Xyz Ltd,EQ,Bonus 1:1,10,{s[21]:%d-%b-%Y},{s[21]:%d-%b-%Y}\n")
        n = CI.import_corporate_actions(self.con, text, "corporate_actions_x.csv", s, s[0], s[-1])
        self.assertEqual(n, 1)
        row = self.con.execute("SELECT symbol, amount, known_from FROM rb.dividend").fetchone()
        self.assertEqual(row, ("ABC", 4.0, s[20 - CI.DIVIDEND_NOTICE_SESSIONS]))
        self.p.symbol[:] = "ABC"
        d = CI.dividends(self.con, self.p, as_of="latest")
        self.assertEqual(d.records, ((0, s[15], s[20], 4.0, None, "latest"),))
        d = CI.dividends(self.con, self.p)          # fetched today, long after these sessions: reconstructed
        self.assertEqual(d.records[0][:4], (0, s[15], s[20], 4.0))
        self.assertEqual(d.records[0][5], "reconstructed")
        self.assertEqual(CI.dividends(self.con, self.p, strict=True).records[0][1] > s[-1], True)
        self.assertEqual([sp[:2] for sp in d.spans], [(s[0], s[-1])])
        self.assertGreater(d.spans[0][2], s[-1])                 # imported today: known only from tonight

    def test_financing_rate_and_staleness(self):
        s = self.p.sessions
        text = "Date,Cut-off Yield (%)\n" + f"{s[3]:%d-%m-%Y},6.80\n" + f"{s[8]:%d-%m-%Y},6.90\n"
        self.assertEqual(CI.import_financing_rate(self.con, text, "tbill91_a.csv", s[0], s[-1]), 2)
        r = CI.rate_series(self.con, s)
        self.assertTrue(np.isnan(r[2]))
        self.assertAlmostEqual(r[3], 0.068)
        self.assertAlmostEqual(r[8], 0.069)
        self.assertAlmostEqual(r[8 + CI.RATE_MAX_AGE], 0.069)
        self.assertTrue(np.isnan(r[9 + CI.RATE_MAX_AGE]))

    def at(self, k, hour, days=0):
        return dt.datetime.combine(self.p.sessions[k] + dt.timedelta(days=days), dt.time(hour), tzinfo=hashing.IST)

    def test_a_revised_auction_is_seen_only_from_its_receipt(self):
        """Track B: the rate an evening used is the version that had arrived by its deadline."""
        s = self.p.sessions
        CI.import_financing_rate(self.con, "Date,Yield\n" + f"{s[3]:%Y-%m-%d},6.80\n", "tbill91_a.csv", s[0], s[-1])
        self.con.execute("UPDATE rb.financing_rate SET received_at = ?", [self.at(3, 20)])
        CI.import_financing_rate(self.con, "Date,Yield\n" + f"{s[3]:%Y-%m-%d},7.50\n", "tbill91_b.csv", s[0], s[-1])
        self.con.execute("UPDATE rb.financing_rate SET received_at = ?", [self.at(6, 9)])
        self.con.execute("UPDATE rb.revision SET replaced_at = ?", [self.at(6, 9)])
        ev = {}
        r = CI.rate_series(self.con, s, evidence=ev)
        self.assertTrue(np.allclose(r[3:6], 0.068))
        self.assertTrue(np.allclose(r[6:9], 0.075))
        self.assertEqual(ev[s[4]]["rb.financing_rate"], {("tbill91", str(s[3])): receipts.POINT_IN_TIME})
        self.assertTrue(np.allclose(CI.rate_series(self.con, s, as_of="latest")[3:9], 0.075))
        # the run started before the revision arrived: it never sees it
        late = CI.rate_series(self.con, s, received_by=self.at(5, 21))
        self.assertTrue(np.allclose(late[3:9], 0.068))

    def test_a_revised_dividend_counts_from_its_receipt(self):
        s = self.p.sessions
        self.p.symbol[:] = "ABC"
        row = lambda amt: ("SYMBOL,COMPANY NAME,SERIES,PURPOSE,FACE VALUE,EX-DATE,RECORD DATE\n"
                           f"ABC,Abc Ltd,EQ,Interim Dividend - Rs {amt} Per Share,10,{s[20]:%d-%b-%Y},{s[20]:%d-%b-%Y}\n")
        CI.import_corporate_actions(self.con, row(4), "corporate_actions_a.csv", s, s[0], s[-1])
        self.con.execute("UPDATE rb.dividend SET received_at = ?", [self.at(14, 20)])
        CI.import_corporate_actions(self.con, row(6), "corporate_actions_b.csv", s, s[0], s[-1])
        self.con.execute("UPDATE rb.dividend SET received_at = ?", [self.at(17, 9)])
        self.con.execute("UPDATE rb.revision SET replaced_at = ?", [self.at(17, 9)])
        ev = {}
        recs = [r for r in CI.dividends(self.con, self.p, evidence=ev).records if r[5] == receipts.POINT_IN_TIME]
        self.assertEqual([(r[1], r[3], r[4]) for r in recs], [(s[15], 4.0, s[16]), (s[17], 6.0, None)])
        self.assertEqual(ev[receipts.POINT_IN_TIME], 2)

    def coverage_case(self, imported_k):
        """ABC on every row, one near expiry at s[19], no dividend in the file, the capture imported at s[k] 20:00."""
        s = self.p.sessions
        self.p.symbol[:] = "ABC"
        text = "SYMBOL,COMPANY NAME,SERIES,PURPOSE,FACE VALUE,EX-DATE,RECORD DATE\n"
        CI.import_corporate_actions(self.con, text, "corporate_actions_c.csv", s, s[0], s[-1])
        if imported_k is not None:
            self.con.execute("UPDATE rb.capture SET imported_at = ?", [self.at(imported_k, 20)])
        else:
            self.con.execute("DELETE FROM rb.capture")

    def basis(self, strict=True, received_by=None):
        d = CI.dividends(self.con, self.p, strict=strict, received_by=received_by)
        return C.measure(self.p, inputs(self.p, divs=d))

    def test_delayed_coverage_counts_only_from_its_receipt(self):
        """B.2: knowing that no dividend was announced needs a capture that had arrived by the evening."""
        self.coverage_case(12)
        m = self.basis()
        self.assertEqual(m.basis_reason[11, 0], "dividends not captured")     # before the capture arrived
        self.assertTrue(np.isnan(m.basis[11, 0]))
        self.assertTrue(np.isfinite(m.basis[12, 0]))                          # from its evening on: no dividend
        self.assertTrue(np.isfinite(self.basis(strict=False).basis[11, 0]))  # reconstructed history, not strict
        # a run that started before the capture arrived never sees it
        early = self.basis(received_by=self.at(11, 21))
        self.assertTrue(np.isnan(early.basis[12, 0]))

    def test_a_missing_capture_is_unknown_never_zero(self):
        self.coverage_case(None)
        m = self.basis(strict=False)
        self.assertTrue(np.all(np.isnan(m.basis[:, 0])))
        self.assertTrue(np.isfinite(m.basis_ex_dividend[12, 0]))           # the unadjusted basis is logged apart
        self.assertEqual(m.basis_reason[12, 0], "dividends not captured")

    def test_a_retrospective_dividend_correction_never_reaches_earlier_evenings(self):
        s = self.p.sessions
        self.p.symbol[:] = "ABC"
        head = "SYMBOL,COMPANY NAME,SERIES,PURPOSE,FACE VALUE,EX-DATE,RECORD DATE\n"
        CI.import_corporate_actions(self.con, head, "corporate_actions_a.csv", s, s[0], s[-1])
        self.con.execute("UPDATE rb.capture SET imported_at = ?", [self.at(5, 20)])
        # weeks later a corrected file adds a dividend with ex-date s[18] that the first capture had missed
        late = head + f"ABC,Abc Ltd,EQ,Interim Dividend - Rs 5 Per Share,10,{s[18]:%d-%b-%Y},{s[18]:%d-%b-%Y}\n"
        CI.import_corporate_actions(self.con, late, "corporate_actions_b.csv", s, s[0], s[-1])
        self.con.execute("UPDATE rb.dividend SET received_at = ?", [self.at(16, 9)])
        self.con.execute("UPDATE rb.capture SET imported_at = ? WHERE file_name = 'corporate_actions_b.csv'",
                         [self.at(16, 9)])
        m = self.basis()
        self.assertTrue(np.isfinite(m.basis[14, 0]))      # evening 14 believed, from its capture, no dividend
        self.assertFalse(m.dividend_inside[14, 0])        # and the later correction does not rewrite it
        self.assertTrue(m.dividend_inside[16, 0])          # from its receipt the corrected record counts

    def test_python_selection_matches_the_sql_selection(self):
        """receipts.pick (read in Python) and receipts.as_of (SQL) choose the same version at every moment."""
        s = self.p.sessions
        for k, (amt, hour) in enumerate(((6.8, 20), (7.1, 21), (7.4, 22))):
            CI.import_financing_rate(self.con, "Date,Yield\n" + f"{s[3]:%Y-%m-%d},{amt}\n", f"t{k}.csv", s[0], s[-1])
            self.con.execute("UPDATE rb.financing_rate SET received_at = ?", [self.at(4 + 2 * k, hour)])
            self.con.execute("UPDATE rb.revision SET replaced_at = ? WHERE replaced_at > ?",
                             [self.at(4 + 2 * k, hour), self.at(4 + 2 * k, hour)])
        vs = receipts.versions(self.con, "rb.financing_rate")
        (key, v), = vs.items()
        for k in range(0, 12):
            for hour in (9, 20, 21, 23):
                by = self.at(k, hour)
                for strict in (False, True):
                    sql, prm = receipts.as_of("rb.financing_rate", by, strict=strict)
                    got = self.con.execute(f"SELECT rate_pct, evidence FROM {sql} x", prm).fetchall()
                    mine = receipts.pick(v, by, strict)
                    want = None if not got else got[0]
                    self.assertEqual(None if mine is None else (mine[0]["rate_pct"], mine[1]), want, (k, hour))
                    win = [(c["rate_pct"], e) for c, a, b, e in receipts.windows(v, strict)
                           if (a is None or a <= by) and (b is None or by < b)]
                    self.assertEqual(win[0] if win else None, want, (k, hour, "windows"))

    def test_inbox_skips_files_seen_before(self):
        s = self.p.sessions
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / f"tbill91_{s[0]:%Y%m%d}_{s[-1]:%Y%m%d}.csv"
            f.write_text("Date,Yield\n" + f"{s[3]:%Y-%m-%d},6.5\n")
            self.assertEqual(CI.import_inbox(self.con, Path(d), s), {f.name: 1})
            self.assertEqual(CI.import_inbox(self.con, Path(d), s), {f.name: 0})


if __name__ == "__main__":
    unittest.main()
