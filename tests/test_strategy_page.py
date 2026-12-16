"""The Strategy page (16 Dec 2026): /api/plans reads each session's nightly run back from the strategy's insert-only
run tables, by date (web/plans.py), and the dashboard date fixes that came with it.

1. A session's plans are its own newest successful run; a session with no run shows none and names its neighbours.
2. Every triggered plan carries its evening levels, state, the morning execution record (the journal's, else the
   played-forward one, labelled) and the result so far; a played-forward row on other levels is flagged.
3. The track record counts each session's plans and results; mean R is over finished plans only.
4. The rules text carries the configured numbers.
5. Server: /api/plans by date; /api/strategy no longer hands an earlier date the newest night's snapshot; today's full
   board reuses the kept walk (PastFold); timings name the session each reply served.
"""
from datetime import date, datetime, timedelta
import json
from pathlib import Path
import sys
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import quote

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from market_pulse import journal
from market_pulse.nse import settings as S
from market_pulse.nse.common import cfg
from market_pulse.web import plans

D1, D2, D3, D4 = date(2026, 12, 9), date(2026, 12, 10), date(2026, 12, 11), date(2026, 12, 14)


def database():
    db = duckdb.connect()
    db.execute("CREATE SCHEMA IF NOT EXISTS sig; CREATE SCHEMA IF NOT EXISTS meta")
    db.execute("CREATE TABLE meta.schema_version (version INTEGER, note VARCHAR, applied_at TIMESTAMP DEFAULT now())")
    db.execute(S.path("strategy_schema_sql").read_text(encoding="utf-8"))
    journal.ensure(db)
    return db


def run(db, run_id, as_of, status="ok"):
    db.execute("INSERT INTO strategy.run_log VALUES (?, ?, ?, ?, ?, 'detail', 'v-test')",
               [run_id, datetime(2026, 12, 1, 20), datetime(2026, 12, 1, 20, 5), as_of, status])


def candidate(db, run_id, as_of, symbol, stage, *, side="long", playbook="markup_pullback", bucket="none", reject=None,
              trigger=None, state="observed", conviction=70.0):
    why = json.dumps({"odds": f"{symbol} odds", "evidence": "Energy 70", "notes": None})
    db.execute("""INSERT INTO strategy.candidate VALUES (?,?,?,?,?,?,?, 'markup', 'neutral', ?, 60, 70, 65, 60, NULL, 55,
                  ?, ?, ?)""", [run_id, as_of, symbol, side, playbook, stage, bucket, conviction, trigger, reject, why])
    db.execute("""INSERT INTO strategy.candidate_state (run_id, as_of, symbol, side, playbook, state, futures_flags,
                  shares, notional_rupees, risk_rupees, not_executed, event_state, conviction_coverage)
                  VALUES (?,?,?,?,?,?, 'thin_futures', NULL, NULL, NULL, NULL, 'unknown', 1.0)""",
               [run_id, as_of, symbol, side, playbook, state])


def plan(db, run_id, as_of, symbol, entry, stop, target, *, side="long", playbook="markup_pullback", decision="rejected",
         passes=None):
    sign = 1 if side == "long" else -1
    db.execute("""INSERT INTO strategy.trade_plan VALUES (?,?,?,?,?, 'neutral', '70-80', ?, ?, ?, NULL, 10, ?, ?, 0.4, 0.3,
                  0.5, 12, 0.35, -0.1, ?, ?, NULL, NULL, NULL, 'IT', true, '{}')""",
               [run_id, as_of, symbol, side, playbook, entry, stop, target, abs(entry - stop),
                sign * (target - entry) / abs(entry - stop),
                decision in ("act", "frozen", "watch") if passes is None else passes, decision])


def outcome(db, signal_date, symbol, result, r, *, stop, target, entry=100.0, side="long", playbook="markup_pullback",
            exit_date=None, execution_date=None, skip=None):
    db.execute("""INSERT INTO strategy.outcome (signal_date, symbol, side, playbook, tide, score_band, conviction, entry,
                  stop, target, time_stop_sessions, exit_date, exit_price, result, r_multiple, sessions_held,
                  execution_date, rr_at_entry, skip_reason)
                  VALUES (?,?,?,?, 'neutral', '70-80', 70, ?, ?, ?, 10, ?, NULL, ?, ?, 2, ?, 1.5, ?)""",
               [signal_date, symbol, side, playbook, entry, stop, target, exit_date, result, r,
                execution_date or signal_date + timedelta(days=1), skip])


