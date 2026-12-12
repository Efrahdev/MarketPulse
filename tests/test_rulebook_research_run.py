"""One qualified research run: C05 cells, gap study and replay with evaluation from one panel, one manifest."""
import json
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from rulebook_fixtures import factor_market, fresh_db, weekdays, add_sessions  # noqa: E402
from market_pulse.rulebook import research_run  # noqa: E402
from market_pulse.rulebook.live import order_sheet  # noqa: E402

T = 560


def database(halt=None):
    close, tax = factor_market(T, sectors=3, industries=2, per_industry=4, seed=21)
    days = weekdays(date(2021, 1, 4), T)
    con = fresh_db()
    add_sessions(con, days)
    rng = np.random.default_rng(5)
    rows = []
    syms = list(tax)
    for j, s in enumerate(syms):
        prev = close[0, j]
        for t, d in enumerate(days):
            if halt and (j, t) in halt:
                continue                               # no trade that day
            c = float(close[t, j])
            o = float(prev * (1 + rng.normal(0, 0.004)))
            rows.append((d, s, "EQ", o, max(o, c) * 1.005, min(o, c) * 0.995, c, c, float(prev), c, 1_000_000,
                         c * 1e7, 1000, None, None, False))
            prev = c
    con.executemany("""INSERT INTO clean.stock_eod_1d (trade_date, symbol, series, open, high, low, close, last,
                       prev_close, vwap, volume, turnover_rs, trades, delivery_qty, delivery_pct, is_fno)
                       VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", rows)
    idx = 100 * np.cumprod(np.r_[1.0, np.mean(close[1:] / close[:-1], axis=1)])
    con.executemany("INSERT INTO clean.index_eod_1d (trade_date, index_name, close) VALUES (?,?,?)",
                    [(d, "Nifty 500", float(v)) for d, v in zip(days, idx)])
    return con, days, tax


class OneRun(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.con, cls.days, cls.tax = database(halt={(0, 530), (0, 531)})
        cls.tmp = tempfile.TemporaryDirectory()
        acc = Path(cls.tmp.name) / "acceptance.json"
        acc.write_text(json.dumps({"example": True}))
        cls.out = Path(cls.tmp.name) / "run"
        cls.r = research_run.run(cls.con, cls.days[-1], T, out=cls.out, acceptance=acc, members=cls.tax,
                                 classification=cls.tax, step=5)
        cls.m = cls.r["manifest"]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_manifest_names_every_identity(self):
        m = self.m
        self.assertEqual(m["status"], "acceptance supplied")
        self.assertEqual(m["engine_version"], order_sheet.engine_version())
        self.assertEqual(len(m["source_digest"]["sha256"]), 64)
        self.assertEqual(len(m["input_fingerprint"]), 64)
        self.assertEqual(len(m["acceptance"]["sha256"]), 64)
        for name in ("cells_ours.csv", "gap_study.json", "replay.json", "equity.csv", "acceptance_record.json"):
            self.assertIn(name, m["outputs"])

    def test_outputs_hash_to_the_manifest(self):
        import hashlib
        for name, digest in self.m["outputs"].items():
            self.assertEqual(hashlib.sha256((self.out / name).read_bytes()).hexdigest(), digest, name)

    def test_the_halt_is_visible_in_the_gap_input(self):
        g = self.m["gap_input"]
        self.assertGreaterEqual(g["after_no_trade_or_first_row"], 1)     # the day after the halt
        self.assertEqual(g["invalid_price"], 0)
        self.assertEqual(g["qualified_gaps"], g["rows_with_open"] - g["after_no_trade_or_first_row"])

    def test_gap_study_and_evaluation_ran_on_the_same_panel(self):
        self.assertGreater(self.r["gap_study"]["stock_evenings_with_span"], 0)
        self.assertIn("cagr_net", self.r["replay"]["evaluation"]["returns"])
        self.assertEqual(self.r["gap_study"]["gap_input"], self.m["gap_input"])

    def test_a_run_without_acceptance_is_labelled_unqualified(self):
        with tempfile.TemporaryDirectory() as d:
            r = research_run.run(self.con, self.days[-1], T, out=Path(d), members=self.tax,
                                 classification=self.tax, step=50)
        self.assertTrue(r["manifest"]["status"].startswith("unqualified"))
        self.assertIsNone(r["manifest"]["acceptance"])
        self.assertEqual(r["manifest"]["source_digest"]["sha256"], self.m["source_digest"]["sha256"])
        self.assertEqual(r["manifest"]["input_fingerprint"], self.m["input_fingerprint"])


if __name__ == "__main__":
    unittest.main()
