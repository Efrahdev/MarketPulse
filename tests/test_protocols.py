"""Plan step B5: the H40 protocol is registered before plan step A2 passes, and frozen."""
from datetime import datetime
import json
from pathlib import Path
import shutil
import sys
import tempfile
from unittest import TestCase
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.backtest import evidence, protocols  # noqa: E402


class Frozen(TestCase):
    def test_the_file_is_the_pinned_protocol(self):
        for key in protocols.PINNED:
            self.assertEqual(protocols.check(key), protocols.PINNED[key], key)

    def test_any_edit_is_refused(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        body = protocols.load("h40_v1")
        body["signal"]["names"] = 8
        (folder / "h40_v1.json").write_text(json.dumps(body), encoding="utf-8")
        with patch.object(protocols, "FOLDER", folder):
            with self.assertRaises(ValueError):
                protocols.check("h40_v1")
            with self.assertRaises(ValueError):
                protocols.hypothesis("h40_v1")

    def test_a_note_is_not_part_of_the_protocol(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        body = protocols.load("h40_v1")
        body["_about"] = "a reworded note"
        (folder / "h40_v1.json").write_text(json.dumps(body, indent=1), encoding="utf-8")
        with patch.object(protocols, "FOLDER", folder):
            self.assertEqual(protocols.check("h40_v1"), protocols.PINNED["h40_v1"])

    def test_what_the_plan_registers(self):
        p = protocols.load("h40_v1")
        self.assertIn("cash", p["instrument"])
        self.assertEqual(p["signal"]["names"], 7)
        self.assertIn("fifth session", p["execution"]["exit"])
        self.assertIn("B3", p["execution"]["rule"])
        self.assertIn("finite capital", p["capital"]["rule"])
        names = {b["name"] for b in p["baselines"]}
        self.assertEqual(names, {"equal weight", "20-day momentum", "sector-matched", "sector-neutral",
                                 "volatility-matched", "leadership alone", "immediate versus delayed entry"})
        self.assertIn("A2", p["evidence_window"]["first_observation"])
        self.assertIn("15 Dec 2026", p["evidence_window"]["development"])


class Registration(TestCase):
    def test_registering_is_idempotent_and_a_changed_definition_is_refused(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        ledger = evidence.Ledger(folder / "ledger.duckdb")
        now = datetime(2026, 12, 15, 23, 0)
        first = protocols.register(ledger, now)
        self.assertEqual(protocols.register(ledger, now), first)
        h = protocols.hypothesis("h40_v1")
        self.assertIn(protocols.PINNED["h40_v1"], h.data)
        changed = evidence.Hypothesis(h.name, h.kind, (5, 10), h.side, h.rationale, h.data)
        with self.assertRaises(ValueError):
            ledger.register(changed, now)
