"""Review 3: adversarial tests for operational integrity (slow: a few minutes).

Each test attacks one way the paper record could be corrupted: an evening that misses midnight, a crash between
two writes, data revised after an evening was decided, evenings that were never frozen, sparse gap history (in
test_rulebook_sizing) and a challenger history rewritten by later data. The market is the synthetic one the replay
and nightly tests use."""
import dataclasses
import datetime as dt
import json
import pickle
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from rulebook_fixtures import add_bar, add_sessions, duckdb, fresh_db  # noqa: E402

if duckdb is not None:
    from market_pulse.rulebook import api, events, hashing, kernels, nightly as NT, receipts, replay  # noqa: E402
    from market_pulse.rulebook import universe as U  # noqa: E402
    from market_pulse.rulebook.challengers import books  # noqa: E402
    from test_rulebook_replay import market  # noqa: E402
    from test_rulebook_nightly import CFG, evening_at, sources  # noqa: E402


def count(store, table, day=None):
    if day is None:
        return store.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
    return store.execute(f"SELECT count(*) FROM {table} WHERE session_date = ?", [day]).fetchone()[0]


class Night(unittest.TestCase):
    T_EXTRA = 6

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.p, self.tax = market(T=NT.WARMUP + self.T_EXTRA)
        self.store = fresh_db()
        add_sessions(self.store, self.p.sessions)
        self.src = sources(self.p, self.tax)
        self.W = NT.WARMUP

    def tearDown(self):
        self.tmp.cleanup()

    def night(self, k, src=None, **kw):
        d = self.p.sessions[k]
        kw.setdefault("now", evening_at(d))
        return NT.run(self.store, self.root, cfg=CFG, sources=src or self.src, session=d, **kw)

    def ledger(self, k):
        row = self.store.execute("SELECT state FROM rb.paper_ledger WHERE session_date = ?",
                                 [self.p.sessions[k]]).fetchone()
        return None if row is None else pickle.loads(bytes(row[0]))


@unittest.skipIf(duckdb is None, "duckdb is not installed")
class MidnightExpiry(Night):
    def test_a_late_sheet_never_becomes_orders(self):
        W = self.W
        self.assertEqual(self.night(W)["status"], "ok")
        late = self.night(W + 1, now=evening_at(self.p.sessions[W + 1], 0, 5, days=1))
        self.assertEqual(late["status"], "late")
        self.assertEqual((late["orders"], late["challengers"]), (0, None))
        self.assertEqual(count(self.store, "rb.freeze", self.p.sessions[W + 1]), 0)
        self.assertEqual(count(self.store, "rb.paper_ledger", self.p.sessions[W + 1]), 0)
        self.assertEqual(count(self.store, "rb.paper_challenger_ledger", self.p.sessions[W + 1]), 0)
        published = api.Store(self.root).evening(self.p.sessions[W + 1])["body"]
        self.assertIs(published["executable"], False)
        # the next night carries the book from W; the late evening's orders are discarded, so nothing fills at
        # W+2's open (W's orders filled at W+1's open)
        nxt = self.night(W + 2)
        self.assertEqual(nxt["status"], "ok", nxt.get("trace"))
        self.assertEqual(nxt["evenings_not_frozen"], [self.p.sessions[W + 1].isoformat()])
        eng = self.ledger(W + 2)["engine"]
        self.assertFalse([f for f in eng.fills if f.row == W + 2], "orders of a late sheet were executed")
        first = api.Store(self.root).evening(self.p.sessions[W])["body"]
        self.assertTrue(any(f.row == W + 1 for f in eng.fills) or not first["orders"])

    def test_a_rerun_before_midnight_after_a_late_run_still_freezes(self):
        """A late attempt keeps nothing, so an on-time rerun that same evening (a clock fixed) freezes normally."""
        W = self.W
        d = self.p.sessions[W]
        self.assertEqual(self.night(W, now=evening_at(d, 0, 1, days=1))["status"], "late")
        self.assertEqual(count(self.store, "rb.freeze"), 0)
        # the same session again on time (in practice impossible after midnight; it proves nothing was kept)
        ok = self.night(W, now=evening_at(d, 23, 0))
        self.assertEqual(ok["status"], "ok", ok.get("trace"))
        self.assertEqual(count(self.store, "rb.paper_ledger"), 1)


