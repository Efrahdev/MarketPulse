"""Run with:  python -m unittest discover -s tests   (from the app folder)"""
import io
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from sdash import analytics, db, ingest  # noqa: E402
from sdash.util import candles_so_far, parse_time, parse_value  # noqa: E402

REAL = (ROOT / "sample" / "2026-11-26_1215_15m.tsv").read_text(encoding="utf-8")


def fresh():
    tmp = tempfile.mkdtemp()
    conn = db.connect(Path(tmp) / "t.db")
    db.init_db(conn)
    db.sync_registry(conn)
    cfg = db.load_config()
    db.load_reference(conn, cfg)
    return conn, cfg


class Units(unittest.TestCase):
    def test_parse_value_keeps_blank_distinct_from_zero(self):
        self.assertEqual(parse_value(""), (None, True))
        self.assertEqual(parse_value("0"), (0.0, True))
        self.assertEqual(parse_value("−1.5%"), (-1.5, True))
        self.assertEqual(parse_value("abc"), (None, False))

    def test_candles(self):
        self.assertEqual(candles_so_far("12:15", 15), 12)
        self.assertEqual(candles_so_far("12:29", 15), 12)
        self.assertEqual(candles_so_far("09:20", 15), 0)
        self.assertEqual(candles_so_far("15:45", 15), 25)
        self.assertEqual(parse_time("1215"), "12:15")
        self.assertEqual(parse_time("2:30 pm"), "14:30")

    def test_sector_map(self):
        rows = db.parse_sector_map((ROOT / "reference" / "sector_map.md").read_text("utf-8"))
        self.assertEqual(len(rows), 218)
        syms = {r["symbol"] for r in rows}
        self.assertIn("M&M", syms)
        self.assertIn("BAJAJ_AUTO", syms)


