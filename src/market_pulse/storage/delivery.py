"""Import only NSE delivery percentages and verify them against the raw reports."""
import argparse
import csv
from datetime import date, datetime
from decimal import Decimal
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT.parent / "NSE DATA"
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.connectors.kite import collector


def read_delivery(source, as_of):
    source_db = source / "3_database" / "market_pulse.duckdb"
    stocks = json.loads((ROOT / "config/universe.json").read_text(encoding="utf-8-sig"))["stocks"]
    with collector.duckdb.connect(str(source_db), read_only=True) as db:
        db.execute("BEGIN TRANSACTION")
        days = [r[0] for r in db.execute("""
            SELECT trade_date FROM ref.trading_day
            WHERE use_in_analysis AND trade_date <= ?
              AND EXISTS (SELECT 1 FROM clean.stock_eod_1d
                          WHERE trade_date = ref.trading_day.trade_date AND delivery_pct IS NOT NULL)
            ORDER BY trade_date DESC LIMIT 20
        """, [as_of]).fetchall()]
        if len(days) != 20:
            raise ValueError(f"Only {len(days)} eligible sessions in the delivery source.")
        rows = db.execute("""
            SELECT e.trade_date, i.symbol, coalesce(i.tv_symbol, i.symbol), e.delivery_pct
            FROM clean.stock_eod_1d e JOIN ref.instrument i USING (symbol)
            WHERE e.trade_date IN (SELECT unnest(?::DATE[]))
              AND (i.is_fno OR coalesce(i.tv_symbol, i.symbol) IN (SELECT unnest(?::VARCHAR[])))
              AND e.delivery_pct IS NOT NULL
            ORDER BY e.trade_date, i.symbol
        """, [days, stocks]).fetchall()
        db.execute("COMMIT")

    reports = {}
    for day in days:
        name = f"sec_bhavdata_full_{day:%d%m%Y}.csv"
        report = source / "1_source_data/nse_daily/delivery" / f"{day:%Y-%m}" / name
        values = {}
        with report.open(newline="", encoding="utf-8-sig") as file:
            for row in csv.DictReader(file, skipinitialspace=True):
                if datetime.strptime(row["DATE1"].strip(), "%d-%b-%Y").date() != day:
                    raise ValueError(f"Unexpected date in {name}.")
                raw = row["DELIV_PER"].strip()
                if raw not in ("", "-"):
                    values.setdefault(row["SYMBOL"].strip(), set()).add(Decimal(raw))
        reports[day] = name, values

    verified = {}
    aliases = {}
    for day, nse_symbol, symbol, pct in rows:
        name, raw = reports[day]
        pct = Decimal(str(pct)).quantize(Decimal("0.01"))
        if not 0 <= pct <= 100 or pct not in raw.get(nse_symbol, set()):
            raise ValueError(f"Delivery mismatch for {nse_symbol} on {day}: {pct}.")
        aliases[symbol] = nse_symbol
        key = day, symbol
        entry = day, symbol, pct, name
        if key in verified and verified[key] != entry:
            raise ValueError(f"Conflicting delivery percentages for {symbol} on {day}.")
        verified[key] = entry
    if {row[0] for row in verified.values()} != set(days):
        raise ValueError("One or more requested sessions has no verified delivery percentages.")
    return days, list(verified.values()), set(stocks), aliases


def save_delivery(db, days, rows, aliases):
    db.execute("BEGIN")
    try:
        db.execute("""CREATE TABLE IF NOT EXISTS market.delivery_sessions (
            trade_date DATE PRIMARY KEY)""")
        db.execute("""CREATE TABLE IF NOT EXISTS market.delivery_pct (
            trade_date DATE NOT NULL, symbol VARCHAR NOT NULL, pct DECIMAL(5,2) NOT NULL
                CHECK (pct BETWEEN 0 AND 100), source_file VARCHAR NOT NULL,
            PRIMARY KEY (trade_date, symbol))""")
        db.executemany("INSERT OR IGNORE INTO market.delivery_sessions VALUES (?)", [(d,) for d in days])
        db.executemany("INSERT OR REPLACE INTO market.delivery_pct VALUES (?,?,?,?)", rows)
        db.execute("""CREATE TABLE IF NOT EXISTS market.delivery_symbol_map (
            source_symbol VARCHAR PRIMARY KEY, nse_symbol VARCHAR NOT NULL)""")
        db.executemany("INSERT OR REPLACE INTO market.delivery_symbol_map VALUES (?, ?)", list(aliases.items()))
        db.execute("""CREATE OR REPLACE VIEW market.delivery_average_20d AS
            WITH sessions AS (
                SELECT trade_date FROM market.delivery_sessions ORDER BY trade_date DESC LIMIT 20
            )
            SELECT m.nse_symbol AS symbol, count(*) AS observations, min(p.trade_date) AS first_observation,
                   max(p.trade_date) AS last_observation,
                   CASE WHEN count(*) = 20 THEN avg(p.pct)::DECIMAL(7,4) END AS average_pct
            FROM market.delivery_pct p JOIN sessions USING (trade_date)
            JOIN market.delivery_symbol_map m ON p.symbol = m.source_symbol
            GROUP BY m.nse_symbol""")
        expected = {}
        for _, symbol, pct, _ in rows:
            expected.setdefault(aliases[symbol], []).append(pct)
        averages = db.execute("""SELECT m.nse_symbol, count(*),
            CASE WHEN count(*) = 20 THEN avg(p.pct)::DECIMAL(7,4) END
            FROM market.delivery_pct p JOIN market.delivery_symbol_map m ON p.symbol = m.source_symbol
            WHERE p.trade_date IN (SELECT unnest(?::DATE[])) GROUP BY m.nse_symbol
        """, [days]).fetchall()
        for symbol, count, avg in averages:
            values = expected.get(symbol, [])
            target = sum(values) / 20 if len(values) == 20 else None
            if count != len(values) or avg != target:
                raise ValueError(f"Delivery average verification failed for {symbol}.")
        if {row[0] for row in averages} != expected.keys():
            raise ValueError("Delivery average verification did not cover all imported symbols.")
        db.execute("COMMIT")
        return averages
    except BaseException:
        db.execute("ROLLBACK")
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--as-of", type=date.fromisoformat,
                        default=datetime.now(collector.IST).date())
    parser.add_argument("--source", type=Path, default=SOURCE)
    args = parser.parse_args()
    days, rows, stocks, aliases = read_delivery(args.source, args.as_of)
    with collector.create_database() as db:
        averages = save_delivery(db, days, rows, aliases)
        db.execute("CHECKPOINT")
    counts = {symbol: count for symbol, count, _ in averages}
    report = {
        "first_session": str(min(days)), "last_session": str(max(days)),
        "requested_as_of": str(args.as_of), "sessions": len(days), "rows_verified": len(rows),
        "symbols_with_20_readings": sum(count == 20 for count in counts.values()),
        "configured_stocks_with_20_readings": sum(counts.get(s) == 20 for s in stocks),
        "configured_stocks_missing_readings": {s: 20 - counts.get(s, 0)
                                               for s in sorted(stocks) if counts.get(s) != 20},
        "SBIN_average_pct": next((avg for symbol, _, avg in averages if symbol == "SBIN"), None),
    }
    print(json.dumps(report, indent=2, default=float))


if __name__ == "__main__":
    main()