class StepClock:
    """A wall clock that stands at `first` until armed, then returns `after` in order (the last one repeats)."""

    def __init__(self, first, *after):
        self.first, self.after, self.armed = first, list(after), False

    def __call__(self):
        if not self.armed:
            return self.first
        return self.after.pop(0) if len(self.after) > 1 else self.after[0]


@unittest.skipIf(duckdb is None, "duckdb is not installed")
class DeadlineAtTheCommit(Night):
    """G1: the decision must be durable before 23:59 IST, not merely started before it."""

    def at(self, k, h, m, s, micro=0, days=0):
        d = self.p.sessions[k] + dt.timedelta(days=days)
        return dt.datetime.combine(d, dt.time(h, m, s, micro), tzinfo=hashing.IST)

    def armed_by_the_ledger(self, clock):
        real = NT.save_ledger

        def save(*a, **kw):
            out = real(*a, **kw)
            clock.armed = True                     # the writes inside the transaction took time
            return out
        return mock.patch.object(NT, "save_ledger", side_effect=save)

    def assert_nothing_kept(self, day):
        for table in ("rb.freeze", "rb.run", "rb.paper_ledger", "rb.paper_challenger_ledger", "rb.freeze_commit"):
            self.assertEqual(count(self.store, table, day), 0, table)

    def test_writes_that_run_past_the_deadline_roll_the_decision_back(self):
        W, d = self.W, self.p.sessions[self.W]
        clock = StepClock(self.at(W, 23, 58, 59, 900_000), self.at(W, 23, 59, 0, 200_000))
        with self.armed_by_the_ledger(clock):
            st = self.night(W, now=None, wall=clock)
        self.assertEqual(st["status"], "late", st.get("trace"))
        self.assertIn("could not be made durable", st["freeze"]["status"])
        self.assert_nothing_kept(d)
        self.assertIs(api.Store(self.root).evening(d)["body"]["executable"], False)

    def test_the_commit_margin_is_required_before_the_deadline(self):
        W, d = self.W, self.p.sessions[self.W]
        clock = StepClock(self.at(W, 23, 58, 59))           # 1 second left, the margin needs 2
        st = self.night(W, now=None, wall=clock)
        self.assertEqual(st["status"], "late", st.get("trace"))
        self.assert_nothing_kept(d)

    def test_a_commit_that_overruns_its_margin_is_withdrawn(self):
        W, d = self.W, self.p.sessions[self.W]
        clock = StepClock(self.at(W, 23, 58, 0), self.at(W, 23, 58, 30), self.at(W, 23, 59, 0, 500_000))
        with self.armed_by_the_ledger(clock):
            st = self.night(W, now=None, wall=clock)
        self.assertEqual(st["status"], "late", st.get("trace"))
        self.assertIn("withdrawn", st["freeze"]["status"])
        for table in ("rb.freeze", "rb.paper_ledger", "rb.paper_challenger_ledger", "rb.freeze_commit"):
            self.assertEqual(count(self.store, table, d), 0, table)
        runs = self.store.execute("SELECT DISTINCT status FROM rb.run WHERE session_date = ?", [d]).fetchall()
        self.assertEqual(runs, [("failed",)])
        self.assertEqual(count(self.store, "rb.freeze_withdrawn", d), 1)
        version = NT.order_sheet.engine_version()
        self.assertEqual(NT.frozen_sessions(self.store, version, d, d), set())

    def test_an_on_time_decision_records_when_it_became_durable(self):
        W, d = self.W, self.p.sessions[self.W]
        st = self.night(W)
        self.assertEqual(st["status"], "ok", st.get("trace"))
        decided, durable = self.store.execute("SELECT decided_at, durable_by FROM rb.freeze_commit").fetchone()
        self.assertLess(durable, hashing.deadline(d))
        self.assertGreaterEqual(durable - decided, dt.timedelta(seconds=NT.COMMIT_MARGIN_SECONDS))
        rec = api.Store(self.root).evening(d)["body"]["freeze"]
        self.assertIsNotNone(rec["durable_by"])
        self.assertIn("available_at", st)

    def test_a_freeze_without_its_commit_record_is_not_executable(self):
        d = self.p.sessions[self.W]
        NT.apply(self.store)
        NT.order_sheet.freeze(self.store, {"orders": []}, d, kind="nightly", at=evening_at(d))
        version = NT.order_sheet.engine_version()
        self.assertEqual(NT.frozen_sessions(self.store, version, d, d), set())


