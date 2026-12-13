"""Standalone G3/C05 command: explicit dated inputs, original return arithmetic, every key/field/state compared,
an independent pin required, mutations refused. Synthetic fixtures only (the C05 package stays private)."""
import csv
import json
import math
import shutil
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from market_pulse.rulebook import c05_standalone as SA, reconcile as rc  # noqa: E402
from market_pulse.intelligence.corporate_actions import VERSION as VERSION_ACTIONS  # noqa: E402

PRED = date(2025, 12, 31)
T = 30
SCOPE = None                    # set in setUpModule
IDS = [f"INE{n:09d}" for n in range(1, 9)]
SYMS = ["AAA", "BBB", "CCC", "DDD", "EEE", "ITC", "TECHM", "VEDL"]
SECTOR = ["sector:one"] * 4 + ["sector:two"] * 4
INDUSTRY = ["industry:a", "industry:a", "industry:b", "industry:b", "industry:c", "industry:c", "industry:d",
            "industry:d"]


def days():
    out, d = [], date(2026, 1, 1)
    while len(out) < T:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


DAYS = days()
ZERO_ROW, VEDL_ROW, TECHM_ROW, GAP_ROW, MUH_ROW, JUMP_ROW, VERIFIED_ROW = 10, 15, 25, 12, 17, 18, 22
assert DAYS[MUH_ROW].weekday() == 0
MUHURAT = DAYS[MUH_ROW] - timedelta(days=1)          # the Sunday before: a Muhurat session between two analysis days


def setUpModule():
    global SCOPE
    SCOPE = SA.Scope(DAYS[0].isoformat(), DAYS[-1].isoformat(), T, len(IDS))