class Ingest(unittest.TestCase):
    def setUp(self):
        self.conn, self.cfg = fresh()

    def tearDown(self):
        self.conn.close()

    def test_real_paste_matches_hand_counts(self):
        res = ingest.ingest(self.conn, self.cfg, date="2026-11-26", time="12:15", timeframe=15, text=REAL)
        self.assertEqual(res["rows"], 167)  # 169 rows less ES1! and USDINR1!, which are ignored
        self.assertEqual(res["ignored"], ["ES1!", "USDINR1!"])
        self.assertEqual(sorted(res["unmapped"]), ["IEX", "IREDA"])
        self.assertEqual(sorted(res["benchmarks"]), ["BANKNIFTY", "BANKNIFTY1!", "NIFTY", "NIFTY1!"])
        self.assertFalse(any("BANKNIFTY" in w for w in res["warnings"]))  # index rows skip the denominator check
        day = analytics.build_day(self.conn, "live", "2026-11-26", self.cfg)
        m = day["groups"]["market"]["all"]["series"][0]
        self.assertEqual((m["n"], m["up"], m["down"], m["flat"]), (163, 92, 71, 0))
        self.assertEqual((m["vwap_k"], m["pdh_k"], m["pdl_k"], m["rvol_k"]), (86, 39, 28, 58))
        self.assertEqual(m["pdla_k"] + m["pdl_k"], m["pdl_n"])  # above PD low + at/below PD low
        self.assertEqual(sum(m["rv_bands"][2:]), m["rvol_k"])  # the two bands above 100 are the RVOL > 100 names
        self.assertEqual(sum(m["rv_bands"]), m["rvol_n"])
        self.assertEqual([i["sym"] for i in day["indices"]], ["NIFTY", "BANKNIFTY"])
        self.assertNotIn("ES1!", [b["sym"] for b in day["benchmarks"]])
        self.assertAlmostEqual(m["ad"], 92 / 71, places=3)
        fo = day["groups"]["market"]["fo"]["series"][0]
        self.assertEqual(fo["n"], 161)
        re_dev = day["groups"]["industry"]["Finance|Real Estate Development"]["series"][0]
        self.assertEqual((re_dev["n"], re_dev["up"]), (7, 7))
        self.assertEqual(re_dev["score_d"], 1)  # all seven up with a positive median
        self.assertIn(re_dev["score"], (1, 2))
        # this paste predates Screener 2 version 2.03 (OI added/reduced % were a share of candles)
        self.assertTrue(any("old Screener 2 export" in w for w in res["warnings"]), res["warnings"])

    def test_blank_oi_is_null_not_zero(self):
        ingest.ingest(self.conn, self.cfg, date="2026-11-26", time="12:15", timeframe=15, text=REAL)
        v = self.conn.execute("SELECT value, raw FROM observation WHERE symbol='IEX' AND metric='oi_pct'").fetchone()
        self.assertEqual(v, (None, ""))
        z = self.conn.execute("SELECT value FROM observation WHERE symbol='360ONE' AND metric='oi_added_pct'").fetchone()
        self.assertEqual(z[0], 0.0)

    def test_new_format_has_no_old_format_warning(self):
        res = ingest.ingest(self.conn, self.cfg, date="2026-11-26", time="12:15", timeframe=15,
                            file_bytes=(ROOT / "sample" / "2026-11-26_1215_15m.csv").read_bytes(), filename="x.csv")
        self.assertFalse(any("old Screener 2" in w or "both above zero" in w for w in res["warnings"]), res["warnings"])

    def test_metric_rename_rereads_stored_scans(self):
        ingest.ingest(self.conn, self.cfg, date="2026-11-26", time="12:15", timeframe=15, text=OI_HEAD + "A\tA Ltd\t1\t1\t100\t240.3\t0\n")
        with self.conn:  # pretend this database was written before the key was renamed
            self.conn.execute("INSERT INTO metric(key, label, kind, aliases, description, sort_order, builtin, first_seen) "
                              "VALUES ('oi_added_freq', 'OI added %', 'freq', '[\"oi added %\", \"oi added\"]', '', -1, 1, '')")
            self.conn.execute("UPDATE observation SET metric = 'oi_added_freq' WHERE metric = 'oi_added_pct'")
        self.assertEqual(ingest.migrate_metrics(self.conn, self.cfg), 1)
        keys = {r[0] for r in self.conn.execute("SELECT DISTINCT metric FROM observation")}
        self.assertIn("oi_added_pct", keys)
        self.assertNotIn("oi_added_freq", keys)
        v = self.conn.execute("SELECT value FROM observation WHERE metric = 'oi_added_pct' AND symbol = 'A'").fetchone()
        self.assertAlmostEqual(v[0], 240.3)
        self.assertIsNone(self.conn.execute("SELECT 1 FROM metric WHERE key = 'oi_added_freq'").fetchone())

    def test_new_column_is_registered_and_stored(self):
        lines = REAL.strip().split("\n")
        text = "\n".join([lines[0] + "\tMy score"] + [ln + "\t" + str(i % 3) for i, ln in enumerate(lines[1:])])
        res = ingest.ingest(self.conn, self.cfg, date="2026-11-26", time="12:15", timeframe=15, text=text)
        self.assertIn("My score", res["new_columns"])
        k = self.conn.execute("SELECT kind FROM metric WHERE key='x_my_score'").fetchone()
        self.assertEqual(k[0], "number")
        day = analytics.build_day(self.conn, "live", "2026-11-26", self.cfg)
        self.assertIn("x:x_my_score", day["groups"]["market"]["all"]["series"][0])

    def test_replace_same_time_and_interval(self):
        ingest.ingest(self.conn, self.cfg, date="2026-11-26", time="12:00", timeframe=15, text=REAL)
        res = ingest.ingest(self.conn, self.cfg, date="2026-11-26", time="12:00", timeframe=15, text=REAL)
        self.assertTrue(res["replaced"])
        ingest.ingest(self.conn, self.cfg, date="2026-11-26", time="12:15", timeframe=15, text=REAL)
        day = analytics.build_day(self.conn, "live", "2026-11-26", self.cfg)
        self.assertEqual(len(day["scans"]), 2)
        m = day["groups"]["market"]["all"]["series"][1]
        self.assertEqual((m["i_n"], m["i_up"], m["i_down"], m["i_flat"]), (163, 0, 0, 163))
        self.assertEqual((m["rv_up"], m["rv_dn"], m["oi_rise"], m["oi_fall"]), (0, 0, 0, 0))
        self.assertGreater(m["rv_in"], 150)

    def test_headerless_and_csv_and_xlsx(self):
        body = "\n".join(REAL.strip().split("\n")[1:])
        res = ingest.ingest(self.conn, self.cfg, date="2026-11-26", time="12:15", timeframe=15, text=body)
        self.assertEqual(res["rows"], 167)
        csv_text = "\n".join(",".join('"%s"' % c for c in ln.split("\t")) for ln in REAL.strip().split("\n"))
        res = ingest.ingest(self.conn, self.cfg, date="2026-11-26", time="12:30", timeframe=15,
                            file_bytes=csv_text.encode(), filename="x.csv")
        self.assertEqual(res["rows"], 167)
        res = ingest.ingest(self.conn, self.cfg, date="2026-11-26", time="12:45", timeframe=15,
                            file_bytes=make_xlsx(REAL), filename="x.xlsx")
        self.assertEqual(res["rows"], 167)
        v = self.conn.execute("SELECT o.value FROM observation o JOIN snapshot s ON s.id=o.snapshot_id "
                              "WHERE s.capture_time='12:45' AND o.symbol='IEX' AND o.metric='oi_pct'").fetchone()
        self.assertIsNone(v[0])

    def test_ov_columns_are_known_metrics(self):
        text = ("Symbol\tDescription\tPrice %\tOI %\tRVOL %\tOI added %\tOI reduced %\tAbove PD VWAP\t"
                "Above PD high\tAbove PD low\tOV % futures\tOV % cash\n"
                "360ONE\t360 One Wam Limited\t3.690987124\t3.027355623\t166.535354\t0\t0\t1\t0\t1\t17.44919411\t8.925031883\n"
                "ABCAPITAL\tAditya Birla Capital Ltd.\t-1.402424531\t1.976663648\t53.15101518\t0\t0\t0\t0\t0\t21.12756264\t33.63691667\n")
        res = ingest.ingest(self.conn, self.cfg, date="2026-11-27", time="12:15", timeframe=15, text=text)
        self.assertEqual(res["new_columns"], [])
        self.assertIn("OV % futures", res["matched_columns"])
        v = self.conn.execute("SELECT value FROM observation WHERE symbol='ABCAPITAL' AND metric='ov_cash_pct'").fetchone()
        self.assertAlmostEqual(v[0], 33.63691667)
        day = analytics.build_day(self.conn, "live", "2026-11-27", self.cfg)
        self.assertAlmostEqual(day["groups"]["market"]["all"]["series"][0]["ovf_med"], (17.44919411 + 21.12756264) / 2, places=3)

    def test_demo_day_is_a_full_session(self):
        from sdash import demo
        self.assertEqual(demo.load_demo(self.conn, self.cfg), 25)
        day = analytics.build_day(self.conn, "demo", "2026-11-26", self.cfg)
        self.assertEqual((day["scans"][0]["time"], day["scans"][-1]["time"], day["scans"][-1]["candles"]), ("09:30", "15:30", 25))
        m = day["groups"]["market"]["all"]["series"][11]  # 12:15 = the real paste
        self.assertEqual((m["up"], m["down"], m["vwap_k"], m["pdh_k"], m["pdl_k"], m["rvol_k"]), (92, 71, 86, 39, 28, 58))

    def test_missing_time_is_rejected(self):
        with self.assertRaises(ValueError):
            ingest.ingest(self.conn, self.cfg, date="2026-11-26", time="", timeframe=15, text=REAL)