@unittest.skipIf(duckdb is None, "duckdb is not installed")
class FailClosedAuthorisation(Night):
    """B.2: a frozen decision is executable only once an observed, on-time confirmation bound to its run id and hash
    has been stored. Anything less (a crash before the confirmation, a late observation, a different hash) leaves it
    unauthorised everywhere: orders, publication, ledger and challenger recovery, and restatement checks."""

    def crash_before_confirmation(self, k, **kw):
        with mock.patch.object(NT, "_confirm", side_effect=RuntimeError("power cut after COMMIT")):
            return self.night(k, **kw)

    def assert_unauthorised(self, d):
        version = NT.order_sheet.engine_version()
        self.assertEqual(NT.frozen_sessions(self.store, version, d, d), set())
        rec = NT.freeze_record(self.store, d, "order_sheet", version)
        self.assertIsNotNone(rec)                                    # the decision is committed ...
        self.assertFalse(rec["authorised"])                          # ... but not authorised
        self.assertNotEqual(rec["status"], "frozen")
        with self.assertRaisesRegex(RuntimeError, "not authorised"):
            NT.republish(self.store, self.root, d)
        self.assertEqual(NT.frozen_decisions(self.store, version, d, d), {})

    def test_a_crash_between_commit_and_confirmation_leaves_the_decision_unauthorised(self):
        W, d = self.W, self.p.sessions[self.W]
        st = self.crash_before_confirmation(W)
        self.assertEqual(st["status"], "failed")
        self.assertEqual(count(self.store, "rb.freeze_commit", d), 1)  # durable_by was in time: not enough
        self.assert_unauthorised(d)
        self.assertIsNone(api.Store(self.root).evening(d))
        self.assertIsNone(NT.load_ledger(self.store, NT.current_era(self.store, NT.order_sheet.engine_version()),
                                         self.p.sessions[W + 1]))

    def test_after_the_deadline_nothing_can_authorise_it_and_the_next_night_skips_it(self):
        W, d = self.W, self.p.sessions[self.W]
        self.assertEqual(self.night(W)["status"], "ok")
        d1 = self.p.sessions[W + 1]
        self.assertEqual(self.crash_before_confirmation(W + 1)["status"], "failed")
        late = self.night(W + 1, now=evening_at(d1, 0, 10, days=1))          # recovery after midnight
        self.assertEqual(late["status"], "late", late.get("trace"))
        self.assertIn("never confirmed", late["freeze"]["status"])
        self.assert_unauthorised(d1)
        self.assertIs(api.Store(self.root).evening(d1)["body"]["executable"], False)
        era = NT.current_era(self.store, NT.order_sheet.engine_version())
        self.assertEqual(NT.load_ledger(self.store, era, self.p.sessions[W + 2])[0], d)   # not the unconfirmed one
        self.assertEqual(NT.load_challengers(self.store, era, self.p.sessions[W + 2])[0], d)
        nxt = self.night(W + 2)
        self.assertEqual(nxt["status"], "ok", nxt.get("trace"))
        self.assertEqual(nxt["evenings_not_frozen"], [d1.isoformat()])
        eng = self.ledger(W + 2)["engine"]
        self.assertFalse([f for f in eng.fills if f.row == W + 2], "orders of an unconfirmed sheet were executed")

    def test_a_rerun_before_the_deadline_authorises_it_by_reading_the_commit_back(self):
        W, d = self.W, self.p.sessions[self.W]
        self.assertEqual(self.crash_before_confirmation(W)["status"], "failed")
        again = self.night(W, now=evening_at(d, 22))
        self.assertEqual(again["status"], "ok", again.get("trace"))
        basis = self.store.execute("SELECT DISTINCT basis FROM rb.freeze_confirm WHERE session_date = ?",
                                   [d]).fetchall()
        self.assertEqual(basis, [("read_back_on_rerun",)])
        self.assertTrue(NT.freeze_record(self.store, d, "order_sheet", NT.order_sheet.engine_version())["authorised"])

    def test_a_confirmation_for_another_hash_or_after_the_deadline_does_not_authorise(self):
        W, d = self.W, self.p.sessions[self.W]
        self.assertEqual(self.night(W)["status"], "ok")
        version = NT.order_sheet.engine_version()
        self.assertEqual(NT.frozen_sessions(self.store, version, d, d), {d})
        run_id = self.store.execute("SELECT run_id FROM rb.freeze WHERE artifact = 'order_sheet'").fetchone()[0]
        self.store.execute("UPDATE rb.freeze_confirm SET sha256 = ? WHERE run_id = ?", ["0" * 64, run_id])
        self.assertEqual(NT.frozen_sessions(self.store, version, d, d), set())
        self.store.execute("UPDATE rb.freeze_confirm SET sha256 = (SELECT sha256 FROM rb.freeze WHERE run_id = ?), "
                           "confirmed_at = ? WHERE run_id = ?", [run_id, hashing.deadline(d), run_id])
        self.assertEqual(NT.frozen_sessions(self.store, version, d, d), set())
        self.assertNotEqual(NT.freeze_record(self.store, d, "order_sheet", version)["status"], "frozen")

    def test_the_published_record_carries_the_observed_confirmation(self):
        W, d = self.W, self.p.sessions[self.W]
        self.assertEqual(self.night(W)["status"], "ok")
        rec = api.Store(self.root).evening(d)["body"]["freeze"]
        self.assertTrue(rec["authorised"])
        self.assertEqual(rec["confirmation"], "commit_returned")
        self.assertLess(dt.datetime.fromisoformat(rec["confirmed_at"]), hashing.deadline(d))
        self.assertGreaterEqual(dt.datetime.fromisoformat(rec["confirmed_at"]),
                                dt.datetime.fromisoformat(rec["decided_at"]))


