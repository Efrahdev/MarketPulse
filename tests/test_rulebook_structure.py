"""Step 18: structure diagnostics. One hand toy per diagnostic, split basis, look-ahead, fence."""
import dataclasses
import sys
import unittest
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from rulebook_fixtures import synthetic_panel, weekdays  # noqa: E402
from market_pulse.rulebook.lenses import structure as S  # noqa: E402


def make(o, h, l, c, v=None, turnover=None, factor=None, prev=None):
    c = np.asarray(c, float)
    if c.ndim == 1:
        o, h, l, c = (np.asarray(x, float)[:, None] for x in (o, h, l, c))
    T, N = c.shape
    p = synthetic_panel(weekdays(date(2024, 1, 1), T), tuple(f"S{j}" for j in range(N)), c)
    v = np.full((T, N), 1000.0) if v is None else np.asarray(v, float).reshape(T, N)
    tv = c * v if turnover is None else np.asarray(turnover, float).reshape(T, N)
    pc = np.vstack([np.full((1, N), np.nan), c[:-1]]) if prev is None else np.asarray(prev, float).reshape(T, N)
    raw = dict(p.raw, open=np.asarray(o, float), high=np.asarray(h, float), low=np.asarray(l, float), close=c,
               prev_close=pc, volume=v, turnover=tv)
    with np.errstate(invalid="ignore", divide="ignore"):
        ret = c / pc - 1
    return dataclasses.replace(p, raw=raw, ret=ret, factor=np.ones((T, N)) if factor is None else factor)


def flat(T, close=100.0, width=2.0):
    c = np.full(T, close)
    return c, c + width / 2, c - width / 2, c


def deliv(T, N=1, dn=-1.0, sur=1.0):
    return SimpleNamespace(vs_own_normal=np.full((T, N), dn), surprise=np.full((T, N), sur))


