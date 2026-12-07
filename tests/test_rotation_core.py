"""Rotation intelligence: the worked examples and rules of the architecture, on small hand-made inputs."""
from datetime import date
from pathlib import Path
import json
import sys
from types import SimpleNamespace
from unittest import TestCase

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from market_pulse.intelligence import aggregation, api, compute, intraday, normalisation as nz, rotation, snapshots
from market_pulse.intelligence.settings import model
from market_pulse.web.market_view import Candle

import rotation_fixture as fixture


class Normalisation(TestCase):
    def test_signed_score_worked_example(self):
        cal = nz.Calibration("history", 30, 0.0, 1.0)
        self.assertAlmostEqual(float(nz.score(np.array([1.5]), "signed", cal, divisor=2)[0]), 81.76, places=2)
        self.assertEqual(float(nz.score(np.array([0.0]), "signed", cal)[0]), 50.0)
        self.assertEqual(float(nz.score(np.array([1.0]), "ratio", cal)[0]), 50.0)  # a normal ratio is neutral
        self.assertTrue(np.isnan(nz.score(np.array([0.0]), "ratio", cal)[0]))
        self.assertEqual(float(nz.score(np.array([0.3]), "bounded01")[0]), 30.0)
        self.assertEqual(float(nz.score(np.array([-0.5]), "bounded11")[0]), 25.0)

    def test_calibration_uses_earlier_sessions_only(self):
        rng = np.random.default_rng(1)
        values = rng.normal(0, 0.02, (40, 30))
        mask = np.ones(values.shape, dtype=bool)
        before = nz.calibrate(values, mask, 30, "signed")
        changed = values.copy()
        changed[30:] *= 50
        self.assertEqual(nz.calibrate(changed, mask, 30, "signed"), before)
        self.assertEqual(before.method, "history")
        early = nz.calibrate(values, mask, 3, "signed")
        self.assertEqual(early.method, "cross_section")  # fewer earlier sessions than the minimum: labelled


class Composites(TestCase):
    weights = model()["weights"]["group_momentum"]
    critical = model()["critical"]["group_momentum"]
    parts = {"intensity": 67.5, "breadth": 80.0, "acceleration": 85.0, "persistence": 70.0, "diversity": 75.0}

    def components(self, **changes):
        return {k: np.array([changes.get(k, v)]) for k, v in self.parts.items()}

    def test_sector_momentum_worked_example(self):
        score, coverage = nz.weighted(self.components(), self.weights, self.critical)
        self.assertAlmostEqual(float(score[0]), 74.25, places=9)
        self.assertEqual(float(coverage[0]), 1.0)
        parts = nz.contributions(self.components(), self.weights, 0)
        self.assertAlmostEqual(sum(parts.values()), 74.25 - 50, places=9)

    def test_missing_component_is_reweighted_not_filled(self):
        score, coverage = nz.weighted(self.components(diversity=np.nan), self.weights, self.critical)
        expected = (0.40 * 67.5 + 0.25 * 80 + 0.15 * 85 + 0.10 * 70) / 0.90
        self.assertAlmostEqual(float(score[0]), expected, places=9)
        self.assertAlmostEqual(float(coverage[0]), 0.90, places=9)

    def test_missing_critical_component_suppresses_the_score(self):
        score, _ = nz.weighted(self.components(breadth=np.nan), self.weights, self.critical)
        self.assertTrue(np.isnan(score[0]))


class Concentration(TestCase):
    def neff(self, contributions):
        c = np.array([contributions], dtype=float)
        valid = np.ones(c.shape, dtype=bool)
        m = np.ones((c.shape[1], 1))
        return float(aggregation.effective_contributors(c, valid, m)[0, 0])

    def test_effective_contributors(self):
        self.assertAlmostEqual(self.neff([1, 1, 1, 1, 1, 1, -2, -3]), 6.0)      # broad: about 6
        self.assertAlmostEqual(self.neff([10, 2, 1, -4, -5]), 169 / 105)        # concentrated: about 1.6
        self.assertEqual(self.neff([-1, -2, 0]), 0.0)                           # none positive: zero


