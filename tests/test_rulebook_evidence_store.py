"""Track B.2: restriction evidence snapshots are reused only while nothing an evening can reach has changed, and
always agree with a full recalculation."""
import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

try:
    import duckdb
except ImportError:  # pragma: no cover
    duckdb = None


@unittest.skipIf(duckdb is None, "duckdb is not installed")
class Snapshots(unittest.TestCase):
    def setUp(self):
        from market_pulse.rulebook import bench_receipts as B
        self.tmp = tempfile.TemporaryDirectory()
        self.path = str(Path(self.tmp.name) / "r.duckdb")
        self.con = duckdb.connect(self.path)
        self.days = B.build(self.con, symbols=30, sessions=40, surveillance=6, revised=0.05)
        self.syms = [f"S{i:05d}" for i in range(30)]
        self.evenings = self.days[5:-6]

    def tearDown(self):
        self.con.close()
        self.tmp.cleanup()

    def run_all(self, snapshots=True, con=None, unknown="block"):
        from market_pulse.rulebook import universe as U
        r = U.restrict_from_db(con or self.con, self.days, unknown=unknown, snapshots=snapshots)
        out = {d: r(d, self.syms) for d in self.evenings}
        return out, r

    def test_snapshots_agree_with_a_full_recalculation(self):
        audit, ra = self.run_all(snapshots=False)
        cold, rc = self.run_all()
        warm, rw = self.run_all()
        self.assertEqual(audit, cold)
        self.assertEqual(audit, warm)
        self.assertEqual(ra.evidence, rw.evidence)              # the evidence is restored exactly (G2)
        self.assertEqual(rc.stats(), {"hits": 0, "misses": len(self.evenings)})
        self.assertEqual(rw.stats(), {"hits": len(self.evenings), "misses": 0})

    def test_a_revision_invalidates_only_the_evenings_that_can_reach_it(self):
        from market_pulse.rulebook import events
        self.run_all()
        d = self.evenings[10]
        self.con.execute("UPDATE rb.price_band SET band_pct = 2, received_at = received_at - INTERVAL 1 HOUR "
                         "WHERE snapshot_date = ? AND symbol = 'S00001'", [d])
        again, r = self.run_all()
        reach = {e for e in self.evenings
                 if d <= e <= self.days[min(len(self.days) - 1, self.days.index(d) + events.SNAPSHOT_MAX_AGE)]}
        self.assertEqual(r.stats()["misses"], len(reach))
        self.assertEqual(again, self.run_all(snapshots=False)[0])
        self.assertEqual(again[d]["S00001"].status, "restricted")   # the new band is seen, not the old snapshot

    def test_a_late_backfilled_row_for_an_old_date_is_seen(self):
        """A reconstructed row arriving tonight for an old date changes the old evening's answer (not strict)."""
        self.run_all()
        d = self.evenings[3]
        self.con.execute("INSERT INTO rb.surveillance VALUES (?, 'asm', 'S00007', 'I', now())", [d])
        again, r = self.run_all(unknown="allow")
        audit = self.run_all(snapshots=False, unknown="allow")[0]
        self.assertEqual(again, audit)
        self.assertIn("on the ASM list", again[d]["S00007"].reasons)

    def test_new_data_after_the_panel_leaves_every_snapshot_alone(self):
        self.run_all()
        later = self.days[-1] + dt.timedelta(days=30)
        self.con.execute("INSERT INTO rb.price_band VALUES (?, 'S00001', 'EQ', 5, now())", [later])
        self.con.execute("INSERT INTO rb.event VALUES ('S00002', 'results', ?, ?, ?, 'r', 'f', now())",
                         [later, later, later])
        _, r = self.run_all()
        self.assertEqual(r.stats(), {"hits": len(self.evenings), "misses": 0})

    def test_a_tampered_snapshot_is_ignored(self):
        self.run_all()
        self.con.execute("UPDATE rb.evidence_snapshot SET checks_json = replace(checks_json, '\"clear\"', "
                         "'\"restricted\"')")
        self.assertGreater(self.con.execute("SELECT count(*) FROM rb.evidence_snapshot WHERE checks_json LIKE "
                                            "'%restricted%'").fetchone()[0], 0)
        again, r = self.run_all()
        self.assertEqual(again, self.run_all(snapshots=False)[0])
        self.assertGreater(r.stats()["misses"], 0)

    def test_a_changed_rule_is_a_new_policy(self):
        from market_pulse.rulebook import evidence_store
        self.run_all()
        with mock.patch.object(evidence_store, "policy", return_value="0" * 64):
            _, r = self.run_all()
        self.assertEqual(r.stats()["hits"], 0)

    def test_a_read_only_database_calculates_without_storing(self):
        self.con.close()
        ro = duckdb.connect(self.path, read_only=True)
        try:
            out, r = self.run_all(con=ro)
            self.assertEqual(r.stats()["misses"], len(self.evenings))
            self.assertEqual(out, self.run_all(snapshots=False, con=ro)[0])
        finally:
            ro.close()
            self.con = duckdb.connect(self.path)


if __name__ == "__main__":
    unittest.main()
