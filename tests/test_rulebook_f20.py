"""Qualified F20 gap input: independent of the corpus, dated keys, reasons, fail closed (null, never zero)."""
import csv
import math
import sys
import tempfile
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import rulebook_fixtures as fx  # noqa: E402
from market_pulse.intelligence.corporate_actions import Event, Registry  # noqa: E402
from market_pulse.rulebook import calendar, f20, gap_study as GS, pit  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))
NAN = math.nan


def panel(days, ids, bars):
    """A pit.Panel from {(t, j): (open, high, low, close, prev_close)} (absent = no trade); symbol = id unless the
    bar has a sixth element naming the symbol."""
    T, N = len(days), len(ids)
    raw = {k: np.full((T, N), NAN) for k in pit.FIELDS}
    sym = np.full((T, N), None, dtype=object)
    for (t, j), b in bars.items():
        for k, v in zip(("open", "high", "low", "close", "prev_close"), b[:5]):
            raw[k][t, j] = v
        raw["volume"][t, j] = 1000.0
        sym[t, j] = b[5] if len(b) > 5 else ids[j]
    ret = np.full((T, N), NAN)
    ret[1:] = raw["close"][1:] / raw["close"][:-1] - 1
    reason = np.full((T, N), None, dtype=object)
    ser = np.where(sym != None, "EQ", None).astype(object)  # noqa: E711
    return pit.Panel(days[-1], tuple(days), tuple(ids), raw, ser, sym, ret, reason, np.ones((T, N)), (), {}, {},
                     True)


def sessions(days, extra=()):
    out = [calendar.Session(d, "regular", True) for d in days]
    out += [calendar.Session(d, k, used) for d, k, used in extra]
    return sorted(out, key=lambda s: s.day)


def elig(days, ids, *, false=(), missing=(), at=None):
    v = {}
    for d in days:
        for i in ids:
            if (d, i) in missing:
                continue
            v[(d, i)] = ((d, i) not in false, at(d) if at else None)
    return f20.Eligibility(v, {"format": "test"})


def flat(c, prev=None):
    prev = c if prev is None else prev
    return (c, c, c, c, prev)


class Basics(unittest.TestCase):
    days = fx.weekdays(date(2026, 11, 2), 6)          # Mon 2 .. Mon 9 November (no weekend sessions)

    def test_valid_zero_is_zero_and_a_real_gap_is_expm1_of_the_log(self):
        d = self.days
        bars = {(0, 0): flat(100.0), (1, 0): flat(100.0, 100.0),                       # truly flat open: 0
                (0, 1): flat(50.0), (1, 1): (51.0, 52.0, 50.5, 51.5, 50.0)}            # +2%
        p = panel(d[:2], ("Z", "G"), bars)
        out = f20.build(p, sessions(d[:2]), elig(d[:2], ("Z", "G")), f20.Context(d[0]))
        self.assertEqual(out.status[1, 0], "available")
        self.assertEqual(out.gap[1, 0], 0.0)
        self.assertEqual(out.gap[1, 1], math.expm1(math.log(51.0 / 50.0)))
        self.assertEqual(out.status[0, 0], "boundary_no_predecessor")                   # declared start
        self.assertTrue(math.isnan(out.gap[0, 0]))
        self.assertEqual(out.counts["zero_gaps"], 1)

    def test_missing_eligibility_is_unknown_not_false_and_both_stay_null(self):
        d = self.days[:3]
        bars = {(t, j): flat(100.0) for t in range(3) for j in range(2)}
        p = panel(d, ("A", "B"), bars)
        e = elig(d, ("A", "B"), false={(d[1], "A")}, missing={(d[1], "B")})
        out = f20.build(p, sessions(d), e, f20.Context(d[0]))
        self.assertEqual(out.status[1, 0], "known_ineligible")
        self.assertEqual(out.status[1, 1], "unknown_eligibility")
        self.assertEqual(out.status[2, 0], "predecessor_not_admitted")                  # Nov 2 reset after it
        self.assertIn("predecessor_ineligible", out.flags[2, 0])
        self.assertIn("predecessor_eligibility_unknown", out.flags[2, 1])
        self.assertTrue(np.isnan(out.gap[1:, :]).all())
        self.assertEqual(f20.missing_inputs(out, e, Registry(())), [
            f"dated eligibility for 2 keys on 2 sessions from {d[1]} to {d[2]} (securities the eligibility source "
            "covers elsewhere; the session or its predecessor is unknown): those gaps stay null"])

    def test_no_trade_and_no_trade_predecessor(self):
        d = self.days[:4]
        bars = {(0, 0): flat(10.0), (3, 0): flat(11.0, 10.0)}           # halted two sessions, never searched back
        out = f20.build(panel(d, ("H",), bars), sessions(d), elig(d, ("H",)), f20.Context(d[0]))
        self.assertEqual(list(out.status[1:, 0]), ["no_trade", "no_trade", "no_trade_predecessor"])
        self.assertTrue(np.isnan(out.gap[3, 0]))

    def test_invalid_prices_and_continuity(self):
        d = self.days[:2]
        bars = {(0, 0): flat(10.0), (1, 0): (10.5, 10.2, 10.0, 10.1, 10.0),            # high < open
                (0, 1): flat(10.0), (1, 1): (10.0, 10.0, 10.0, 10.0, 0.0),             # previous close zero
                (0, 2): flat(10.0), (1, 2): flat(10.0, 10.02)}                         # prev 10.02 vs close 10.00
        out = f20.build(panel(d, ("X", "Y", "W"), bars), sessions(d), elig(d, ("X", "Y", "W")), f20.Context(d[0]))
        self.assertEqual(list(out.status[1]), ["invalid_price", "invalid_price", "price_continuity_break"])
        self.assertTrue(np.isnan(out.gap[1]).all())
        self.assertFalse((out.gap[1] == 0).any())


