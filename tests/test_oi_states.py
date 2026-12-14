"""Neutral price-OI state names (tracker 20): one module, neutral keys everywhere, trader words only as labels,
and an in-place migration of the stored columns and values."""
import re
import sys
import unittest
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse import oi_states as S  # noqa: E402
from market_pulse.nse import pipeline, settings as nse_settings  # noqa: E402

FORMER = re.compile(r"long_buildup|short_buildup|short_covering|long_unwinding")


class States(unittest.TestCase):
    def test_four_states_from_two_signs(self):
        self.assertEqual(S.state(1.2, 500), S.PRICE_UP_OI_UP)
        self.assertEqual(S.state(-0.4, 500), S.PRICE_DOWN_OI_UP)
        self.assertEqual(S.state(0.3, -10), S.PRICE_UP_OI_DOWN)
        self.assertEqual(S.state(-0.3, -10), S.PRICE_DOWN_OI_DOWN)
        for p, o in ((0, 5), (1, 0), (None, 1), (1, float("nan"))):
            self.assertIsNone(S.state(p, o))

    def test_labels_cover_every_state_and_former_names_map_one_to_one(self):
        self.assertEqual(set(S.LABEL), set(S.STATES))
        self.assertEqual(set(S.FORMER.values()), set(S.STATES))
        self.assertEqual(len(S.FORMER), 4)


class NoFormerKeys(unittest.TestCase):
    def test_code_uses_only_neutral_keys(self):
        """Former names survive only in oi_states.FORMER (migration) and the rotation page's label map (old
        snapshots); prose such as "long build-up" is a label and allowed."""
        allowed = {Path("src/market_pulse/oi_states.py"), Path("src/market_pulse/web/static/rotation/app.js")}
        hits = []
        for ext in ("*.py", "*.js", "*.sql", "*.json"):
            for f in (ROOT / "src").rglob(ext):
                rel = f.relative_to(ROOT)
                if rel in allowed or "__pycache__" in rel.parts:
                    continue
                if FORMER.search(f.read_text(encoding="utf-8")):
                    hits.append(str(rel))
        for f in (ROOT / "config").glob("*.json"):
            if FORMER.search(f.read_text(encoding="utf-8")):
                hits.append(str(f.relative_to(ROOT)))
        self.assertEqual(hits, [])

    def test_rotation_page_reads_former_snapshot_fields_only_as_fallback(self):
        js = (ROOT / "src/market_pulse/web/static/rotation/app.js").read_text(encoding="utf-8")
        self.assertIn("fut.price_up_oi_up_share_pct ?? fut.long_buildup_share_pct", js)
        for state in S.STATES:
            self.assertIn(f"{state}: '{S.LABEL[state]}'", js)

    def test_tray_labels_every_state(self):
        js = (ROOT / "src/market_pulse/web/static/legacy/js/tray.js").read_text(encoding="utf-8")
        for state in S.STATES:
            self.assertIn(f"{state}: [", js)


class Migration(unittest.TestCase):
    def old_schema(self):
        """The schema files as they were before tracker 20 (neutral names turned back into the former ones)."""
        back = {new: old for old, new in S.FORMER.items()}
        out = []
        for key in ("schema_sql", "strategy_schema_sql"):
            sql = nse_settings.path(key).read_text(encoding="utf-8")
            for new, old in back.items():
                sql = sql.replace(new, old)
            out.append(sql)
        return out

    def test_columns_and_values_renamed_in_place_rows_kept(self):
        db = duckdb.connect(":memory:")
        for sql in self.old_schema():
            db.execute(sql)
        db.execute("INSERT INTO sig.stock_oi_1d (trade_date, symbol, buildup, long_buildup_days_20, short_covering_days_20) "
                   "VALUES ('2026-12-10', 'AAA', 'long_buildup', 7, 2), ('2026-12-10', 'BBB', 'short_covering', 1, 9), "
                   "('2026-12-11', 'AAA', NULL, 6, 2)")
        db.execute("INSERT INTO sig.stock_setup_1d (trade_date, symbol, first_long_buildup, first_short_buildup) "
                   "VALUES ('2026-12-10', 'AAA', TRUE, FALSE)")
        pipeline.init(db)
        pipeline.init(db)                       # a second start changes nothing
        rows = db.execute("SELECT symbol, buildup, price_up_oi_up_days_20, price_up_oi_down_days_20 "
                          "FROM sig.stock_oi_1d ORDER BY trade_date, symbol").fetchall()
        self.assertEqual(rows, [("AAA", "price_up_oi_up", 7, 2), ("BBB", "price_up_oi_down", 1, 9), ("AAA", None, 6, 2)])
        self.assertEqual(db.execute("SELECT first_price_up_oi_up, first_price_down_oi_up FROM sig.stock_setup_1d").fetchall(),
                         [(True, False)])
        cols = {r[0] for r in db.execute("SELECT column_name FROM information_schema.columns "
                                         "WHERE table_schema = 'sig'").fetchall()}
        self.assertFalse({c for c in cols if FORMER.search(c)})

    def test_new_database_needs_no_migration(self):
        db = duckdb.connect(":memory:")
        pipeline.init(db)
        cols = {r[0] for r in db.execute("SELECT column_name FROM information_schema.columns "
                                         "WHERE table_schema = 'sig' AND table_name = 'stock_oi_1d'").fetchall()}
        self.assertTrue({f"{s}_days_20" for s in S.STATES} <= cols)


if __name__ == "__main__":
    unittest.main()