@unittest.skipIf(duckdb is None, "duckdb is not installed")
class CrashBetweenWrites(Night):
    def assert_nothing_kept(self, day):
        for table in ("rb.freeze", "rb.run", "rb.paper_ledger", "rb.paper_challenger_ledger"):
            self.assertEqual(count(self.store, table, day), 0, table)

    def test_crash_after_the_freeze_before_the_book_keeps_nothing(self):
        W, d = self.W, self.p.sessions[self.W]
        with mock.patch.object(NT, "save_ledger", side_effect=RuntimeError("power cut")):
            st = self.night(W)
        self.assertEqual(st["status"], "failed")
        self.assertIn("power cut", st["message"])
        self.assert_nothing_kept(d)
        again = self.night(W)
        self.assertEqual(again["status"], "ok", again.get("trace"))
        frozen = self.store.execute("SELECT run_id, sha256 FROM rb.freeze WHERE artifact='order_sheet'").fetchone()
        bound = self.store.execute("SELECT decision_run_id, order_sheet_sha256 FROM rb.paper_ledger").fetchone()
        self.assertEqual(frozen, bound)                    # one decision identity and hash across both records

    def test_crash_in_the_challenger_books_keeps_nothing(self):
        W, d = self.W, self.p.sessions[self.W]
        with mock.patch.object(NT, "save_challengers", side_effect=RuntimeError("disk full")):
            st = self.night(W)
        self.assertEqual(st["status"], "failed")
        self.assert_nothing_kept(d)

    def test_crash_after_the_commit_is_recovered_from_the_database(self):
        W, d = self.W, self.p.sessions[self.W]
        with mock.patch.object(NT, "republish", side_effect=RuntimeError("killed before the file")):
            st = self.night(W)
        self.assertEqual(st["status"], "failed")
        self.assertEqual(count(self.store, "rb.paper_ledger", d), 1)       # the decision was committed
        self.assertIsNone(api.Store(self.root).evening(d))
        NT.republish(self.store, self.root, d)
        rec = api.Store(self.root).evening(d)
        self.assertTrue(rec["verified"])
        frozen = json.loads(self.store.execute("SELECT payload_json FROM rb.freeze WHERE artifact='order_sheet'")
                            .fetchone()[0])
        self.assertEqual({k: v for k, v in rec["body"].items() if k != "freeze"}, frozen)
        self.assertEqual(rec["body"]["freeze"]["sha256"], hashing.sha256_hex(frozen))
        # a rerun of the night publishes the same file (no "different body" refusal)
        again = self.night(W, now=evening_at(d, 22))
        self.assertEqual(again["status"], "ok", again.get("trace"))
        self.assertNotIn("different body", again["published"])

    def test_a_ledger_not_bound_to_its_freeze_fails_the_night(self):
        W = self.W
        self.night(W)
        self.store.execute("UPDATE rb.paper_ledger SET order_sheet_sha256 = ?", ["f" * 64])
        st = self.night(W + 1)
        self.assertEqual(st["status"], "failed")
        self.assertIn("not bound", st["message"])

    def test_a_frozen_evening_without_its_book_fails_the_night(self):
        W = self.W
        for k in (W, W + 1):
            self.assertEqual(self.night(k)["status"], "ok")
        self.store.execute("DELETE FROM rb.paper_ledger WHERE session_date = ?", [self.p.sessions[W + 1]])
        st = self.night(W + 2)
        self.assertEqual(st["status"], "failed")
        self.assertIn("record is incomplete", st["message"])


