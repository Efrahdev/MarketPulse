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
        g = self.m["legacy_gap_audit"]
        self.assertGreaterEqual(g["after_no_trade_or_first_row"], 1)     # the day after the halt
        self.assertEqual(g["invalid_price"], 0)
        self.assertEqual(g["qualified_gaps"], g["rows_with_open"] - g["after_no_trade_or_first_row"])

    def test_gap_study_and_evaluation_ran_on_the_same_panel(self):
        self.assertGreater(self.r["gap_study"]["stock_evenings_with_span"], 0)
        self.assertIn("cagr_net", self.r["replay"]["evaluation"]["returns"])
        self.assertEqual(self.r["gap_study"]["gap_input_consumed"], self.m["gap_input_consumed"])
        self.assertEqual(self.r["replay"]["gap_input_consumed"], self.m["gap_input_consumed"])
        self.assertEqual(self.m["gap_input_consumed"]["kind"], "qualified F20")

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
            outputs = {p.name for p in (Path(d) / "run").iterdir()}
        self.assertTrue(r["manifest"]["status"].startswith("not qualified: the F20 input was refused"))
        self.assertIn("comparison failed", r["manifest"]["status"])
        self.assertEqual(r["manifest"]["gap1"]["check"]["value_mismatch"]["count"], 1)
        self.assertTrue(r["gap_study"]["status"].startswith("not run"))
        self.assertTrue(r["replay"]["status"].startswith("not run"))          # no portfolio outcome at all
        self.assertNotIn("stats", r["replay"])
        self.assertNotIn("equity.csv", outputs)
        self.assertIsNone(r["manifest"]["gap_input_consumed"])                # and no silent legacy fallback

    def test_stale_equity_from_an_earlier_success_cannot_pass_for_a_failed_run(self):
        import shutil
        self.assertTrue((self.out / "equity.csv").exists())          # the earlier successful invocation's curve
        stale = (self.out / "equity.csv").read_bytes()

        def shift(rows):
            r = list(rows)
            i = next(k for k, x in enumerate(r) if x[3] == "equivalent")
            r[i] = r[i][:4] + (r[i][4] + 0.001,)
            return r
        with tempfile.TemporaryDirectory() as d:
            run = Path(d) / "run"
            shutil.copytree(self.out, run)                            # same folder, same file names
            bad_csv, bad_acc = corpus(self.con, self.days, Path(d), tamper=shift)
            # 1. refused by the comparison: the folder holds only this run's own refusal
            r = research_run.run(self.con, self.days[-1], T, out=run, acceptance=bad_acc, gap1=bad_csv,
                                 members=self.tax, classification=self.tax, step=50, actions=Registry(()),
                                 eligibility=self.elig, history_start=self.start)
            self.assertFalse((run / "equity.csv").exists())
            self.assertNotIn("equity.csv", r["manifest"]["outputs"])
            on_disk = json.loads((run / "replay.json").read_text())
            self.assertTrue(on_disk["status"].startswith("not run"))
            self.assertNotIn("stats", on_disk)
            self.assertIsNone(json.loads((run / "manifest.json").read_text())["gap_input_consumed"])
            # 2. refused for a missing register, after a fresh success in the same folder
            shutil.rmtree(run)
            shutil.copytree(self.out, run)
            research_run.run(self.con, self.days[-1], T, out=run, acceptance=self.gap1[1], gap1=self.gap1[0],
                             members=self.tax, classification=self.tax, step=50,
                             eligibility=self.elig, history_start=self.start)
            self.assertFalse((run / "equity.csv").exists())
            self.assertTrue(json.loads((run / "replay.json").read_text())["status"].startswith("not run"))
            # 3. a corpus that fails its own acceptance record raises before any work: nothing earlier survives
            shutil.rmtree(run)
            shutil.copytree(self.out, run)
            broken = Path(d) / "broken.json"
            rec = json.loads(Path(self.gap1[1]).read_text())

            def zero(o):                                              # every recorded digest made wrong
                if isinstance(o, dict):
                    return {k: ("0" * 64 if "sha256" in k and isinstance(v, str) else zero(v)) for k, v in o.items()}
                return [zero(v) for v in o] if isinstance(o, list) else o
            broken.write_text(json.dumps(zero(rec)))
            with self.assertRaises(ValueError):
                research_run.run(self.con, self.days[-1], T, out=run, acceptance=broken, gap1=self.gap1[0],
                                 members=self.tax, classification=self.tax, step=50, actions=Registry(()),
                                 eligibility=self.elig, history_start=self.start)
            for name in research_run.OUTPUTS:
                if name != "acceptance_record.json":                  # the record under test is copied first
                    self.assertFalse((run / name).exists(), name)
        self.assertEqual((self.out / "equity.csv").read_bytes(), stale)   # the original folder is untouched

    def test_the_research_command_clears_its_earlier_outputs_before_its_early_checks(self):
        import shutil
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            db = d / "r.duckdb"
            self.con.execute(f"ATTACH '{db}' AS f")
            self.con.execute("COPY FROM DATABASE memory TO f")
            self.con.execute("DETACH f")
            (d / "e.csv").write_text("session,security_id,eligible\n")
            (d / "empty.json").write_text(json.dumps({"scope": {}, "source_reports": [], "events": []}))
            base = ["--db", str(db), "--as-of", self.days[-1].isoformat(), "--sessions", str(T)]
            cases = {
                "eligibility without a history start": (base + ["--eligibility", str(d / "e.csv")], SystemExit),
                "a history start without eligibility": (base + ["--history-start", self.days[0].isoformat()],
                                                         SystemExit),
                "an empty archived actions file": (base + ["--actions", str(d / "empty.json")], ValueError),
            }
            for why, (argv, err) in cases.items():
                with self.subTest(why):
                    run = d / "run"
                    shutil.rmtree(run, ignore_errors=True)
                    shutil.copytree(self.out, run)                    # an earlier successful run's folder
                    (run / "notes.txt").write_text("not this command's")
                    self.assertTrue((run / "equity.csv").exists())
                    with self.assertRaises(err):
                        research_run.main(argv + ["--out", str(run)])
                    for name in research_run.OUTPUTS:
                        self.assertFalse((run / name).exists(), name)
                    self.assertEqual((run / "notes.txt").read_text(), "not this command's")   # only its own files

    def test_the_replay_command_leaves_no_earlier_equity_after_a_refusal(self):
        from market_pulse.rulebook import replay as RP
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            db = d / "r.duckdb"
            self.con.execute(f"ATTACH '{db}' AS f")
            self.con.execute("COPY FROM DATABASE memory TO f")
            self.con.execute("DETACH f")
            rows = self.con.execute("SELECT DISTINCT trade_date, symbol FROM clean.stock_eod_1d").fetchall()
            syms = sorted({s for _, s in rows})
            (d / "e.csv").write_text("session,security_id,eligible\n"
                                     + "".join(f"{x},{s},true\n" for x in self.days for s in syms))
            (d / "a.json").write_text(json.dumps({"version": "corporate-actions-research-1.0",
                                                  "coverage": "partial_unverified_vintage", "events": []}))
            out = d / "rp"
            out.mkdir()
            tag = self.days[-1].isoformat()
            (out / f"equity_{tag}.csv").write_text("session,equity\nstale,1\n")
            (out / f"replay_{tag}.json").write_text(json.dumps({"status": "F20 gaps bound", "stats": {}}))
            with self.assertRaises(SystemExit) as e:
                RP.main(["--db", str(db), "--as-of", tag, "--sessions", str(T), "--eligibility", str(d / "e.csv"),
                         "--history-start", self.days[100].isoformat(), "--actions", str(d / "a.json"),
                         "--out", str(out)])
            self.assertIn("insufficient qualified history", str(e.exception.code))
            self.assertFalse((out / f"equity_{tag}.csv").exists())
            rep = json.loads((out / f"replay_{tag}.json").read_text())
            self.assertTrue(rep["status"].startswith("not run"))
            self.assertIsNone(rep["gap_input_consumed"])

    def test_a_corpus_comparison_needs_the_qualified_input_and_its_evidence(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(ValueError):
                research_run.run(self.con, self.days[-1], T, out=Path(d), acceptance=self.gap1[1],
                                 gap1=self.gap1[0], members=self.tax, classification=self.tax, step=50)
            r = research_run.run(self.con, self.days[-1], T, out=Path(d) / "r", acceptance=self.gap1[1],
                                 gap1=self.gap1[0], members=self.tax, classification=self.tax, step=50,
                                 eligibility=self.elig, history_start=self.start)          # no register given
        self.assertIn("no corporate-action register", r["manifest"]["status"])
        self.assertTrue(r["gap_study"]["status"].startswith("not run"))
        self.assertTrue(r["replay"]["status"].startswith("not run"))
        with tempfile.TemporaryDirectory() as d:                                       # history too short
            r = research_run.run(self.con, self.days[-1], T, out=Path(d), acceptance=self.gap1[1],
                                 gap1=self.gap1[0], members=self.tax, classification=self.tax, step=50,
                                 actions=Registry(()), eligibility=self.elig, history_start=self.days[T - 499])
        self.assertIn("insufficient qualified history: 499 of 500", r["manifest"]["status"])
        self.assertNotIn("stats", r["replay"])

    def test_a_run_without_acceptance_is_labelled_unqualified(self):
        with tempfile.TemporaryDirectory() as d:
            r = research_run.run(self.con, self.days[-1], T, out=Path(d), members=self.tax,
                                 classification=self.tax, step=50, actions=Registry(()))
        self.assertTrue(r["manifest"]["status"].startswith("unqualified"))
        self.assertTrue(r["manifest"]["gap_input_consumed"]["kind"].startswith("legacy"))   # labelled, not silent
        self.assertIsNone(r["manifest"]["acceptance"])
        self.assertEqual(r["manifest"]["source_digest"]["sha256"], self.m["source_digest"]["sha256"])
        self.assertEqual(r["manifest"]["input_fingerprint"], self.m["input_fingerprint"])


if __name__ == "__main__":
    unittest.main()
