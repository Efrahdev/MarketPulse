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