@unittest.skipIf(duckdb is None, "duckdb is not installed")
class SkippedEvenings(Night):
    def test_skipped_evenings_are_not_reconstructed_as_orders(self):
        W = self.W
        self.assertEqual(self.night(W)["status"], "ok")
        st = self.night(W + 4)                              # W+1..W+3 never ran
        self.assertEqual(st["status"], "ok", st.get("trace"))
        self.assertEqual(st["evenings_not_frozen"], [self.p.sessions[k].isoformat() for k in (W + 1, W + 2, W + 3)])
        self.assertFalse(st["replay_differs_tonight"])     # the research walk drops the same evenings
        eng = self.ledger(W + 4)["engine"]
        self.assertFalse([f for f in eng.fills if f.row in (W + 2, W + 3, W + 4)])

    def test_walk_drops_only_unauthorised_evenings(self):
        inp = replay.prepare(self.p, kernels.assumed_reference(self.p, members=self.tax, classification=self.tax))
        start = replay.first_row(inp)
        full = replay.walk(inp, 1_000_000.0, start=start)
        k = next(f.row for f in full.fills if f.row > start + 1 and f.shares > 0) - 1   # an evening that traded
        rows = set(range(start, inp.panel.T)) - {k}
        cut = replay.walk(inp, 1_000_000.0, start=start, authorised=rows)
        self.assertEqual(cut.unauthorised, [k])
        self.assertFalse([f for f in cut.fills if f.row == k + 1])
        self.assertEqual([f for f in cut.fills if f.row <= k], [f for f in full.fills if f.row <= k])


