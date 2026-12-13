"""One validated qualified F20 input bound to the gap study AND every research replay consumer (held sizing, entry
limits, challenger sizing): the decisive 449-versus-450 regression, axes, scope, leakage, refusals."""
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import rulebook_fixtures as fx  # noqa: E402
from market_pulse.intelligence.corporate_actions import Registry  # noqa: E402
from market_pulse.rulebook import calendar, f20, kernels, pit, replay, universe as U  # noqa: E402
from market_pulse.rulebook import gap_study as GS  # noqa: E402
from market_pulse.rulebook.live import sizing as S  # noqa: E402

T = 560
RUN = 300          # the ineligible run starts this many rows before the refresh row, far outside the last 65


@unittest.skipIf(fx.duckdb is None, "duckdb not installed")
class QualifiedHistoryReachesSizing(unittest.TestCase):
    """Clean prices give the legacy kernel 500 past gaps at a monthly refresh. Dated qualification (one stock
    ineligible for k sessions, which also blocks the session after the run) leaves 450 (k = 49) or 449 (k = 50);
    the last-65 corpus passes in both cases. 450 is sized, 449 is unknown gap risk."""

    @classmethod
    def setUpClass(cls):
        from test_rulebook_research_run import corpus, database
        cls.con, cls.days, cls.tax = database()
        cls.actions = Registry(())
        panel = pit.load(cls.con, cls.days[-1], T)
        cls.panel = pit.apply_actions(panel, cls.actions)[0]
        cls.tmp = tempfile.TemporaryDirectory()
        cls.g1 = GS.load_gap1(*corpus(cls.con, cls.days, Path(cls.tmp.name)))
        cls.ref = kernels.assumed_reference(cls.panel, members=cls.tax, classification=cls.tax)
        cls.restrict = staticmethod(U.restrict_from_db(cls.con, cls.panel.sessions, unknown="allow"))
        cls.sid = cls.panel.ids[0]
        cls.j = 0
        cls.legacy = S.panel_gaps(cls.panel, cls.actions)
        cls.case = {k: cls.qualified(k) for k in (49, 50)}

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @classmethod
    def qualified(cls, k):
        p = cls.panel
        # the refresh row is a property of the universe, the same in both cases; find it once from a prepare
        if not hasattr(cls, "refresh"):
            inp0 = replay.prepare(p, cls.ref, cls.restrict, actions=cls.actions)
            rows = sorted({int(r) for r in inp0.uni.refresh_row if r >= S.GAP_WINDOW})
            cls.refresh = rows[0]
            cls.evening = int(np.flatnonzero(inp0.uni.refresh_row == cls.refresh)[-1])
            del inp0
        R = cls.refresh
        off = set(range(R - RUN, R - RUN + k))
        values = {(d, i): (not (i == cls.sid and t in off), None) for t, d in enumerate(p.sessions) for i in p.ids}
        elig = f20.Eligibility(values, {"format": f"test: {cls.sid} ineligible {k} sessions"})
        q = f20.build(p, [calendar.Session(d, "regular", True)
                          for d in p.sessions], elig, f20.Context(p.sessions[0]), cls.actions)
        cmp_ = f20.compare(q, p, cls.g1)
        b = f20.bind(q, p, elig, cls.actions, comparison=cmp_)
        inp = replay.prepare(p, cls.ref, cls.restrict, actions=cls.actions, qualified=b)
        return {"elig": elig, "q": q, "cmp": cmp_, "b": b, "inp": inp}

    def window(self, a):
        R = self.refresh
        return a[R - S.GAP_WINDOW + 1:R + 1, self.j]

    def test_legacy_has_500_and_the_corpus_passes_in_both_cases(self):
        self.assertEqual(int(np.isfinite(self.window(self.legacy)).sum()), 500)
        for k in (49, 50):
            self.assertTrue(self.case[k]["cmp"]["check"]["passed"], k)
            self.assertEqual(self.case[k]["cmp"]["check"]["matched"],
                             sum(1 for v in self.g1["records"].values() if v[0] == "equivalent"))

    def test_the_bound_history_reaches_the_snapshot_with_its_nulls(self):
        for k, want in ((49, 450), (50, 449)):
            c = self.case[k]
            snap = replay.snapshot(c["inp"], self.evening, extra=(self.sid,))
            got = np.asarray(snap.gaps[self.sid])
            expect = self.window(c["b"].gaps)
            self.assertEqual(got.size, S.GAP_WINDOW)
            np.testing.assert_array_equal(got, expect)                       # NaN positions included
            self.assertTrue(np.shares_memory(got, c["b"].gaps))              # read from the bound array
            self.assertFalse(np.shares_memory(got, self.legacy))
            self.assertEqual(int(np.isfinite(got).sum()), want)
            R = self.refresh
            nulls = [R - S.GAP_WINDOW + 1 + i for i in np.flatnonzero(~np.isfinite(got))]
            self.assertEqual(nulls, list(range(R - RUN, R - RUN + k + 1)))   # the run and the session after it
            self.assertLessEqual(R, self.evening)                            # nothing after the refresh row

    def test_449_is_risk_unknown_and_450_is_sized(self):
        out = {}
        for k in (49, 50):
            c = self.case[k]
            snap = replay.snapshot(c["inp"], self.evening, extra=(self.sid,))
            g = snap.gaps[self.sid]
            ok, span, count, why = S.gap_qualification(g)
            loss, basis = S.stressed_loss(g)
            limit, u, how = S.entry_limit(snap.close[self.sid], g)
            size = S.size(equity=1_000_000.0, exposure=1.0, start_capital=1_000_000.0, price=snap.close[self.sid],
                          gaps_window=g, median_traded_value=snap.mtv[self.sid])
            out[k] = (ok, count, loss, limit, size)
        ok, count, loss, limit, size = out[49]
        self.assertTrue(ok)
        self.assertEqual(count, 450)
        self.assertTrue(np.isfinite(loss) and np.isfinite(limit))
        self.assertIsNone(size.skipped)
        self.assertGreater(size.shares, 0)
        ok, count, loss, limit, size = out[50]
        self.assertFalse(ok)
        self.assertEqual(count, 449)
        self.assertTrue(np.isnan(loss) and np.isnan(limit))
        self.assertEqual(size.skipped, "unknown gap risk: 449 observed gaps in the last 500 sessions, fewer than 450")
        self.assertEqual(S.MIN_GAP_OBSERVATIONS, 450)                       # the rule itself is unchanged

    def test_every_sizing_and_entry_limit_call_in_the_replay_reads_the_bound_array(self):
        c = self.case[49]
        seen = {"stressed_loss": 0, "entry_limit": 0}
        real_loss, real_limit = S.stressed_loss, S.entry_limit
        bound = c["b"].gaps

        def loss(g, *a, **kw):
            seen["stressed_loss"] += 1
            if np.size(g):
                self.assertTrue(np.shares_memory(np.asarray(g), bound), "stressed loss read another gap array")
            return real_loss(g, *a, **kw)

        def limit(price, g):
            seen["entry_limit"] += 1
            if np.size(g):
                self.assertTrue(np.shares_memory(np.asarray(g), bound), "entry limit read another gap array")
            return real_limit(price, g)

        with mock.patch.object(S, "stressed_loss", loss), mock.patch.object(S, "entry_limit", limit):
            replay.walk(c["inp"], 1_000_000.0, start=self.evening - 5, end=T - 1)
        self.assertGreater(seen["stressed_loss"], 0)
        self.assertGreater(seen["entry_limit"], 0)

    def test_receipts_name_the_consumed_digest(self):
        for k in (49, 50):
            c = self.case[k]
            r = c["inp"].gap_source
            self.assertEqual(r["kind"], "qualified F20")
            self.assertEqual(r["version"], f20.F20_VERSION)
            self.assertEqual(r["consumed_sha256"], f20.gap_digest(c["inp"].gaps, self.panel.sessions, self.panel.ids))
            self.assertEqual(r["fingerprint"], c["q"].fingerprint)
        self.assertNotEqual(self.case[49]["inp"].gap_source["consumed_sha256"],
                            self.case[50]["inp"].gap_source["consumed_sha256"])
        legacy = replay.prepare(self.panel, self.ref, self.restrict, actions=self.actions).gap_source
        self.assertTrue(legacy["kind"].startswith("legacy"))
        self.assertIn("unqualified", legacy["kind"])

    def test_no_future_rows_change_past_qualified_gaps(self):
        c = self.case[50]
        k = self.refresh
        cut = replay.prefix_panel(self.panel, k)
        q = f20.build(cut, [calendar.Session(d, "regular", True)
                            for d in cut.sessions], c["elig"], f20.Context(cut.sessions[0]), self.actions)
        np.testing.assert_array_equal(q.gap, c["q"].gap[:k + 1])
        self.assertTrue((q.status == c["q"].status[:k + 1]).all())

    def test_insufficient_history_and_a_failed_comparison_are_refused(self):
        c = self.case[49]
        p = self.panel
        short = f20.build(p, [calendar.Session(d, "regular", True)
                              for d in p.sessions], c["elig"], f20.Context(p.sessions[T - 499]), self.actions)
        with self.assertRaisesRegex(ValueError, "insufficient qualified history: 499 of 500"):
            f20.bind(short, p, c["elig"], self.actions)
        with self.assertRaisesRegex(ValueError, "comparison failed"):
            f20.bind(c["q"], p, c["elig"], self.actions, comparison={"check": {"passed": False}})
        with self.assertRaisesRegex(ValueError, "no corporate-action register"):
            f20.bind(c["q"], p, c["elig"], None)
        other = f20.Eligibility(dict(c["elig"].values), {"format": "another source"})
        with self.assertRaisesRegex(ValueError, "eligibility evidence"):
            f20.bind(c["q"], p, other, self.actions)


