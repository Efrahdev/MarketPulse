"""Tracker 19: signals the data cannot identify are gone (Fuel and the trapped-side cost basis, the trapped-short
squeeze, Algo Trail, the Last 90 lens), the Short-term strategy still runs end to end, and an existing database
loses only the rebuilt columns."""
import json
import re
import sys
import unittest
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from market_pulse import oi_states  # noqa: E402
from market_pulse.nse import engine, pipeline  # noqa: E402

RETIRED = re.compile(r"\b(fuel|algo_trail|algo_low_impact|last90_tendency|last90_same_side|trapped_short_squeeze|"
                     r"(short|long)_cost_basis|(short|long)_trap_atr|(short|long)_dtc(_rank)?|(short|long)_held_share|"
                     r"days_to_cover|intraday_inputs|_trail_block_)\b")


class Gone(unittest.TestCase):
    def test_four_ingredients(self):
        self.assertEqual(engine.INGREDIENTS, ("energy", "absorption", "sponsorship", "ignition"))

    def test_config_has_no_retired_keys(self):
        c = json.loads((ROOT / "config/nse_strategy.json").read_text(encoding="utf-8"))
        self.assertNotIn("fuel", c["ingredients"])
        self.assertNotIn("fuel", c["ingredients"]["blend"])
        self.assertNotIn("trapped_short_squeeze", c["playbooks"])
        self.assertNotIn("last90", c)
        self.assertNotIn("algo_trail", c)
        flat = json.dumps({k: v for k, v in c.items() if not k.startswith("_")})
        self.assertIsNone(re.search(r"algo_|last90|trapped_opposite|days_to_cover", flat))

    def test_strategy_code_uses_none_of_them(self):
        hits = []
        for name in ("engine.py", "signals.py", "strategy.py", "weekly.py", "intraday.py"):
            for i, line in enumerate((ROOT / "src/market_pulse/nse" / name).read_text(encoding="utf-8").splitlines(), 1):
                code = line.split("#", 1)[0]
                if RETIRED.search(code):
                    hits.append(f"{name}:{i}: {line.strip()}")
        self.assertEqual(hits, [])

    def test_last90_page_gone_and_fuel_bar_gone(self):
        legacy = ROOT / "src/market_pulse/web/static/legacy"
        self.assertFalse((legacy / "js/last90.js").exists())
        self.assertFalse((legacy / "last90.css").exists())
        self.assertNotIn("last90.css", (legacy / "index.html").read_text(encoding="utf-8"))
        self.assertNotIn("bar('Fuel'", (legacy / "js/strategy.js").read_text(encoding="utf-8"))
        self.assertNotIn("r.last90", (legacy / "js/tray.js").read_text(encoding="utf-8"))


class SchemaUpgrade(unittest.TestCase):
    def test_rebuilt_columns_dropped_rows_kept_history_kept(self):
        db = duckdb.connect(":memory:")
        pipeline.init(db)
        old = {"sig.stock_oi_1d": ["long_cost_basis DOUBLE", "short_cost_basis DOUBLE", "shorts_trapped BOOLEAN",
                                   "longs_trapped BOOLEAN", "days_to_cover DOUBLE"],
               "sig.stock_setup_1d": ["short_trap_atr DOUBLE", "long_dtc_rank DOUBLE", "long_held_share DOUBLE"],
               "sig.stock_side_score_1d": ["fuel DOUBLE"], "sig.stock_scorecard_1d": ["fuel_score DOUBLE"]}
        for table, cols in old.items():
            for col in cols:
                db.execute(f"ALTER TABLE {table} ADD COLUMN {col}")
        db.execute("INSERT INTO sig.stock_oi_1d (trade_date, symbol, buildup, long_cost_basis) "
                   "VALUES ('2026-12-10', 'AAA', 'price_up_oi_up', 101.5)")
        db.execute("INSERT INTO sig.stock_side_score_1d (trade_date, symbol, side, energy, fuel) "
                   "VALUES ('2026-12-10', 'AAA', 'long', 50, 60)")
        db.execute("INSERT INTO strategy.candidate (run_id, as_of, symbol, side, playbook, stage, fuel) "
                   "VALUES (1, '2026-12-10', 'AAA', 'long', 'trapped_short_squeeze', 'setup', 70)")
        pipeline.init(db)
        pipeline.init(db)
        for table, cols in old.items():
            schema, name = table.split(".")
            have = {r[0] for r in db.execute("SELECT column_name FROM information_schema.columns "
                                             "WHERE table_schema = ? AND table_name = ?", [schema, name]).fetchall()}
            self.assertFalse(have & {c.split()[0] for c in cols}, table)
        self.assertEqual(db.execute("SELECT symbol, buildup FROM sig.stock_oi_1d").fetchall(), [("AAA", "price_up_oi_up")])
        self.assertEqual(db.execute("SELECT energy FROM sig.stock_side_score_1d").fetchall(), [(50.0,)])
        # the append-only learning log keeps its past fuel values
        self.assertEqual(db.execute("SELECT fuel FROM strategy.candidate").fetchall(), [(70.0,)])


