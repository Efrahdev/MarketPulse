"""Step 3: history backfill tooling (format mapping, loading, short sessions, coverage). Offline only."""
import datetime as dt
import io
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

import pandas as pd

import rulebook_fixtures as fx
from market_pulse.nse import download
from market_pulse.rulebook import backfill as bf

D = dt.date(2023, 12, 11)
OLD_CASH = """SYMBOL,SERIES,OPEN,HIGH,LOW,CLOSE,LAST,PREVCLOSE,TOTTRDQTY,TOTTRDVAL,TIMESTAMP,TOTALTRADES,ISIN,
RELIANCE,EQ,2400,2420,2390,2410.5,2411,2400,1000000,2410500000,11-DEC-2023,50000,INE002A01018,
RELIANCE,BL,2400,2400,2400,2400,2400,2400,10,24000,11-DEC-2023,1,INE002A01018,
TINY,BE,10,10,9,9.5,9.5,10,100,950,11-DEC-2023,3,INE000Z01019,
"""
OLD_FO = """INSTRUMENT,SYMBOL,EXPIRY_DT,STRIKE_PR,OPTION_TYPE,OPEN,HIGH,LOW,CLOSE,SETTLE_PR,CONTRACTS,VAL_INLAKH,OPEN_INT,CHG_IN_OI,TIMESTAMP,
FUTSTK,RELIANCE,28-Dec-2023,0,XX,2410,2430,2400,2420,2420,5000,30250.5,25000000,500000,11-DEC-2023,
FUTSTK,RELIANCE,25-Jan-24,0,XX,2420,2440,2410,2430,2430,100,1215,2000000,10000,11-DEC-2023,
OPTSTK,RELIANCE,28-Dec-2023,2500,CE,10,12,9,11,11,300,0,900000,1000,11-DEC-2023,
FUTIDX,NIFTY,28-Dec-2023,0,XX,21000,21100,20900,21050,21050,9000,0,12000000,0,11-DEC-2023,
Updated on 12-DEC-2023
"""


def zipped(name, text):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(name, text)
    return buf.getvalue()


class FormatTests(unittest.TestCase):
    def test_old_cash_maps_into_udiff_columns(self):
        df = bf.old_cash_frame(bf._old_rows(OLD_CASH), D)
        self.assertEqual(len(df), 3)
        r = df[(df.tckr_symb == "RELIANCE") & (df.scty_srs == "EQ")].iloc[0]
        self.assertEqual(r.cls_pric, 2410.5)
        self.assertEqual(r.prvs_clsg_pric, 2400)
        self.assertEqual(r.ttl_tradg_vol, 1_000_000)
        self.assertEqual(r["isin"], "INE002A01018")
        self.assertEqual(df.fin_instrm_id.nunique(), 3)   # EQ and BL rows of one ISIN stay apart

    def test_old_fo_maps_types_units_and_skips_footer(self):
        df = bf.old_fo_frame(bf._old_rows(OLD_FO), D)
        self.assertEqual(len(df), 4)                     # the "Updated" footer is not a row
        fut = df[(df.fin_instrm_tp == "STF") & (df.xpry_dt == dt.date(2023, 12, 28))].iloc[0]
        self.assertTrue(pd.isna(fut.optn_tp))
        self.assertTrue(pd.isna(fut.strk_pric))
        self.assertAlmostEqual(fut.ttl_trf_val, 30250.5e5)  # lakhs to rupees
        self.assertEqual(fut.opn_intrst, 25_000_000)
        self.assertTrue(dt.date(2024, 1, 25) in set(df.xpry_dt))  # two-digit year read correctly
        self.assertEqual(set(df.fin_instrm_tp), {"STF", "STO", "IDF"})
        self.assertTrue(df.new_brd_lot_qty.isna().all())      # unknown in old files, not invented
        self.assertEqual(df.fin_instrm_id.nunique(), 4)

    def test_date_check_inside_the_file(self):
        body = zipped("cm11DEC2023bhav.csv", OLD_CASH)
        bf.chk_old(body, D, None)
        with self.assertRaises(download.CheckFailed):
            bf.chk_old(body, dt.date(2023, 12, 12), None)

    def test_eras_and_parity_day(self):
        self.assertEqual([s.key for s in bf.sources_for(D)][:2], ["cash_bhavcopy_old", "fo_bhavcopy_old"])
        self.assertEqual([s.key for s in bf.sources_for(bf.UDIFF_FROM)][:2], ["cash_bhavcopy", "fo_bhavcopy"])
        parity = [s.key for s in bf.sources_for(bf.PARITY_DAY)]
        self.assertIn("cash_bhavcopy", parity)
        self.assertEqual(parity[0], "cash_bhavcopy_old")
        self.assertEqual(bf.OLD_CASH.url_path(D), "/content/historical/EQUITIES/2023/DEC/cm11DEC2023bhav.csv.zip")
        self.assertEqual(bf.OLD_FO.url_path(D), "/content/historical/DERIVATIVES/2023/DEC/fo11DEC2023bhav.csv.zip")

    def test_candidate_days_add_weekend_sessions(self):
        cfg = bf.session_config()
        days = bf.candidate_days(dt.date(2024, 1, 19), dt.date(2024, 1, 22), cfg)
        self.assertEqual(days, [dt.date(2024, 1, 19), dt.date(2024, 1, 20), dt.date(2024, 1, 22)])
        days = bf.candidate_days(dt.date(2023, 11, 10), dt.date(2023, 11, 13), cfg)
        self.assertIn(dt.date(2023, 11, 12), days)            # Sunday Muhurat

    def test_parity_compares_matched_rows(self):
        old = bf.old_cash_frame(bf._old_rows(OLD_CASH), D)
        new = old.copy()
        new.loc[new.tckr_symb == "TINY", "cls_pric"] = 9.6
        result = bf.parity(old, new)
        self.assertEqual(result["matched"], 3)
        self.assertAlmostEqual(result["worst_abs_difference"]["cls_pric"], 0.1)


