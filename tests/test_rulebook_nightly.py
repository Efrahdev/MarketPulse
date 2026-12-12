"""Step 29: the nightly run and the paper log, on a synthetic market (slow: about a minute).

The research database here is an in-memory DuckDB with the real schema; the panel comes from the same synthetic
market the replay tests use, cut at each night's session, so a later night's panel is the earlier night's plus
rows, exactly as pit.load would give it."""
import dataclasses
import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from rulebook_fixtures import add_sessions, duckdb, fresh_db  # noqa: E402

if duckdb is not None:
    from market_pulse.rulebook import api, hashing, kernels, nightly as NT, replay  # noqa: E402
    from market_pulse.rulebook.challengers import books  # noqa: E402
    from test_rulebook_replay import market  # noqa: E402


def sources(p, tax, fail=None):
    idx = {d: k for k, d in enumerate(p.sessions)}

    def panel(as_of, start):
        if fail:
            raise fail
        assert start == p.sessions[0]
        return replay.prefix_panel(p, idx[as_of])
    return NT.Sources(lambda a: list(p.sessions[:idx[a] + 1]), panel,
                      lambda pp: kernels.assumed_reference(pp, members=tax, classification=tax),
                      lambda pp: None, lambda inp: books.prepare_extras(inp))


def evening_at(d, hour=19, minute=0, days=0):
    return dt.datetime.combine(d + dt.timedelta(days=days), dt.time(hour, minute), tzinfo=hashing.IST)


CFG = {"refresh_research_db": False, "inbox": "no-inbox-here"}