class PlansRead(TestCase):
    def setUp(self):
        self.db = database()
        self.addCleanup(self.db.close)
        self.c = cfg()
        run(self.db, 1, D1)
        candidate(self.db, 1, D1, "OLD", "rejected", reject="only 4 independent past cases")
        plan(self.db, 1, D1, "OLD", 100, 95, 110)
        run(self.db, 2, D1)                                   # a re-run the same evening replaces run 1 on the page
        candidate(self.db, 2, D1, "INFY", "rejected", reject="only 4 independent past cases: acting needs 30")
        plan(self.db, 2, D1, "INFY", 100, 95, 110)
        candidate(self.db, 2, D1, "TCS", "triggered", bucket="watch", state="hypothetical")
        plan(self.db, 2, D1, "TCS", 200, 190, 230, decision="frozen")
        candidate(self.db, 2, D1, "SBIN", "setup", bucket="watch", trigger="close above 812.00 (today's high)")
        candidate(self.db, 2, D1, "ITC", "setup", reject="cooked data: volume over 3x normal")
        run(self.db, 3, D3, status="failed")                  # a failed run is not a session's plans
        run(self.db, 4, D4)
        candidate(self.db, 4, D4, "WIPRO", "rejected", reject="conviction 50 is below the neutral bar of 60")
        plan(self.db, 4, D4, "WIPRO", 300, 290, 320)
        # played forward: INFY won 2R on the plan's own levels; TCS on other levels (flagged); WIPRO still open
        outcome(self.db, D1, "INFY", "win", 2.0, stop=95, target=110, exit_date=D3)
        outcome(self.db, D1, "TCS", "loss", -1.0, entry=200, stop=189, target=230, exit_date=D3)
        outcome(self.db, D4, "WIPRO", "unfilled", None, entry=None, stop=290, target=320, skip="the open is at or through the stop")
        # the journal's execution record for the paper plan (made by the next session's run)
        did = journal.decision_id("strategy", D1, ["strategy", str(D1), 2])
        self.db.execute("INSERT INTO journal.decision VALUES (?, 'strategy', ?, now(), NULL, NULL, NULL, NULL, NULL, NULL, "
                        "'{}', NULL, 'x', ?, NULL)", [did, D1, did])
        journal.record_outcome(self.db, did, "TCS", "long", "markup_pullback", "execution", datetime(2026, 12, 10, 9, 15),
                               201.0, {"execution_date": "2026-12-10", "open": 201.0, "filled": True, "reason": None,
                                       "rr_at_entry": 2.6, "entry": 201.0})

    def test_a_session_shows_its_newest_run_only(self):
        r = plans.read(self.db, D1, self.c)
        self.assertEqual(r["run"]["run_id"], 2)
        self.assertEqual([k["symbol"] for k in r["plans"]], ["TCS", "INFY"])   # passed first
        self.assertNotIn("OLD", json.dumps(r, default=str))
        self.assertEqual([k["symbol"] for k in r["setups"]], ["SBIN"])
        self.assertEqual([k["symbol"] for k in r["vetoed"]], ["ITC"])
        self.assertEqual(r["counts"], {"plans": 2, "passed": 1, "setups": 1, "vetoed": 1, "wrong_side_target": 0,
                                       "states": {"hypothetical": 1, "observed": 3}})

    def test_passed_is_the_stored_verdict_beside_the_stored_decision(self):
        # Before plan B2 (15 Dec) sizing could still decide a passing plan "rejected": the page keeps both facts.
        run(self.db, 5, D2)
        candidate(self.db, 5, D2, "LT", "rejected", reject="one lot already breaks the risk limit")
        plan(self.db, 5, D2, "LT", 100, 95, 110, decision="rejected", passes=True)
        r = plans.read(self.db, D2, self.c)
        (k,) = r["plans"]
        self.assertTrue(k["passed"])
        self.assertEqual((k["decision"], k["reject_reason"]), ("rejected", "one lot already breaks the risk limit"))
        self.assertEqual(r["counts"]["passed"], 1)
        self.assertEqual(next(t for t in r["track"] if t["session"] == D2)["passed"], 1)

    def test_a_target_on_the_wrong_side_is_flagged_and_listed_last(self):
        run(self.db, 5, D2)
        candidate(self.db, 5, D2, "AAA", "rejected", reject="target is not beyond the entry")
        plan(self.db, 5, D2, "AAA", 100, 95, 98)             # a long whose target is below its entry reference
        candidate(self.db, 5, D2, "BBB", "rejected", reject="conviction below the bar")
        plan(self.db, 5, D2, "BBB", 100, 95, 110)
        r = plans.read(self.db, D2, self.c)
        self.assertEqual([(k["symbol"], k["wrong_side_target"]) for k in r["plans"]], [("BBB", False), ("AAA", True)])
        self.assertEqual(r["counts"]["wrong_side_target"], 1)

    def test_retired_playbooks_and_signals_are_named_and_marked(self):
        run(self.db, 5, D2)
        candidate(self.db, 5, D2, "ZZZ", "rejected", playbook="trapped_short_squeeze",
                  reject="no Last 90 long signal")
        plan(self.db, 5, D2, "ZZZ", 100, 95, 110, playbook="trapped_short_squeeze")
        (k,) = plans.read(self.db, D2, self.c)["plans"]
        self.assertEqual(k["playbook_name"], "Trapped-short squeeze (retired)")
        self.assertTrue(k["retired"])
        self.assertTrue(k["reject_reason"].startswith("no Last 90 long signal"))
        self.assertIn("retired signal", k["reject_reason"])

    def test_a_session_without_a_run_shows_none_and_names_its_neighbours(self):
        for day, earlier, later in ((D2, D1, D4), (D3, D1, D4)):     # D3 has only a failed run
            with self.subTest(day=day):
                r = plans.read(self.db, day, self.c)
                self.assertIsNone(r["run"])
                self.assertEqual((r["plans"], r["setups"], r["vetoed"]), ([], [], []))
                self.assertEqual((r["earlier"], r["later"]), (earlier, later))
        self.assertEqual(plans.read(self.db, D4, self.c)["sessions"], [D4, D1])

    def test_a_plan_card_carries_levels_state_execution_and_result(self):
        cards = {k["symbol"]: k for k in plans.read(self.db, D1, self.c)["plans"]}
        tcs, infy = cards["TCS"], cards["INFY"]
        self.assertEqual((tcs["entry"], tcs["stop"], tcs["target1"], tcs["time_stop_sessions"]), (200, 190, 230, 10))
        self.assertEqual((tcs["state"], tcs["passed"], tcs["decision"]), ("hypothetical", True, "frozen"))
        self.assertEqual(tcs["playbook_name"], "Markup pullback")
        self.assertEqual(tcs["futures_flags"], ["thin_futures"])
        self.assertEqual(tcs["execution"]["entry"], 201.0)                       # the journal's own record
        self.assertNotIn("from", tcs["execution"])
        self.assertFalse(tcs["outcome"]["matches_plan"])                         # played forward on a stop of 189
        self.assertEqual((infy["passed"], infy["reject_reason"]), (False, "only 4 independent past cases: acting needs 30"))
        self.assertEqual(infy["outcome"]["result"], "win")
        self.assertTrue(infy["outcome"]["matches_plan"])
        self.assertEqual(infy["execution"]["from"], "played forward")             # no journal record: labelled
        self.assertEqual(infy["why"]["odds"], "INFY odds")
        wipro = plans.read(self.db, D4, self.c)["plans"][0]
        self.assertEqual((wipro["execution"]["filled"], wipro["execution"]["reason"]),
                         (False, "the open is at or through the stop"))

    def test_track_record_counts_each_session(self):
        rows = {r["session"]: r for r in plans.read(self.db, D4, self.c)["track"]}
        self.assertEqual(sorted(rows), [D1, D4])
        d1 = rows[D1]
        self.assertEqual((d1["triggered"], d1["passed"], d1["paper"], d1["setups"]), (2, 1, 1, 2))
        self.assertEqual((d1["wins"], d1["losses"], d1["finished"]), (1, 1, 2))
        self.assertAlmostEqual(d1["r_mean"], 0.5)
        self.assertEqual((rows[D4]["unfilled"], rows[D4]["finished"], rows[D4]["r_mean"]), (1, 0, None))
        self.assertEqual([r["session"] for r in plans.read(self.db, D2, self.c)["track"]], [D1])   # up to the session

    def test_rules_carry_the_configured_numbers(self):
        c = json.loads(json.dumps(self.c))
        c["playbooks"]["markup_pullback"]["time_stop_sessions"] = 7
        c["odds"]["min_independent_cases"] = 41
        r = plans.rules(c)
        mp = next(x for x in r["playbooks"] if x["playbook"] == "markup_pullback")
        self.assertEqual(mp["time_stop"], "7 sessions.")
        self.assertIn("at least 41 independent past cases", r["common"]["passes"])
        self.assertEqual({x["playbook"] for x in r["playbooks"]}, set(self.c["playbooks"]))

    def test_an_old_database_without_the_run_tables_answers_empty(self):
        db = duckdb.connect()
        r = plans.read(db, D1, self.c)
        self.assertEqual((r["run"], r["plans"], r["track"], r["sessions"]), (None, [], [], []))