class Toys(unittest.TestCase):
    def test_compression_ratio(self):
        o, h, l, c = flat(81)
        h[61:], l[61:] = 100.5, 99.5                       # range 2 for 60 sessions, then 1 for 20
        m = S.measure(make(o, h, l, c))
        self.assertAlmostEqual(m.compression_ratio[80, 0], 0.5)
        self.assertTrue(np.isnan(m.compression_ratio[79, 0]))   # row 0 has no previous close

    def test_own_percentile_mid_rank(self):
        x = np.array([[1.0], [2.0], [3.0], [4.0], [2.5], [2.0]])
        out = S.own_percentile(x, history=4)
        self.assertAlmostEqual(out[4, 0], 50.0)
        self.assertAlmostEqual(out[5, 0], 100 * (0 + 0.5 * 1) / 4)    # past 2, 3, 4, 2.5: none below, one equal

    def test_inside_week(self):
        o, h, l, c = flat(15)                               # 2024-01-01 is a Monday: three full weeks
        h[0:5], l[0:5] = 110, 90
        h[5:10], l[5:10] = 105, 95
        m = S.measure(make(o, h, l, c))
        self.assertTrue((m.inside_week[10:15, 0] == 1.0).all())
        self.assertTrue(np.isnan(m.inside_week[:10, 0]).all())

    def test_shakeout_is_stamped_on_the_reclaim_day_only(self):
        o, h, l, c = flat(30)
        l[25], c[25] = 95.0, 97.0                           # breaks the 20-session low of 99 on low delivery
        c[26] = 98.5
        c[27] = 99.5                                        # first close back above 99
        m = S.measure(make(o, h, l, c), delivery=deliv(30))
        self.assertEqual(list(m.shakeout[24:29, 0]), [0.0, 0.0, 0.0, 1.0, 0.0])
        m2 = S.measure(make(o, h, l, c), delivery=deliv(30, dn=+1.0))    # heavy delivery: not a shakeout
        self.assertEqual(m2.shakeout[27, 0], 0.0)

    def test_anchored_vwap_distance(self):
        o, h, l, c = flat(70)
        l[40] = 90.0                                        # the 60-session low
        c[69] = 110.0
        v = np.full(70, 1000.0)
        tv = np.full(70, 100.0 * 1000)                      # every day trades at an average of 100
        m = S.measure(make(o, h, l, c, v, tv))
        self.assertAlmostEqual(m.avwap_distance[69, 0], np.log(1.1))

    def test_change_of_character(self):
        o, h, l, c = flat(100)
        l[70] = 90.0
        c[85], h[85] = 102.0, 102.5                         # first close above the prior 20-session high
        c[86], h[86] = 104.0, 104.5                         # second: not a first
        m = S.measure(make(o, h, l, c))
        self.assertEqual(m.change_of_character[85, 0], 1.0)
        self.assertEqual(m.change_of_character[86, 0], 0.0)
        self.assertEqual(m.change_of_character[84, 0], 0.0)

    def test_red_day_share(self):
        T = 61
        o, h, l, c = flat(T)
        r_idx = np.zeros(T)
        r_idx[[10, 30, 50]] = -0.02
        mkt = np.zeros((T, 1))
        mkt[[10, 30, 50]] = -0.02
        p = make(o, h, l, c)
        ret = np.zeros((T, 1))
        ret[[10, 30]] = -0.01                               # beat the market on two red days
        ret[50] = -0.03
        p = dataclasses.replace(p, ret=ret)
        m = S.measure(p, market_return=mkt, index_return=r_idx)
        self.assertEqual((m.red_days[60, 0], m.red_day_beats[60, 0]), (3.0, 2.0))
        self.assertAlmostEqual(m.red_day_share[60, 0], 2 / 3)

    def test_rs_line_new_high_while_price_is_not(self):
        T = 260
        r = np.full((T, 1), -0.001)
        r[:100] = 0.004                                     # price peaked at row 99
        mkt = np.full((T, 1), -0.003)
        mkt[:100] = 0.004
        c = 100 * np.cumprod(1 + r[:, 0])
        o, h, l = c, c * 1.001, c * 0.999
        p = dataclasses.replace(make(o, h, l, c), ret=r)
        m = S.measure(p, market_return=mkt)
        self.assertEqual(m.rs_new_high[259, 0], 1.0)

    def test_decoupling(self):
        rng = np.random.default_rng(4)
        T = 60
        sec = rng.normal(0, 0.01, (T, 1))
        r = sec.copy()
        r[40:] = rng.normal(0.002, 0.01, (20, 1))           # the last 20 sessions go their own way
        o, h, l, c = flat(T)
        p = dataclasses.replace(make(o, h, l, c), ret=r)
        m = S.measure(p, sector_return=sec, h20_relative=np.full((T, 1), 0.05))
        self.assertEqual(m.decoupling[59, 0], 1.0)
        m2 = S.measure(p, sector_return=sec, h20_relative=np.full((T, 1), -0.05))
        self.assertEqual(m2.decoupling[59, 0], 0.0)

    def test_closing_behaviour(self):
        o, h, l, c = flat(20)
        c[[3, 7, 11]] = 100.9                               # top of the 99 - 101 range
        h[[3, 7, 11]] = 101.0
        m = S.measure(make(o, h, l, c), delivery=deliv(20, sur=0.1))
        self.assertEqual(m.strong_closes[19, 0], 3.0)

    def test_unfilled_gaps(self):
        o, h, l, c = flat(90, width=1.0)
        for t in range(70, 90):
            o[t] = c[t] = 110.0
            h[t], l[t] = 110.5, 109.5                       # gap up at row 70 over 100.5
        m = S.measure(make(o, h, l, c))
        self.assertEqual(m.unfilled_up_gaps[80, 0], 1.0)
        l[85] = 100.0                                       # the gap fills on row 85
        m2 = S.measure(make(o, h, l, c))
        self.assertEqual(m2.unfilled_up_gaps[84, 0], 1.0)
        self.assertEqual(m2.unfilled_up_gaps[86, 0], 0.0)


def random_bars(T=300, N=3, seed=2):
    rng = np.random.default_rng(seed)
    r = rng.normal(0.0005, 0.015, (T, N))
    c = 100 * np.cumprod(1 + r, axis=0)
    pc = np.vstack([np.full((1, N), np.nan), c[:-1]])
    o = np.vstack([c[:1], c[:-1]]) * (1 + rng.normal(0, 0.003, (T, N)))
    h = np.maximum(o, c) * (1 + np.abs(rng.normal(0, 0.006, (T, N))))
    l = np.minimum(o, c) * (1 - np.abs(rng.normal(0, 0.006, (T, N))))
    v = np.exp(rng.normal(12, 0.4, (T, N)))
    return o, h, l, c, v, pc


