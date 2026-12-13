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

from rulebook_fixtures import factor_market, fresh_db, weekdays, add_sessions, write_gap1  # noqa: E402
from market_pulse.intelligence.corporate_actions import Registry  # noqa: E402
from market_pulse.rulebook import f20, research_run  # noqa: E402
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


def corpus(con, days, folder, last=65, tamper=None):
    """A gap/1 corpus over the last sessions, computed independently from the stored rows: open / NSE previous
    close - 1 where the stock also traded the session before, otherwise canonical_unavailable."""
    keep = days[-last:]
    have = {(d, s): (o, p) for d, s, o, p in con.execute(
        "SELECT trade_date, symbol, open, prev_close FROM clean.stock_eod_1d").fetchall()}
    syms = sorted({s for _, s in have})
    rows = []
    for k, d in enumerate(keep):
        before = days[len(days) - last + k - 1]
        for s in syms:
            if (d, s) in have and (before, s) in have:
                o, p = have[(d, s)]
                rows.append((d.isoformat(), s, s, "equivalent", o / p - 1))
            else:
                rows.append((d.isoformat(), s, s, "canonical_unavailable", None))
    if tamper:
        rows = tamper(rows)
    return write_gap1(folder, rows)


def all_eligible(con):
    """Dated eligibility: every stored (session, symbol) eligible (ids are symbols in this fixture)."""
    rows = con.execute("SELECT DISTINCT trade_date, symbol FROM clean.stock_eod_1d").fetchall()
    days = sorted({d for d, _ in rows})
    syms = sorted({s for _, s in rows})
    return f20.Eligibility({(d, s): (True, None) for d in days for s in syms}, {"format": "test: all eligible"})


class OneRun(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.con, cls.days, cls.tax = database(halt={(0, 530), (0, 531)})
        cls.tmp = tempfile.TemporaryDirectory()
        cls.gap1 = corpus(cls.con, cls.days, Path(cls.tmp.name))
        cls.out = Path(cls.tmp.name) / "run"
        cls.elig = all_eligible(cls.con)
        cls.start = cls.days[0]                      # declared: the study needs the whole history qualified
        cls.r = research_run.run(cls.con, cls.days[-1], T, out=cls.out, acceptance=cls.gap1[1], gap1=cls.gap1[0],
                                 members=cls.tax, classification=cls.tax, step=5, actions=Registry(()),
                                 eligibility=cls.elig, history_start=cls.start)
        cls.m = cls.r["manifest"]

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_manifest_names_every_identity(self):
        m = self.m
        self.assertEqual(m["status"], "qualified: independent F20 gaps match the gap/1 corpus before any overlay")
        self.assertTrue(m["gap1"]["check"]["passed"])
        self.assertEqual(m["f20"]["by_status"]["no_trade"], 2)                       # the halt
        self.assertEqual(m["f20"]["by_status"]["no_trade_predecessor"], 1)
        self.assertEqual(m["gap1"]["check"]["agreeing_by_comparison"]["canonical_unavailable"], 3)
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

    def test_a_corpus_that_disagrees_leaves_the_run_unqualified_and_the_study_unrun(self):
        def shift(rows):
            r = list(rows)
            i = next(k for k, x in enumerate(r) if x[3] == "equivalent")
            r[i] = r[i][:4] + (r[i][4] + 0.001,)
            return r
        with tempfile.TemporaryDirectory() as d:
            csv_path, acc = corpus(self.con, self.days, Path(d), tamper=shift)
            r = research_run.run(self.con, self.days[-1], T, out=Path(d) / "run", acceptance=acc, gap1=csv_path,
                                 members=self.tax, classification=self.tax, step=50, actions=Registry(()),
                                 eligibility=self.elig, history_start=self.start)
        self.assertTrue(r["manifest"]["status"].startswith("unqualified: F20 gaps do not match"))
        self.assertEqual(r["manifest"]["gap1"]["check"]["value_mismatch"]["count"], 1)
        self.assertTrue(r["gap_study"]["status"].startswith("not run"))

    def test_a_corpus_comparison_needs_the_qualified_input_and_its_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                research_run.run(self.con, self.days[-1], T, out=Path(d), acceptance=self.gap1[1],
                                 gap1=self.gap1[0], members=self.tax, classification=self.tax, step=50)
            r = research_run.run(self.con, self.days[-1], T, out=Path(d) / "r", acceptance=self.gap1[1],
                                 gap1=self.gap1[0], members=self.tax, classification=self.tax, step=50,
                                 eligibility=self.elig, history_start=self.start)          # no register given
        self.assertEqual(r["manifest"]["status"], "unqualified: the F20 input is missing evidence")
        self.assertTrue(r["gap_study"]["status"].startswith("not run"))

    def test_a_run_without_acceptance_is_labelled_unqualified(self):
        with tempfile.TemporaryDirectory() as d:
            r = research_run.run(self.con, self.days[-1], T, out=Path(d), members=self.tax,
                                 classification=self.tax, step=50, actions=Registry(()))
        self.assertTrue(r["manifest"]["status"].startswith("unqualified"))
        self.assertIsNone(r["manifest"]["acceptance"])
        self.assertEqual(r["manifest"]["source_digest"]["sha256"], self.m["source_digest"]["sha256"])
        self.assertEqual(r["manifest"]["input_fingerprint"], self.m["input_fingerprint"])


if __name__ == "__main__":
    unittest.main()
