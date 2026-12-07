"""Compare a TradingView CSV against the local JSON API without importing its rows."""
import argparse
import csv
from datetime import datetime
import json
from math import isclose
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import ProxyHandler, build_opener

SCREENER_FIELDS = {
    "VWAP": 0.000001, "Close": 0.01, "PD close": 0.01,
    "PD VWAP": 0.01, "PD high": 0.01, "PD low": 0.01,
    "Candle open": 0.01, "Candle high": 0.01, "Candle low": 0.01,
}


def number(value):
    if value is None:
        return None
    value = str(value).strip().replace("−", "-").replace(",", "")
    if value in ("", "-", "—", "NaN", "na", "None"):
        return None
    scales = {"K": 1e3, "M": 1e6, "B": 1e9}
    if value[-1:].upper() in scales:
        return float(value[:-1]) * scales[value[-1].upper()]
    return float(value.removesuffix("%"))


def reference_key(row, interval):
    for field in ("Scan ID", "Candle ID"):
        if row.get(field):
            return int(number(row[field]))
    for field in ("time", "Time"):
        if row.get(field):
            raw = row[field]
            from datetime import timezone, timedelta
            ist = timezone(timedelta(hours=5, minutes=30))
            try:
                time = datetime.fromtimestamp(float(raw), ist)
            except ValueError:
                time = datetime.fromisoformat(raw)
                if time.tzinfo is None:
                    raise ValueError("TradingView timestamp needs UNIX seconds or an explicit offset.")
                time = time.astimezone(ist)
            return int(time.strftime("%y%m%d%H%M") + f"{interval:02d}")
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("instrument", help="Local chart instrument ID, for example NSE:SBIN")
    parser.add_argument("--interval", type=int, default=5)
    parser.add_argument("--port", type=int, default=8766)
    parser.add_argument("--dataset", choices=("screener", "first", "tracker", "footprint", "export", "footprintTest"),
                        default="screener")
    args = parser.parse_args()
    query = urlencode({"instrument": args.instrument, "interval": args.interval})
    with build_opener(ProxyHandler({})).open(f"http://127.0.0.1:{args.port}/api/chart?{query}", timeout=30) as api:
        bars = json.load(api)["bars"]
    actual = {int(b["screener"]["Scan ID"]): b for b in bars
              if b["closed"] and not b["provisional"] and "Scan ID" in b["screener"]}
    matched = checked = missing = differences = 0
    examples = []
    symbol = args.instrument.split(":", 1)[-1].replace("-", "_")
    with args.reference.open(newline="", encoding="utf-8-sig") as file:
        for row in csv.DictReader(file):
            exported = (row.get("Symbol") or row.get("Ticker") or symbol).split(":", 1)[-1].replace("-", "_")
            if exported != symbol:
                continue
            key = reference_key(row, args.interval)
            bar = actual.get(key)
            if bar is None:
                missing += 1
                continue
            matched += 1
            for field, value in bar.get(args.dataset, {}).items():
                if field not in row:
                    continue
                try:
                    expected, local = number(row[field]), number(value)
                except ValueError:
                    continue
                if expected is None and local is None:
                    continue
                checked += 1
                if expected is None or local is None or not isclose(expected, local, rel_tol=0,
                        abs_tol=SCREENER_FIELDS.get(field, 0.005) if args.dataset == "screener" else 0.05):
                    differences += 1
                    if len(examples) < 25:
                        examples.append({"timestamp_id": key, "field": field, "tradingview": expected, "kite": local})
    print(json.dumps({"matched_closed_historical_bars": matched, "field_values_compared": checked,
                      "reference_rows_without_kite_bar": missing, "differences": differences,
                      "first_differences": examples}, indent=2))
    return int(not matched or not checked or bool(missing or differences))


if __name__ == "__main__":
    raise SystemExit(main())
