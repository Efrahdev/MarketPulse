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
        rep = RC.report(ours, acc, RC.explain(reg, [])[0])
        self.assertFalse(rep["passed"])
        self.assertEqual(rep["investigation"]["unexplained"], 4)

    def test_missing_cells_and_explanations(self):
        acc = {("d", "A"): row("d", "A", "neither", "not_positive", "not_positive"),
               ("d", "B"): row("d", "B", "neither", "not_positive", "not_positive", score=1.0)}
        ours = {("d", "B"): row("d", "B", "neither", "not_positive", "not_positive", score=1.0 + 1e-6),
                ("d", "C"): row("d", "C", "neither", "not_positive", "not_positive")}
        reg = RC.compare(ours, acc)
        kinds = sorted((e["security_id"], e["kind"]) for e in reg)
        self.assertEqual(kinds, [("A", "missing_in_ours"), ("B", "number"), ("C", "missing_in_accepted")])
        reg, refused = RC.explain(reg, [{"session": "d", "security_id": "B", "field": "r_score",
                                         "reason": "rounding in the frozen file", "classification": "rounding",
                                         "reviewer": "Arhaan"}])
        self.assertEqual((sum(1 for e in reg if e["explained"]), refused), (1, []))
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
        pin = {"accepted_sha256": RC.file_sha256(self.dir / "ours.csv"), "source_fingerprint": "fp",
               "cells": len(cells), "keys_sha256": RC.keys_sha256(ours),
               "first_session": self.inp.panel.sessions[710].isoformat(),
               "last_session": self.inp.panel.sessions[759].isoformat()}
        rep = RC.report(ours, ours, [], lanes.C05_PANEL, pin=pin, accepted_sha256=pin["accepted_sha256"],
                        source_fingerprint="fp")
        self.assertTrue(rep["passed"], rep["exact_equivalence"])
        self.assertTrue(rep["totals_differ_from_target"])                    # synthetic data is not C05
        # the same comparison without a pin, with the default 50,380-cell panel, cannot pass
        self.assertFalse(RC.report(ours, ours, [], accepted_sha256=pin["accepted_sha256"],
                                   source_fingerprint="fp")["passed"])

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
        self.assertEqual({(e["field"], e["kind"]) for e in reg}, {("r_beta_peer", "field_missing")})
        rep = RC.report(ours, acc, reg)
        self.assertEqual(rep["fields_not_compared"], {"r_beta_peer": len(acc)})
        self.assertFalse(rep["passed"])                       # a field not checked is not a pass
        json.dumps(rep)


class FalsePasses(unittest.TestCase):
    """B.2: the four ways the first version could pass without proving equivalence (G3.1 to G3.4)."""

    def cell(self, sid="A", **kw):
        r = row("2026-01-05", sid, "neither", "not_positive", "not_positive")
        r.update(kw)
        return {("2026-01-05", sid): r}

    def pin_for(self, cells_, n=None):
        return {"accepted_sha256": "a" * 64, "source_fingerprint": "f", "cells": n or len(cells_),
                "keys_sha256": RC.keys_sha256(cells_)}

    def test_g3_1_a_one_cell_file_matching_itself_does_not_pass(self):
        one = self.cell()
        rep = RC.report(one, one, [], pin={"accepted_sha256": "a" * 64, "source_fingerprint": "f"},
                        accepted_sha256="a" * 64, source_fingerprint="f")
        self.assertFalse(rep["passed"])
        self.assertEqual(rep["cells_expected"], 50380)
        self.assertTrue(any("expected 50380" in f for f in rep["exact_equivalence"]["failures"]))

    def test_g3_1_the_key_set_must_be_the_pinned_one(self):
        a, b = self.cell("A"), self.cell("B")
        pin = self.pin_for(a)
        rep = RC.report(b, b, [], pin=pin, accepted_sha256="a" * 64, source_fingerprint="f")
        self.assertIn("keys_sha256", " ".join(rep["exact_equivalence"]["failures"]))

    def test_g3_2_an_unpinned_or_different_source_does_not_pass(self):
        one = self.cell()
        pin = self.pin_for(one)
        self.assertTrue(RC.report(one, one, [], pin=pin, accepted_sha256="a" * 64, source_fingerprint="f")["passed"])
        for kw in ({"pin": None}, {"accepted_sha256": "b" * 64}, {"source_fingerprint": "unknown"}):
            args = {"pin": pin, "accepted_sha256": "a" * 64, "source_fingerprint": "f", **kw}
            self.assertFalse(RC.report(one, one, [], **args)["passed"], kw)

    def test_g3_2_the_fingerprint_follows_the_inputs(self):
        p, tax = market(T=120)
        ref = kernels.assumed_reference(p, members=tax, classification=tax)
        f0 = RC.input_fingerprint(p, ref)
        self.assertEqual(f0, RC.input_fingerprint(p, ref))
        p.raw["close"][50, 3] *= 1.0001
        self.assertNotEqual(f0, RC.input_fingerprint(p, ref))

    def test_g3_3_explanations_never_make_cells_equivalent(self):
        a, b = self.cell(r_score="0.5"), self.cell(r_score="0.7")
        reg = RC.compare(a, b)
        broad = [{"reason": "known difference"}, {"field": "r_score", "reason": "x", "classification": "rounding",
                                                    "reviewer": "R"}]
        reg2, refused = RC.explain(reg, broad)
        self.assertEqual((len(refused), sum(1 for e in reg2 if e["explained"])), (2, 0))
        exact = [{"session": "2026-01-05", "security_id": "A", "field": "r_score", "reason": "checked by hand",
                  "classification": "definition_difference", "reviewer": "Arhaan"}]
        reg3, refused = RC.explain(reg, exact)
        rep = RC.report(a, b, reg3, pin=self.pin_for(a), accepted_sha256="a" * 64, source_fingerprint="f",
                        refused=refused)
        self.assertTrue(rep["investigation"]["complete"])
        self.assertFalse(rep["exact_equivalence"]["passed"])
        self.assertFalse(rep["passed"])

    def test_g3_4_a_malformed_number_is_not_a_missing_one(self):
        for bad in ("abc", "inf", "-Infinity", "1.2.3"):
            reg = RC.compare(self.cell(r_score=""), self.cell(r_score=bad))
            self.assertEqual([e["kind"] for e in reg], ["malformed"], bad)
        for unknown in ("", "NaN", "NA", "null"):
            self.assertEqual(RC.compare(self.cell(r_score=""), self.cell(r_score=unknown)), [], unknown)

    def test_g3_4_a_field_missing_in_a_later_row_is_found(self):
        acc = {**self.cell("A"), **self.cell("B")}
        acc[("2026-01-05", "B")]["r_beta_peer"] = None          # only the second row lacks it
        ours = {**self.cell("A"), **self.cell("B")}
        reg = RC.compare(ours, acc)
        self.assertEqual([(e["security_id"], e["kind"]) for e in reg], [("B", "field_missing")])
        self.assertEqual(RC.uncompared(acc), {"r_beta_peer": 1})


