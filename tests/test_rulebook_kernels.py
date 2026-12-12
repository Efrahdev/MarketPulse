"""Step 5: the bridge to the audited Phase 1-4 kernels, and the R2 universe."""
import sys
import unittest
from datetime import date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from rulebook_fixtures import factor_market, synthetic_panel, weekdays  # noqa: E402
from market_pulse.intelligence.reference import Classification  # noqa: E402
from market_pulse.rulebook import kernels, universe  # noqa: E402
from market_pulse.rulebook.events import Check  # noqa: E402


def market(T=260, seed=7):
    close, tax = factor_market(T, seed=seed)
    days = weekdays(date(2024, 1, 1), T)
    ids = tuple(tax)
    panel = synthetic_panel(days, ids, close)
    ref = kernels.assumed_reference(panel, members=ids, classification=tax)
    return panel, ref, tax


def truncate(panel, t):
    """The same panel as it would have been loaded on the evening of row t."""
    from rulebook_fixtures import synthetic_panel as sp
    return sp(list(panel.sessions[:t + 1]), panel.ids, panel.raw["close"][:t + 1],
              turnover=panel.raw["turnover"][:t + 1])


class Reference(unittest.TestCase):
    def test_assumed_everywhere_and_untracked_excluded(self):
        panel, _, tax = market(T=30)
        members = [s for s in tax if not s.startswith("S2")]
        ref = kernels.assumed_reference(panel, members=members, classification=tax)
        self.assertTrue((ref.provenance == "assumed").all())
        g = kernels.groups(panel, ref)
        self.assertEqual(g["sector"].ids, ("sector:sector-0", "sector:sector-1"))
        col = panel.ids.index("S2I0K0")
        self.assertFalse(g["sector"].matrix[:, :, col].any())
        self.assertEqual(ref.tracked[0, col], 0)

    def test_industry_needs_a_known_sector(self):
        panel, _, tax = market(T=30)
        tax = dict(tax)
        tax["S0I0K0"] = Classification("S0I0K0", "x", "", "M", "Unclassified", "Industry 0.0", "b")
        ref = kernels.assumed_reference(panel, members=tax, classification=tax)
        g = kernels.groups(panel, ref)
        col = panel.ids.index("S0I0K0")
        self.assertFalse(g["sector"].matrix[:, :, col].any())
        self.assertFalse(g["industry"].matrix[:, :, col].any())

    def test_renamed_column_uses_the_symbol_of_each_day(self):
        panel, _, tax = market(T=10)
        panel.symbol[:5, 0] = "OLDNAME"
        ref = kernels.assumed_reference(panel, members=list(tax), classification=tax)
        self.assertTrue((ref.tracked[:5, 0] == 0).all())
        self.assertTrue((ref.tracked[5:, 0] == 1).all())


class PhaseEligibility(unittest.TestCase):
    def test_turnover_and_price_rules_come_from_the_audited_kernel(self):
        panel, ref, _ = market(T=40)
        panel.raw["turnover"][:, 0] = 40_000_000.0          # Rs 4 crore: below Rs 5 crore
        panel.raw["close"][:, 1] = 15.0                      # below Rs 20
        eligible, reason, mtv = kernels.phase_eligibility(panel, ref)
        self.assertFalse(eligible[:, 0].any())
        self.assertEqual(int(reason[-1, 0]), 3)
        self.assertEqual(int(reason[-1, 1]), 2)
        self.assertFalse(eligible[:6].any())                 # prior-20 median needs >= 6 earlier sessions
        self.assertTrue(eligible[-1, 2])


