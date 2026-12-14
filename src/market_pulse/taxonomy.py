"""One list of sector and industry names for the whole app.

- Names: NSE's own sector and industry names, read from config/nse_industries.csv (industry_code -> sector,
  industry). Stocks are placed with config/stock_reference.csv (symbol -> industry_code).
- Short codes: the approved code of each NSE sector, in legacy_reference/config.json "sector_codes". Every chip,
  chart label and export uses this code; sentences and tooltips use the full NSE name.
- No classification: a stock without a known industry code is "Unmapped" (code UNMP) everywhere. Older stored
  rows may still say "Unclassified"; is_unmapped() treats both the same.
"""
from __future__ import annotations

import csv
import json
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CODES_FILE = Path(__file__).with_name("web") / "legacy_reference" / "config.json"
UNMAPPED = "Unmapped"
_UNMAPPED_SPELLINGS = frozenset({"unmapped", "unclassified"})


def is_unmapped(value) -> bool:
    """True for a missing group name or either spelling of "no classification"."""
    return not isinstance(value, str) or not value.strip() or value.strip().casefold() in _UNMAPPED_SPELLINGS


@lru_cache(maxsize=1)
def nse_industries() -> dict[str, tuple[str, str]]:
    """industry_code -> (sector, industry), exactly as NSE names them."""
    with (ROOT / "config/nse_industries.csv").open(newline="", encoding="utf-8-sig") as file:
        return {row["industry_code"]: (row["sector"], row["industry"]) for row in csv.DictReader(file)}


def nse_sectors() -> list[str]:
    """Every NSE sector name, sorted."""
    return sorted({sector for sector, _ in nse_industries().values()})


def sector_codes() -> dict[str, str]:
    """NSE sector name -> approved short code (re-read each call: the file can be edited while the app runs)."""
    return json.loads(CODES_FILE.read_text(encoding="utf-8-sig")).get("sector_codes", {})