class SourceDigest(unittest.TestCase):
    """The database-level source identity any independent implementation can recompute (proposed procedure)."""

    def db(self, rows, order=1):
        import datetime as dt
        import duckdb
        con = duckdb.connect()
        con.execute("CREATE SCHEMA clean")
        con.execute("CREATE TABLE clean.stock_eod_1d (trade_date DATE, symbol VARCHAR, close DOUBLE, volume BIGINT)")
        for r in rows[::order]:
            con.execute("INSERT INTO clean.stock_eod_1d VALUES (?, ?, ?, ?)", r)
        return con, dt.date

    def rows(self):
        import datetime as dt
        return [(dt.date(2024, 1, 2), "A", 100.1, 10), (dt.date(2024, 1, 3), "A", 101.0, None),
                (dt.date(2024, 1, 2), "B", 0.1 + 0.2, 5)]

    def test_same_rows_in_any_order_give_the_same_digest(self):
        import datetime as dt
        a, _ = self.db(self.rows())
        b, _ = self.db(self.rows(), order=-1)
        da = RC.source_digest(a, dt.date(2024, 1, 1), dt.date(2024, 1, 31))
        db = RC.source_digest(b, dt.date(2024, 1, 1), dt.date(2024, 1, 31))
        self.assertEqual(da["sha256"], db["sha256"])
        t = da["tables"][0]
        self.assertEqual((t["table"], t["rows"], t["columns"]), ("clean.stock_eod_1d", 3,
                                                                   ["close", "symbol", "trade_date", "volume"]))
        self.assertFalse(da["tables"][1]["present"])            # a table the database lacks is named, not skipped

    def test_the_smallest_float_change_changes_it(self):
        import datetime as dt
        rows = self.rows()
        a, _ = self.db(rows)
        rows[2] = (rows[2][0], "B", float(np.nextafter(0.1 + 0.2, 1)), 5)
        b, _ = self.db(rows)
        args = (dt.date(2024, 1, 1), dt.date(2024, 1, 31))
        self.assertNotEqual(RC.source_digest(a, *args)["sha256"], RC.source_digest(b, *args)["sha256"])

    def test_only_rows_inside_the_window_count(self):
        import datetime as dt
        a, _ = self.db(self.rows())
        d = RC.table_digest(a, "clean.stock_eod_1d", "trade_date", dt.date(2024, 1, 3), dt.date(2024, 1, 3))
        self.assertEqual(d["rows"], 1)

    def test_canonical_values(self):
        import datetime as dt
        self.assertEqual(RC.canonical_value(None), "\\N")
        self.assertEqual(RC.canonical_value(0.5), "0x1.0000000000000p-1")
        self.assertEqual(RC.canonical_value(float("nan")), "nan")
        self.assertEqual(RC.canonical_value(True), "true")
        self.assertEqual(RC.canonical_value(dt.date(2024, 1, 2)), "2024-01-02")

    def test_a_pinned_digest_must_match(self):
        ours = {("2024-01-02", "A"): {}}
        pin = {"accepted_sha256": "x", "source_fingerprint": "f", "cells": 1, "source_digest": "d1"}
        out = RC.exact_equivalence(ours, ours, [], pin=pin, accepted_sha256="x", source_fingerprint="f",
                                   source_digest_sha256="d2")
        self.assertTrue(any("source digest" in f for f in out["failures"]))


if __name__ == "__main__":
    unittest.main()
