"""Step 20: OI lenses. Shares not contracts, lot revisions, expiry days, series matching, splits, look-ahead."""
import dataclasses
import datetime
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from test_rulebook_structure import flat, make  # noqa: E402
from market_pulse.rulebook.lenses import oi as O  # noqa: E402


def setup(T, oi, ret=None, nxt=None, vol=None, lot=None, every=5):
    o, h, l, c = flat(T)
    p = make(o, h, l, c)
    if ret is not None:
        p = dataclasses.replace(p, ret=np.asarray(ret, float).reshape(T, 1))
    ex = tuple(p.sessions[k] for k in range(every - 1, T, every))      # an expiry every `every` sessions
    ex = ex + (p.sessions[-1] + datetime.timedelta(days=30),)          # the running series' expiry is known ahead
    f = O.Futures(np.asarray(oi, float).reshape(T, 1),
                  np.full((T, 1), 0.0) if nxt is None else np.asarray(nxt, float).reshape(T, 1),
                  np.full((T, 1), 1e6) if vol is None else np.asarray(vol, float).reshape(T, 1),
                  np.full((T, 1), 500.0) if lot is None else np.asarray(lot, float).reshape(T, 1),
                  np.full((T, 1), 40.0), np.zeros((T, 1), bool), ex)
    return p, f


class Classes(unittest.TestCase):
    def test_four_classes_and_n20(self):
        T = 25
        oi = 1000 + np.cumsum(np.r_[0, [10, 10, -10, -10] * 6])
        ret = np.r_[0, [0.01, -0.01, 0.01, -0.01] * 6]
        p, f = setup(T, oi, ret)
        m = O.measure(p, f)
        self.assertEqual(list(m.cls[1:5, 0]), [O.LB, O.SB, O.SC, O.LU])
        self.assertEqual(m.n20[24, 0], 0.0)                 # 5 long build-ups, 5 short build-ups
        self.assertTrue(m.expiry_day[4])

    def test_quality_of_move_is_two_sums(self):
        T = 21
        oi = 1000 + np.cumsum(np.r_[0, [5, -5] * 10])
        ret = np.r_[0, [0.02, -0.01] * 10]
        m = O.measure(*setup(T, oi, ret))
        self.assertAlmostEqual(m.up_sum[20, 0], 0.2)
        self.assertAlmostEqual(m.down_sum[20, 0], -0.1)

    def test_holding_intensity_and_crowding(self):
        T = 260
        oi = np.linspace(1e6, 2e6, T)
        m = O.measure(*setup(T, oi, vol=np.full(T, 1e5)))
        step = (2e6 - 1e6) / (T - 1)
        self.assertAlmostEqual(m.hi10[259, 0], 10 * step / 1e6)
        self.assertEqual(m.oi_percentile[259, 0], 100.0)


class Series(unittest.TestCase):
    def test_normal_series_pattern_is_removed(self):
        T = 40
        pattern = [1000, 1100, 1200, 1300, 600]             # builds through the series, drops at expiry
        oi = np.array(pattern * 8, float)
        m = O.measure(*setup(T, oi))
        known = np.isfinite(m.sm[:, 0])
        self.assertTrue(known.any())
        np.testing.assert_allclose(m.sm[known, 0], 0.0, atol=1e-12)
        oi2 = oi.copy()
        oi2[36:39] *= 1.2                                    # extra build-up in the last series
        m2 = O.measure(*setup(T, oi2))
        self.assertGreater(m2.sm[37, 0], 0.0)

    def test_series_days(self):
        T = 12
        p, f = setup(T, np.full(T, 1000.0))
        m = O.measure(p, f)
        self.assertEqual(list(m.series_day[:12]), [-1] * 5 + [0, 1, 2, 3, 4, 0, 1])


class SharesNotContracts(unittest.TestCase):
    def test_lot_revision_is_flagged_and_moves_nothing(self):
        T = 30
        oi = np.linspace(1e6, 1.3e6, T)
        lot = np.full(T, 500.0)
        lot[15:] = 250.0
        a = O.measure(*setup(T, oi))
        b = O.measure(*setup(T, oi, lot=lot))
        self.assertTrue(b.lot_revision[15, 0])
        np.testing.assert_array_equal(a.change, b.change)

    def test_a_split_is_not_a_buildup(self):
        T = 80
        rng = np.random.default_rng(0)
        oi = 1e6 * np.exp(np.cumsum(rng.normal(0, 0.02, T)))
        ret = rng.normal(0, 0.01, T)
        p, f = setup(T, oi, ret)
        a = O.measure(p, f)
        fac = np.ones((T, 1))
        fac[40] = 0.5
        oi2 = oi.copy()
        oi2[40:] *= 2
        p2 = dataclasses.replace(p, factor=fac)
        p2.raw["close"] = p.raw["close"].copy()
        p2.raw["close"][40:] /= 2
        f2 = dataclasses.replace(f, oi=oi2.reshape(T, 1))
        b = O.measure(p2, f2)
        np.testing.assert_allclose(b.change, a.change, rtol=1e-9, equal_nan=True)
        np.testing.assert_allclose(b.reference_distance, a.reference_distance, atol=1e-12, equal_nan=True)