import test_phase3 as phase3  # noqa: E402  (a module name, so its own tests are not collected here again)
from test_phase3 import TODAY  # noqa: E402


class ServerDates(phase3.KeptReplies):
    test_same_version_is_served_from_the_kept_reply_and_a_correction_rebuilds = None
    test_momentum_is_kept_until_end_of_day_data_changes = None
    test_board_is_built_ahead_when_the_version_moves = None
    test_a_new_version_is_shown_only_once_its_board_is_built = None

    def test_plans_answer_by_date(self):
        body, _ = self.get(f"/api/plans?date={self.days[-2]}")
        reply = json.loads(body)
        self.assertEqual(reply["session"], str(self.days[-2]))
        self.assertIsNone(reply["run"])                 # the fixture has no strategy run: said, not borrowed
        self.assertEqual(self.last("/api/plans")["x"]["day"], str(self.days[-2]))

    def test_strategy_does_not_hand_an_earlier_date_the_newest_snapshot(self):
        snap = {"as_of": str(self.days[-2]), "run_id": 9, "watch": []}
        with patch("market_pulse.web.server.pipeline.read_snapshot", lambda name: dict(snap)):
            own = json.loads(self.get(f"/api/strategy?day={self.days[-2]}")[0])
            older = json.loads(self.get(f"/api/strategy?day={self.days[-4]}")[0])
            today = json.loads(self.get(f"/api/strategy?day={TODAY}")[0])
        self.assertEqual(own["nightly"]["run_id"], 9)
        self.assertIsNone(older["nightly"])
        self.assertEqual(older["nightly_as_of"], str(self.days[-2]))
        self.assertEqual(today["nightly"]["run_id"], 9)   # today's session runs on the last close's plans

    def test_todays_full_board_reuses_the_kept_walk(self):
        fold = self.server.past_fold
        version = json.loads(self.get("/api/version")[0])["version"]
        first, _ = self.get(f"/api/day?dataset=live&date={TODAY}&revision={quote(version)}")
        self.assertEqual((fold.misses, fold.hits), (1, 0))
        record = self.last("/api/day")["x"]
        self.assertEqual((record["day"], record["lane"]), (str(TODAY), "dashboard"))
        self.minutes_today(126)                          # the next step: today's minutes moved, earlier sessions did not
        self.now = phase3.at(TODAY, 11, 22)
        moved = json.loads(self.get("/api/version")[0])["version"]
        self.assertNotEqual(moved, version)
        again, _ = self.get(f"/api/day?dataset=live&date={TODAY}&revision={quote(moved)}")
        self.assertEqual(self.last("/api/day")["x"]["cache"], "built")
        self.assertEqual((fold.misses, fold.hits), (1, 1))  # walked today only
        self.assertNotEqual(again, first)