class Basis(unittest.TestCase):
    def test_a_split_changes_nothing(self):
        o, h, l, c, v, pc = random_bars()
        s = 150
        f = np.ones_like(c)
        f[s, 1] = 0.5
        o2, h2, l2, c2, v2, pc2 = (x.copy() for x in (o, h, l, c, v, pc))
        for x in (o2, h2, l2, c2):
            x[s:, 1] /= 2
        pc2[s + 1:, 1] /= 2
        pc2[s, 1] = c[s - 1, 1] / 2
        v2[s:, 1] *= 2
        dl = deliv(300, 3)
        a = S.measure(make(o, h, l, c, v, c * v, prev=pc), delivery=dl)
        b = S.measure(make(o2, h2, l2, c2, v2, c * v, factor=f, prev=pc2), delivery=dl)
        for name in ("compression_ratio", "atr_pct_rank", "shakeout", "avwap_distance", "change_of_character",
                     "unfilled_up_gaps", "unfilled_down_gaps", "inside_week", "dry_up_days"):
            np.testing.assert_allclose(getattr(b, name), getattr(a, name), rtol=1e-9, atol=1e-12,
                                       equal_nan=True, err_msg=name)


class LookAhead(unittest.TestCase):
    def test_rows_after_t_do_not_change_t(self):
        o, h, l, c, v, pc = random_bars()
        rng = np.random.default_rng(1)
        mkt = rng.normal(0, 0.01, c.shape)
        idx = rng.normal(0, 0.012, c.shape[0])
        sec = rng.normal(0, 0.01, c.shape)
        h20 = rng.normal(0, 0.05, c.shape)
        dl = SimpleNamespace(vs_own_normal=rng.normal(0, 1, c.shape), surprise=rng.normal(0, 1, c.shape))
        base = S.measure(make(o, h, l, c, v, prev=pc), delivery=dl, market_return=mkt, index_return=idx,
                         sector_return=sec, h20_relative=h20)
        for t in (120, 200, 280):
            xs = [x.copy() for x in (o, h, l, c, v, pc)]
            for x in xs:
                x[t + 1:] = x[t + 1:][::-1] * 1.7
            p = make(*xs[:5], prev=xs[5])
            out = S.measure(p, delivery=dl, market_return=mkt, index_return=idx, sector_return=sec, h20_relative=h20)
            for name in base.__dataclass_fields__:
                np.testing.assert_array_equal(getattr(out, name)[:t + 1], getattr(base, name)[:t + 1], err_msg=name)


if __name__ == "__main__":
    unittest.main()


class CompressionBefore(unittest.TestCase):
    """Fix 4 (outside review): CR on the session before the 20-session delivery window."""

    def test_reads_cr_just_before_the_window(self):
        T = 60
        cr = np.arange(T, dtype=float)[:, None]
        sur = np.ones((T, 1))
        sur[[30, 33]] = np.nan                               # two sessions without a delivery surprise
        out = S.compression_before(cr, sur, window=20)
        rows = np.flatnonzero(np.isfinite(sur[:, 0]))
        t = 45
        start = rows[rows <= t][-20]
        self.assertEqual(out[t, 0], cr[start - 1, 0])
        self.assertEqual(start, 24)                          # 45 back 20 known sessions, skipping 30 and 33
        self.assertTrue(np.isnan(out[19, 0]))                # window starts at row 0: nothing before it
        self.assertEqual(out[20, 0], 0.0)

    def test_no_look_ahead(self):
        rng = np.random.default_rng(2)
        cr, sur = rng.normal(1, 0.2, (120, 2)), rng.normal(0, 1, (120, 2))
        base = S.compression_before(cr, sur)
        cr2, sur2 = cr.copy(), sur.copy()
        cr2[81:], sur2[81:] = 9.0, np.nan
        np.testing.assert_array_equal(S.compression_before(cr2, sur2)[:81], base[:81])
