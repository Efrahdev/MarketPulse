"""Step 28: intraday OI capture from the collector's minute bars, and the late-carry lens that stays deferred until
60 usable sessions exist."""
import datetime as dt
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

try:
    import duckdb
except ImportError:  # pragma: no cover
    duckdb = None

from market_pulse.rulebook import intraday_oi as IO  # noqa: E402

D = dt.date(2026, 12, 10)            # a Thursday
NEAR, NEXT = dt.date(2026, 12, 29), dt.date(2027, 1, 26)


def app_db():
    """The collector's own tables (collector.open_db, history.py), in memory."""
    con = duckdb.connect()
    con.execute("SET TimeZone='Asia/Kolkata'")
    con.execute("CREATE SCHEMA market")
    con.execute("""CREATE TABLE market.instruments (instrument_id VARCHAR PRIMARY KEY, instrument_token BIGINT,
        exchange VARCHAR, trading_symbol VARCHAR, instrument_type VARCHAR, expiry DATE, lot_size INTEGER, mapped_on DATE)""")
    con.execute("""CREATE TABLE market.bars_1m (instrument_id VARCHAR, bar_start TIMESTAMPTZ,
        open DECIMAL(18,6), high DECIMAL(18,6), low DECIMAL(18,6), close DECIMAL(18,6),
        volume BIGINT, open_interest BIGINT, oi_observed_at TIMESTAMPTZ,
        source VARCHAR, quality VARCHAR, closed BOOLEAN, last_observed_at TIMESTAMPTZ,
        PRIMARY KEY(instrument_id, bar_start, source))""")
    con.execute("""CREATE TABLE market.instrument_underlying (instrument_id VARCHAR PRIMARY KEY,
        underlying VARCHAR NOT NULL, mapped_on DATE NOT NULL)""")
    inst = [("NFO:AAA26DECFUT", "AAA", NEAR), ("NFO:AAA27JANFUT", "AAA", NEXT),
            ("NFO:NIFTY26DECFUT", "NIFTY", NEAR), ("NSE:AAA", "AAA", None)]
    for iid, und, exp in inst:
        con.execute("INSERT INTO market.instruments VALUES (?,1,'NFO',?,?,?,500,?)",
                    [iid, iid.split(":")[1], "FUT" if exp else "EQ", exp, D])
        con.execute("INSERT INTO market.instrument_underlying VALUES (?,?,?)", [iid, und, D])
    return con


def put(con, iid, day, hhmm, oi, source="kite_websocket", observed=None):
    t = dt.datetime.combine(day, dt.time(*hhmm)).replace(tzinfo=dt.timezone(dt.timedelta(hours=5, minutes=30)))
    con.execute("INSERT INTO market.bars_1m VALUES (?,?,1,1,1,1,10,?,?,?,'ok',true,?)",
                [iid, t, oi, t, source, observed or t])


def full_day(con, day, near_path, next_oi=200_000):
    """A recorded-style day: the near contract prints every minute along `near_path(minute index)`, the next
    contract prints at the edges only."""
    t = dt.datetime.combine(day, dt.time(9, 15))
    k = 0
    while t.time() < dt.time(15, 30):
        put(con, "NFO:AAA26DECFUT", day, (t.hour, t.minute), near_path(k))
        t += dt.timedelta(minutes=1)
        k += 1
    for hm in ((9, 15), (14, 20), (15, 25)):
        put(con, "NFO:AAA27JANFUT", day, hm, next_oi)
        put(con, "NFO:NIFTY26DECFUT", day, hm, 9_999_999)