@unittest.skipIf(fx.duckdb is None, "duckdb not installed")
class LoadTests(unittest.TestCase):
    def test_old_files_load_into_raw_tables(self):
        con = fx.fresh_db()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "cash_bhavcopy_old" / "2023-12").mkdir(parents=True)
            (root / "fo_bhavcopy_old" / "2023-12").mkdir(parents=True)
            (root / "cash_bhavcopy_old" / "2023-12" / "cm11DEC2023bhav.csv.zip").write_bytes(
                zipped("cm11DEC2023bhav.csv", OLD_CASH))
            (root / "fo_bhavcopy_old" / "2023-12" / "fo11DEC2023bhav.csv.zip").write_bytes(
                zipped("fo11DEC2023bhav.csv", OLD_FO))
            first = bf.load_range(con, D, D, folder_root=root)
            again = bf.load_range(con, D, D, folder_root=root)
        self.assertEqual(first["cash_bhavcopy_old"]["loaded"], 1)
        self.assertEqual(first["fo_bhavcopy_old"]["loaded"], 1)
        self.assertEqual(again["cash_bhavcopy_old"], {"loaded": 0, "already": 1, "failed": 0})
        self.assertEqual(con.execute("SELECT count(*) FROM raw.cash_bhavcopy_1d").fetchone()[0], 3)
        self.assertEqual(con.execute("SELECT count(*) FROM raw.fo_bhavcopy_1d").fetchone()[0], 4)
        self.assertEqual(con.execute("SELECT count(*) FROM meta.file_load WHERE status='loaded' "
                                     "AND received_at IS NULL").fetchone()[0], 0)    # fix 9: the file's own time
        close = con.execute("SELECT cls_pric FROM raw.cash_bhavcopy_1d WHERE tckr_symb='RELIANCE' "
                            "AND scty_srs='EQ'").fetchone()[0]
        self.assertEqual(close, 2410.5)

    def test_wrong_date_inside_is_recorded_not_loaded(self):
        con = fx.fresh_db()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "cash_bhavcopy_old").mkdir(parents=True)
            (root / "cash_bhavcopy_old" / "cm12DEC2023bhav.csv.zip").write_bytes(zipped("x.csv", OLD_CASH))
            result = bf.load_range(con, D, dt.date(2023, 12, 12), folder_root=root)
        self.assertEqual(result["cash_bhavcopy_old"]["failed"], 1)
        self.assertEqual(con.execute("SELECT count(*) FROM raw.cash_bhavcopy_1d").fetchone()[0], 0)
        self.assertEqual(con.execute("SELECT status FROM meta.file_load").fetchone()[0], "failed")


@unittest.skipIf(fx.duckdb is None, "duckdb not installed")
class ShortSessionAndCoverageTests(unittest.TestCase):
    def setUp(self):
        self.con = fx.fresh_db()
        self.days = fx.weekdays(dt.date(2024, 1, 1), 26)
        fx.add_sessions(self.con, self.days)
        for i, d in enumerate(self.days):
            turnover = 2e6 if i == 24 else 1e8        # session 24 looks like a one-hour session
            fx.add_bar(self.con, d, "AAA", 100, 100, turnover=turnover / 2, delivery_qty=50_000)
            fx.add_bar(self.con, d, "BBB", 100, 100, turnover=turnover / 2)
            fx.add_index(self.con, d, "Nifty 500", 20000)

    def test_listed_and_low_turnover_sessions_leave_windows(self):
        cfg = {"short": {self.days[3]: "muhurat"}, "extra": set()}
        result = bf.mark_short_sessions(self.con, cfg)
        self.assertEqual(result["listed"], [self.days[3].isoformat()])
        self.assertEqual([f["date"] for f in result["flagged_by_turnover"]], [self.days[24].isoformat()])
        out = dict(self.con.execute("SELECT trade_date, use_in_analysis FROM ref.trading_day").fetchall())
        self.assertFalse(out[self.days[3]])
        self.assertFalse(out[self.days[24]])
        self.assertTrue(out[self.days[25]])
        seq = self.con.execute("SELECT max(day_seq) FROM ref.trading_day").fetchone()[0]
        self.assertEqual(seq, 24)

    def test_coverage_counts(self):
        bf.mark_short_sessions(self.con, {"short": {}, "extra": set()})
        report = bf.coverage(self.con)
        s = report["summary"]
        self.assertEqual(s["analysis_sessions"], 25)
        self.assertEqual(s["eq_rows_without_delivery_pct"], 50.0)   # BBB never has delivery
        self.assertEqual(s["eq_stocks_per_session"]["median"], 2)
        self.assertEqual(len(s["sessions_without_stock_futures"]), 25)
        self.assertIn("25 analysis sessions", bf.coverage_text(report))


if __name__ == "__main__":
    unittest.main()
