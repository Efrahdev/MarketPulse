"""Rulebook v3.0 build plan, step 1: package skeleton, register, known/unknown values, hashing, freeze clock,
`rb` schema and the live-path fence."""
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
import math
import sys
import tempfile
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.rulebook import fence, hashing, registry, schema
from market_pulse.rulebook.measure import Measure, from_kernel
from market_pulse.rulebook.registry import Role

try:
    import duckdb
except ImportError:  # the container used for step 1 had no duckdb; the laptop has it
    duckdb = None


class Register(unittest.TestCase):
    def test_register_is_sound(self):
        self.assertEqual(registry.problems(), [])

    def test_counts_match_the_build_plan(self):
        # Build plan section 4, as corrected on 12 Dec 2026 after this test counted the rows.
        self.assertEqual(len(registry.LENSES), 64)
        self.assertEqual(registry.counts(), {Role.LIVE: 7, Role.CHALLENGER: 7, Role.LOGGED: 34,
                                             Role.DEFERRED: 10, Role.NOT_MEASURABLE: 6})

    def test_live_lenses_are_exactly_the_rulebook_decisions(self):
        self.assertEqual(set(registry.ids(Role.LIVE)), {
            "tide.stress_regime", "sector.concentration_caps", "stock.leadership_h20", "stock.resilience_h40",
            "stock.lanes", "entry.next_open", "events.results_dates"})

    def test_every_challenger_book_has_inputs(self):
        books = {b for lens in registry.LENSES for b in lens.books}
        # C1 to C4 use the live lanes with a different book rule (uncapped, controls, equal weight, hedged).
        self.assertEqual(books, {"C5", "C6", "C7", "C8", "C9", "C10"})

    def test_rejected_and_unmeasurable_claims_are_not_built(self):
        for lens_id in ("oi.trapped_positions", "delivery.price_map", "quality.manipulation_intent",
                        "method.ingredient_vote", "structure.three_cost_bases"):
            self.assertIs(registry.BY_ID[lens_id].role, Role.NOT_MEASURABLE)
            self.assertIsNone(registry.BY_ID[lens_id].step)


