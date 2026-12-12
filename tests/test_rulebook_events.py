"""Step 4: results dates, price bands, trade-for-trade, ASM/GSM, point in time."""
import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import rulebook_fixtures as fx
from market_pulse.rulebook import calendar, events

BOARD = """"SYMBOL","COMPANY NAME","PURPOSE","DETAILS","MEETING DATE","BROADCAST DATE/TIME"
"AAA","Aaa Ltd","Financial Results","Q3 results","{m1}","{b1}"
"BBB","Bbb Ltd","Fund Raising","QIP","{m2}","{b2}"
"CCC","Ccc Ltd","Financial Results/Dividend","Q3","{m3}",""
"""


@unittest.skipIf(fx.duckdb is None, "duckdb not installed")
class EventTests(unittest.TestCase):
    def setUp(self):
        self.con = fx.fresh_db()
        self.days = fx.weekdays(dt.date(2026, 1, 5), 20)
        fx.add_sessions(self.con, self.days)
        self.t = self.days[5]
        for sym in ("AAA", "BBB", "CCC", "DDD"):
            fx.add_bar(self.con, self.t, sym, 100, 100)
        fx.add_bar(self.con, self.t, "TTT", 100, 100, series="BE")

    def fmt(self, d):
        return d.strftime("%d-%b-%Y")

    def board(self, m1, b1, m2, b2, m3):
        text = BOARD.format(m1=self.fmt(m1), b1=self.fmt(b1) + " 18:05:00", m2=self.fmt(m2),
                            b2=self.fmt(b2) + " 10:00:00", m3=self.fmt(m3))
        return events.import_board_meetings(self.con, text, "bm.csv", self.days, self.days[0], self.days[-1])

    def capture_lists(self, day, band_rows="AAA,EQ,Aaa,20\nBBB,EQ,Bbb,5\nCCC,EQ,Ccc,No Band\nDDD,EQ,Ddd,10\nTTT,BE,Ttt,5\n",
                      asm="Symbol,Stage\n", gsm="Symbol\n"):
        events.import_sec_list(self.con, "Symbol,Series,Security Name,Band\n" + band_rows, "sl.csv", day)
        events.import_surveillance(self.con, asm, "asm.csv", day, "asm")
        events.import_surveillance(self.con, gsm, "gsm.csv", day, "gsm")

    def test_results_inside_window_block_and_announcement_date_matters(self):
        # AAA results 3 sessions after t, announced on t: blocked on t, not known on t-1
        self.board(self.days[8], self.days[5], self.days[7], self.days[2], self.days[15])
        self.capture_lists(self.t)
        self.capture_lists(self.days[4])
        out = events.restrictions(self.con, self.t, ["AAA", "BBB", "CCC", "DDD"], self.days)
        self.assertEqual(out["AAA"].status, "restricted")
        self.assertIn("results meeting", out["AAA"].reasons[0])
        self.assertEqual(out["CCC"].status, "clear")                  # results 10 sessions away
        self.assertEqual(out["BBB"].status, "restricted")             # 5% band, not the fund-raising meeting
        self.assertEqual(out["BBB"].reasons, ("5% price band",))
        for sym in ("AAA", "BBB", "CCC", "DDD"):
            fx.add_bar(self.con, self.days[4], sym, 100, 100)
        earlier = events.restrictions(self.con, self.days[4], ["AAA"], self.days)
        self.assertEqual(earlier["AAA"].status, "clear")              # not yet announced on t-1

    def test_missing_announcement_date_uses_three_session_notice(self):
        self.board(self.days[15], self.days[14], self.days[16], self.days[1], self.days[9])
        known = self.con.execute("SELECT known_from FROM rb.event WHERE symbol='CCC'").fetchone()[0]
        self.assertEqual(known, self.days[6])                       # 3 sessions before day 9
        self.capture_lists(self.t)
        self.assertEqual(events.restrictions(self.con, self.t, ["CCC"], self.days)["CCC"].status, "clear")
        fx.add_bar(self.con, self.days[6], "CCC", 100, 100)
        self.capture_lists(self.days[6])
        self.assertEqual(events.restrictions(self.con, self.days[6], ["CCC"], self.days)["CCC"].status,
                         "restricted")

    def test_trade_for_trade_and_untraded_are_restricted(self):
        self.board(self.days[15], self.days[1], self.days[15], self.days[1], self.days[15])
        self.capture_lists(self.t)
        out = events.restrictions(self.con, self.t, ["TTT", "ZZZ"], self.days)
        self.assertTrue(out["TTT"].reasons[0].startswith("trade-for-trade"))
        self.assertIn("5% price band", out["TTT"].reasons)
        self.assertEqual(out["ZZZ"].reasons[0], "not traded today (or suspended)")

    def test_surveillance_lists(self):
        self.board(self.days[15], self.days[1], self.days[15], self.days[1], self.days[15])
        self.capture_lists(self.t, asm="Symbol,Stage\nDDD,Stage I\n", gsm="Symbol\nCCC\n")
        out = events.restrictions(self.con, self.t, ["CCC", "DDD", "AAA"], self.days)
        self.assertEqual(out["DDD"].reasons, ("on the ASM list",))
        self.assertEqual(out["CCC"].reasons, ("on the GSM list",))
        self.assertEqual(out["AAA"].status, "clear")

    def test_unknown_blocks_live_and_is_flagged_in_replay(self):
        out = events.restrictions(self.con, self.t, ["AAA"], self.days)
        self.assertEqual(out["AAA"].status, "unknown")
        self.assertIn("price band unknown", out["AAA"].reasons)
        self.assertIn("results calendar not captured for today", out["AAA"].reasons)
        replay = events.restrictions(self.con, self.t, ["AAA"], self.days, unknown="allow")
        self.assertTrue(replay["AAA"].buyable)
        self.assertTrue(all(r.startswith("assumed clear") for r in replay["AAA"].reasons))

    def test_stale_snapshot_is_unknown(self):
        self.board(self.days[15], self.days[1], self.days[15], self.days[1], self.days[15])
        self.capture_lists(self.days[1])                    # 4 sessions old on t
        out = events.restrictions(self.con, self.t, ["AAA"], self.days)
        self.assertEqual(out["AAA"].status, "unknown")
        self.assertIn("price band unknown", out["AAA"].reasons)

    def test_window_beyond_calendar_is_unknown(self):
        self.board(self.days[15], self.days[1], self.days[15], self.days[1], self.days[15])
        last = self.days[-2]
        fx.add_bar(self.con, last, "AAA", 100, 100)
        self.capture_lists(last)
        out = events.restrictions(self.con, last, ["AAA"], self.days)
        self.assertIn("next 5 sessions not in the calendar yet", out["AAA"].reasons)

    def test_reimport_is_idempotent_and_inbox_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / f"sec_list_{self.t:%Y%m%d}.csv").write_text("Symbol,Series,Band\nAAA,EQ,20\n")
            (folder / f"asm_{self.t:%Y%m%d}.csv").write_text("Symbol\n")
            (folder / "notes.csv").write_text("Symbol\nX\n")
            first = events.import_inbox(self.con, folder, self.days)
            again = events.import_inbox(self.con, folder, self.days)
        self.assertEqual(set(first), {f"sec_list_{self.t:%Y%m%d}.csv", f"asm_{self.t:%Y%m%d}.csv"})
        self.assertEqual(set(again.values()), {0})
        self.assertEqual(self.con.execute("SELECT count(*) FROM rb.capture").fetchone()[0], 2)

    def test_future_sessions_follow_holiday_list(self):
        self.assertEqual(calendar.future_sessions(dt.date(2026, 12, 23), 3),
                         (dt.date(2026, 12, 24), dt.date(2026, 12, 28), dt.date(2026, 12, 29)))


if __name__ == "__main__":
    unittest.main()