@unittest.skipIf(duckdb is None, "duckdb is not installed")
class RevisedData(Night):
    def test_a_rerun_on_revised_data_keeps_the_committed_record(self):
        W, d = self.W, self.p.sessions[self.W]
        first = self.night(W)
        rev = self.p.raw["close"].copy()                  # a restatement of the last 40 closes, stock by stock
        rev[-40:] *= np.random.default_rng(7).uniform(0.85, 1.15, (40, self.p.N))
        ret = self.p.ret.copy()
        ret[-40:] += np.random.default_rng(8).normal(0, 0.02, (40, self.p.N))
        q = dataclasses.replace(self.p, raw={**self.p.raw, "close": rev}, ret=ret)
        rerun = self.night(W, src=sources(q, self.tax), now=evening_at(d, 22))
        self.assertEqual(rerun["status"], "ok", rerun.get("trace"))
        self.assertTrue(rerun["freeze"]["status"].startswith("frozen earlier"))
        self.assertEqual(rerun["freeze"]["sha256"], first["freeze"]["sha256"])
        rec = api.Store(self.root).evening(d)
        self.assertEqual(rec["body"]["freeze"]["sha256"], first["freeze"]["sha256"])   # the record, not the rerun
        self.assertEqual(count(self.store, "rb.paper_ledger"), 1)

    def test_a_revision_after_the_evening_is_not_seen_by_that_evening(self):
        store = fresh_db()
        days = [dt.date(2026, 3, d) for d in (2, 3, 4, 5, 6, 9, 10, 11, 12, 13)]
        add_sessions(store, days)
        add_bar(store, days[2], "AAA", 100.0, 99.0)
        events.apply(store)
        receipts.apply_revisions(store)
        d = days[2]
        events.import_sec_list(store, "Symbol,Series,Band\nAAA,EQ,20\n", "sec_a.csv", d)
        received = dt.datetime.combine(d, dt.time(20, 0), hashing.IST)
        store.execute("UPDATE rb.price_band SET received_at = ?", [received])
        events.import_sec_list(store, "Symbol,Series,Band\nAAA,EQ,5\n", "sec_b.csv", d)   # revised: 5% band
        revised = dt.datetime.combine(days[4], dt.time(9, 0), hashing.IST)
        store.execute("UPDATE rb.price_band SET received_at = ?", [revised])
        store.execute("UPDATE rb.revision SET replaced_at = ?", [revised])
        self.assertEqual(store.execute("SELECT band_pct FROM rb.price_band").fetchone()[0], 5.0)

        def band(by, strict=False):
            ev = {}
            got = events.restrictions(store, d, ["AAA"], days, unknown="allow", received_by=by, strict=strict,
                                      evidence=ev)["AAA"]
            return got, ev

        then, ev = band(hashing.deadline(d))
        self.assertFalse(any("5% price band" in r for r in then.reasons), then)      # the 20% band it saw
        self.assertEqual(list(ev["rb.price_band"].values()), [receipts.POINT_IN_TIME])
        now, _ = band(revised + dt.timedelta(hours=1))
        self.assertTrue(any("5% price band" in r for r in now.reasons), now)
        latest, ev = band(None)
        self.assertTrue(any("5% price band" in r for r in latest.reasons))
        self.assertEqual(list(ev["rb.price_band"].values()), ["latest"])
        # before anything arrived: reconstructed from the earliest version we hold, or unknown when strict
        early = dt.datetime.combine(d, dt.time(10, 0), hashing.IST)
        got, ev = band(early)
        self.assertEqual(list(ev["rb.price_band"].values()), [receipts.RECONSTRUCTED])
        self.assertFalse(any("5% price band" in r for r in got.reasons))
        got, _ = band(early, strict=True)
        self.assertTrue(any("price band unknown" in r for r in got.reasons), got)
        # restrict_from_db: each evening reads as received by its own deadline
        r = U.restrict_from_db(store, days, unknown="allow")
        self.assertFalse(any("5% price band" in x for x in r(d, ["AAA"])["AAA"].reasons))
        r(d, ["AAA", "BBB"])                       # a second call for the same evening records the same rows once
        tally = receipts.summarise(r.evidence, [d])
        self.assertEqual(tally["rows"]["rb.price_band"], {receipts.POINT_IN_TIME: 1})

    def test_the_evidence_report_counts_the_version_the_evening_used(self):
        """G2: the stored row is the revision that arrived after the evening; the evening used the earlier version,
        which had arrived in time. The report must say point in time, as the selection did, not 'arrived later'."""
        store = fresh_db()
        days = [dt.date(2026, 3, d) for d in (2, 3, 4, 5, 6, 9, 10, 11, 12, 13)]
        add_sessions(store, days)
        add_bar(store, days[2], "AAA", 100.0, 99.0)
        events.apply(store)
        receipts.apply_revisions(store)
        d = days[2]
        events.import_sec_list(store, "Symbol,Series,Band\nAAA,EQ,20\n", "sec_a.csv", d)
        store.execute("UPDATE rb.price_band SET received_at = ?", [dt.datetime.combine(d, dt.time(20), hashing.IST)])
        events.import_sec_list(store, "Symbol,Series,Band\nAAA,EQ,5\n", "sec_b.csv", d)
        later = dt.datetime.combine(days[4], dt.time(9), hashing.IST)
        store.execute("UPDATE rb.price_band SET received_at = ?", [later])
        store.execute("UPDATE rb.revision SET replaced_at = ?", [later])
        stored = store.execute("SELECT received_at FROM rb.price_band").fetchone()[0]
        self.assertGreater(stored, hashing.deadline(d))          # the stored table alone would say "arrived later"
        r = U.restrict_from_db(store, days, unknown="allow")
        r(d, ["AAA"])
        used = r.evidence[d]["rb.price_band"]
        self.assertEqual(used, {(str(d), "AAA", "EQ"): receipts.POINT_IN_TIME})
        self.assertEqual(receipts.summarise(r.evidence)["rows"]["rb.price_band"], {receipts.POINT_IN_TIME: 1})