class Axes(unittest.TestCase):
    """Axis, scope and integrity checks on small panels (no kernels needed)."""

    def setUp(self):
        from test_rulebook_f20 import elig, flat, panel, sessions
        self.days = fx.weekdays(date(2026, 11, 2), 4)
        self.ids = ("A", "B")
        bars = {(t, j): flat(100.0 + j) for t in range(4) for j in range(2)}
        self.p = panel(self.days, self.ids, bars)
        self.e = elig(self.days, self.ids)
        self.reg = Registry(())
        self.q = f20.build(self.p, sessions(self.days), self.e, f20.Context(self.days[0]), self.reg)
        self.panel_fn, self.sessions_fn, self.flat = panel, sessions, flat

    def test_a_valid_binding_keeps_unavailable_values_null(self):
        b = f20.bind(self.q, self.p, self.e, self.reg, min_history=1)
        self.assertTrue(np.isnan(b.gaps[0]).all())                         # declared boundary stays null
        self.assertTrue((b.gaps[1:] == 0.0).all())                         # flat opens are real zeros
        self.assertFalse(b.gaps.flags.writeable)

    def test_reordered_or_different_axes_are_refused(self):
        bars = {(t, 1 - j): self.flat(100.0 + j) for t in range(4) for j in range(2)}
        swapped = self.panel_fn(self.days, self.ids[::-1], bars)
        with self.assertRaisesRegex(ValueError, "security axis"):
            f20.bind(self.q, swapped, self.e, self.reg, min_history=1)
        shorter = replay.prefix_panel(self.p, 2)
        with self.assertRaisesRegex(ValueError, "session axis"):
            f20.bind(self.q, shorter, self.e, self.reg, min_history=1)
        b = f20.bind(self.q, self.p, self.e, self.reg, min_history=1)
        with self.assertRaisesRegex(ValueError, "axes are not this panel's"):
            replay.prepare(swapped, qualified=b)

    def test_an_input_changed_after_it_was_built_is_refused(self):
        self.q.gap[2, 0] = 0.5                                              # tampered value
        with self.assertRaisesRegex(ValueError, "changed after it was built"):
            f20.bind(self.q, self.p, self.e, self.reg, min_history=1)

    def test_status_and_value_must_agree(self):
        self.q.status[2, 1] = "no_trade"
        self.q.built = self.q.fingerprint                                   # even with a refreshed fingerprint
        with self.assertRaisesRegex(ValueError, "gaps and statuses disagree"):
            f20.bind(self.q, self.p, self.e, self.reg, min_history=1)

    def test_techm_gap_null_and_return_unchanged_through_the_binding(self):
        from test_rulebook_f20 import ActionsAndIdentity
        a = ActionsAndIdentity()
        ids = ("TECHM", "VEDL")
        p = self.panel_fn(a.days, ids, a.bars())
        reg = a.register()
        q_panel, _ = pit.apply_actions(p, reg)
        e = self.e.__class__({(d, i): (True, None) for d in a.days for i in ids}, {"format": "test"})
        q = f20.build(q_panel, self.sessions_fn(a.days), e, f20.Context(a.days[0]), reg)
        b = f20.bind(q, q_panel, e, reg, min_history=1)
        self.assertTrue(np.isnan(b.gaps[2]).all())                          # TECHM and VEDL gaps null
        self.assertAlmostEqual(q_panel.ret[2, 0], 0.04801808258448648, places=12)   # return applied once
        np.testing.assert_array_equal(q_panel.raw["open"], p.raw["open"])


if __name__ == "__main__":
    unittest.main()
