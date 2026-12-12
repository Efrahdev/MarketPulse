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
        self.assertEqual(self.late["status"], "ok")
        self.assertTrue(self.late["freeze"]["status"].startswith("not frozen"))
        rec = api.Store(self.root).evening(self.p.sessions[self.W + 12])
        self.assertTrue(rec["verified"])
        self.assertTrue(rec["body"]["freeze"]["status"].startswith("not frozen"))
        n = self.store.execute("SELECT count(*) FROM rb.freeze WHERE session_date=?",
                               [self.p.sessions[self.W + 12]]).fetchone()[0]
        self.assertEqual(n, 0)

    def test_status_file_and_log(self):
        status = json.loads((self.root / NT.STATUS_FILE).read_text())
        self.assertEqual(status["last_attempt"]["session"], self.p.sessions[self.W + 12].isoformat())
        self.assertIn("kernels", status["last_attempt"]["stages"])
        rows = self.store.execute("SELECT count(*) FROM rb.nightly_log WHERE status='ok'").fetchone()[0]
        self.assertEqual(rows, 7)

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