def evidence(rows):
    keys = ("M", "E", "accS", "B", "bc", "acc", "pers", "rs5", "rs20")
    a = {k: np.array([[r.get(k, np.nan)] for r in rows], dtype=float) for k in keys}
    sc = {"momentum": a["M"], "emergence": a["E"], "acceleration": a["accS"]}
    ev = SimpleNamespace(ids=["sector:test"], level="sector", values={
        "breadth_20": a["B"], "breadth_change_5": a["bc"], "acceleration": a["acc"], "persistence_20": a["pers"],
        "rs_5": a["rs5"], "rs_20": a["rs20"]})
    return sc, ev


NEUTRAL = dict(M=55, E=50, accS=50, B=0.55, bc=0, acc=0.01, pers=0.5, rs5=0.01, rs20=0.01)
ESTABLISHED = dict(M=75, E=50, accS=50, B=0.6, bc=0, acc=0.0, pers=0.6, rs5=0.01, rs20=0.02)
ACCELERATING = dict(M=75, E=75, accS=60, B=0.7, bc=0, acc=0.01, pers=0.6, rs5=0.01, rs20=0.02)
WEAKENING = dict(M=72, E=40, accS=20, B=0.6, bc=-15, acc=-0.01, pers=0.6, rs5=-0.01, rs20=0.01)


class States(TestCase):
    def path(self, rows, provisional=False):
        sc, ev = evidence(rows)
        confirmed, candidate, since = rotation.path(sc, ev, provisional)
        return [c[0] for c in confirmed], [c[0] for c in candidate], [s[0] for s in since]

    def test_one_session_blip_does_not_change_state(self):
        confirmed, candidate, since = self.path([NEUTRAL, ESTABLISHED, NEUTRAL, ESTABLISHED, ESTABLISHED])
        self.assertEqual(candidate, ["neutral", "established", "neutral", "established", "established"])
        self.assertEqual(confirmed, ["unclassified"] * 4 + ["established"])
        self.assertEqual(since[-1], 3)

    def test_priority_order(self):
        confirmed, candidate, _ = self.path([ACCELERATING, ACCELERATING])  # also qualifies as established
        self.assertEqual(candidate, ["accelerating", "accelerating"])
        self.assertEqual(confirmed[-1], "accelerating")

    def test_weakening_only_follows_strength(self):
        _, candidate, _ = self.path([WEAKENING, WEAKENING])
        self.assertNotIn("weakening", candidate)
        confirmed, candidate, _ = self.path([ESTABLISHED, ESTABLISHED, WEAKENING, WEAKENING])
        self.assertEqual(candidate[2:], ["weakening", "weakening"])
        self.assertEqual(confirmed[-1], "weakening")

    def test_provisional_row_never_confirms(self):
        confirmed, candidate, _ = self.path([NEUTRAL, NEUTRAL, ESTABLISHED, ESTABLISHED], provisional=True)
        self.assertEqual(candidate[-1], "established")
        self.assertEqual(confirmed[-1], "neutral")

    def test_missing_score_is_insufficient_data_at_once(self):
        confirmed, _, _ = self.path([NEUTRAL, NEUTRAL, dict(NEUTRAL, M=np.nan)])
        self.assertEqual(confirmed[-1], "insufficient_data")


class Signals(TestCase):
    def run_rows(self, rows, states):
        sc, ev = evidence(rows)
        out, _ = rotation.signals(sc, ev, [[s] for s in states])
        return out

    def test_lifecycle(self):
        good = dict(E=72, M=58, rs5=0.01, rs20=0.02, B=0.6)
        rows = [dict(good, E=75), good, good, dict(good, M=72), dict(good, M=45)]
        states = ["neutral", "neutral", "neutral", "accelerating", "accelerating"]
        (s,) = self.run_rows(rows, states)
        self.assertEqual([e[1] for e in s.events], ["watch", "confirmed", "active", "invalidated"])
        self.assertEqual((s.opened, s.confirmed, s.activated, s.closed), (0, 2, 3, 4))
        self.assertEqual(s.reason, "MOMENTUM_BELOW_50")

    def test_watch_expires_or_lapses(self):
        weak = dict(E=65, M=58, rs5=0.01, rs20=-0.01, B=0.4)
        (s,) = self.run_rows([dict(weak, E=75)] + [weak] * 11, ["neutral"] * 12)
        self.assertEqual((s.status, s.reason, s.closed), ("invalidated", "NOT_CONFIRMED_IN_TIME", 10))
        (s,) = self.run_rows([dict(weak, E=75), dict(weak, E=55), dict(weak, E=55)], ["neutral"] * 3)
        self.assertEqual((s.reason, s.closed), ("EMERGENCE_LAPSED", 2))