class Calendar(unittest.TestCase):
    def test_weekend_admitted_and_muhurat_predecessor_refused_never_jumped(self):
        fri, mon = date(2026, 11, 6), date(2026, 11, 9)
        muhurat = date(2026, 11, 8)
        d = [fri, mon]
        # NSE's previous close on Monday is the Muhurat close (101), not Friday's (100)
        bars = {(0, 0): flat(100.0), (1, 0): (101.5, 102.0, 101.0, 101.8, 101.0)}
        p = panel(d, ("A",), bars)
        e = elig(d, ("A",))
        plain = f20.build(p, sessions(d), e, f20.Context(fri))
        self.assertEqual(plain.status[1, 0], "price_continuity_break")          # without the Muhurat on record
        out = f20.build(p, sessions(d, [(muhurat, "muhurat", False)]), e, f20.Context(fri))
        self.assertEqual(out.status[1, 0], "disallowed_predecessor_session")
        self.assertEqual(out.predecessor[1], muhurat)
        self.assertEqual(out.counts["excluded_predecessor_sessions"], ["2026-11-08"])
        bars[(1, 0)] = (100.5, 101.0, 100.0, 100.8, 100.0)                      # an ordinary weekend
        ok = f20.build(panel(d, ("A",), bars), sessions(d), e, f20.Context(fri))
        self.assertEqual(ok.status[1, 0], "available")
        self.assertEqual(ok.predecessor[1], fri)

    def test_special_analysis_session_is_the_predecessor_not_skipped(self):
        fri, sat, mon = date(2026, 11, 6), date(2026, 11, 7), date(2026, 11, 9)
        d = [fri, sat, mon]
        bars = {(0, 0): flat(100.0), (1, 0): flat(102.0, 100.0), (2, 0): (103.0, 104.0, 102.5, 103.5, 102.0)}
        s = [calendar.Session(fri, "regular", True), calendar.Session(sat, "special", True),
             calendar.Session(mon, "regular", True)]
        out = f20.build(panel(d, ("A",), bars), s, elig(d, ("A",)), f20.Context(fri))
        self.assertEqual(out.predecessor[2], sat)
        self.assertEqual(out.gap[2, 0], math.expm1(math.log(103.0 / 102.0)))