class Fence(unittest.TestCase):
    def test_live_package_holds(self):
        self.assertEqual(fence.check_live_package(), [])

    def test_assert_live_inputs(self):
        registry.assert_live_inputs(("stock.leadership_h20", "stock.resilience_h40"))
        with self.assertRaises(registry.FenceError):
            registry.assert_live_inputs(("stock.resilience_h40", "delivery.ed20"))
        with self.assertRaises(registry.FenceError):
            registry.assert_live_inputs(("no.such_lens",))

    def test_planted_wiring_is_caught(self):
        module = "market_pulse.rulebook.live.portfolio"
        cases = {
            "from market_pulse.rulebook.lenses import delivery\nLIVE_INPUTS = ()": "imports from",
            "from ..lenses.delivery import ed20\nLIVE_INPUTS = ()": "imports from",
            "from .. import challengers\nLIVE_INPUTS = ()": "imports market_pulse.rulebook.challengers",
            "import market_pulse.rulebook.lenses.oi\nLIVE_INPUTS = ()": "imports market_pulse.rulebook.lenses.oi",
            "import importlib\nm = importlib.import_module('x')\nLIVE_INPUTS = ()": "dynamic import",
            "LIVE_INPUTS = ('delivery.ed20',)": "whose role is challenger",
            "LIVE_INPUTS = ('made.up',)": "not in the register",
            "LIVE_INPUTS = tuple(['stock.lanes'])": "literal tuple",
            "x = 1": "does not declare LIVE_INPUTS",
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                found = fence.check_source(source, module)
                self.assertTrue(any(expected in f for f in found), found)

    def test_clean_live_module_passes(self):
        source = ("from market_pulse.rulebook.measure import Measure\n"
                  "from ..hashing import sha256_hex\n"
                  "LIVE_INPUTS = ('stock.leadership_h20', 'stock.resilience_h40')\n")
        self.assertEqual(fence.check_source(source, "market_pulse.rulebook.live.lanes"), [])

    def test_planted_file_in_a_live_folder_fails_the_package_check(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "__init__.py").write_text("LIVE_INPUTS = ()\n", encoding="utf-8")
            Path(folder, "bad.py").write_text("from ..lenses import oi\nLIVE_INPUTS = ('oi.crowding',)\n", encoding="utf-8")
            found = fence.check_live_package(folder)
            self.assertEqual(len(found), 2, found)


class Measures(unittest.TestCase):
    def test_known_and_unknown(self):
        self.assertEqual(Measure(2).value, 2.0)
        self.assertTrue(Measure(0.0).known)          # zero is a real value, not a stand-in for unknown
        u = Measure.unknown("fewer than 5 completed stress episodes")
        self.assertFalse(u.known)
        self.assertIsNone(u.value)

    def test_refusals(self):
        for bad in (lambda: Measure(None), lambda: Measure(None, "  "), lambda: Measure(float("nan")),
                    lambda: Measure(math.inf), lambda: Measure(1.0, "why"), lambda: Measure(True),
                    lambda: Measure("1")):
            with self.assertRaises((ValueError, TypeError)):
                bad()

    def test_from_kernel(self):
        out = from_kernel(np.array([1.5, np.nan]), np.array([None, "no peers"], dtype=object))
        self.assertEqual(out[0], Measure(1.5))
        self.assertEqual(out[1], Measure.unknown("no peers"))
        with self.assertRaises(ValueError):          # NaN with no reason
            from_kernel(np.array([np.nan]), np.array([None], dtype=object))
        with self.assertRaises(ValueError):          # infinity
            from_kernel(np.array([np.inf]), np.array([None], dtype=object))
        with self.assertRaises(ValueError):          # a finite value that also claims to be unknown
            from_kernel(np.array([1.0]), np.array(["why"], dtype=object))


class Hashing(unittest.TestCase):
    def test_canonical_and_order_free(self):
        a = {"b": [1, 2.5, None], "a": {"y": True, "x": date(2026, 12, 11)}}
        b = {"a": {"x": date(2026, 12, 11), "y": True}, "b": [1, 2.5, None]}
        self.assertEqual(hashing.canonical_json(a), '{"a":{"x":"2026-12-11","y":true},"b":[1,2.5,null]}')
        self.assertEqual(hashing.sha256_hex(a), hashing.sha256_hex(b))
        self.assertEqual(len(hashing.sha256_hex(a)), 64)

    def test_known_digest(self):
        # sha256 of the bytes {"a":1}, worked out independently of this module.
        self.assertEqual(hashing.sha256_hex({"a": 1}),
                         "015abd7f5cc57a2dd94b7590f04ad8084273905ee33ec5cebeae62276a97f862")

    def test_floats_round_trip_exactly(self):
        self.assertEqual(hashing.canonical_json([0.1, 1e-300, np.float64(0.30000000000000004)]),
                         "[0.1,1e-300,0.30000000000000004]")
        self.assertNotEqual(hashing.sha256_hex(0.1 + 0.2), hashing.sha256_hex(0.3))

    def test_measures_and_numpy(self):
        self.assertEqual(hashing.canonical_json([Measure(1), Measure.unknown("no data"), np.int64(3), np.bool_(False)]),
                         '[{"unknown":null,"value":1.0},{"unknown":"no data","value":null},3,false]')

    def test_refusals(self):
        for bad in (float("nan"), math.inf, {1: "x"}, datetime(2026, 12, 11, 20, 0), object()):
            with self.subTest(bad=bad):
                with self.assertRaises((ValueError, TypeError)):
                    hashing.canonical_json(bad)

    def test_model_version(self):
        v1 = hashing.model_version("rulebook-v3.0", {"tail": 0.2, "windows": [20, 40]})
        v2 = hashing.model_version("rulebook-v3.0", {"windows": [20, 40], "tail": 0.2})
        v3 = hashing.model_version("rulebook-v3.0", {"tail": 0.25, "windows": [20, 40]})
        self.assertEqual(v1, v2)
        self.assertNotEqual(v1, v3)
        self.assertRegex(v1, r"^rulebook-v3\.0\+[0-9a-f]{12}$")
        with self.assertRaises(ValueError):
            hashing.model_version("a+b", {})


class FreezeClock(unittest.TestCase):
    def test_deadline_is_2359_ist(self):
        d = hashing.freeze_deadline(date(2026, 12, 11))
        self.assertEqual(d.isoformat(), "2026-12-11T23:59:00+05:30")

    def test_may_freeze(self):
        day = date(2026, 12, 11)
        ist = hashing.IST
        self.assertTrue(hashing.may_freeze(day, datetime(2026, 12, 11, 21, 0, tzinfo=ist)))
        self.assertTrue(hashing.may_freeze(day, datetime(2026, 12, 11, 23, 58, 59, 999999, tzinfo=ist)))
        self.assertFalse(hashing.may_freeze(day, datetime(2026, 12, 11, 23, 59, tzinfo=ist)))
        self.assertFalse(hashing.may_freeze(day, datetime(2026, 12, 12, 0, 30, tzinfo=ist)))
        self.assertFalse(hashing.may_freeze(day, datetime(2026, 12, 10, 22, 0, tzinfo=ist)))
        # 18:00 UTC is 23:30 IST the same day: allowed. 18:30 UTC is 00:00 IST next day: refused.
        self.assertTrue(hashing.may_freeze(day, datetime(2026, 12, 11, 18, 0, tzinfo=timezone.utc)))
        self.assertFalse(hashing.may_freeze(day, datetime(2026, 12, 11, 18, 30, tzinfo=timezone.utc)))
        with self.assertRaises(ValueError):
            hashing.may_freeze(day, datetime(2026, 12, 11, 21, 0))
        with self.assertRaises(TypeError):
            hashing.freeze_deadline(datetime(2026, 12, 11, 21, 0, tzinfo=ist))


@unittest.skipIf(duckdb is None, "duckdb is not installed in this environment")
class Schema(unittest.TestCase):
    def setUp(self):
        self.con = duckdb.connect(":memory:")
        schema.apply(self.con)
        schema.apply(self.con)  # idempotent
        now = datetime(2026, 12, 11, 21, 0, tzinfo=hashing.IST)
        settings = {"name": "test"}
        self.version = hashing.model_version("rulebook-test", settings)
        self.con.execute("INSERT INTO rb.model_version VALUES (?, ?, ?, ?, ?)",
                         [self.version, "rulebook-test", hashing.canonical_json(settings),
                          hashing.sha256_hex(settings), now])
        self.con.execute("INSERT INTO rb.run (run_id, session_date, model_version, kind, started_at, status) "
                         "VALUES ('r1', DATE '2026-12-11', ?, 'test', ?, 'running')", [self.version, now])

    def insert(self, value, reason, component=""):
        self.con.execute("INSERT INTO rb.lens_value VALUES (DATE '2026-12-11', 'INE000A01010', "
                         "'stock.resilience_h40', ?, ?, 'r1', ?, ?)", [component, self.version, value, reason])

    def test_known_and_unknown_rows(self):
        self.insert(0.6, None, "score")
        self.insert(None, "fewer than 5 completed stress episodes", "state")
        self.assertEqual(self.con.execute("SELECT count(*) FROM rb.lens_value").fetchone()[0], 2)

    def test_unknown_is_not_zero_in_the_database(self):
        for value, reason in ((None, None), (1.0, "why"), (float("nan"), None), (float("inf"), None), (None, " ")):
            with self.subTest(value=value, reason=reason):
                with self.assertRaises(duckdb.Error):
                    self.insert(value, reason, f"c{value}{reason}")

    def test_rows_are_written_once(self):
        self.insert(0.6, None)
        with self.assertRaises(duckdb.Error):
            self.insert(0.7, None)


if __name__ == "__main__":
    unittest.main()
