"""Track B: the receipt-query timing tool runs, and its two modes agree on what they decide."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

try:
    import duckdb
except ImportError:  # pragma: no cover
    duckdb = None


@unittest.skipIf(duckdb is None, "duckdb is not installed")
class Bench(unittest.TestCase):
    def test_small_build_and_measure(self):
        from market_pulse.rulebook import bench_receipts as B, universe as U
        con = duckdb.connect()
        days = B.build(con, symbols=40, sessions=60, surveillance=4)
        rep = B.measure(con, days, evenings=5, universe=20, panel_length=len(days))
        self.assertEqual(rep["rows"]["rb.price_band"], 40 * 60)
        self.assertGreater(rep["rows"]["rb.revision"], 0)
        for mode in ("deadline", "latest"):
            self.assertGreater(rep["timing"][mode]["median_seconds"], 0)
        # a band revised the morning after: the evening saw the old band, the latest read sees the new one
        key = con.execute("SELECT CAST(json_extract_string(row_key, '$.snapshot_date') AS DATE), "
                          "json_extract_string(row_key, '$.symbol') FROM rb.revision LIMIT 1").fetchone()
        from market_pulse.rulebook import hashing, receipts
        by = hashing.deadline(key[0])
        where, prm = "snapshot_date = ? AND symbol = ?", [key[0], key[1]]
        sql, ps = receipts.as_of("rb.price_band", by, where=where, params=prm)
        self.assertEqual(con.execute(f"SELECT band_pct, evidence FROM {sql} x", ps).fetchone(),
                         (20.0, receipts.POINT_IN_TIME))
        sql, ps = receipts.as_of("rb.price_band", None, where=where, params=prm)
        self.assertEqual(con.execute(f"SELECT band_pct FROM {sql} x", ps).fetchone()[0], 10.0)
        r = U.restrict_from_db(con, days, unknown="allow")
        r(key[0], [key[1]])
        self.assertEqual(r.evidence[key[0]]["rb.price_band"][(str(key[0]), key[1], "EQ")], receipts.POINT_IN_TIME)

if __name__ == "__main__":
    unittest.main()