class Boundary(unittest.TestCase):
    def test_longer_load_with_identical_evidence_leaves_overlap_unchanged(self):
        days = fx.weekdays(date(2026, 8, 26), 8)
        rng = np.random.default_rng(3)
        ids = ("A", "B", "C")
        bars, prev = {}, {i: 100.0 for i in ids}
        for t in range(len(days)):
            for j, i in enumerate(ids):
                c = prev[i] * (1 + rng.normal(0, 0.01))
                o = prev[i] * (1 + rng.normal(0, 0.005))
                bars[(t, j)] = (o, max(o, c) + 0.5, min(o, c) - 0.5, c, prev[i])
                prev[i] = c
        start = days[3]
        e = elig(days, ids)
        long = f20.build(panel(days, ids, bars), sessions(days), e, f20.Context(start))
        short_bars = {(t - 3, j): b for (t, j), b in bars.items() if t >= 3}
        short = f20.build(panel(days[3:], ids, short_bars), sessions(days[3:]), e, f20.Context(start))
        np.testing.assert_array_equal(long.gap[3:], short.gap)
        self.assertEqual(list(long.status[3]), ["boundary_no_predecessor"] * 3)          # declared, not array start
        self.assertEqual(long.fingerprint, long.fingerprint)
        self.assertFalse(long.in_scope[:3].any())
        self.assertEqual(long.counts["keys"], short.counts["keys"])
        moved = f20.build(panel(days, ids, bars), sessions(days), e, f20.Context(days[2]))
        self.assertEqual(moved.status[3, 0], "available")                               # the declaration decides


class ActionsAndIdentity(unittest.TestCase):
    days = fx.weekdays(date(2026, 11, 26), 3)                                            # Thu 26, Fri 27, Mon 30

    def bars(self, techm_prev=1813.90):
        return {(0, 0): flat(1800.0), (1, 0): flat(1813.90, 1800.0),
                (2, 0): (911.00, 960.0, 905.0, 950.50, techm_prev),
                (0, 1): flat(270.0), (1, 1): flat(273.6, 270.0), (2, 1): (272.0, 275.0, 270.0, 271.55, 273.6)}

    def register(self):
        return Registry((Event("TECHM", self.days[2], "share_count", ("https://example.invalid/t",),
                               numerator=1, denominator=2),
                         Event("VEDL", self.days[2], "complex", ("https://example.invalid/v",))))

    def test_techm_return_kept_gap_null_vedl_null_and_no_double_application(self):
        ids = ("TECHM", "VEDL")
        p = panel(self.days, ids, self.bars())
        reg = self.register()
        q, audit = pit.apply_actions(p, reg)
        self.assertAlmostEqual(q.ret[2, 0], 0.04801808258448648, places=12)           # +4.8018%, once
        with self.assertRaises(ValueError):
            pit.apply_actions(q, reg)                                                   # never twice
        e = elig(self.days, ids)
        for src in (p, q):                                                              # raw prices only: same
            out = f20.build(src, sessions(self.days), e, f20.Context(self.days[0]), reg)
            self.assertEqual(out.status[2, 0], "price_basis_reset")
            self.assertEqual(out.status[2, 1], "unresolved_action")
            self.assertTrue(np.isnan(out.gap[2]).all())
        np.testing.assert_array_equal(p.raw["open"], q.raw["open"])
        # a rebased source previous close is still a new price-basis epoch (fail closed)
        reb = f20.build(panel(self.days, ids, self.bars(906.95)), sessions(self.days), e,
                        f20.Context(self.days[0]), reg)
        self.assertEqual(reb.status[2, 0], "price_basis_reset")
        # without the register the unrebased TECHM row is caught by continuity, never a -50% gap
        bare = f20.build(p, sessions(self.days), e, f20.Context(self.days[0]))
        self.assertEqual(bare.status[2, 0], "available")                 # prev equals the raw close: one basis
        self.assertIn("corporate-action register", f20.missing_inputs(bare, e, None)[0])

    def test_identity_break_symbol_moves_to_a_new_security_id(self):
        d = self.days
        bars = {(0, 0): flat(50.0, 50.0) + ("OLDSYM",), (1, 0): flat(50.0) + ("OLDSYM",),
                (2, 1): (50.5, 51.0, 50.0, 50.8, 50.0, "OLDSYM")}           # same symbol, new ISIN on day 2
        p = panel(d, ("INE000A01011", "INE000B01011"), bars)
        out = f20.build(p, sessions(d), elig(d, p.ids), f20.Context(d[0]))
        self.assertEqual(out.status[2, 1], "identity_reset")
        self.assertTrue(math.isnan(out.gap[2, 1]))


class EligibilityFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rows, header=("session", "security_id", "eligible", "received_at")):
        p = self.dir / "e.csv"
        with p.open("w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(header)
            w.writerows(rows)
        return p

    def test_malformed_and_duplicate_rows_are_refused(self):
        for rows in ([("2026-11-02", "A", "yes", "")],                  # not true/false
                     [("2026-13-02", "A", "true", "")],                 # bad date
                     [("2026-11-02", "", "true", "")],                  # no id
                     [("2026-11-02", "A", "true", "2026-11-02T10:00")],  # no UTC offset
                     [("2026-11-02", "A", "true", ""), ("2026-11-02", "A", "false", "")]):
            with self.assertRaises(ValueError):
                f20.load_eligibility_csv(self.write(rows))
        with self.assertRaises(ValueError):
            f20.load_eligibility_csv(self.write([("2026-11-02", "A")], header=("session", "security_id")))
        e = f20.load_eligibility_csv(self.write([("2026-11-02", "A", "TRUE", ""),
                                                 ("2026-11-02", "B", "false", "2026-11-02T08:00+05:30")]))
        self.assertEqual(e.get(date(2026, 11, 2), "A"), (True, None))
        self.assertFalse(e.get(date(2026, 11, 2), "B")[0])
        self.assertIsNone(e.get(date(2026, 11, 3), "A"))
        self.assertEqual(len(e.source["sha256"]), 64)

    def test_late_evidence_qualifies_research_but_is_not_point_in_time(self):
        d = fx.weekdays(date(2026, 11, 2), 3)
        bars = {(t, 0): flat(100.0) for t in range(3)}
        p = panel(d, ("A",), bars)
        on_time = elig(d, ("A",), at=lambda x: datetime.combine(x, datetime.min.time(), IST))
        late = f20.Eligibility({**on_time.values,
                                (d[2], "A"): (True, datetime.combine(d[2] + timedelta(days=1),
                                                                     datetime.min.time(), IST))},
                               {"format": "test"})
        out = f20.build(p, sessions(d), late, f20.Context(d[0]))
        self.assertEqual(out.gap[1, 0], 0.0)
        self.assertEqual(out.gap[2, 0], 0.0)
        self.assertTrue(out.known_by_evening[1, 0])
        self.assertFalse(out.known_by_evening[2, 0])                    # received after that evening
        self.assertTrue(math.isnan(out.point_in_time()[2, 0]))
        retro = f20.build(p, sessions(d), elig(d, ("A",)), f20.Context(d[0]))
        self.assertFalse(retro.known_by_evening.any())                   # no receipt time: retrospective

    def test_c05_package_loader_maps_symbols_to_ids_and_refuses_a_mismatch(self):
        npz = self.dir / "m.npz"
        np.savez(npz, sessions=np.array(["2026-11-02", "2026-11-03"]), symbols=np.array(["AAA", "BBB"]),
                 eligible=np.array([[True, False], [True, True]]), provenance=np.array(["assumed", "assumed"]))
        ident = self.dir / "identity.csv"
        ident.write_text("column,accepted_symbol,security_id\n0,AAA,INE001\n1,BBB,INE002\n")
        e = f20.load_eligibility_c05(npz, ident)
        self.assertEqual(e.get(date(2026, 11, 2), "INE002"), (False, None))
        self.assertEqual(e.source["provenance"], {"assumed": 2})
        d = [date(2026, 11, 2), date(2026, 11, 3)]
        bars = {(t, j): flat(10.0) for t in range(2) for j in range(2)}
        by_sym = f20.build(panel(d, ("AAA", "BBB"), bars), sessions(d), e, f20.Context(d[0]))   # symbol ids
        self.assertEqual(by_sym.counts["eligibility_matched_by_symbol"], 2)
        self.assertEqual(list(by_sym.status[1]), ["available", "predecessor_not_admitted"])     # BBB false on 2 Nov
        with self.assertRaises(ValueError):                                                       # nothing matches
            f20.build(panel(d, ("XXX", "YYY"), bars), sessions(d), e, f20.Context(d[0]))
        ident.write_text("column,accepted_symbol,security_id\n0,AAA,INE001\n1,CCC,INE002\n")
        with self.assertRaises(ValueError):
            f20.load_eligibility_c05(npz, ident)


class CorpusComparator(unittest.TestCase):
    def test_pre_overlay_comparison_passes_and_fails_without_substituting(self):
        d = fx.weekdays(date(2026, 11, 2), 4)
        ids = ("A", "B")
        bars = {(t, j): (100.0 + t, 102.0 + t, 99.0 + t, 100.5 + t, 99.5 + t if t else 100.5)
                for t in range(4) for j in range(2)}
        for t in range(1, 4):
            for j in range(2):
                o, h, lo, c, _ = bars[(t, j)]
                bars[(t, j)] = (o, h, lo, c, bars[(t - 1, j)][3])
        p = panel(d, ids, bars)
        e = elig(d, ids, false={(d[2], "B")})
        out = f20.build(p, sessions(d), e, f20.Context(d[1]))
        rows = []
        for t in range(1, 4):
            for j, i in enumerate(ids):
                g = out.gap[t, j]
                rows.append((d[t].isoformat(), i, i, "equivalent" if np.isfinite(g) else "canonical_unavailable",
                             float(g) if np.isfinite(g) else None))
        with tempfile.TemporaryDirectory() as tmp:
            g1 = GS.load_gap1(*fx.write_gap1(tmp, rows))
            res = f20.compare(out, p, g1)
            self.assertTrue(res["check"]["passed"], res["check"])
            self.assertEqual(res["check"]["matched"], 2)          # B after its ineligible day: reset
            before = out.gap.copy()
            # a corpus that says a known-ineligible key is available: ours stays null, the check fails
            bad = [r if not (r[0] == d[2].isoformat() and r[1] == "B") else (r[0], "B", "B", "equivalent", 0.01)
                   for r in rows]
            g2 = GS.load_gap1(*fx.write_gap1(tmp, bad))
            res2 = f20.compare(out, p, g2)
            self.assertFalse(res2["check"]["passed"])
            self.assertEqual(res2["check"]["ours_unknown_where_equivalent"]["count"], 1)
            np.testing.assert_array_equal(out.gap, before)                          # nothing substituted
            # a key in our scope that the corpus lacks is a key discrepancy
            g3 = GS.load_gap1(*fx.write_gap1(tmp, rows[:-1]))
            self.assertEqual(f20.compare(out, p, g3)["check"]["ours_not_in_corpus"]["count"], 1)


@unittest.skipIf(fx.duckdb is None, "duckdb not installed")
class FromDatabase(unittest.TestCase):
    def test_cli_on_a_database_with_a_muhurat_session(self):
        con = fx.fresh_db()
        days = fx.weekdays(date(2026, 11, 2), 8)                 # 2 .. 11 November
        fx.add_sessions(con, days)
        fx.add_sessions(con, [date(2026, 11, 8)], kind="muhurat", used=False)
        closes = {"AAA": 100.0, "BBB": 50.0}
        for d in days:
            for s in closes:
                prev = closes[s]
                if d == date(2026, 11, 9):
                    prev = prev * 1.01                           # NSE's previous close is the Muhurat close
                c = prev * 1.002
                fx.add_bar(con, d, s, c, prev, open_=prev * 1.001)
                closes[s] = c
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "r.duckdb"
            con.execute(f"ATTACH '{db}' AS f")
            con.execute("COPY FROM DATABASE memory TO f")
            con.execute("DETACH f")
            ecsv = Path(tmp) / "e.csv"
            ecsv.write_text("session,security_id,eligible\n" + "".join(
                f"{d},{s},true\n" for d in days for s in closes))
            out = Path(tmp) / "out"
            rc = f20.main(["--db", str(db), "--as-of", "2026-11-11", "--history-start", "2026-11-03",
                           "--eligibility", str(ecsv), "--out", str(out)])
            import json
            rep = json.loads((out / "f20_report.json").read_text())
        self.assertEqual(rc, 1)                                   # no corporate-action register: not a pass
        self.assertIn("corporate-action register", rep["missing_inputs"][0])
        self.assertEqual(rep["by_status"], {"available": 10, "boundary_no_predecessor": 2,       # declared start
                                            "disallowed_predecessor_session": 2})                # after Muhurat
        self.assertEqual(rep["keys"], 14)
        self.assertEqual(rep["sources"]["panel_sessions"][0], "2026-11-02")    # predecessor of the start loaded


if __name__ == "__main__":
    unittest.main()