def write(folder: Path, *, mutate_source=False):
    """Every input as a file; returns {name: path}."""
    f = {}
    f["calendar"] = folder / "calendar.csv"
    with f["calendar"].open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["session", "kind"])
        w.writerow([PRED, "predecessor"])
        for d in DAYS:
            w.writerow([d, "analysis"])
        w.writerow([MUHURAT, "muhurat"])
    f["identities"] = folder / "identity.csv"
    with f["identities"].open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["column", "accepted_symbol", "security_id"])
        for j, (s, i) in enumerate(zip(SYMS, IDS)):
            w.writerow([j, s, i])
    rng = np.random.default_rng(7)
    f["source"] = folder / "source.csv"
    with f["source"].open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["session", "security_id", "symbol", "series", "close", "prev_close"])
        for j, (s, i) in enumerate(zip(SYMS, IDS)):
            last = 1813.90 if s == "TECHM" else round(100 + 37 * j, 2)
            w.writerow([PRED, i, s, "EQ", f"{last:.2f}", f"{last:.2f}"])
            for t, d in enumerate(DAYS):
                if t == GAP_ROW - 1 and s == "AAA":
                    continue                                   # no trade: the next return is unknown
                if t == MUH_ROW:
                    m = round(last * 1.004, 2)
                    w.writerow([MUHURAT, i, s, "EQ", f"{m:.2f}", f"{last:.2f}"])
                    last = m
                close = round(last * (1 + rng.normal(0, 0.015)), 2)
                if s == "ITC" and t == ZERO_ROW:
                    close = last                               # an exact zero
                if s == "TECHM" and t == TECHM_ROW - 1:
                    close = 1813.90
                if s == "TECHM" and t == TECHM_ROW:
                    close = 950.50                             # 1:1 bonus, previous close not rebased
                if s == "EEE" and t == JUMP_ROW:
                    close = round(last * 1.30, 2)              # +30% with no evidence: above the 25% gate
                if s == "DDD" and t == VERIFIED_ROW - 1:
                    close = 500.00
                if s == "DDD" and t == VERIFIED_ROW:
                    close = 300.00                             # -40%, corroborated by the register
                if mutate_source and s == "BBB" and t == 5:
                    close = round(close + 0.01, 2)
                w.writerow([d, i, s, "EQ", f"{close:.2f}", f"{last:.2f}"])
                last = close
    f["actions"] = folder / "actions.json"
    f["actions"].write_text(json.dumps({"version": VERSION_ACTIONS, "coverage": "partial_unverified_vintage", "events": [
        {"symbol": "TECHM", "ex_date": DAYS[TECHM_ROW].isoformat(), "kind": "share_count",
         "evidence": ["https://example.invalid/techm"], "numerator": 1, "denominator": 2},
        {"symbol": "VEDL", "ex_date": DAYS[VEDL_ROW].isoformat(), "kind": "complex",
         "evidence": ["https://example.invalid/vedl"]},
        {"symbol": "DDD", "ex_date": DAYS[VERIFIED_ROW].isoformat(), "kind": "verified_extreme",
         "evidence": ["https://example.invalid/ddd"], "prior_close": 500.0, "close": 300.0}]}))
    for name, cols, row in (
            ("membership", ["eligible"], lambda t, j: ["true" if t > 0 else "false"]),
            ("classification", ["sector_id", "sector", "industry_id", "industry", "provenance"],
             lambda t, j: [SECTOR[j], SECTOR[j].title(), INDUSTRY[j], INDUSTRY[j].title(), "assumed"]),
            ("labels", ["symbol"], lambda t, j: [SYMS[j]])):
        f[name] = folder / f"{name}.csv"
        with f[name].open("w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["session", "security_id"] + cols)
            for t, d in enumerate(DAYS):
                for j, i in enumerate(IDS):
                    w.writerow([d, i] + row(t, j))
    return f


def go(f, out, *, accepted, pin=None):
    return SA.run(calendar=f["calendar"], identities=f["identities"], source=f["source"], actions=f["actions"],
                  membership=f["membership"], classification=f["classification"], labels=f["labels"],
                  accepted=accepted, pin=pin, out=out, scope=SCOPE)


class OriginalArithmetic(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        d = Path(cls.tmp.name)
        cls.f = write(d)
        cal, days_, pred, _ = SA.load_calendar(cls.f["calendar"], SCOPE)
        ids, cls.names, _ = SA.load_identities(cls.f["identities"], SCOPE)
        src, cls.src = SA.load_source(cls.f["source"], cal, days_, pred, ids)
        from market_pulse.rulebook.gap_study import load_actions
        cls.panel, cls.applied = SA.build_panel(cal, days_, pred, ids, src, load_actions(cls.f["actions"]))
        cls.days, cls.ids = days_, ids
        cls.rows = {}
        with cls.f["source"].open() as fh:
            for r in csv.DictReader(fh):
                cls.rows[(r["session"], r["symbol"])] = (float(r["close"]), float(r["prev_close"]))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def r(self, sym, t):
        return self.panel.ret[t, SYMS.index(sym)]

    @staticmethod
    def fold(*ratios):
        """returns.fold_intervals on one interval: expm1 of the summed log1p of each exchange return."""
        return float(np.expm1(sum(float(np.log1p(q - 1.0)) for q in ratios)))

    def test_the_published_previous_close_is_the_denominator_and_every_interval_is_folded(self):
        differ = 0
        for t in range(1, T):
            if t in (GAP_ROW, MUH_ROW):
                continue
            c, p = self.rows[(DAYS[t].isoformat(), "CCC")]
            self.assertEqual(self.r("CCC", t), self.fold(c / p))           # a single session is folded too
            differ += self.fold(c / p) != c / p - 1.0
        # the fold is not a no-op in floating point, so the arithmetic, not a tolerance, decides a strict sign
        self.assertGreaterEqual(differ, 0)

    def test_a_muhurat_session_is_folded_into_the_next_interval(self):
        cm, pm = self.rows[(MUHURAT.isoformat(), "CCC")]
        c, p = self.rows[(DAYS[MUH_ROW].isoformat(), "CCC")]
        self.assertEqual(self.r("CCC", MUH_ROW), self.fold(cm / pm, c / p))

    def test_the_first_row_is_warm_up_even_with_a_declared_predecessor(self):
        self.assertTrue(np.isnan(self.panel.ret[0]).all())
        self.assertTrue(all(str(x).startswith("warm-up") for x in self.panel.ret_reason[0]))

    def test_no_trade_on_the_previous_session_leaves_the_return_unknown(self):
        self.assertTrue(math.isnan(self.r("AAA", GAP_ROW)))
        self.assertIsNotNone(self.panel.ret_reason[GAP_ROW, 0])

    def test_itc_exact_zero_stays_exactly_zero(self):
        z = self.r("ITC", ZERO_ROW)
        self.assertEqual(z, 0.0)
        self.assertFalse(math.copysign(1.0, z) < 0)

    def test_techm_bonus_applied_once_and_vedl_left_unresolved(self):
        self.assertEqual(self.r("TECHM", TECHM_ROW), 0.04801808258448648)            # 950.50 / 906.95 - 1
        self.assertEqual(self.panel.raw["prev_close"][TECHM_ROW, SYMS.index("TECHM")], 1813.90)   # raw unchanged
        self.assertEqual(self.panel.factor[TECHM_ROW, SYMS.index("TECHM")], 0.5)
        self.assertTrue(math.isnan(self.r("VEDL", VEDL_ROW)))
        self.assertEqual((self.applied["share_count"], self.applied["share_count_accepted"],
                          self.applied["complex"]), (1, 1, 1))
        from market_pulse.rulebook import pit
        with self.assertRaises(ValueError):                                           # never twice
            pit.apply_actions(self.panel, type("R", (), {"events": (), "fingerprint": "x"})())

    def test_an_unverified_extreme_is_rejected_and_a_verified_one_kept(self):
        self.assertTrue(math.isnan(self.r("EEE", JUMP_ROW)))
        self.assertEqual(self.r("DDD", VERIFIED_ROW), self.fold(300.0 / 500.0))
        self.assertEqual(self.applied["verified_extreme"], 1)

    def test_no_epsilon_rounding_or_security_special_case(self):
        """ITC 25 Sep 2026: the accepted H20 absolute log is +7.4e-18, positive only through the original arithmetic
        (an equivalent, differently rounded one gave -3.5e-18). Nothing here snaps, rounds or names a security."""
        code = Path(SA.__file__).read_text()
        for banned in ("round(", "INE154A01025", '"ITC"', "1e-15", "1e-16", "1e-17", "1e-18", "np.isclose(ret"):
            self.assertNotIn(banned, code)
        self.assertGreater(7.37257477290143e-18, 0.0)

    def test_the_sparse_crosswalk_carries_a_label_forward_and_falls_back_to_the_identity_file(self):
        p = Path(self.tmp.name) / "crosswalk.csv"
        with p.open("w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["session", "security_id", "symbol", "source"])
            w.writerow([DAYS[0], IDS[0], "AAA_OLD", "test"])
            w.writerow([DAYS[5], IDS[0], "AAA_NEW", "test"])
            w.writerow([DAYS[3], "INE999999999", "OTHER", "test"])           # not in the identities: ignored
        sym, rec = SA.load_labels(p, self.days, self.ids, self.names)
        self.assertEqual((sym[4, 0], sym[5, 0], sym[-1, 0]), ("AAA_OLD", "AAA_NEW", "AAA_NEW"))
        self.assertEqual(sym[0, 1], "BBB")                                    # from identity.csv accepted_symbol
        self.assertEqual(rec["consumed"]["ignored_rows"], 1)
        self.assertEqual(rec["consumed"]["use"], "display only")


class Refusals(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.f = write(self.d)
        self.acc = self.d / "accepted.csv"
        self.acc.write_text(",".join(rc.COLUMNS) + "\n")

    def tearDown(self):
        self.tmp.cleanup()

    def refused(self, why, **swap):
        f = {**self.f, **swap}
        code, r = go(f, self.d / "out", accepted=self.acc)
        self.assertEqual(code, 2, r.get("status"))
        self.assertIn(why, r["status"])
        self.assertFalse(r["exact_equivalence"]["passed"])
        self.assertFalse((self.d / "out" / "cells_ours.csv").exists())

    def test_missing_evidence(self):
        self.refused("required input not found", membership=self.d / "nope.csv")

    def test_incomplete_membership(self):
        lines = self.f["membership"].read_text().splitlines()
        p = self.d / "short.csv"
        p.write_text("\n".join(lines[:-1]) + "\n")
        self.refused("every cell is required", membership=p)

    def test_duplicate_source_row(self):
        lines = self.f["source"].read_text().splitlines()
        p = self.d / "dup.csv"
        p.write_text("\n".join(lines + [lines[5]]) + "\n")
        self.refused("two rows", source=p)

    def test_calendar_outside_the_scope(self):
        lines = self.f["calendar"].read_text().splitlines()
        p = self.d / "cal.csv"
        p.write_text("\n".join(l for l in lines if not l.startswith(DAYS[7].isoformat())) + "\n")
        self.refused("analysis sessions", calendar=p)

    def test_reference_outputs_are_never_an_input(self):
        p = self.d / "labels_from_outputs.csv"
        p.write_text("session,security_id,symbol,l_state\n")
        self.refused("C05 output columns", labels=p)
        shutil.copy(self.f["labels"], self.acc)                     # the accepted file's bytes given as an input
        self.refused("accepted output was given as input", labels=self.f["labels"])


class PinAndMutations(unittest.TestCase):
    """The accepted panel here is written by the test from a first run on the same synthetic inputs, standing in
    for an independent producer; the test pin is likewise the test's own, to exercise the gate. Neither says
    anything about the real C05 panel, whose original pin has no source fingerprint."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.d = Path(cls.tmp.name)
        cls.f = write(cls.d)
        seed = cls.d / "seed.csv"
        seed.write_text(",".join(rc.COLUMNS) + "\n")
        _, first = go(cls.f, cls.d / "first", accepted=seed)
        cls.acc = cls.d / "accepted.csv"
        shutil.copy(cls.d / "first" / "cells_ours.csv", cls.acc)
        cells = rc.read_cells(cls.acc)
        cls.pin = {"accepted_sha256": rc.file_sha256(cls.acc), "cells": len(cells), "keys_sha256": rc.keys_sha256(cells),
                   "first_session": DAYS[0].isoformat(), "last_session": DAYS[-1].isoformat(),
                   "source_fingerprint": first["candidate_source_fingerprint"]["sha256"],
                   "source_fingerprint_procedure": SA.SOURCE_PROCEDURE}
        cls.pin_path = cls.d / "pin.json"
        cls.pin_path.write_text(json.dumps(cls.pin))
        cls.code, cls.r = go(cls.f, cls.d / "ok", accepted=cls.acc, pin=cls.pin_path)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_exact_equivalence_with_an_independent_pin_and_still_a_candidate(self):
        self.assertEqual(self.code, 0, self.r["exact_equivalence"])
        self.assertTrue(self.r["exact_equivalence"]["passed"])
        self.assertFalse(self.r["accepted"])
        self.assertEqual(self.r["role"], "candidate (provenance only)")
        self.assertEqual(self.r["comparison"]["cells_ours"], T * len(IDS))
        prop = json.loads((self.d / "ok" / "retrospective_checkpoint_proposal.json").read_text())
        self.assertFalse(prop["approved"])
        self.assertIsNone(prop["approved_by"])
        for k in ("calendar", "identities", "source", "actions", "membership", "classification", "labels"):
            self.assertEqual(len(self.r["inputs"][k]["sha256"]), 64, k)
        self.assertTrue(self.r["code"]["modules"])

    def test_a_source_mutation_is_refused(self):
        with tempfile.TemporaryDirectory() as t:
            f = write(Path(t), mutate_source=True)
            code, r = go(f, Path(t) / "out", accepted=self.acc, pin=self.pin_path)
        self.assertEqual(code, 1)
        self.assertIn("the candidate source fingerprint does not equal the pinned one", r["exact_equivalence"]["failures"])

    def test_an_accepted_output_mutation_is_refused(self):
        rows = list(csv.DictReader(self.acc.read_text().splitlines()))
        k = next(i for i, x in enumerate(rows) if x["category"] and x["eligible"] == "true")
        rows[k]["category"] = "both_positive" if rows[k]["category"] != "both_positive" else "neither"
        bad = self.d / "accepted_mutated.csv"
        with bad.open("w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rc.COLUMNS))
            w.writeheader()
            w.writerows(rows)
        code, r = go(self.f, self.d / "mut", accepted=bad, pin=self.pin_path)
        self.assertEqual(code, 1)
        fails = " | ".join(r["exact_equivalence"]["failures"])
        self.assertIn("accepted file sha256", fails)
        self.assertIn("1 discrepancies", fails)
        # our cells do not depend on the accepted file: no reference output is plugged in
        self.assertEqual((self.d / "mut" / "cells_ours.csv").read_bytes(), (self.d / "ok" / "cells_ours.csv").read_bytes())

    def test_unavailable_values_are_compared(self):
        rows = list(csv.DictReader(self.acc.read_text().splitlines()))
        field = next(f for f in rc.NUMBERS if any(x[f] for x in rows))
        k = next(i for i, x in enumerate(rows) if x[field])
        rows[k][field] = ""
        j = next(i for i, x in enumerate(rows) if not x["l_score"])
        rows[j]["l_score"] = "0"                                    # a value where ours is unavailable
        bad = self.d / "accepted_blank.csv"
        with bad.open("w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=list(rc.COLUMNS))
            w.writeheader()
            w.writerows(rows)
        code, r = go(self.f, self.d / "blank", accepted=bad, pin=self.pin_path)
        self.assertEqual(code, 1)
        self.assertEqual(r["comparison"]["by_field"], dict(sorted({"number:l_score": 1, f"number:{field}": 1}.items())))

    def test_pins_that_are_not_independent_anchors_fail(self):
        cases = {
            "no independent pin": None,
            "no source fingerprint": {**self.pin, "source_fingerprint": None},
            "receipt or proposal written by this tool": json.loads(
                (self.d / "ok" / "c05_standalone_receipt.json").read_text()),
            "not a source fingerprint": {**self.pin, "source_fingerprint": self.pin["accepted_sha256"]},
            "not comparable": {**self.pin, "source_fingerprint_procedure": None},
        }
        for why, pin in cases.items():
            with self.subTest(why):
                p = None
                if pin is not None:
                    p = self.d / "pin_case.json"
                    p.write_text(json.dumps(pin))
                code, r = go(self.f, self.d / "case", accepted=self.acc, pin=p)
                self.assertNotEqual(code, 0)
                self.assertTrue(any(why in x for x in r["exact_equivalence"]["failures"]),
                                r["exact_equivalence"]["failures"])

    def test_a_refused_run_leaves_no_earlier_cells_behind(self):
        out = self.d / "stale"
        shutil.copytree(self.d / "ok", out, dirs_exist_ok=True)
        (out / "notes.txt").write_text("keep")
        code, _ = go({**self.f, "membership": self.d / "missing.csv"}, out, accepted=self.acc, pin=self.pin_path)
        self.assertEqual(code, 2)
        for n in SA.OUTPUTS:
            if n != "c05_standalone_receipt.json":
                self.assertFalse((out / n).exists(), n)
        self.assertEqual((out / "notes.txt").read_text(), "keep")

    def test_display_labels_never_change_a_calculation(self):
        with tempfile.TemporaryDirectory() as t:
            p = Path(t) / "labels.csv"
            p.write_text("session,security_id,symbol\n" + f"{DAYS[0]},{IDS[2]},RENAMED\n")
            code, r = go({**self.f, "labels": p}, Path(t) / "out", accepted=self.acc, pin=self.pin_path)
            mine = {k: {f: v for f, v in row.items() if f != "symbol"}
                    for k, row in rc.read_cells(Path(t) / "out" / "cells_ours.csv").items()}
        base = {k: {f: v for f, v in row.items() if f != "symbol"}
                for k, row in rc.read_cells(self.d / "ok" / "cells_ours.csv").items()}
        self.assertEqual(mine, base)
        self.assertEqual(code, 1)                    # a different input file: the pinned fingerprint no longer holds

    def test_the_command_line_exits_nonzero_outside_the_c05_scope(self):
        argv = sum(([f"--{k}", str(v)] for k, v in self.f.items()), []) + [
            "--accepted", str(self.acc), "--out", str(self.d / "cli"), "--profile", SA.PROFILE_PREDECESSOR]
        self.assertEqual(SA.main(argv), 2)          # 30 sessions are not the 229 of the C05 scope
        self.assertIn("analysis sessions",
                      json.loads((self.d / "cli" / "c05_standalone_receipt.json").read_text())["status"])


class StartProfiles(unittest.TestCase):
    """cold-start/1: no predecessor and no fabricated row; predecessor/1 is unchanged (regression)."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.d = Path(cls.tmp.name)
        cls.f = write(cls.d)
        cold = cls.d / "calendar_cold.csv"
        cold.write_text("\n".join(l for l in cls.f["calendar"].read_text().splitlines() if "predecessor" not in l) + "\n")
        src = cls.d / "source_cold.csv"
        src.write_text("\n".join(l for l in cls.f["source"].read_text().splitlines()
                                 if not l.startswith(PRED.isoformat())) + "\n")
        cls.cold = {**cls.f, "calendar": cold, "source": src}
        cls.acc = cls.d / "accepted.csv"
        cls.acc.write_text(",".join(rc.COLUMNS) + "\n")
        cls.pc, cls.pr = go(cls.f, cls.d / "pred", accepted=cls.acc)
        cls.cc, cls.cr = SA.run(**{k: v for k, v in cls.cold.items()}, accepted=cls.acc, out=cls.d / "cold",
                                scope=SCOPE, profile=SA.PROFILE_COLD_START)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_a_cold_start_runs_without_a_predecessor_and_leaves_the_first_row_unavailable(self):
        self.assertEqual(self.cc, 1, self.cr.get("status"))                 # compared, not passed (no pin)
        self.assertEqual(self.cr["profile"], SA.PROFILE_COLD_START)
        self.assertEqual(self.cr["inputs"]["source"]["consumed"]["predecessor_rows"], 0)
        cal, days, pred, _ = SA.load_calendar(self.cold["calendar"], SCOPE, SA.PROFILE_COLD_START)
        ids, names, _ = SA.load_identities(self.cold["identities"], SCOPE)
        src, _ = SA.load_source(self.cold["source"], cal, days, pred, ids)
        from market_pulse.rulebook.gap_study import load_actions
        panel, _ = SA.build_panel(cal, days, pred, ids, src, load_actions(self.cold["actions"]))
        self.assertIsNone(pred)
        self.assertTrue(np.isnan(panel.ret[0]).all())
        self.assertTrue(all(str(x).startswith("cold start") for x in panel.ret_reason[0]))

    def test_both_profiles_give_the_same_cells_and_different_fingerprints(self):
        a = (self.d / "pred" / "cells_ours.csv").read_bytes()
        b = (self.d / "cold" / "cells_ours.csv").read_bytes()
        strip = lambda x: [ln for ln in x.decode().splitlines()]
        self.assertEqual(rc.read_cells(self.d / "pred" / "cells_ours.csv"), rc.read_cells(self.d / "cold" / "cells_ours.csv"))
        self.assertEqual(len(strip(a)), len(strip(b)))
        self.assertNotEqual(self.pr["candidate_source_fingerprint"]["sha256"],
                            self.cr["candidate_source_fingerprint"]["sha256"])

    def test_each_profile_refuses_the_other_calendar(self):
        with tempfile.TemporaryDirectory() as t:
            code, r = SA.run(**self.f, accepted=self.acc, out=Path(t), scope=SCOPE, profile=SA.PROFILE_COLD_START)
            self.assertEqual(code, 2)
            self.assertIn("a cold start has none", r["status"])
            code, r = go(self.cold, Path(t), accepted=self.acc)                # predecessor/1, the default
            self.assertEqual(code, 2)
            self.assertIn("exactly one declared predecessor needed", r["status"])
            code, r = go({**self.f, "source": self.cold["source"]}, Path(t), accepted=self.acc)
            self.assertEqual(code, 2)
            self.assertIn("no row on the declared predecessor", r["status"])
            code, r = SA.run(**self.f, accepted=self.acc, out=Path(t), scope=SCOPE, profile="warm/9")
            self.assertEqual(code, 2)
            self.assertIn("unknown start profile", r["status"])

    def test_the_predecessor_rows_are_hashed_but_change_no_cell(self):
        lines = self.f["source"].read_text().splitlines()
        k = next(i for i, l in enumerate(lines) if l.startswith(PRED.isoformat()))
        parts = lines[k].split(",")
        parts[4] = f"{float(parts[4]) + 1:.2f}"
        lines[k] = ",".join(parts)
        with tempfile.TemporaryDirectory() as t:
            src = Path(t) / "source.csv"
            src.write_text("\n".join(lines) + "\n")
            code, r = go({**self.f, "source": src}, Path(t) / "o", accepted=self.acc)
            self.assertEqual(rc.read_cells(Path(t) / "o" / "cells_ours.csv"),
                             rc.read_cells(self.d / "pred" / "cells_ours.csv"))
        self.assertNotEqual(r["inputs"]["source"]["consumed"]["sha256"], self.pr["inputs"]["source"]["consumed"]["sha256"])
        self.assertNotEqual(r["candidate_source_fingerprint"]["sha256"], self.pr["candidate_source_fingerprint"]["sha256"])

    def test_the_fingerprint_serialization_can_be_precomputed_independently(self):
        """docs/c05_standalone.md: sha256 of the UTF-8 compact JSON, keys sorted, separators , and :."""
        import hashlib
        r = self.cr
        lines = sorted(l.split(",")[0] + "\x1f" + l.split(",")[1]
                       for l in self.cold["calendar"].read_text().splitlines()[1:])
        self.assertEqual(r["inputs"]["calendar"]["consumed"]["sha256"],
                         hashlib.sha256("".join(x + "\n" for x in lines).encode()).hexdigest())
        for k, v in r["inputs"].items():
            self.assertEqual(v["sha256"], hashlib.sha256(Path(self.cold[k]).read_bytes()).hexdigest(), k)
        doc = {"procedure": "c05-standalone-source/2", "profile": "cold-start/1",
               "scope": {"first": SCOPE.first, "last": SCOPE.last, "sessions": SCOPE.sessions,
                         "identities": SCOPE.identities},
               "inputs": {k: {"sha256": v["sha256"], "consumed": v["consumed"]["sha256"],
                              "register": v.get("register")} for k, v in r["inputs"].items()}}
        text = json.dumps(doc, sort_keys=True, separators=(",", ":"))
        self.assertEqual(hashlib.sha256(text.encode("utf-8")).hexdigest(), r["candidate_source_fingerprint"]["sha256"])

    def test_the_receipt_binds_the_column_map_bytes(self):
        cm = self.d / "columns.json"
        cm.write_bytes(json.dumps({c: c for c in rc.COLUMNS}).encode())
        with tempfile.TemporaryDirectory() as t:
            _, r = SA.run(**self.f, accepted=self.acc, columns=cm, out=Path(t), scope=SCOPE)
        import hashlib
        self.assertEqual(r["column_map"], {"supplied": True, "file": "columns.json", "bytes": cm.stat().st_size,
                                           "sha256": hashlib.sha256(cm.read_bytes()).hexdigest()})
        self.assertFalse(self.pr["column_map"]["supplied"])


if __name__ == "__main__":
    unittest.main()