OI_HEAD = "Symbol\tDescription\tPrice %\tOI %\tRVOL %\tOI added %\tOI reduced %\n"


class OiContract(unittest.TestCase):
    """OI added % / OI reduced % = this candle's size against its own average (Screener 2 version 2.03+).
    100 = an average candle. Strictly above 100 is an unusual event, counted once per candle."""

    def setUp(self):
        self.conn, self.cfg = fresh()

    def tearDown(self):
        self.conn.close()

    def day(self, scans):
        """scans: [(time, {symbol: (added %, reduced %)})]; '' = blank cell."""
        for time, rows in scans:
            text = OI_HEAD + "".join(f"{s}\t{s} Ltd\t-1\t2\t120\t{a}\t{r}\n" for s, (a, r) in rows.items())
            ingest.ingest(self.conn, self.cfg, date="2026-11-27", time=time, timeframe=15, text=text)
        d = analytics.build_day(self.conn, "live", "2026-11-27", self.cfg)
        return d, {s["sym"]: s for s in d["stocks"]}

    def test_one_shock_and_eight_tremors_both_count(self):
        # Against a 120k baseline: one 240k candle reads 200; eight 121k candles read 100.83 each
        times = ["09:30", "09:45", "10:00", "10:15", "10:30", "10:45", "11:00", "11:15"]
        scans = [(t, {"SHOCK": (200 if i == 0 else 40, 0), "TREMOR": (100.83, 0), "AVG": (100, 0)}) for i, t in enumerate(times)]
        d, by = self.day(scans)
        self.assertEqual(by["SHOCK"]["d"]["add_k"][-1], 1)
        self.assertEqual(by["SHOCK"]["d"]["add_pk"][-1], 200)
        self.assertEqual(by["TREMOR"]["d"]["add_k"][-1], 8)
        self.assertAlmostEqual(by["TREMOR"]["d"]["add_pk"][-1], 100.83)
        self.assertEqual(by["AVG"]["d"]["add_k"][-1], 0)  # exactly average is not unusual ("more than")
        self.assertEqual(by["TREMOR"]["d"]["ev_obs"][-1], 8)
        self.assertEqual(d["groups"]["market"]["all"]["series"][-1]["add_k"], 9)  # events, not names
        self.assertEqual(d["groups"]["market"]["all"]["series"][-1]["add_k_names"], 2)

    def test_hyundai_row_reaches_the_payload_with_blanks_intact(self):
        text = (OI_HEAD.replace("\n", "\tAbove PD VWAP\tAbove PD high\tAbove PD low\n")
                + "HYUNDAI\tHyundai Motor India Limited\t-4.55\t5.15\t110\t240.30\t0.00\t0\t0\t1\n"
                + "BLANKCO\tBlank Co\t1\t1\t90\t\t\t1\t0\t1\n")
        ingest.ingest(self.conn, self.cfg, date="2026-11-27", time="10:15", timeframe=15, text=text)
        d = analytics.build_day(self.conn, "live", "2026-11-27", self.cfg)
        by = {s["sym"]: s for s in d["stocks"]}
        h = by["HYUNDAI"]
        self.assertAlmostEqual(h["m"]["oi_added_pct"][0], 240.3)
        self.assertEqual(h["m"]["oi_reduced_pct"][0], 0)  # a real zero, not missing
        self.assertAlmostEqual(h["m"]["oi_pct"][0], 5.15)
        self.assertEqual((h["d"]["add_new"][0], h["d"]["red_new"][0], h["d"]["add_k"][0], h["d"]["red_k"][0]), (1, 0, 1, 0))
        b = by["BLANKCO"]
        self.assertEqual((b["m"]["oi_added_pct"][0], b["m"]["oi_reduced_pct"][0]), (None, None))  # blank stays blank
        self.assertEqual((b["d"]["add_new"][0], b["d"]["add_k"][0], b["d"]["ev_obs"][0]), (None, None, 0))

    def test_missed_candles_are_unknown_not_zero(self):
        d, by = self.day([("09:30", {"X": (150, 0)}), ("10:15", {"X": (130, 0)})])
        self.assertEqual(by["X"]["d"]["add_k"][-1], 2)
        self.assertEqual(by["X"]["d"]["ev_obs"][-1], 2)  # 2 of 4 candles read
        self.assertEqual(d["quality"][-1]["unread"], ["09:30-09:45", "09:45-10:00"])
        self.assertEqual(by["X"]["d"]["add_new"][-1], 1)  # the event sits in the 10:00-10:15 candle only

    def test_same_candle_read_twice_counts_once(self):
        d, by = self.day([("09:31", {"X": (150, 0)}), ("09:40", {"X": (150, 0)})])
        self.assertEqual([s["candles"] for s in d["scans"]], [1, 1])
        self.assertEqual(by["X"]["d"]["add_k"], [1, 1])
        self.assertEqual(by["X"]["d"]["add_new"], [1, 0])

    def test_added_and_reduced_both_above_zero_is_left_out(self):
        res = ingest.ingest(self.conn, self.cfg, date="2026-11-27", time="09:30", timeframe=15,
                            text=OI_HEAD + "X\tX Ltd\t1\t1\t100\t150\t120\n")
        self.assertTrue(any("both above zero" in w for w in res["warnings"]))
        d = analytics.build_day(self.conn, "live", "2026-11-27", self.cfg)
        x = d["stocks"][0]
        self.assertEqual((x["d"]["add_k"][0], x["d"]["ev_both"][0], d["quality"][0]["ev_both"]), (None, 1, ["X"]))

    def test_reductions_mirror_additions(self):
        d, by = self.day([("09:30", {"X": (0, 180)}), ("09:45", {"X": (0, 90)}), ("10:00", {"X": (60, 0)})])
        self.assertEqual((by["X"]["d"]["red_k"][-1], by["X"]["d"]["add_k"][-1], by["X"]["d"]["red_pk"][-1]), (1, 0, 180))