@unittest.skipIf(duckdb is None, "duckdb is not installed")
class Capture(unittest.TestCase):
    def test_recorded_sample(self):
        app = app_db()
        # 1,000,000 at the open, +100 a minute to 14:30 (315 minutes), then +1,000 a minute to the close
        full_day(app, D, lambda k: 1_000_000 + 100 * min(k, 315) + 1000 * max(0, k - 314))
        put(app, "NFO:AAA26DECFUT", D, (10, 0), 1, source="other")          # a lower-priority duplicate
        rows = IO.summarise(D, IO._minutes(app, D))
        self.assertEqual(set(rows), {"AAA"})                                # index futures and cash left out
        r = rows["AAA"]
        self.assertEqual(r["oi_first"], 1_000_000 + 200_000)
        self.assertEqual(r["oi_1430"], 1_000_000 + 100 * 314 + 200_000)    # bar 14:29 is the last before 14:30
        self.assertEqual(r["oi_close"], 1_000_000 + 100 * 315 + 1000 * 60 + 200_000)
        self.assertEqual(r["minutes"], 375)
        self.assertTrue(r["usable"])
        self.assertFalse(r["expiry_day"])
        self.assertEqual(r["contracts"], "NFO:AAA26DECFUT,NFO:AAA27JANFUT")

    def test_missing_edges_are_not_usable(self):
        app = app_db()
        for hm in ((9, 40), (14, 20), (15, 25)):                            # no print in the first 15 minutes
            put(app, "NFO:AAA26DECFUT", D, hm, 1000)
            put(app, "NFO:AAA27JANFUT", D, hm, 10)
        self.assertFalse(IO.summarise(D, IO._minutes(app, D))["AAA"]["usable"])

    def test_expiry_day_flagged(self):
        app = app_db()
        full_day(app, NEAR, lambda k: 5000)
        self.assertTrue(IO.summarise(NEAR, IO._minutes(app, NEAR))["AAA"]["expiry_day"])

    def test_capture_into_research_db_and_status(self):
        app, store = app_db(), duckdb.connect()
        full_day(app, D, lambda k: 1000 + k)
        self.assertEqual(IO.capture(app, store, D), 1)
        self.assertEqual(IO.capture(app, store, D), 1)                      # rerun replaces, never duplicates
        self.assertEqual(store.execute("SELECT count(*) FROM rb.intraday_oi").fetchone()[0], 1)
        st = IO.status(store)
        self.assertEqual((st["underlyings"], st["median_usable_sessions"], st["ready"]), (1, 1, 0))
        self.assertEqual(st["needs"], 60)
        self.assertEqual(IO.history_of(store, "AAA")[0]["oi_first"], 1000 + 200_000)

    def test_schema_apply_creates_the_table(self):
        from market_pulse.rulebook import schema
        con = duckdb.connect()
        schema.apply(con)
        self.assertEqual(con.execute("SELECT count(*) FROM rb.intraday_oi").fetchone()[0], 0)


def row(k, first, at1430, close, usable=True, expiry=False, contracts="A,B"):
    return {"session": dt.date(2026, 1, 1) + dt.timedelta(days=k), "contracts": contracts, "oi_first": first,
            "oi_1430": at1430, "oi_close": close, "usable": usable, "expiry_day": expiry}


class LateCarry(unittest.TestCase):
    def history(self, n=64):
        return [row(k, 1000 + 10 * k, 1000 + 10 * k, 1000 + 10 * k) for k in range(n)]

    def test_deferred_until_sixty_usable_sessions(self):
        out = IO.late_carry(self.history(62))
        self.assertTrue(all(o.value is None and o.reason.startswith("deferred") for o in out[:60]))
        self.assertIn("59 of 60", out[59].reason)
        self.assertIsNone(out[60].reason)                         # the 61st day is computed:
        self.assertEqual(out[60].value, 0.0)                      # OI rose, but none of it after 14:30

    def test_formula(self):
        h = self.history(63)
        # day 61: previous close 1600; 14:30 at 1700; close 1900 (late add 200); next first print 1800 (100 held)
        h[61] = row(61, 1650, 1700, 1900)
        h[62] = row(62, 1800, 1800, 1800)
        out = IO.late_carry(h)
        self.assertAlmostEqual(out[61].value, 100 / (1900 - 1600))
        self.assertIsNone(out[61].reason)

    def test_held_is_bounded_by_the_late_add(self):
        h = self.history(63)
        h[61] = row(61, 1650, 1700, 1900)
        h[62] = row(62, 5000, 5000, 5000)                       # an overnight jump is not late carry
        self.assertAlmostEqual(IO.late_carry(h)[61].value, 200 / 300)

    def test_unknowns(self):
        h = self.history(66)
        h[61] = row(61, 1650, 1700, 1500)                       # OI fell: no share to give
        h[62] = row(62, 1650, 1700, 1900, expiry=True)
        h[63] = row(63, 1650, 1700, 1900, usable=False)
        h[64] = row(64, 1650, 1700, 1900)
        h[65] = row(65, 1650, 1700, 1900, contracts="B,C")      # contracts differ next morning for day 64
        out = IO.late_carry(h)
        self.assertEqual(out[61].reason, "the day did not add OI")
        self.assertTrue(out[62].reason.startswith("expiry day"))
        self.assertEqual(out[63].reason, "minute OI incomplete this day")
        self.assertTrue(out[64].reason.startswith("next morning"))
        self.assertTrue(out[65].reason.startswith("needs"))

    def test_no_late_add_is_zero(self):
        h = self.history(63)
        h[61] = row(61, 1650, 1900, 1900)
        h[62] = row(62, 1900, 1900, 1900)
        self.assertEqual(IO.late_carry(h)[61].value, 0.0)

    def test_only_uses_the_next_morning(self):
        h = self.history(64)
        h[61] = row(61, 1650, 1700, 1900)
        h[62] = row(62, 1800, 1800, 1800)
        a = IO.late_carry(h)[61]
        h[63] = row(63, 99999, 99999, 99999)                    # anything after t+1's first print is never read
        self.assertEqual(IO.late_carry(h)[61], a)


if __name__ == "__main__":
    unittest.main()