class Run(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.panel, cls.ref, cls.tax = market()
        cls.out = kernels.run(cls.panel, cls.ref)

    def test_market_benchmark_is_leave_one_out_of_prior_eligible(self):
        r = kernels.accepted_returns(self.panel)
        e = self.out.eligible
        t, j = 150, 4
        others = [k for k in range(self.panel.N) if k != j and e[t - 1, k] and np.isfinite(r[t, k])]
        self.assertAlmostEqual(self.out.relative["market"].benchmark[t, j], np.mean(r[t, others]), places=12)

    def test_peer_is_the_industry_without_the_stock(self):
        r = kernels.accepted_returns(self.panel)
        t, j = 150, 0                                        # S0I0K0, industry S0I0 has 5 members
        peers = [self.panel.ids.index(f"S0I0K{k}") for k in range(1, 5)]
        self.assertEqual(self.out.relative["peer_level"][t, j], "industry")
        self.assertAlmostEqual(self.out.relative["peer"].benchmark[t, j], np.mean(r[t, peers]), places=12)

    def test_residual_is_return_minus_conditional_expectation(self):
        c = self.out.conditional
        r = kernels.accepted_returns(self.panel)
        t, j = 200, 3
        m = self.out.relative["market"].benchmark[t, j]
        p = self.out.relative["peer"].benchmark[t, j]
        expected = c["alpha"][t, j] + c["beta_market"][t, j] * m + c["beta_peer"][t, j] * p
        self.assertAlmostEqual(c["expected"][t, j], expected, places=12)
        self.assertAlmostEqual(c["residual"][t, j], r[t, j] - expected, places=12)

    def test_stress_days_exist_and_z_needs_sixty_residuals(self):
        res = self.out.resilience
        self.assertTrue((res["event"] == 1).any())
        self.assertTrue(np.isnan(res["z"][:150]).all())      # 90 fit rows + 1 + 59 residuals before any Z
        self.assertTrue(np.isfinite(res["z"][-1]).any())

    def test_no_row_depends_on_a_later_row(self):
        t = 220
        short = kernels.run(truncate(self.panel, t), kernels.assumed_reference(
            truncate(self.panel, t), members=self.tax, classification=self.tax))
        full = self.out
        np.testing.assert_array_equal(short.eligible, full.eligible[:t + 1])
        for key in ("expected", "residual", "beta_market"):
            np.testing.assert_allclose(short.conditional[key], full.conditional[key][:t + 1], equal_nan=True)
        for key in ("z", "scale"):
            np.testing.assert_allclose(short.resilience[key], full.resilience[key][:t + 1], equal_nan=True)
        np.testing.assert_array_equal(short.resilience["event"], full.resilience["event"][:t + 1])
        s20, f20 = short.ranking["rankings"]["peer"][20], full.ranking["rankings"]["peer"][20]
        np.testing.assert_allclose(s20.percentile, f20.percentile[:t + 1], equal_nan=True)


def clear(day, symbols):
    return {s: Check("clear", ()) for s in symbols}


class Universe(unittest.TestCase):
    def setUp(self):
        days = weekdays(date(2024, 1, 1), 70)
        ids = ("A", "B", "C", "D")
        close = np.full((70, 4), 100.0)
        self.turnover = np.full((70, 4), 300_000_000.0)      # Rs 30 crore
        self.days, self.ids, self.close = days, ids, close

    def build(self, restrict=clear):
        panel = synthetic_panel(self.days, self.ids, self.close, turnover=self.turnover)
        tax = {s: Classification(s, s, "1", "M", "S", "I", "B") for s in self.ids}
        ref = kernels.assumed_reference(panel, members=["A", "B", "C"], classification=tax)
        return panel, universe.build(panel, ref, restrict)

    def test_median_includes_the_evening_session_and_absent_days_count_zero(self):
        self.turnover[40:51, 0] = np.nan                      # 11 of the 20 sessions ending at row 59 absent
        self.close[40:51, 0] = np.nan
        panel, u = self.build()
        self.assertEqual(u.median_traded_value[59, 0], 0.0)
        self.assertEqual(u.median_traded_value[60, 0], 150_000_000.0)   # 10 absent, 10 present: midpoint
        self.assertFalse(u.liquid[60, 0])

    def test_short_history_is_unknown_not_zero(self):
        self.turnover[:30, 1] = np.nan
        self.close[:30, 1] = np.nan
        _, u = self.build()
        self.assertTrue(np.isnan(u.median_traded_value[45, 1]))
        self.assertFalse(u.liquid[45, 1])
        self.assertTrue(u.liquid[49, 1])

    def test_membership_is_fixed_at_the_month_refresh(self):
        feb = next(i for i, d in enumerate(self.days) if d.month == 2)
        mar = next(i for i, d in enumerate(self.days) if d.month == 3)
        self.turnover[: feb + 3, 2] = 100_000_000.0          # illiquid at the February refresh
        self.turnover[feb + 3:, 0] = 100_000_000.0           # A becomes illiquid during February
        _, u = self.build()
        self.assertFalse(u.member[feb + 10, 2])               # C turned liquid mid-month: not added
        self.assertTrue(u.member[mar, 2])                     # added at the March refresh
        self.assertTrue(u.member[feb + 15, 0])                # A stays a member for February
        self.assertFalse(u.buyable[feb + 15, 0])              # but cannot be newly bought
        self.assertIn("20-day median traded value below Rs 20 crore", u.reasons[(feb + 15, 0)])
        self.assertFalse(u.member[:, 3].any())                # D is outside the configured coverage

    def test_restrictions_block_and_unknown_allowed_is_flagged(self):
        def restrict(day, symbols):
            out = {s: Check("clear", ("assumed clear: ASM list unknown",)) for s in symbols}
            if day >= self.days[45]:
                out["B"] = Check("restricted", ("on the ASM list",))
            return out
        _, u = self.build(restrict)
        self.assertTrue(u.unknown_allowed[30, 0])
        self.assertTrue(u.member[50, 1])                     # refreshed before it was listed
        self.assertFalse(u.buyable[50, 1])
        self.assertIn("on the ASM list", u.reasons[(50, 1)])

    def test_rows_subset_matches_full_build(self):
        panel, u = self.build()
        ref = kernels.assumed_reference(panel, members=["A", "B", "C"],
                                        classification={s: Classification(s, s, "1", "M", "S", "I", "B")
                                                        for s in self.ids})
        part = universe.build(panel, ref, clear, rows=[65])
        np.testing.assert_array_equal(part.buyable[65], u.buyable[65])


if __name__ == "__main__":
    unittest.main()