class LookAhead(unittest.TestCase):
    def test_rows_after_t_do_not_change_t(self):
        T = 300
        rng = np.random.default_rng(5)
        oi = 1e6 * np.exp(np.cumsum(rng.normal(0, 0.02, T)))
        ret = rng.normal(0, 0.01, T)
        base = O.measure(*setup(T, oi, ret, nxt=oi * 0.3))
        for t in (100, 200, 280):
            oi2, r2 = oi.copy(), ret.copy()
            oi2[t + 1:] *= 3
            r2[t + 1:] = -r2[t + 1:]
            nx2 = np.r_[oi[:t + 1] * 0.3, oi2[t + 1:] * 0.7]
            out = O.measure(*setup(T, oi2, r2, nxt=nx2))
            for name in ("change", "n20", "sm", "up_sum", "down_sum", "next_share_matched", "oi_percentile", "hi10",
                         "reference_distance"):
                np.testing.assert_array_equal(getattr(out, name)[:t + 1], getattr(base, name)[:t + 1], err_msg=name)


class Loader(unittest.TestCase):
    def test_reads_shares_and_the_published_calendar(self):
        import duckdb
        T = 6
        p, _ = setup(T, np.full(T, 1.0))
        p.symbol[:] = "ABC"
        con = duckdb.connect()
        con.execute("CREATE SCHEMA clean; CREATE SCHEMA ref")
        con.execute("CREATE TABLE clean.fno_stock_1d (trade_date DATE, symbol VARCHAR, fut_oi_shares DOUBLE, "
                    "fut_oi_next_shares DOUBLE, fut_volume_shares DOUBLE, lot_size DOUBLE, mwpl_used_pct DOUBLE, "
                    "in_ban BOOLEAN)")
        con.execute("CREATE TABLE clean.futures_1d (expiry_date DATE, underlying_type VARCHAR)")
        con.execute("CREATE TABLE ref.fo_expiry (expiry_date DATE, underlying_type VARCHAR)")
        for t, d in enumerate(p.sessions):
            con.execute("INSERT INTO clean.fno_stock_1d VALUES (?, 'ABC', ?, 10, 5, 500, 40, ?)", [d, 100.0 + t, t == 3])
        con.execute("INSERT INTO clean.futures_1d VALUES (?, 'stock')", [p.sessions[2]])
        later = p.sessions[-1] + datetime.timedelta(days=20)
        con.execute("INSERT INTO ref.fo_expiry VALUES (?, 'stock'), (?, 'index')", [later, later + datetime.timedelta(1)])
        f = O.load(con, p)
        self.assertEqual(list(f.oi[:, 0]), [100.0 + t for t in range(T)])
        self.assertEqual(f.expiries, (p.sessions[2], later))
        self.assertTrue(f.ban[3, 0] and not f.ban[2, 0])


if __name__ == "__main__":
    unittest.main()


class NeutralStates(unittest.TestCase):
    """Fix 6 (outside review): observed states, not participant labels; flat apart from unknown."""

    def test_state_names(self):
        self.assertEqual((O.LB, O.SB, O.SC, O.LU, O.FLAT),
                         ("price_up_oi_up", "price_down_oi_up", "price_up_oi_down", "price_down_oi_down", "flat"))
        self.assertEqual(O.CONVENTIONAL[O.LB], "long build-up")
        src = (ROOT / "src/market_pulse/rulebook/lenses/oi.py").read_text()
        self.assertNotIn('"long_buildup"', src)

    def test_flat_is_known_and_unknown_is_none(self):
        T = 6
        oi = np.array([1000, 1000, 1010, np.nan, 1020, 1030], float)
        ret = np.array([0, 0.01, 0.0, 0.01, 0.01, -0.01])
        m = O.measure(*setup(T, oi, ret))
        self.assertEqual(m.cls[1, 0], O.FLAT)               # OI unchanged
        self.assertEqual(m.cls[2, 0], O.FLAT)               # price unchanged
        self.assertIsNone(m.cls[3, 0])                      # OI unknown
        self.assertEqual(m.cls[5, 0], O.SB)
