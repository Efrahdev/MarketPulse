"""G3: cell-by-cell C05 reconciliation (counts alone are not enough)."""
import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from market_pulse.rulebook import kernels, reconcile as RC, replay  # noqa: E402
from market_pulse.rulebook.live import lanes  # noqa: E402
from test_rulebook_replay import market  # noqa: E402


def row(session, sid, category, l_state, r_state, score=0.5):
    r = {c: "" for c in RC.COLUMNS}
    r.update(session=session, security_id=sid, category=category, l_state=l_state, r_state=r_state,
             eligible="true", r_score=repr(score))
    return r


class Swaps(unittest.TestCase):
    def test_swapped_classes_with_equal_totals_fail(self):
        """The reviewer's example: stock A resilient and B not in the accepted engine, the reverse in ours."""
        acc = {("2026-01-05", "A"): row("2026-01-05", "A", "r_only", "not_positive", "positive"),
               ("2026-01-05", "B"): row("2026-01-05", "B", "neither", "not_positive", "not_positive")}
        ours = {("2026-01-05", "A"): row("2026-01-05", "A", "neither", "not_positive", "not_positive"),
                ("2026-01-05", "B"): row("2026-01-05", "B", "r_only", "not_positive", "positive")}
        self.assertEqual(RC._totals(ours), RC._totals(acc))
        self.assertEqual(lanes.reconcile(RC._totals(ours), RC._totals(acc)), {})     # the old check passes
        reg = RC.compare(ours, acc)
        self.assertEqual({(e["security_id"], e["field"]) for e in reg},
                         {("A", "category"), ("A", "r_state"), ("B", "category"), ("B", "r_state")})
        rep = RC.report(ours, acc, RC.explain(reg, []))
        self.assertFalse(rep["passed"])
        self.assertEqual(rep["unexplained"], 4)

    def test_missing_cells_and_explanations(self):
        acc = {("d", "A"): row("d", "A", "neither", "not_positive", "not_positive"),
               ("d", "B"): row("d", "B", "neither", "not_positive", "not_positive", score=1.0)}
        ours = {("d", "B"): row("d", "B", "neither", "not_positive", "not_positive", score=1.0 + 1e-6),
                ("d", "C"): row("d", "C", "neither", "not_positive", "not_positive")}
        reg = RC.compare(ours, acc)
        kinds = sorted((e["security_id"], e["kind"]) for e in reg)
        self.assertEqual(kinds, [("A", "missing_in_ours"), ("B", "number"), ("C", "missing_in_accepted")])
        reg = RC.explain(reg, [{"security_id": "B", "field": "r_score", "reason": "rounding in the frozen file"}])
        self.assertEqual(sum(1 for e in reg if e["explained"]), 1)
        self.assertFalse(RC.report(ours, acc, reg)["passed"])

    def test_numbers_within_rounding_agree(self):
        a = {("d", "A"): row("d", "A", "neither", "not_positive", "not_positive", score=0.123456789)}
        b = {("d", "A"): row("d", "A", "neither", "not_positive", "not_positive", score=0.123456789 + 1e-13)}
        self.assertEqual(RC.compare(a, b), [])


class FromTheEngine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        p, tax = market()
        cls.inp = replay.prepare(p, kernels.assumed_reference(p, members=tax, classification=tax))
        cls.tmp = tempfile.TemporaryDirectory()
        cls.dir = Path(cls.tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_cells_round_trip_and_match_themselves(self):
        rows = list(range(710, 760))
        cells = RC.cells(self.inp, rows)
        self.assertEqual(len(cells), 50 * len(self.inp.panel.ids))
        self.assertTrue(any(c["l_state"] in ("positive", "not_positive") for c in cells))   # real states compared
        self.assertTrue(any(np.isfinite(c["l_score"]) for c in cells))
        man = RC.write_cells(cells, self.dir / "ours.csv", source_fingerprint="synthetic")
        self.assertEqual(man["rows"], len(cells))
        self.assertEqual(sum(man["category_totals"].values()), len(cells))
        cat = self.inp.lanes.category[rows]
        self.assertEqual(man["category_totals"], lanes.counts(cat))          # the totals are the same quantity
        ours = RC.read_cells(self.dir / "ours.csv")
        self.assertEqual(RC.compare(ours, ours), [])
        rep = RC.report(ours, ours, [], lanes.C05_PANEL)
        self.assertTrue(rep["passed"])
        self.assertTrue(rep["totals_differ_from_target"])                    # synthetic data is not C05

    def test_a_single_cell_difference_is_found_in_its_field(self):
        cells = RC.cells(self.inp, [759])
        RC.write_cells(cells, self.dir / "a.csv")
        changed = [dict(c) for c in cells]
        k = next(i for i, c in enumerate(changed) if np.isfinite(float(c["l_score"])))
        changed[k]["l_score"] = float(changed[k]["l_score"]) + 1e-4
        RC.write_cells(changed, self.dir / "b.csv")
        reg = RC.compare(RC.read_cells(self.dir / "a.csv"), RC.read_cells(self.dir / "b.csv"))
        self.assertEqual([(e["security_id"], e["field"]) for e in reg], [(cells[k]["security_id"], "l_score")])
        self.assertTrue(RC.write_register(reg, self.dir / "reg.csv"))

    def test_an_accepted_file_with_other_column_names_and_missing_fields(self):
        cells = RC.cells(self.inp, [759])
        RC.write_cells(cells, self.dir / "ours2.csv")
        names = {c: "X_" + c for c in RC.COLUMNS if c != "r_beta_peer"}
        with (self.dir / "ours2.csv").open(newline="") as fh:
            src = list(csv.reader(fh))
        keep = [i for i, c in enumerate(src[0]) if c != "r_beta_peer"]
        with (self.dir / "acc.csv").open("w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["X_" + src[0][i] for i in keep])
            for line in src[1:]:
                w.writerow([line[i] for i in keep])
        acc = RC.read_cells(self.dir / "acc.csv", names)
        ours = RC.read_cells(self.dir / "ours2.csv")
        reg = RC.compare(ours, acc)
        self.assertEqual(reg, [])
        rep = RC.report(ours, acc, reg)
        self.assertEqual(rep["fields_not_compared"], ["r_beta_peer"])
        self.assertFalse(rep["passed"])                       # a field not checked is not a pass
        json.dumps(rep)


if __name__ == "__main__":
    unittest.main()