@unittest.skipIf(duckdb is None, "duckdb is not installed")
class PaperLog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        W = NT.WARMUP
        cls.W = W
        cls.p, cls.tax = market(T=W + 14)
        cls.store = fresh_db()
        add_sessions(cls.store, cls.p.sessions)
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        src = sources(cls.p, cls.tax)
        cls.st = {}
        for k in (W, W + 1, W + 2, W + 10):
            d = cls.p.sessions[k]
            cls.st[k] = NT.run(cls.store, cls.root, cfg=CFG, now=evening_at(d), sources=src, session=d)
        cls.freezes_before_rerun = cls.count("order_sheet")
        cls.rerun = NT.run(cls.store, cls.root, cfg=CFG, now=evening_at(cls.p.sessions[W + 10], 21), sources=src,
                           session=cls.p.sessions[W + 10])
        # a data fix restates an earlier evening: tamper with what was frozen for W+1, then run W+11
        cls.tampered = cls.p.sessions[W + 1]
        text = cls.store.execute("SELECT payload_json FROM rb.freeze WHERE artifact='order_sheet' AND session_date=?",
                                 [cls.tampered]).fetchone()[0]
        body = json.loads(text)
        body["decision"]["equity"] += 1000.0
        cls.store.execute("UPDATE rb.freeze SET payload_json=? WHERE artifact='order_sheet' AND session_date=?",
                          [hashing.canonical_json(body), cls.tampered])
        d = cls.p.sessions[W + 11]
        cls.st[W + 11] = NT.run(cls.store, cls.root, cfg=CFG, now=evening_at(d), sources=src, session=d)
        d = cls.p.sessions[W + 12]                         # run after midnight: decided and shown, not frozen
        cls.late = NT.run(cls.store, cls.root, cfg=CFG, now=evening_at(d, 0, 30, days=1), sources=src, session=d)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @classmethod
    def count(cls, artifact):
        return cls.store.execute("SELECT count(*) FROM rb.freeze WHERE artifact=?", [artifact]).fetchone()[0]

    def test_first_night_starts_the_era(self):
        st = self.st[self.W]
        self.assertEqual(st["status"], "ok", st.get("trace"))
        era = self.store.execute("SELECT era, first_session, panel_start, capital FROM rb.paper_era").fetchall()
        self.assertEqual(era, [(1, self.p.sessions[self.W], self.p.sessions[0], NT.CAPITAL)])
        self.assertEqual(st["evenings"], 1)

    def test_every_night_is_frozen_published_and_verified(self):
        store = api.Store(self.root)
        for k in (self.W, self.W + 1, self.W + 2, self.W + 10, self.W + 11):
            self.assertEqual(self.st[k]["status"], "ok", self.st[k].get("trace"))
            self.assertEqual(self.st[k]["freeze"]["status"], "frozen")
            rec = store.evening(self.p.sessions[k])
            self.assertTrue(rec["verified"])
            body = rec["body"]
            for key in ("decision", "orders", "ranked", "watch", "book", "paper", "checklist", "freeze"):
                self.assertIn(key, body)
            # the frozen payload is the published body without its freeze record
            frozen = {k2: v for k2, v in body.items() if k2 != "freeze"}
            if k != self.W + 1:
                self.assertEqual(hashing.sha256_hex(frozen), body["freeze"]["sha256"])
        self.assertEqual(self.count("order_sheet"), 5)
        self.assertEqual(self.count("challengers"), 5)
        self.assertTrue((self.root / "paper" / f"paper_{self.p.sessions[self.W + 11].isoformat()}.json").exists())

    def test_rewalk_reproduces_every_frozen_evening(self):
        for k in (self.W, self.W + 1, self.W + 2, self.W + 10):
            self.assertEqual(self.st[k]["restated"], [])
        self.assertEqual(self.st[self.W + 10]["evenings"], 11)

    def test_book_carries_from_night_to_night(self):
        store = api.Store(self.root)
        a = store.evening(self.p.sessions[self.W + 1])["body"]
        b = store.evening(self.p.sessions[self.W + 2])["body"]
        held_a = {x["security_id"] for x in a["book"]["positions"]}
        buys_a = {o["security_id"] for o in a["orders"] if o["side"] == "buy"}
        held_b = {x["security_id"] for x in b["book"]["positions"]}
        # tonight's book can hold only what last night held or ordered for this morning's open
        self.assertTrue(held_b <= held_a | buys_a)
        self.assertTrue(held_a | held_b)
        # fix 7: the book's covariance volatility is logged beside R6's assumed figure; fix 1: buys carry a limit
        risk = b["risk"]
        self.assertIn("not the most a position can lose", risk["stressed_loss_note"])
        if risk["sigma_covariance"] is not None:
            self.assertGreater(risk["sigma_covariance"], 0)
        # review 2, P1.3: the stress-day beta is logged beside the H40 beta the cap uses
        beta = risk["beta"]
        self.assertIn("never a cap", beta["note"])
        self.assertLessEqual(beta["stocks_with_stress_beta"], beta["stocks"])
        if beta["book_h40"] is not None:
            self.assertGreaterEqual(beta["book_h40"], 0.8)
        for o in a["orders"] + b["orders"]:
            if o["side"] == "buy":
                self.assertGreaterEqual(o["limit"], 0)
                self.assertLessEqual(o["most_spent"], o["shares"] * o["limit"] * 1.0006)

    def test_rerun_the_same_night_changes_nothing(self):
        self.assertEqual(self.rerun["status"], "ok")
        self.assertEqual(self.rerun["freeze"]["status"], "frozen")
        self.assertEqual(self.rerun["freeze"]["sha256"], self.st[self.W + 10]["freeze"]["sha256"])
        self.assertEqual(self.freezes_before_rerun, 4)

    def test_a_changed_past_is_logged_as_a_restatement(self):
        st = self.st[self.W + 11]
        self.assertEqual(st["restated"], [self.tampered.isoformat()])
        rec = api.Store(self.root).evening(self.p.sessions[self.W + 11])
        self.assertEqual(rec["body"]["paper"]["restated"], [self.tampered.isoformat()])

    def test_late_run_is_shown_but_not_frozen(self):
        # review 3, point 1: a late evening is reported as late, never ok; it is shown, marked not executable,
        # creates no orders, and the paper book does not move
        self.assertEqual(self.late["status"], "late")
        self.assertEqual(self.late["orders"], 0)
        self.assertTrue(self.late["freeze"]["status"].startswith("not frozen"))
        rec = api.Store(self.root).evening(self.p.sessions[self.W + 12])
        self.assertTrue(rec["verified"])
        self.assertTrue(rec["body"]["freeze"]["status"].startswith("not frozen"))
        self.assertIs(rec["body"]["executable"], False)
        self.assertEqual(self.store.execute("SELECT count(*) FROM rb.paper_ledger WHERE session_date=?",
                                            [self.p.sessions[self.W + 12]]).fetchone()[0], 0)
        status = json.loads((self.root / NT.STATUS_FILE).read_text())
        self.assertEqual(status["last_ok"]["session"], self.p.sessions[self.W + 11].isoformat())
        n = self.store.execute("SELECT count(*) FROM rb.freeze WHERE session_date=?",
                               [self.p.sessions[self.W + 12]]).fetchone()[0]
        self.assertEqual(n, 0)

    def test_status_file_and_log(self):
        status = json.loads((self.root / NT.STATUS_FILE).read_text())
        self.assertEqual(status["last_attempt"]["session"], self.p.sessions[self.W + 12].isoformat())
        self.assertIn("kernels", status["last_attempt"]["stages"])
        rows = self.store.execute("SELECT count(*) FROM rb.nightly_log WHERE status='ok'").fetchone()[0]
        self.assertEqual(rows, 6)
        self.assertEqual(self.store.execute("SELECT count(*) FROM rb.nightly_log WHERE status='late'")
                         .fetchone()[0], 1)

    def test_labels_are_logged_and_unknown_is_null(self):
        body = api.Store(self.root).evening(self.p.sessions[self.W + 10])["body"]
        self.assertTrue(body["ranked"])
        row = body["ranked"][0]
        for key in ("h60", "sector", "quadrant", "breadth", "delivery_only", "oi_only", "cr", "ed20", "sm", "n20"):
            self.assertIn(key, row)
        self.assertIsNone(row["ed20"])                       # no free float: unknown, never zero
        self.assertEqual(body["paper"]["deferred"]["needs"], 60)
        for w in body["watch"]:
            self.assertIn(w["state"], ("L+R-", "L+R?"))


