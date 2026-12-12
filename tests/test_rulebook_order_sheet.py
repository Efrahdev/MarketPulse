"""Step 15: the evening order sheet, its engine version, the 23:59 IST freeze and the checklist."""
import datetime as dt
import json
import sys
import tempfile
import unittest
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests"))

from market_pulse.rulebook import hashing  # noqa: E402
from market_pulse.rulebook.live import order_sheet as O, portfolio as P  # noqa: E402
from test_rulebook_portfolio import DAY0, snap  # noqa: E402

IST = hashing.IST


def evening(**kw):
    e = P.Engine(1_000_000)
    s = snap(0, **kw)
    return e.evening(s), s


class Payload(unittest.TestCase):
    def test_payload_carries_the_decision_orders_and_ranked_list(self):
        sheet, s = evening()
        body = O.payload(sheet, s, labels={"S0": {"h60": "established"}}, watch=["S7"],
                         sizes={"S0": {"loss_fraction": 0.083}})
        self.assertEqual(body["engine"], O.engine_version())
        self.assertEqual(body["decision"]["binding"], sheet.allowed.binding)
        self.assertEqual(len(body["orders"]), 3)
        self.assertEqual(body["orders"][0]["loss_fraction"], 0.083)
        self.assertEqual(body["orders"][0]["planned_value"], body["orders"][0]["shares"] * 100.0)
        self.assertEqual(body["ranked"][0]["h60"], "established")
        self.assertEqual(body["watch"], ["S7"])
        self.assertEqual(hashing.sha256_hex(body), hashing.sha256_hex(json.loads(hashing.canonical_json(body))))

    def test_same_inputs_give_the_same_hash(self):
        a, sa = evening()
        b, sb = evening()
        self.assertEqual(hashing.sha256_hex(O.payload(a, sa)), hashing.sha256_hex(O.payload(b, sb)))

    def test_engine_version_changes_with_any_setting(self):
        v = O.engine_version()
        from market_pulse.rulebook.live import sizing
        old = sizing.RISK_BUDGET
        try:
            sizing.RISK_BUDGET = 0.006
            self.assertNotEqual(O.engine_version(), v)
        finally:
            sizing.RISK_BUDGET = old
        self.assertEqual(O.engine_version(), v)


class Freeze(unittest.TestCase):
    def setUp(self):
        self.con = duckdb.connect()
        sheet, s = evening()
        self.body = O.payload(sheet, s)
        self.day = DAY0

    def at(self, h, m):
        return dt.datetime.combine(self.day, dt.time(h, m), tzinfo=IST)

    def test_nightly_freeze_on_time_is_stored_once_and_verifies(self):
        with tempfile.TemporaryDirectory() as d:
            out = O.freeze(self.con, self.body, self.day, at=self.at(21, 30), folder=Path(d))
            self.assertTrue(out["path"].exists())
            self.assertEqual(out["sha256"], hashing.sha256_hex(json.loads(out["path"].read_text())))
        self.assertTrue(O.verify(self.con, self.day))
        with self.assertRaises(ValueError):
            O.freeze(self.con, self.body, self.day, at=self.at(21, 31))

    def test_nightly_freeze_after_2359_is_refused(self):
        with self.assertRaises(ValueError):
            O.freeze(self.con, self.body, self.day, at=self.at(23, 59))
        self.assertFalse(O.verify(self.con, self.day))

    def test_replay_is_marked_as_replay_not_as_live(self):
        late = dt.datetime(2026, 12, 12, 10, 0, tzinfo=IST)
        out = O.freeze(self.con, self.body, self.day, kind="replay", at=late)
        kind = self.con.execute("SELECT kind FROM rb.run WHERE run_id = ?", [out["run_id"]]).fetchone()[0]
        self.assertEqual(kind, "replay")

    def test_tampered_payload_fails_verification(self):
        O.freeze(self.con, self.body, self.day, at=self.at(20, 0))
        self.con.execute("UPDATE rb.freeze SET payload_json = replace(payload_json, '\"S0\"', '\"S9\"')")
        self.assertFalse(O.verify(self.con, self.day))


class Checklist(unittest.TestCase):
    def test_lines_follow_the_rulebook_order(self):
        sheet, s = evening()
        lines = O.checklist(sheet, s)
        self.assertTrue(lines[0].startswith("Data: loaded"))
        self.assertIn("allowed", lines[3])
        self.assertTrue(lines[-1].startswith("Freeze"))

    def test_missing_data_means_no_new_buys_but_exits_still_run(self):
        e = P.Engine(1_000_000)
        e.evening(snap(0))
        e.open_session(1, DAY0 + dt.timedelta(days=1), {i: (100.0, 101.0, 99.0, 100.0) for i in snap(0).close})
        s = snap(1, close={i: (85.0 if i == "S0" else 100.0) for i in snap(0).close})
        s.data_ok = False
        sheet = e.evening(s)
        self.assertEqual([o.side for o in sheet.orders], ["sell"])           # the disaster exit still fires
        self.assertIn(("*", "data missing: no new buys tonight, exits still run"), sheet.skipped)
        self.assertIn("data missing", O.checklist(sheet, s)[0])


if __name__ == "__main__":
    unittest.main()
