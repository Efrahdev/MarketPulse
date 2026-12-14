"""Tracker item 22: Kite one-minute price and OI are kept forever at one-minute grain; coarser views are derived."""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src" / "market_pulse"
REMOVE = re.compile(r"(DELETE\s+FROM|TRUNCATE(\s+TABLE)?|DROP\s+TABLE(\s+IF\s+EXISTS)?|ALTER\s+TABLE)\s+market\.bars_1m\b",
                    re.IGNORECASE)
COARSE = re.compile(r"CREATE\s+(OR\s+REPLACE\s+)?TABLE\s+(IF\s+NOT\s+EXISTS\s+)?market\.bars_(?!1m\b)", re.IGNORECASE)


class Policy(unittest.TestCase):
    def test_the_written_policy_is_permanent_with_no_eviction(self):
        p = json.loads((ROOT / "config/storage_policy.json").read_text(encoding="utf-8"))
        self.assertEqual(p["base_interval_minutes"], 1)
        self.assertEqual(p["minute_retention"], "permanent")
        self.assertIs(p["automatic_eviction_enabled"], False)
        self.assertIn("open_interest", p["market_fields"])

    def test_no_code_removes_or_rewrites_stored_minutes(self):
        files = [*SRC.rglob("*.py"), *SRC.rglob("*.sql"), *(ROOT / "scripts").rglob("*.py")]
        for f in files:
            text = f.read_text(encoding="utf-8", errors="replace")
            hit = REMOVE.search(text)
            self.assertIsNone(hit, f"{f.relative_to(ROOT)}: {hit and hit.group(0)}")

    def test_no_coarser_interval_is_stored_as_a_second_copy(self):
        for f in [*SRC.rglob("*.py"), *SRC.rglob("*.sql")]:
            hit = COARSE.search(f.read_text(encoding="utf-8", errors="replace"))
            self.assertIsNone(hit, f"{f.relative_to(ROOT)}: {hit and hit.group(0)}")


if __name__ == "__main__":
    unittest.main()
