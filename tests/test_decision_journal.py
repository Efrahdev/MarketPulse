"""Plan B1: the decision journal. Every candidate at every decision, insert-only, and each decision's selected,
rejected, vetoed, pending, filled and unfilled counts reconcile exactly with the reply the screen was served."""
from datetime import date, datetime, timedelta, timezone
import json
import sys
import unittest
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from market_pulse import journal  # noqa: E402

IST = timezone(timedelta(hours=5, minutes=30))
T0 = datetime(2026, 12, 15, 21, 0, tzinfo=IST)


def cand(symbol, stage, detail="selection", **kw):
    return {"symbol": symbol, "side": "long", "detail": detail, "stage": stage, "state": None, "reasons": [],
            "features": {"momentum": 70.0}, "coverage": 90.0, **kw}


def screen(selected=0, rejected=0, vetoed=0, pending=0):
    return {"selected": selected, "rejected": rejected, "vetoed": vetoed, "pending": pending,
            "filled": None, "unfilled": None}


class Record(unittest.TestCase):
    def setUp(self):
        self.db = duckdb.connect(":memory:")

    def write(self, rows, counts, at=T0, **kw):
        return journal.record(self.db, product="rotation", session=date(2026, 12, 15), decided_at=at,
                              candidates=rows, screen_counts=counts, **kw)

    def test_a_decision_that_does_not_reconcile_is_refused(self):
        rows = [cand("A", "selected"), cand("B", "rejected")]
        with self.assertRaisesRegex(ValueError, "does not reconcile"):
            self.write(rows, screen(selected=2))
        journal.ensure(self.db)
        self.assertEqual(self.db.execute("SELECT count(*) FROM journal.decision").fetchone()[0], 0)

    def test_insert_only_and_written_once(self):
        rows = [cand("A", "selected"), cand("B", "vetoed"), cand("C", "observed"), cand("A", "pending", "live")]
        first = self.write(rows, screen(selected=1, vetoed=1, pending=1), decision_key=["k", 1])
        again = self.write(rows, screen(selected=1, vetoed=1, pending=1), at=T0 + timedelta(minutes=5),
                           decision_key=["k", 1])
        self.assertEqual(first, again)
        self.assertEqual(self.db.execute("SELECT count(*) FROM journal.decision").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM journal.candidate").fetchone()[0], 4)
        got = journal.candidates(self.db, first)
        self.assertEqual({(c["symbol"], c["detail"], c["stage"]) for c in got},
                         {("A", "selection", "selected"), ("B", "selection", "vetoed"), ("C", "selection", "observed"),
                          ("A", "live", "pending")})
        self.assertTrue(all(c["instrument"] == "NSE cash" for c in got))
        counts = json.loads(self.db.execute("SELECT counts FROM journal.decision").fetchone()[0])
        self.assertEqual(counts, screen(selected=1, vetoed=1, pending=1))

    def test_an_unchanged_reading_points_at_the_rows_it_repeats(self):
        rows = [cand("A", "selected"), cand("B", "rejected")]
        first = self.write(rows, screen(1, 1))
        second = self.write(rows, screen(1, 1), at=T0 + timedelta(minutes=15))
        third = self.write([cand("A", "selected")], screen(1), at=T0 + timedelta(minutes=30))
        fourth = self.write(rows, screen(1, 1), at=T0 + timedelta(minutes=45))
        self.assertEqual(len({first, second, third, fourth}), 4)
        src = dict(self.db.execute("SELECT decision_id, candidates_from FROM journal.decision").fetchall())
        self.assertEqual((src[first], src[second], src[third], src[fourth]), (first, first, third, fourth))
        self.assertEqual(journal.candidates(self.db, second), journal.candidates(self.db, first))
        self.assertEqual(self.db.execute("SELECT count(*) FROM journal.candidate").fetchone()[0], 2 + 1 + 2)

    def test_outcomes_are_added_never_changed(self):
        d = self.write([cand("A", "selected")], screen(1))
        self.assertTrue(journal.record_outcome(self.db, d, "A", "long", "selection", "fill", T0, 101.5, {"rule": "x"}))
        self.assertFalse(journal.record_outcome(self.db, d, "A", "long", "selection", "fill", T0, 999.0))
        self.assertEqual(self.db.execute("SELECT value FROM journal.outcome").fetchall(), [(101.5,)])
        with self.assertRaises(KeyError):
            journal.record_outcome(self.db, "rotation:nope", "A", "long", "selection", "fill", T0)

    def test_unknown_stage_and_product_refused(self):
        with self.assertRaises(ValueError):
            self.write([cand("A", "maybe")], screen())
        with self.assertRaises(ValueError):
            journal.record(self.db, product="other", session=date(2026, 12, 15), decided_at=T0, candidates=[],
                           screen_counts=screen())

    def test_nan_and_numpy_values_are_stored_as_json(self):
        import numpy as np
        d = self.write([cand("A", "selected", features={"x": np.float64("nan"), "n": np.int64(3)})], screen(1))
        self.assertEqual(journal.candidates(self.db, d)[0]["features"], {"x": None, "n": 3})


class Strategy(unittest.TestCase):
    """The nightly run (every F&O stock banned, see strategy_run.py) journals what strategy_latest.json shows."""

    @classmethod
    def setUpClass(cls):
        from strategy_run import banned_run
        cls.db, cls.rc, cls.snap, cls.folder = banned_run()
        cls.row = cls.db.execute("SELECT * FROM journal.decision WHERE product = 'strategy'").fetchall()
        cls.cols = [d[0] for d in cls.db.description]

    def decision(self):
        self.assertEqual(len(self.row), 1)
        return dict(zip(self.cols, self.row[0]))

    def test_counts_reconcile_with_the_served_file(self):
        d = self.decision()
        served = json.loads((self.folder / "strategy_latest.json").read_text(encoding="utf-8"))
        self.assertEqual(json.loads(d["counts"]), journal.strategy_screen_counts(served))
        self.assertEqual(d["screen_sha256"], journal.sha256(served))
        rows = journal.candidates(self.db, d["decision_id"])
        self.assertEqual(served["executions"], [])                  # the first run: no evening plans before it
        self.assertEqual(journal.counts_of(rows, served["executions"]), journal.strategy_screen_counts(served))
        n = self.db.execute("SELECT count(*) FROM strategy.candidate").fetchone()[0]
        self.assertEqual(len(rows), n)
        self.assertEqual(len(served["act"]) + len(served["watch"]) + len(served["rejected"]), n)   # one list each

    def test_provenance(self):
        from market_pulse.nse.common import cfg
        d = self.decision()
        as_of = date.fromisoformat(self.snap["as_of"][:10])
        self.assertEqual(d["session"], as_of)
        from market_pulse import market_calendar as M
        close = max(M.closing_time(as_of), M.closing_time(as_of, futures=True))     # the later of cash and futures
        self.assertEqual(d["data_cutoff"].astimezone(IST).replace(tzinfo=None), datetime.combine(as_of, close))
        self.assertTrue(d["feed_revision"].startswith("inputs sha256:"))
        self.assertIn(cfg()["version"], d["calc_version"])
        self.assertEqual(len(d["settings_hash"]), 16)
        self.assertEqual(json.loads(d["detail"])["run_id"], self.snap["run_id"])
        rows = journal.candidates(self.db, d["decision_id"])
        self.assertTrue(all(c["instrument"] == "NSE cash" for c in rows))
        self.assertTrue(all(any("F&O ban" in r for r in c["reasons"]) for c in rows))   # the futures flag text
        self.assertTrue(all("conviction" in c["features"] for c in rows))


class Snapshot(unittest.TestCase):
    def test_every_candidate_is_on_exactly_one_served_list(self):
        """Before B1 a rejected plan never reached the reply (only cards without a stage could), a vetoed setup was on
        no list, and the watch list was cut at 60."""
        import pandas as pd
        from market_pulse.nse import strategy
        from market_pulse.nse.common import cfg
        c = cfg()
        base = {"side": "long", "playbook": "coiled_breakout", "conviction": 50.0, "phase": "markup", "tide": "neutral"}
        cards = ([{**base, "symbol": "PLAN_REJ", "stage": "triggered", "decision": "rejected", "veto": None,
                   "reject_reason": "conviction 50 is below the neutral bar of 60", "state": "observed"},
                  {**base, "symbol": "PLAN_VETO", "stage": "triggered", "decision": "rejected",
                   "veto": "cooked data: volume over 3x normal with delivery below normal", "state": "observed"},
                  {**base, "symbol": "PLAN_OK", "stage": "triggered", "decision": "frozen", "veto": None,
                   "state": "hypothetical", "shares": 10},
                  {**base, "symbol": "SETUP_VETO", "stage": "setup", "veto": "results on 2026-12-20 inside the window"}]
                 + [{**base, "symbol": f"SETUP{i:02d}", "stage": "setup", "veto": None} for i in range(70)])
        cdf = pd.DataFrame([{"_card": k, "symbol": k["symbol"]} for k in cards])
        f = pd.DataFrame({"trade_date": [pd.Timestamp("2026-12-15")]})
        tide = pd.DataFrame([{"trade_date": pd.Timestamp("2026-12-15"), "tide": "neutral"}])
        snap = strategy.snapshot(f, tide, cdf, pd.DataFrame(), pd.DataFrame(), [], pd.Timestamp("2026-12-15"), 9, c)
        lists = {name: [k["symbol"] for k in snap[name]] for name in ("act", "watch", "rejected")}
        seen = [s for v in lists.values() for s in v]
        self.assertEqual(sorted(seen), sorted(k["symbol"] for k in cards))           # each exactly once
        self.assertEqual(sorted(lists["rejected"]), ["PLAN_REJ", "PLAN_VETO", "SETUP_VETO"])
        self.assertEqual(len(lists["watch"]), 71)                                       # no cut at 60
        rows = journal.strategy_candidates([strategy.card(k, c) for k in cards])
        self.assertEqual(journal.counts_of(rows, snap["executions"]), journal.strategy_screen_counts(snap))
        self.assertEqual(journal.strategy_screen_counts(snap),
                         {"selected": 1, "rejected": 1, "vetoed": 2, "pending": 70, "filled": 0, "unfilled": 0})


class Rotation(unittest.TestCase):
    """The Rotation engine journals each published reading with what /api/rotation/workspace serves."""

    def test_daily_then_intraday_reconcile_with_the_workspace(self):
        import rotation_fixture as fixture
        from market_pulse.intelligence import api, engine
        today = date(2026, 12, 7)
        db = fixture.database()
        now = {"v": fixture.at(today, 8, 0)}
        published = api.Published()
        eng = engine.Engine(db, published=published, clock=lambda: now["v"], row_reader=fixture.intraday_reader())
        eng.step()
        eng.step()                                                  # unchanged: no new decision
        now["v"] = fixture.at(today, 11, 31)
        self.assertEqual(eng.step()["intraday"], "published")
        rows = db.execute("SELECT decision_id, session, counts, detail, screen_sha256, data_cutoff, feed_revision "
                          "FROM journal.decision WHERE product = 'rotation' ORDER BY decided_at").fetchall()
        self.assertEqual([json.loads(r[3])["clock"] for r in rows], ["daily", "intraday"])
        self.assertEqual([r[1] for r in rows], [fixture.END, today])
        for (did, session, counts, detail, sha, cutoff, feed), clock in zip(rows, ("daily", "intraday")):
            code, body = api.handle("/api/rotation/workspace", {"clock": [clock]}, today, published)
            self.assertEqual(code, 200)
            cands = json.loads(body)["workspace"]["candidates"]
            served = {"selected": len(cands["shortlist"]), "rejected": len(cands["capped"]),
                      "vetoed": cands["counts"]["fading"] + cands["counts"]["extended"],
                      "pending": sum(1 for m in (cands["live"] or {}).get("live") or [] if m["status"] == "pending"),
                      "filled": None, "unfilled": None}
            self.assertEqual(json.loads(counts), served, clock)
            self.assertEqual(journal.counts_of(journal.candidates(db, did)), served)
            self.assertEqual(sha, journal.sha256({"shortlist": cands["shortlist"], "capped": cands["capped"],
                                                  "counts": cands["counts"],
                                                  "funnel": [{k: f[k] for k in ("stage", "count")}
                                                             for f in cands["funnel"]],
                                                  "live": (cands["live"] or {}).get("live") or []}))
            self.assertIsNotNone(cutoff)
            self.assertTrue(feed.startswith("snapshot "))
        self.assertEqual(db.execute("SELECT count(*) FROM intel.engine_run WHERE clock = 'journal'").fetchone()[0], 0)

        # a restart serves the same daily snapshot again: it is not written twice
        again = engine.Engine(db, published=api.Published(), clock=lambda: fixture.at(today, 8, 0),
                              row_reader=fixture.intraday_reader())
        again.step()
        self.assertEqual(db.execute("SELECT count(*) FROM journal.decision WHERE product = 'rotation'").fetchone()[0], 2)

    def test_a_journal_failure_never_blocks_a_reading(self):
        import rotation_fixture as fixture
        from unittest import mock
        from market_pulse.intelligence import api, engine
        db = fixture.database()
        eng = engine.Engine(db, published=api.Published(), clock=lambda: fixture.at(date(2026, 12, 7), 8, 0),
                            row_reader=fixture.intraday_reader())
        with mock.patch.object(journal, "record", side_effect=ValueError("disk full")):
            self.assertTrue(eng.step()["daily"].startswith("published"))
        detail = db.execute("SELECT status, detail FROM intel.engine_run WHERE clock = 'journal'").fetchall()
        self.assertEqual(detail, [("failed", "daily ValueError: disk full")])


if __name__ == "__main__":
    unittest.main()
