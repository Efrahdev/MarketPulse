"""scripts/atlas_latest_check.py: latest-freeze counts read from a published body equal the kernels' own counts."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts"), str(ROOT / "tests")]

import atlas_latest_check as chk  # noqa: E402
from market_pulse.intelligence import atlas, atlas_inputs  # noqa: E402
from test_atlas import synthetic  # noqa: E402


class LatestCheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = synthetic()
        cls.raw = atlas.encode(atlas.build(cls.m, effective=atlas_inputs.effective_time))
        cls.P = json.loads(cls.raw)

    def test_counts_equal_the_kernels(self):
        L, R, _ = atlas.compute(self.m)
        t = len(self.m.sessions) - 1
        e = np.asarray(self.m.eligible, bool)[t]
        lk, rk = e & np.isin(L.state[t], atlas.KNOWN), e & np.isin(R.state[t], atlas.KNOWN)
        got = chk.counts(self.P)
        self.assertEqual(got["session"], str(self.m.sessions[t]))
        self.assertEqual(got["eligible"], int(e.sum()))
        self.assertEqual((got["L"], got["R"], got["paired"]), (int(lk.sum()), int(rk.sum()), int((lk & rk).sum())))
        self.assertEqual(got["L_positive"], int((e & (L.state[t] == "positive")).sum()))
        self.assertEqual(got["sectors"], sum(1 for p in self.P["sector_points"].values() if p[-1]["q"]))

    def test_expect_pass_fail_and_bad_arguments(self):
        got = chk.counts(self.P)
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "body.json"
            f.write_bytes(self.raw)
            ok = f"session={got['session']},eligible={got['eligible']},L={got['L']},R={got['R']},paired={got['paired']}"
            self.assertEqual(chk.main(["--body", str(f), "--expect", ok]), 0)
            self.assertEqual(chk.main(["--body", str(f), "--expect", f"eligible={got['eligible'] + 1}"]), 1)
            self.assertEqual(chk.main(["--body", str(f), "--expect", "nonsense=1"]), 2)
            self.assertEqual(chk.main(["--body", str(f)]), 0)


if __name__ == "__main__":
    unittest.main()


class FromDatabase(unittest.TestCase):
    """--db: an existing non-live file, opened read-only, through the producer's own code (stubbed DuckDB here)."""

    def test_reads_only_and_counts_the_latest_only_map(self):
        import types
        from market_pulse.intelligence import atlas_warmstart
        opened, m = [], synthetic()

        class Conn:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        fake = types.ModuleType("duckdb")
        fake.connect = lambda path, read_only=False: opened.append((path, read_only)) or Conn()
        real_inputs, real_mod = atlas_warmstart.inputs, sys.modules.get("duckdb")
        atlas_warmstart.inputs = lambda conn, through, **kw: (m, None)
        sys.modules["duckdb"] = fake
        try:
            with tempfile.TemporaryDirectory() as d:
                db = Path(d) / "market_pulse_20261214.duckdb"
                db.write_bytes(b"")
                P = json.loads(chk.from_db(db, m.sessions[-1]))
                self.assertEqual(opened, [(str(db), True)])
                self.assertEqual(len(P["freezes"]), 1)
                full = json.loads(atlas.encode(atlas.build(m)))
                self.assertEqual(chk.counts(P), chk.counts(full))
                live = Path(d) / "database" / "market_pulse.duckdb"
                live.parent.mkdir()
                live.write_bytes(b"")
                self.assertEqual(chk.main(["--db", str(live), "--through", "2026-12-11"]), 2)
                self.assertEqual(chk.main(["--db", str(db)]), 2)                 # --through is required
                self.assertEqual(len(opened), 1)                                   # refusals open nothing
        finally:
            atlas_warmstart.inputs = real_inputs
            if real_mod is None:
                sys.modules.pop("duckdb", None)
            else:
                sys.modules["duckdb"] = real_mod

    def test_roster_hashes_name_the_files_the_producer_reads(self):
        got = chk.roster_files()
        self.assertEqual(set(got), set(chk.ROSTER))
        self.assertTrue(all(len(v) == 16 for v in got.values()))
