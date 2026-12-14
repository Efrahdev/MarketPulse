"""One list of sector and industry names: NSE's names, the approved sector codes, one "no classification" label."""
import csv
import json
from pathlib import Path
import re
import sys
from unittest import TestCase

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse import taxonomy  # noqa: E402
from market_pulse.intelligence import reference, temporal_groups  # noqa: E402
from market_pulse.web import market_view  # noqa: E402


def _rows(name):
    with (ROOT / "config" / name).open(newline="", encoding="utf-8-sig") as file:
        return list(csv.DictReader(file))


class OneNameList(TestCase):
    def test_every_nse_sector_has_one_unique_approved_code(self):
        codes = taxonomy.sector_codes()
        sectors = taxonomy.nse_sectors()
        self.assertEqual(len(sectors), 22)
        self.assertEqual([s for s in sectors if s not in codes], [])
        self.assertEqual(len(set(codes.values())), len(codes), "a code never stands for two sectors")
        self.assertEqual(set(codes) - set(sectors), {taxonomy.UNMAPPED}, "every code names an NSE sector")
        self.assertEqual(codes[taxonomy.UNMAPPED], "UNMP")

    def test_one_label_for_no_classification(self):
        self.assertEqual(taxonomy.UNMAPPED, "Unmapped")
        self.assertEqual(market_view.UNCLASSIFIED, taxonomy.UNMAPPED)
        self.assertEqual(reference.UNCLASSIFIED, taxonomy.UNMAPPED)
        for value in ("Unmapped", "Unclassified", " unclassified ", "", None):
            self.assertTrue(taxonomy.is_unmapped(value), value)
            self.assertFalse(temporal_groups.known(value), value)
        self.assertFalse(taxonomy.is_unmapped("Power"))
        self.assertTrue(temporal_groups.known("Power"))

    def test_no_second_spelling_in_the_code(self):
        found = []
        for path in (ROOT / "src/market_pulse").rglob("*"):
            if path.suffix not in {".py", ".js"} or path.name == "taxonomy.py":
                continue
            text = path.read_text(encoding="utf-8")
            if re.search(r"[\"']Unclassified[\"']", text):
                found.append(str(path.relative_to(ROOT)))
        self.assertEqual(found, [])

    def test_every_tracked_stock_has_an_nse_industry(self):
        industries = taxonomy.nse_industries()
        stocks = json.loads((ROOT / "config/universe.json").read_text(encoding="utf-8-sig"))["stocks"]
        codes = {r["symbol"]: r["industry_code"] for r in _rows("stock_reference.csv")}
        self.assertEqual([s for s in stocks if codes.get(s) not in industries], [])

    def test_server_and_snapshot_name_a_stock_the_same_way(self):
        board = market_view.reference()
        for symbol, c in reference.taxonomy().items():
            self.assertEqual(board[symbol][1:], (c.sector, c.industry), symbol)

    def test_atlas_and_relative_strength_use_the_approved_codes(self):
        js = ROOT / "src/market_pulse/web/static/legacy/js"
        model = (js / "atlas-model.js").read_text(encoding="utf-8")
        self.assertIn("export let SHORT = {};", model)
        self.assertNotIn("'Financials'", model)
        self.assertIn("useSectorCodes(state.meta.config?.sector_codes)", (js / "core.js").read_text(encoding="utf-8"))