V205_HEAD = ("Symbol\tDescription\tPrice %\tOI %\tRVOL %\tOI added %\tOI reduced %\tAbove PD VWAP\tAbove PD high\t"
             "Above PD low\tOI added bars\tOI reduced bars\n")
V205_SAMPLE = V205_HEAD + (  # the user's Screener 2 version 2.05 rows, verbatim
    "SHRIRAMFIN\tShriram Finance Limited\t-4.164937759\t8.228148148\t361.4821125\t116.8018332\t0\t0\t0\t0\t19\t1\n"
    "HYUNDAI\tHyundai Motor India Limited\t-5.200945626\t15.52413513\t242.421663\t321.7516934\t0\t0\t0\t0\t14\t1\n"
    "SBICARD\tSBI Cards & Payment Services Ltd\t-3.792517007\t19.41198467\t289.0661281\t263.266348\t0\t0\t0\t0\t11\t1\n"
    "ASHOKLEY\tAshok Leyland Limited\t-3.354632588\t11.54104774\t154.925951\t115.0384766\t0\t0\t0\t0\t8\t2\n")


class Screener205(unittest.TestCase):
    """Screener 2 version 2.05: columns 9 and 10 are OI added bars / OI reduced bars, today's count of candles
    (09:15 up to and including the selected one) with an addition / cut strictly above the average."""

    def setUp(self):
        self.conn, self.cfg = fresh()

    def tearDown(self):
        self.conn.close()

    def day(self, scans):
        """scans: [(time, {symbol: (OI %, added %, reduced %, added bars, reduced bars)})]"""
        for time, rows in scans:
            text = V205_HEAD + "".join(f"{s}\t{s} Ltd\t-1\t{o}\t120\t{a}\t{r}\t0\t0\t1\t{ab}\t{rb}\n" for s, (o, a, r, ab, rb) in rows.items())
            ingest.ingest(self.conn, self.cfg, date="2026-11-27", time=time, timeframe=15, text=text)
        d = analytics.build_day(self.conn, "live", "2026-11-27", self.cfg)
        return d, {s["sym"]: s for s in d["stocks"]}

    def test_sample_maps_every_column(self):
        res = ingest.ingest(self.conn, self.cfg, date="2026-11-27", time="14:45", timeframe=15, text=V205_SAMPLE)
        self.assertEqual(res["new_columns"], [])
        self.assertIn("OI added bars", res["matched_columns"])
        self.assertIn("OI reduced bars", res["matched_columns"])
        self.assertEqual(res["warnings"], [])
        d = analytics.build_day(self.conn, "live", "2026-11-27", self.cfg)
        by = {s["sym"]: s for s in d["stocks"]}
        sh = by["SHRIRAMFIN"]
        self.assertEqual((sh["d"]["add_k"][0], sh["d"]["red_k"][0], sh["d"]["ev_den"][0], sh["d"]["ev_src"][0]), (19, 1, 22, 1))
        self.assertAlmostEqual(by["HYUNDAI"]["m"]["oi_added_pct"][0], 321.7517, places=4)  # the payload keeps 4 decimals
        self.assertEqual(by["HYUNDAI"]["d"]["add_new"][0], 14)  # first scan: the interval runs from the open
        self.assertEqual(d["quality"][0]["bars_chk"], [])
        self.assertTrue(by["SHRIRAMFIN"]["d"]["pat_steady"][0])  # 19 of 22 candles above average

    def test_count_above_candles_is_flagged_at_upload(self):
        res = ingest.ingest(self.conn, self.cfg, date="2026-11-27", time="10:00", timeframe=15, text=V205_SAMPLE)
        self.assertTrue(any("larger than the 3 candles" in w and "SHRIRAMFIN" in w for w in res["warnings"]))

    def test_reading_above_average_with_zero_count_is_flagged(self):
        res = ingest.ingest(self.conn, self.cfg, date="2026-11-27", time="10:00", timeframe=15,
                            text=V205_HEAD + "X\tX Ltd\t1\t1\t100\t150\t0\t1\t0\t1\t0\t0\n")
        self.assertTrue(any("bar count is 0" in w for w in res["warnings"]))

    def test_neighbouring_candles_cross_check(self):
        d, by = self.day([("10:00", {"OK": (1, 40, 0, 2, 0), "STEP": (1, 40, 0, 2, 0), "FELL": (1, 40, 0, 2, 0)}),
                          ("10:15", {"OK": (2, 150, 0, 3, 0), "STEP": (2, 80, 0, 3, 0), "FELL": (2, 40, 0, 1, 0)})])
        self.assertEqual(by["OK"]["d"]["add_chk"], [None, None])
        self.assertEqual(by["OK"]["d"]["add_new"], [2, 1])
        self.assertEqual(by["STEP"]["d"]["add_chk"][-1], "step")  # rose by 1 but the candle read 80
        self.assertEqual(by["FELL"]["d"]["add_chk"][-1], "fell")
        self.assertEqual({(x["sym"], x["code"]) for x in d["quality"][-1]["bars_chk"]}, {("STEP", "step"), ("FELL", "fell")})

    def test_count_covers_missed_scans(self):
        # scans at candle 4 and candle 7: candles 5 and 6 were never uploaded
        d, by = self.day([("10:15", {"X": (1, 40, 0, 2, 0)}), ("11:00", {"X": (2, 130, 0, 4, 0)})])
        x = by["X"]["d"]
        self.assertEqual((x["add_k"][-1], x["ev_den"][-1], x["ev_obs"][-1]), (4, 7, 2))
        self.assertEqual((x["add_new"][-1], x["add_gap"][-1]), (2, 1))  # one in 11:00's candle, one somewhere in 10:15-10:45
        self.assertIsNone(x["add_chk"][-1])

    def test_four_readings(self):
        times = ["09:30", "09:45", "10:00", "10:15", "10:30", "10:45", "11:00", "11:15"]
        rows = []
        for i, t in enumerate(times):
            n = i + 1
            rows.append((t, {
                "SHOCK": (1.0, 320 if n == 2 else 30, 0, 1 if n >= 2 else 0, 0),          # one big one, nothing else
                "STEADY": (0.5 + 0.1 * n, 105, 0, n, 0),                               # every candle just above average
                "UNWIND": (2.0 - 0.3 * max(0, n - 4), 0, 130 if n > 4 else 0, 0, max(0, n - 4)),  # cuts pile up late
            }))
        d, by = self.day(rows)
        self.assertTrue(by["SHOCK"]["d"]["pat_shock"][-1])
        self.assertFalse(by["SHOCK"]["d"]["pat_steady"][-1])
        self.assertTrue(by["STEADY"]["d"]["pat_steady"][-1])
        self.assertTrue(by["STEADY"]["d"]["pat_conv"][-1])  # OI % up and 4 more unusual additions in the last 4 candles
        self.assertEqual(by["STEADY"]["d"]["win_from"][-1], 4)
        self.assertFalse(by["SHOCK"]["d"]["pat_conv"][-1])
        self.assertTrue(by["UNWIND"]["d"]["pat_unw"][-1])
        self.assertEqual(by["UNWIND"]["d"]["win_dred"][-1], 4)

    def test_auto_registered_bar_columns_move_to_the_registry_key(self):
        ingest.ingest(self.conn, self.cfg, date="2026-11-27", time="14:45", timeframe=15, text=V205_SAMPLE)
        with self.conn:  # pretend these scans were stored before the registry knew the two columns
            for k in ("oi_added_bars", "oi_reduced_bars"):
                self.conn.execute("INSERT INTO metric(key, label, kind, aliases, description, sort_order, builtin, first_seen) "
                                  f"VALUES ('x_{k}', ?, 'number', ?, '', 1000, 0, '')", (k.replace("_", " "), f'["{k.replace("_", " ")}"]'))
                self.conn.execute(f"UPDATE observation SET metric = 'x_{k}' WHERE metric = '{k}'")
        self.assertEqual(ingest.migrate_metrics(self.conn, self.cfg), 1)
        v = self.conn.execute("SELECT value FROM observation WHERE metric = 'oi_added_bars' AND symbol = 'SHRIRAMFIN'").fetchone()
        self.assertEqual(v[0], 19)
        self.assertIsNone(self.conn.execute("SELECT 1 FROM metric WHERE key = 'x_oi_added_bars'").fetchone())

    def test_demo_follows_the_205_layout_and_passes_the_cross_check(self):
        from sdash import demo
        demo.load_demo(self.conn, self.cfg)
        day = analytics.build_day(self.conn, "demo", "2026-11-26", self.cfg)
        self.assertTrue(all(q["bars_chk"] == [] for q in day["quality"]))
        self.assertEqual(day["quality"][-1]["bars_src"], 161)
        self.assertFalse(any("ov_fut_pct" in s["m"] for s in day["stocks"]))


def make_xlsx(tsv: str) -> bytes:
    rows = [ln.split("\t") for ln in tsv.strip().split("\n")]
    def col(i):
        s = ""
        i += 1
        while i:
            i, r = divmod(i - 1, 26)
            s = chr(65 + r) + s
        return s
    from xml.sax.saxutils import escape
    sheet = ['<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>']
    for ri, r in enumerate(rows, 1):
        sheet.append(f'<row r="{ri}">')
        for ci, v in enumerate(r):
            ref = f"{col(ci)}{ri}"
            if v == "":
                continue
            try:
                float(v)
                sheet.append(f'<c r="{ref}"><v>{v}</v></c>')
            except ValueError:
                sheet.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(v)}</t></is></c>')
        sheet.append("</row>")
    sheet.append("</sheetData></worksheet>")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("xl/workbook.xml", '<?xml version="1.0"?><workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="S" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr("xl/_rels/workbook.xml.rels", '<?xml version="1.0"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr("xl/worksheets/sheet1.xml", "".join(sheet))
    return buf.getvalue()


if __name__ == "__main__":
    unittest.main()
