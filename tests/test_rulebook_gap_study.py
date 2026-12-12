"""Track B: the R5 gap-count threshold study (450, 475, 490, 500 of 500)."""
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from market_pulse.rulebook import gap_study as GS  # noqa: E402
from market_pulse.rulebook.live import sizing as SZ  # noqa: E402


class Study(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rng = np.random.default_rng(5)
        T, N = 560, 6
        cls.idx = rng.normal(0, 0.01, T)
        g = rng.standard_t(4, (T, N)) * 0.03 + cls.idx[:, None] * 0.8
        # stock 2: 30 gaps missing at random (qualifies at 450 and 475, not at 490 or 500)
        g[rng.choice(np.arange(100, T), 30, replace=False), 2] = np.nan
        # stock 3: 40 gaps missing exactly on the market's worst days (missingness hides stress)
        worst = np.argsort(cls.idx[60:])[:40] + 60
        g[worst, 3] = np.nan
        cls.g = g
        cls.rep = GS.study(g, cls.idx, rows=range(SZ.GAP_WINDOW - 1, T, 20))

    def test_eligibility_falls_as_the_threshold_rises(self):
        q = [self.rep["thresholds"][k]["qualified"] for k in GS.THRESHOLDS]
        self.assertEqual(q, sorted(q, reverse=True))
        self.assertGreater(q[0], q[-1])

    def test_the_floor_share_is_reported(self):
        f = self.rep["thresholds"][450]["floor_binds_share"]
        self.assertTrue(0 <= f < 0.5, f)
        calm = GS.study(self.g * 0.2, self.idx, rows=range(SZ.GAP_WINDOW - 1, self.g.shape[0], 20))
        self.assertGreater(calm["thresholds"][450]["floor_binds_share"], 0.9)    # the floor makes the count moot

    def test_the_tail_rests_on_about_five_observations(self):
        sup = self.rep["thresholds"][450]["tail_support"]
        self.assertTrue(4 <= sup["median"] <= 6, sup)

    def test_hidden_risk_is_largest_for_the_lowest_threshold(self):
        t = self.rep["thresholds"]
        self.assertIsNone(t[500]["hidden_risk_loss_drop"])
        drops = [t[k]["hidden_risk_loss_drop"]["median"] for k in (450, 475, 490)]
        self.assertTrue(all(d >= 0 for d in drops))
        self.assertGreaterEqual(drops[0], drops[1])
        self.assertGreaterEqual(drops[1], drops[2])
        self.assertGreater(t[450]["hidden_risk_size_increase"]["median"], 0)

    def test_missingness_on_stress_days_is_detected(self):
        r = self.rep["thresholds"][450]
        self.assertGreater(r["missing_on_stress_share"], 3 * r["missing_on_stress_expected_share"])
        self.assertGreater(r["missing_on_stress_ratio"], 3)

    def test_the_stress_baseline_is_the_window_s_real_share(self):
        """B.2: with tied index returns and missing index days the expected share is not the nominal 5%."""
        T, N = 560, 1
        idx = np.zeros(T)
        idx[::4] = -0.02                           # a quarter of days tie at the worst return: all are stress
        idx[1::10] = np.nan                        # and a tenth of days have no index return
        g = np.full((T, N), 0.01)
        miss = np.arange(100, 140)
        g[miss, 0] = np.nan                        # missing at random with respect to stress
        r = GS.study(g, idx, rows=[T - 1], thresholds=(450,))["thresholds"][450]
        self.assertGreater(r["missing_on_stress_expected_share"], 0.2)    # far above 5%
        self.assertAlmostEqual(r["missing_on_stress_ratio"], 1.0, delta=0.35)
        self.assertEqual(r["missing_unclassified"], int(np.isnan(idx[miss]).sum()))

    def test_the_command_line_studies_every_evening_by_default(self):
        import inspect
        src = inspect.getsource(GS.main)
        self.assertIn('"--step", type=int, default=1', src)

    def test_leave_k_out_shows_dependence_on_single_events(self):
        loo = self.rep["thresholds"][500]["leave_k_out_loss_drop"]
        self.assertGreaterEqual(loo[3]["median"], loo[1]["median"])
        self.assertGreaterEqual(loo[1]["median"], 0)

    def test_the_study_matches_the_live_rule(self):
        """The study's qualification is the live rule's, at each threshold."""
        t, j = SZ.GAP_WINDOW - 1 + 40, 2
        w = self.g[t - SZ.GAP_WINDOW + 1:t + 1, j]
        n = int(np.isfinite(w).sum())
        for k in GS.THRESHOLDS:
            self.assertEqual(SZ.gap_qualification(w, k)[0], n >= k)
            loss, _ = SZ.stressed_loss(w, k)
            if n >= k:
                self.assertAlmostEqual(loss, GS._loss(np.sort(-w[np.isfinite(w)])))



class Gap1Corpus(unittest.TestCase):
    """MarketPulse.gap/1: the qualified input is read, verified and matched key by key; unavailable stays unknown."""

    def setUp(self):
        import datetime as dt
        import tempfile
        from types import SimpleNamespace
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        days = (dt.date(2026, 11, 27), dt.date(2026, 11, 30), dt.date(2026, 12, 1))
        self.panel = SimpleNamespace(sessions=days, ids=("INE1", "INE2"), N=2, T=3,
                                     symbol=np.array([["AAA", "TECHM"]] * 3, dtype=object))
        self.rows = [("2026-11-27", "INE1", "AAA", "canonical_unavailable", None),
                     ("2026-11-27", "INE2", "TECHM", "canonical_unavailable", None),
                     ("2026-11-30", "INE1", "AAA", "equivalent", 0.01),
                     ("2026-11-30", "INE2", "TECHM", "share_reset", None),
                     ("2026-12-01", "INE1", "AAA", "equivalent", 0.0),
                     ("2026-12-01", "INE2", "TECHM", "equivalent", -0.02)]
        # our input: first row unknown, TECHM blanked by the corporate-action register, the rest equal
        self.ours = np.array([[np.nan, np.nan], [0.01, np.nan], [0.0, -0.02]])

    def tearDown(self):
        self.tmp.cleanup()

    def load(self, **kw):
        from rulebook_fixtures import write_gap1
        return GS.load_gap1(*write_gap1(self.dir, self.rows, **kw))

    def test_loads_and_verifies_counts_and_values(self):
        for gz in (False, True):
            g1 = self.load(gz=gz)
            self.assertEqual(g1["counts"], {"canonical_unavailable": 2, "equivalent": 3, "share_reset": 1})
            self.assertTrue(np.isnan(g1["records"][("2026-11-30", "INE2")][2]))   # the reset carries no value
            self.assertEqual(g1["records"][("2026-12-01", "INE1")][2], 0.0)       # a real zero gap is kept

    def test_corpus_not_matching_its_record_is_refused(self):
        from rulebook_fixtures import write_gap1
        bad = [lambda b: b.replace(b",share_reset,,,", b",share_reset,0.0,0.0,"),    # zero filled
               lambda b: b + b"2026-12-01,INE1,AAA,available,equivalent,0.0,0.0,cfg,epoch\n"]   # duplicate key
        for tamper in bad:
            csv_path, acc = write_gap1(self.dir, self.rows, tamper=tamper)
            with self.assertRaises(ValueError):
                GS.load_gap1(csv_path, acc)
        with self.assertRaises(ValueError):                                          # counts differ from the record
            self.load(counts={"canonical_unavailable": 3, "equivalent": 3})
        csv_path, acc = write_gap1(self.dir, self.rows)
        csv_path.write_bytes(csv_path.read_bytes().replace(b"0.01", b"0.02"))      # file changed after acceptance
        with self.assertRaises(ValueError):
            GS.load_gap1(csv_path, acc)

    def test_matching_input_passes_and_the_reset_stays_unknown(self):
        g1 = self.load()
        chk = GS.check_gap1(self.ours, self.panel, g1)
        self.assertTrue(chk["passed"], chk)
        self.assertEqual(chk["agreeing_by_comparison"], {"equivalent": 3, "canonical_unavailable": 2, "share_reset": 1})
        q = GS.apply_gap1(self.ours, self.panel, g1)
        self.assertTrue(np.isnan(q[1, 1]) and np.isnan(q[0]).all())

    def test_a_raw_reset_gap_or_a_zero_fill_fails_the_check(self):
        g1 = self.load()
        raw = self.ours.copy(); raw[1, 1] = 911.0 / 1813.9 - 1                      # no register: the raw break
        chk = GS.check_gap1(raw, self.panel, g1)
        self.assertFalse(chk["passed"])
        self.assertEqual(chk["ours_known_where_unavailable"]["count"], 1)
        zero = self.ours.copy(); zero[0, 0] = 0.0                                     # unknown filled with zero
        self.assertFalse(GS.check_gap1(zero, self.panel, g1)["passed"])
        off = self.ours.copy(); off[2, 1] = -0.0201                                   # a value that differs
        self.assertEqual(GS.check_gap1(off, self.panel, g1)["value_mismatch"]["count"], 1)
        gone = self.ours.copy(); gone[1, 0] = np.nan                                  # ours unknown, corpus known
        self.assertEqual(GS.check_gap1(gone, self.panel, g1)["ours_unknown_where_equivalent"]["count"], 1)

class ArchivedActions(unittest.TestCase):
    """--actions takes the archived C05 action_evidence.json as well as the versioned register."""

    EVENTS = [
        {"symbol": "TECHM", "ex_date": "2026-11-30", "kind": "share_count", "evidence": ["https://example.invalid/a"],
         "numerator": 1, "denominator": 2, "prior_close": None, "close": None, "factor": 0.5,
         "official_return": -0.476, "old_accepted_return": None, "corrected_return": 0.048,
         "reason": "confirmed_adjustment_raw_reference", "next_exchange_return": -0.027},
        {"symbol": "TRENT", "ex_date": "2026-06-04", "kind": "share_count", "evidence": ["https://example.invalid/b"],
         "numerator": 2, "denominator": 3, "prior_close": None, "close": None, "factor": 2 / 3,
         "official_return": None, "old_accepted_return": None, "corrected_return": None, "reason": "x",
         "next_exchange_return": None},
        {"symbol": "VEDL", "ex_date": "2026-04-30", "kind": "complex", "evidence": ["https://example.invalid/c"],
         "numerator": None, "denominator": None, "prior_close": None, "close": None, "factor": None,
         "official_return": -0.65, "old_accepted_return": None, "corrected_return": None,
         "reason": "unresolved_corporate_action", "next_exchange_return": 0.085},
        {"symbol": "POLICYBZR", "ex_date": "2026-09-24", "kind": "verified_extreme",
         "evidence": ["https://example.invalid/d"], "numerator": None, "denominator": None, "prior_close": 1886.3,
         "close": 1207.2, "factor": None, "official_return": -0.36, "old_accepted_return": None,
         "corrected_return": -0.36, "reason": "corroborated_market_extreme", "next_exchange_return": -0.034},
    ]

    def write(self, folder, events=None, top=None):
        import json
        path = Path(folder) / "action_evidence.json"
        body = top if top is not None else {"scope": "accepted research adjustments only",
                                            "source_reports": {"4D3": ["r.json", "0" * 64]},
                                            "events": self.EVENTS if events is None else events}
        path.write_text(json.dumps(body), encoding="utf-8")
        return path

    def test_maps_to_the_register(self):
        import copy
        import hashlib
        import json
        import tempfile
        from market_pulse.intelligence.corporate_actions import VERSION, Registry
        with tempfile.TemporaryDirectory() as d:
            path = self.write(d)
            reg = GS.load_actions(path)
            self.assertEqual(reg.source["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertEqual(reg.source["events"], 4)
            self.assertEqual({(e.symbol, e.kind) for e in reg.events},
                             {("TECHM", "share_count"), ("TRENT", "share_count"), ("VEDL", "complex"),
                              ("POLICYBZR", "verified_extreme")})
            self.assertEqual([e.factor for e in reg.events if e.symbol == "TECHM"], [0.5])
            # the same events in the versioned format give the same fingerprint; diagnostic returns play no part
            keep = ("symbol", "ex_date", "kind", "evidence", "numerator", "denominator", "prior_close", "close")
            versioned = Path(d) / "register.json"
            versioned.write_text(json.dumps({"version": VERSION, "coverage": "partial_unverified_vintage",
                                             "events": [{k: e[k] for k in keep} for e in self.EVENTS]}))
            self.assertEqual(reg.fingerprint, Registry.load(versioned).fingerprint)
            self.assertEqual(GS.load_actions(versioned).fingerprint, reg.fingerprint)
            self.assertEqual(GS.load_actions(versioned).source["format"], VERSION)
            changed = copy.deepcopy(self.EVENTS)
            changed[0]["corrected_return"] = 0.9
            self.assertEqual(GS.load_actions(self.write(d, changed)).fingerprint, reg.fingerprint)

    def test_refusals(self):
        import copy
        import tempfile

        def bad(**edit):
            ev = copy.deepcopy(self.EVENTS)
            i = edit.pop("i")
            for k, v in edit.items():
                if v is ...:
                    ev[i].pop(k)
                else:
                    ev[i][k] = v
            return ev
        with tempfile.TemporaryDirectory() as d:
            for events in (bad(i=0, factor=0.2),             # stated factor is not 1/2
                           bad(i=0, factor=None),            # share-count event without its factor
                           bad(i=2, factor=0.5),             # complex event carrying a factor
                           bad(i=1, adjusted_close=1.0),     # unknown key
                           bad(i=0, evidence=...),           # evidence missing
                           bad(i=0, evidence=["http://x"]),  # not https
                           []):
                with self.subTest(events=events[:1]), self.assertRaises(ValueError):
                    GS.load_actions(self.write(d, events))
            with self.assertRaises(ValueError):
                GS.load_actions(self.write(d, top={"scope": "x", "events": self.EVENTS}))
            p = Path(d) / "dup.json"
            p.write_text('{"scope": "x", "scope": "y", "source_reports": {}, "events": []}')
            with self.assertRaises(ValueError):
                GS.load_actions(p)


if __name__ == "__main__":
    unittest.main()