@unittest.skipIf(duckdb is None, "duckdb is not installed")
class Failures(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_failure_keeps_the_last_good_evening_and_marks_it_stale(self):
        p, tax = market(T=NT.WARMUP + 2)
        store = fresh_db()
        add_sessions(store, p.sessions)
        d0, d1 = p.sessions[NT.WARMUP], p.sessions[NT.WARMUP + 1]
        ok = NT.run(store, self.root, cfg=CFG, now=evening_at(d0), sources=sources(p, tax), session=d0)
        self.assertEqual(ok["status"], "ok", ok.get("trace"))
        bad = NT.run(store, self.root, cfg=CFG, now=evening_at(d1), sources=sources(p, tax, OSError("disk")),
                     session=d1)
        self.assertEqual(bad["status"], "failed")
        self.assertIn("disk", bad["message"])
        status = json.loads((self.root / NT.STATUS_FILE).read_text())
        self.assertEqual(status["last_ok"]["session"], d0.isoformat())
        self.assertTrue((self.root / "nightly_error.log").exists())
        code, body = api.handle("/api/signals/status", {}, api.Store(self.root), d1)
        got = json.loads(body)
        self.assertEqual(code, 200)
        self.assertTrue(got["stale"])
        self.assertEqual(got["latest"], d0.isoformat())
        self.assertEqual(got["nightly"]["status"], "failed")

    def test_not_enough_history_waits(self):
        p, tax = market(T=300)
        store = fresh_db()
        add_sessions(store, p.sessions)
        st = NT.run(store, self.root, cfg=CFG, now=evening_at(p.sessions[-1]), sources=sources(p, tax))
        self.assertEqual(st["status"], "waiting")
        self.assertIn(str(NT.WARMUP), st["message"])
        self.assertEqual(store.execute("SELECT count(*) FROM rb.paper_era").fetchone()[0], 0)

    def test_pipeline_without_a_research_database_waits(self):
        lines = []
        st = NT.from_pipeline(None, lines.append, project=self.root)
        self.assertEqual(st["status"], "waiting")
        self.assertTrue(any("backfill" in x for x in lines))
        self.assertTrue((self.root / "runtime/rulebook" / NT.STATUS_FILE).exists())

    def test_pipeline_calls_the_paper_log_after_its_own_steps(self):
        src = (ROOT / "src/market_pulse/nse/pipeline.py").read_text()
        self.assertLess(src.index("strategy.run(conn)"), src.index("rulebook_nightly.from_pipeline("))

    def test_review_needs_its_text(self):
        store = fresh_db()
        with self.assertRaises(ValueError):
            NT.record_review(store, dt.date(2026, 12, 11), "  ")
        NT.record_review(store, dt.date(2026, 12, 11), "Checked the halt: a data error on 9 Dec.")
        self.assertEqual(NT.reviews(store), [dt.date(2026, 12, 11)])


@unittest.skipIf(duckdb is None, "duckdb is not installed")
class CorporateActions(unittest.TestCase):
    """The configured corporate-action register reaches every evening (pit.apply_actions and the gap input), is
    recorded in the payload, and a configured file that cannot be loaded fails the night."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def night(self, p, tax, cfg, folder):
        store = fresh_db()
        add_sessions(store, p.sessions)
        d = p.sessions[NT.WARMUP]
        root = self.root / folder
        st = NT.run(store, root, cfg={**CFG, **cfg}, now=evening_at(d), sources=sources(p, tax), session=d)
        return st, (api.Store(root).evening(d) or {}).get("body")

    def test_register_is_applied_recorded_and_required(self):
        from market_pulse.intelligence.corporate_actions import VERSION, Event, Registry
        W = NT.WARMUP
        p, tax = market(T=W + 1, split=(0, W))          # the source rebased this split itself
        sym = str(p.symbol[W, 0])
        reg = Registry((Event(sym, p.sessions[W], "share_count", ("https://example.invalid/split",),
                              numerator=1, denominator=2),))
        path = self.root / "actions.json"
        path.write_text(json.dumps({"version": VERSION, "coverage": reg.coverage, "events": [
            {"symbol": sym, "ex_date": p.sessions[W].isoformat(), "kind": "share_count",
             "evidence": ["https://example.invalid/split"], "numerator": 1, "denominator": 2,
             "prior_close": None, "close": None}]}))
        plain, plain_body = self.night(p, tax, {}, "plain")
        self.assertEqual(plain["status"], "ok", plain.get("trace"))
        self.assertIsNone(plain["corporate_actions"])
        self.assertTrue(plain_body["corporate_actions"].startswith("none"))
        st, body = self.night(p, tax, {"actions": str(path)}, "with")
        self.assertEqual(st["status"], "ok", st.get("trace"))
        self.assertEqual(st["corporate_actions"], reg.fingerprint)
        self.assertEqual(body["corporate_actions"]["register"], reg.fingerprint)
        self.assertEqual((body["corporate_actions"]["source_adjusted"], body["corporate_actions"]["applied"]), (1, 0))
        # a split the source already rebased: the factor is not applied a second time, so the decisions match
        self.assertEqual(body["orders"], plain_body["orders"])
        self.assertEqual(body["decision"], plain_body["decision"])
        # an unrebased reset on another stock gets the register's factor
        other = str(p.symbol[W, 1])
        two = self.root / "two.json"
        two.write_text(json.dumps({"version": VERSION, "coverage": reg.coverage, "events": [
            {"symbol": s, "ex_date": p.sessions[W].isoformat(), "kind": "share_count",
             "evidence": ["https://example.invalid/split"], "numerator": 1, "denominator": 2,
             "prior_close": None, "close": None} for s in (sym, other)]}))
        st2, body2 = self.night(p, tax, {"actions": str(two)}, "two")
        self.assertEqual(st2["status"], "ok", st2.get("trace"))
        self.assertEqual((body2["corporate_actions"]["source_adjusted"], body2["corporate_actions"]["applied"]),
                         (1, 1))
        bad, _ = self.night(p, tax, {"actions": str(self.root / "missing.json")}, "missing")
        self.assertEqual(bad["status"], "failed")
        self.assertIn("corporate-action register", bad["message"])


@unittest.skipIf(duckdb is None, "duckdb is not installed")
class Ledger(unittest.TestCase):
    """Review P0.2 and P0.3: tonight's book is carried forward from the stored book, never rebuilt from the replay;
    the freeze deadline is read when the freeze happens."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.p, self.tax = market(T=NT.WARMUP + 6)
        self.store = fresh_db()
        add_sessions(self.store, self.p.sessions)
        self.src = sources(self.p, self.tax)

    def tearDown(self):
        self.tmp.cleanup()

    def night(self, k, **kw):
        d = self.p.sessions[k]
        kw.setdefault("now", evening_at(d))
        return NT.run(self.store, self.root, cfg=CFG, sources=self.src, session=d, **kw)

    def test_unchanged_data_gives_the_replay_book_and_later_nights_use_the_ledger(self):
        W = NT.WARMUP
        first, second, fourth = self.night(W), self.night(W + 1), self.night(W + 3)
        for st in (first, second, fourth):
            self.assertEqual(st["status"], "ok", st.get("trace"))
            self.assertFalse(st["replay_differs_tonight"])
        self.assertEqual(first["book_source"], "replay")       # the era's first evening
        self.assertEqual((second["book_source"], fourth["book_source"]), ("ledger", "ledger"))
        rows = self.store.execute("SELECT session_date, source FROM rb.paper_ledger ORDER BY 1").fetchall()
        self.assertEqual([r[0] for r in rows], [self.p.sessions[k] for k in (W, W + 1, W + 3)])

    def test_tonight_trades_from_the_stored_book_not_the_replay(self):
        import pickle
        W = NT.WARMUP
        self.assertEqual(self.night(W)["status"], "ok")
        blob = bytes(self.store.execute("SELECT state FROM rb.paper_ledger").fetchone()[0])
        state = pickle.loads(blob)
        state["engine"].bank += 50_000.0                   # the stored book differs from what a replay would build
        new = pickle.dumps(state, protocol=4)
        import hashlib
        self.store.execute("UPDATE rb.paper_ledger SET state=?, sha256=?", [new, hashlib.sha256(new).hexdigest()])
        st = self.night(W + 1)
        self.assertEqual(st["status"], "ok", st.get("trace"))
        self.assertTrue(st["replay_differs_tonight"])
        body = api.Store(self.root).evening(self.p.sessions[W + 1])["body"]
        self.assertGreater(body["book"]["cash"], 50_000.0)
        self.assertEqual(body["paper"]["book_source"], "ledger")

    def test_a_damaged_ledger_fails_the_night_instead_of_rebuilding(self):
        W = NT.WARMUP
        self.night(W)
        self.store.execute("UPDATE rb.paper_ledger SET sha256=?", ["0" * 64])
        st = self.night(W + 1)
        self.assertEqual(st["status"], "failed")
        self.assertIn("does not match its hash", st["message"])

    def test_deadline_is_read_at_the_freeze(self):
        d = self.p.sessions[NT.WARMUP]
        times = iter([evening_at(d, 23, 58)] + [evening_at(d, 0, 1, days=1)] * 10)
        st = self.night(NT.WARMUP, now=None, wall=lambda: next(times))
        self.assertEqual(st["status"], "late", st.get("trace"))
        self.assertTrue(st["freeze"]["status"].startswith("not frozen"))
        for table in ("rb.freeze", "rb.paper_ledger", "rb.paper_challenger_ledger"):
            self.assertEqual(self.store.execute(f"SELECT count(*) FROM {table}").fetchone()[0], 0, table)


@unittest.skipIf(duckdb is None, "duckdb is not installed")
class Columns(unittest.TestCase):
    def test_untracked_columns_change_nothing(self):
        """Dropping columns tracked on no row leaves every evening identical (they only cost time)."""
        p, tax = market(T=300)
        rng = np.random.default_rng(1)
        K, T = 6, p.T
        cx = 100 * np.exp(np.cumsum(rng.normal(0, 0.02, (T, K)), axis=0))
        raw = {}
        for f, v in p.raw.items():
            x = cx.copy() if f in ("close", "open", "high", "low", "vwap") else (
                np.vstack([cx[:1], cx[:-1]]) if f == "prev_close" else np.full((T, K), 1e6))
            raw[f] = np.concatenate([v, x], axis=1)
        ids = p.ids + tuple(f"U{k}" for k in range(K))
        r = np.vstack([np.full((1, K), np.nan), cx[1:] / cx[:-1] - 1])
        q = dataclasses.replace(
            p, ids=ids, raw=raw, ret=np.concatenate([p.ret, r], axis=1),
            ret_reason=np.concatenate([p.ret_reason, np.where(np.isnan(r), "x", None).astype(object)], axis=1),
            symbol=np.concatenate([p.symbol, np.array([list(ids[p.N:])] * T, dtype=object)], axis=1),
            series=np.concatenate([p.series, np.full((T, K), "EQ", dtype=object)], axis=1),
            factor=np.concatenate([p.factor, np.ones((T, K))], axis=1))
        ref = kernels.assumed_reference(q, members=tax, classification=tax)
        q2, ref2 = NT.tracked_columns(q, ref)
        self.assertEqual(q2.ids, p.ids)
        a = replay.prepare(q, ref)
        b = replay.prepare(q2, ref2)
        for t in (260, 299):
            sa, sb = replay.snapshot(a, t), replay.snapshot(b, t)
            self.assertEqual([(c.security_id, c.lane, round(c.h40_score, 12)) for c in sa.ranked],
                             [(c.security_id, c.lane, round(c.h40_score, 12)) for c in sb.ranked])
            self.assertEqual(sa.buyable, sb.buyable)
        np.testing.assert_allclose(replay.walk(a).equity, replay.walk(b).equity)


if __name__ == "__main__":
    unittest.main()
