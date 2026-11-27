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
        prestige = next(s for s in day["stocks"] if s["sym"] == "PRESTIGE")
        self.assertEqual((prestige["d"]["add_k"][0], prestige["d"]["red_k"][0]), (3, 4))

    def test_blank_oi_is_null_not_zero(self):
        ingest.ingest(self.conn, self.cfg, date="2026-11-26", time="12:15", timeframe=15, text=REAL)
        v = self.conn.execute("SELECT value, raw FROM observation WHERE symbol='IEX' AND metric='oi_pct'").fetchone()
        self.assertEqual(v, (None, ""))
        z = self.conn.execute("SELECT value FROM observation WHERE symbol='360ONE' AND metric='oi_added_freq'").fetchone()
        self.assertEqual(z[0], 0.0)

    def test_denominator_warning(self):
        res = ingest.ingest(self.conn, self.cfg, date="2026-11-26", time="12:00", timeframe=15, text=REAL)
        self.assertTrue(any("fit 12 candles" in w for w in res["warnings"]), res["warnings"])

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