@unittest.skipIf(duckdb is None, "duckdb is not installed")
class ChallengerHistory(Night):
    def report(self, k):
        return json.loads((self.root / "paper" / f"paper_{self.p.sessions[k].isoformat()}.json").read_text())

    def test_later_data_does_not_rewrite_the_forward_books(self):
        W = self.W
        for k in (W, W + 1):
            self.assertEqual(self.night(k)["status"], "ok")
        before = self.report(W + 1)
        # a later revision of every earlier price: a re-walk would give different books
        rev = self.p.raw["close"].copy()
        rev[: W + 2] *= np.linspace(0.9, 1.1, self.p.N)
        ret = self.p.ret.copy()
        ret[: W + 2] *= 1.25
        q = dataclasses.replace(self.p, raw={**self.p.raw, "close": rev}, ret=ret)
        st = self.night(W + 2, src=sources(q, self.tax))
        self.assertEqual(st["status"], "ok", st.get("trace"))
        after = self.report(W + 2)
        self.assertEqual(after["history"]["kind"], "forward")
        self.assertEqual(after["history"]["recalculated_sessions"], [])
        self.assertEqual(set(after["books"]), set(before["books"]))
        st_w1 = pickle.loads(bytes(self.store.execute(
            "SELECT state FROM rb.paper_challenger_ledger WHERE session_date = ?",
            [self.p.sessions[W + 1]]).fetchone()[0]))
        st_w2 = pickle.loads(bytes(self.store.execute(
            "SELECT state FROM rb.paper_challenger_ledger WHERE session_date = ?",
            [self.p.sessions[W + 2]]).fetchone()[0]))
        for name, book in st_w1["runner"]["books"].items():
            self.assertEqual(st_w2["runner"]["books"][name].equity[:2], book.equity[:2], name)

    def test_a_frozen_evening_without_books_moves_the_evidence_start(self):
        W = self.W
        self.assertEqual(self.night(W)["status"], "ok")
        broken = dataclasses.replace(self.src, extras=lambda inp: (_ for _ in ()).throw(OSError("no OI file")))
        st = self.night(W + 1, src=broken)                 # frozen, but no challenger books that night
        self.assertEqual((st["status"], st["challengers"]), ("ok", None))
        self.assertEqual(self.night(W + 2)["status"], "ok")
        rep = self.report(W + 2)
        self.assertEqual(rep["history"]["kind"], "partly recalculated")
        self.assertEqual(rep["history"]["recalculated_sessions"], [self.p.sessions[W + 1].isoformat()])
        self.assertEqual(rep["history"]["promotion_evidence_from"], self.p.sessions[W + 2].isoformat())


if __name__ == "__main__":
    unittest.main()