class EndToEnd(unittest.TestCase):
    """The whole nightly Short-term run on the synthetic rotation fixture."""

    @classmethod
    def setUpClass(cls):
        import tempfile
        from unittest import mock
        import rotation_fixture as F
        from market_pulse.nse import settings as S, strategy
        cls.tmp = tempfile.TemporaryDirectory()
        state = Path(cls.tmp.name)
        real_path = S.path
        cls.db = db = F.database(count=60)
        pipeline.init(db)
        db.execute("""INSERT INTO ref.instrument (symbol, is_fno, is_nifty500, excluded, tv_sector, tv_industry)
                      SELECT symbol, bool_or(symbol IN (SELECT symbol FROM clean.fno_stock_1d)), true, false,
                             'Information Technology', 'IT - Software'
                      FROM clean.stock_eod_1d GROUP BY symbol""")
        with mock.patch.object(S, "path", lambda key: state / key if key == "pipeline_state" else real_path(key)):
            cls.rc = strategy.run(db)
        cls.state = state / "pipeline_state"

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_runs_and_scores_four_ingredients(self):
        self.assertEqual(self.rc, 0)
        cols = {r[0] for r in self.db.execute("SELECT column_name FROM information_schema.columns "
                                              "WHERE table_schema = 'sig' AND table_name = 'stock_side_score_1d'").fetchall()}
        self.assertTrue({"energy", "absorption", "sponsorship", "ignition", "conviction"} <= cols)
        self.assertNotIn("fuel", cols)
        n = self.db.execute("SELECT count(*) FROM sig.stock_side_score_1d WHERE conviction IS NOT NULL").fetchone()[0]
        self.assertGreater(n, 0)

    def test_no_retired_playbook_and_fuel_null_from_now(self):
        rows = self.db.execute("SELECT DISTINCT playbook FROM strategy.candidate").fetchall()
        self.assertNotIn(("trapped_short_squeeze",), rows)
        self.assertEqual(self.db.execute("SELECT count(fuel) FROM strategy.candidate").fetchone()[0], 0)

    def test_states_are_neutral(self):
        got = {r[0] for r in self.db.execute("SELECT DISTINCT buildup FROM sig.stock_oi_1d WHERE buildup IS NOT NULL").fetchall()}
        self.assertTrue(got)
        self.assertLessEqual(got, set(oi_states.STATES))

    def test_snapshot_has_no_intraday_lens_and_no_trail_block(self):
        snap = json.loads((self.state / "strategy_latest.json").read_text(encoding="utf-8"))
        self.assertNotIn("intraday_loaded", snap)
        self.assertFalse(any("Algo Trail" in g or "Last 90" in g for g in snap["data_gaps"]))
        # a markup pullback setup's trigger named the removed lens until 17 Dec 2026
        triggers = [t for (t,) in self.db.execute("SELECT DISTINCT trigger_text FROM strategy.candidate WHERE trigger_text IS NOT NULL").fetchall()]
        self.assertFalse(any("Last 90" in t for t in triggers), triggers)
        ctx = json.loads((self.state / "daily_context.json").read_text(encoding="utf-8"))
        self.assertTrue(all("trail_block" not in s for s in ctx["stocks"].values()))


if __name__ == "__main__":
    unittest.main()