class Graph(TestCase):
    def test_graph_order_and_loop(self):
        order = compute.check_graph()
        self.assertLess(order.index("inputs"), order.index("features"))
        self.assertLess(order.index("group_scores"), order.index("snapshot"))
        with self.assertRaises(ValueError):
            compute.check_graph({"a": ("b",), "b": ("a",)})


def bar(slot, close, volume=1000, oi=None, minutes=15):
    return Candle(slot, close, close, close, close, volume, oi, close * volume, minutes, True)


class IntradayRow(TestCase):
    day = date(2026, 12, 2)

    def test_missing_slot_stops_volume_coverage(self):
        k, chosen = intraday.covered_through([bar(0, 10), bar(1, 11), bar(3, 12)], 3)
        self.assertEqual((k, [b.slot for b in chosen]), (1, [0, 1]))
        k, _ = intraday.covered_through([bar(0, 10, minutes=3)], 0)  # a partial slot is not complete
        self.assertEqual(k, -1)

    def test_oi_change_is_per_contract_so_expiry_never_shows_as_a_fall(self):
        db = fixture.database(count=1, end=date(2026, 12, 1))
        db.execute("""INSERT INTO clean.futures_1d (trade_date, underlying, underlying_type, expiry_date, oi_shares)
                      VALUES (DATE '2026-12-01', 'ABC', 'stock', DATE '2026-12-29', 900)""")
        db.execute("""INSERT INTO clean.futures_1d (trade_date, underlying, underlying_type, expiry_date, oi_shares)
                      VALUES (DATE '2026-12-01', 'ABC', 'stock', DATE '2026-11-24', 5000)""")
        futures = {"NFO:ABC27JANFUT": "ABC", "NFO:ABC26DECFUT": "ABC"}
        previous = intraday.previous_contract_oi(db, futures, date(2026, 12, 1))
        self.assertEqual(previous, {"NFO:ABC26DECFUT": 900.0, "NFO:ABC27JANFUT": None})  # January starts at zero
        buckets = {("NSE:ABC", self.day): [bar(0, 100)],
                   ("NFO:ABC26DECFUT", self.day): [bar(0, 100.4, oi=1000)],
                   ("NFO:ABC27JANFUT", self.day): [bar(0, 101, oi=500)]}
        values, coverage = intraday.build_row(["ABC"], buckets, 0, self.day, previous,
                                              intraday._expiry_ordered(futures))
        self.assertEqual(values["fut_oi"][0], 1500.0)
        self.assertEqual(values["fut_oi_change"][0], (1000 - 900) + 500.0)  # not 1500 - 5900
        self.assertEqual(values["fut_near_close"][0], 100.4)               # nearest expiry first
        values, _ = intraday.build_row(["ABC"], buckets, 0, self.day, {"NFO:ABC27JANFUT": None},
                                       intraday._expiry_ordered(futures))
        self.assertTrue(np.isnan(values["fut_oi_change"][0]))             # unknown base: not invented


class Api(TestCase):
    def test_without_a_snapshot(self):
        published = api.Published()
        code, body = api.handle("/api/rotation/overview", {}, date(2026, 12, 4), published)
        self.assertEqual(code, 503)
        self.assertIn("status", json.loads(body))
        self.assertEqual(api.handle("/api/rotation/overview", {"clock": ["weekly"]}, date(2026, 12, 4), published)[0], 400)
        self.assertEqual(api.handle("/api/rotation/status", {}, date(2026, 12, 4), published)[0], 200)

    def test_clean_removes_non_finite_numbers(self):
        self.assertEqual(snapshots.clean({"a": float("nan"), "b": [float("inf"), 1.0], "c": np.float64(2.5)}),
                         {"a": None, "b": [None, 1.0], "c": 2.5})
