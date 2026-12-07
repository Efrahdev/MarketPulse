"""Refresh the modern stock reference from NSE equity quotes."""
import argparse
import csv
import json
import os
from pathlib import Path
import sys
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode

import requests

CONFIG = Path(__file__).resolve().parents[1] / "config"
NSE = "https://betanseapi.nseindia.com"
QUOTE = NSE + "/api/NextApi/apiClient/GetQuoteApi"
# The live quote feed omits commas in these published hierarchy labels.
SECTOR_LABELS = {"Oil Gas & Consumable Fuels": "Oil, Gas & Consumable Fuels"}
INDUSTRY_LABELS = {
    "Agricultural Commercial & Construction Vehicles": "Agricultural, Commercial & Construction Vehicles",
}
FIELDS = ["symbol", "company", "industry_code", "basic_industry", "nse_source"]


def refresh(symbols):
    target = CONFIG / "stock_reference.csv"
    original = target.read_bytes()
    rows = {row["symbol"]: row for row in csv.DictReader(original.decode("utf-8-sig").splitlines())}
    with (CONFIG / "nse_industries.csv").open(newline="", encoding="utf-8") as file:
        codes = {(r["sector"], r["industry"]): r["industry_code"] for r in csv.DictReader(file)}
    if not symbols:
        symbols = json.loads((CONFIG / "universe.json").read_text(encoding="utf-8-sig"))["stocks"]

    failures = []
    updated = 0
    with requests.Session() as session:
        session.headers.update({"User-Agent": "Mozilla/5.0", "Referer": NSE + "/"})
        for symbol in dict.fromkeys(symbols):
            try:
                params = {"functionName": "getSymbolData", "marketType": "N", "series": "EQ", "symbol": symbol}
                response = session.get(QUOTE, params=params, timeout=12)
                response.raise_for_status()
                quote = response.json()["equityResponse"][0]
                info = quote["metaData"]
                classification = quote["secInfo"]
                if (info["symbol"], info["series"], info["marketType"]) != (symbol, "EQ", "N"):
                    raise ValueError("NSE returned a different instrument")
                sector = classification["sector"].strip()
                industry = classification["industryInfo"].strip()
                code = codes[SECTOR_LABELS.get(sector, sector), INDUSTRY_LABELS.get(industry, industry)]
                basic = classification["basicIndustry"].strip()
                if not basic or basic in {"-", "NA", "N/A"}:
                    raise ValueError("NSE did not return a basic industry")
            except (requests.RequestException, KeyError, IndexError, TypeError, AttributeError, ValueError) as error:
                failures.append(symbol)
                print(f"{symbol}: {error}", file=sys.stderr)
                continue
            rows[symbol] = {
                "symbol": symbol, "company": info.get("companyName") or rows.get(symbol, {}).get("company", ""),
                "industry_code": code, "basic_industry": basic,
                "nse_source": QUOTE + "?" + urlencode(params),
            }
            updated += 1

    if updated:
        temporary = None
        try:
            with NamedTemporaryFile(mode="w", encoding="utf-8", newline="", dir=CONFIG, delete=False) as file:
                temporary = Path(file.name)
                writer = csv.DictWriter(file, fieldnames=FIELDS)
                writer.writeheader()
                writer.writerows(rows[symbol] for symbol in sorted(rows))
            if target.read_bytes() != original:
                raise RuntimeError("Stock reference changed during refresh. Retry against the latest file.")
            os.replace(temporary, target)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
    print(f"Verified {updated} of {len(set(symbols))} symbols directly against NSE.")
    return 1 if failures else 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("symbols", nargs="*", type=str.upper, help="Defaults to the configured stock universe.")
    try:
        sys.exit(refresh(parser.parse_args().symbols))
    except (requests.RequestException, RuntimeError) as error:
        sys.exit(f"NSE classification refresh failed: {error}")
