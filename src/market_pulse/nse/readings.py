"""Official NSE closes and dated futures OI for the retained dashboard views."""
from collections import defaultdict

from market_pulse import price_kernel

from . import adjust

PRICE_KEYS = ("open", "high", "low", "c", "prev_close", "vwap")
QUANTITY_KEYS = ("v", "dq", "oi", "doi", "two_leg_oi")


def has_eod(db):
    return db.execute("""SELECT 1 FROM information_schema.tables
                         WHERE table_schema='clean' AND table_name='stock_eod_1d'""").fetchone() is not None


def dates(db, through):
    if not has_eod(db):
        return []
    return [row[0] for row in db.execute("""
        SELECT trade_date FROM ref.trading_day WHERE use_in_analysis AND trade_date <= ? ORDER BY trade_date
    """, [through]).fetchall()]


def daily_readings(db, symbols, begin, end):
    cash = defaultdict(dict)
    if not symbols or not has_eod(db):
        return cash, set()
    stock_rows = db.execute("""
        WITH fut AS (
            SELECT trade_date, underlying AS symbol, sum(oi_shares)
                      FILTER (WHERE expiry_date > trade_date) AS oi,
                   CASE WHEN count(oi_shares) FILTER (WHERE expiry_rank <= 2 AND expiry_date > trade_date) = 2
                        THEN sum(oi_shares) FILTER (WHERE expiry_rank <= 2 AND expiry_date > trade_date) END AS two_leg_oi,
                   sum(oi_change_shares)
                       - coalesce(sum(oi_shares) FILTER (WHERE expiry_date = trade_date), 0) AS doi,
                   min(expiry_date) AS expiry
            FROM clean.futures_1d
            WHERE trade_date BETWEEN ? AND ? AND underlying_type = 'stock'
              AND underlying IN (SELECT unnest(?::VARCHAR[]))
            GROUP BY trade_date, underlying
        )
        SELECT e.symbol, e.trade_date, e.open, e.high, e.low, e.close, e.prev_close, e.vwap,
               e.volume, e.delivery_qty, e.delivery_pct, f.oi, f.doi, f.expiry, f.two_leg_oi
        FROM clean.stock_eod_1d e
        JOIN ref.trading_day t USING (trade_date)
        LEFT JOIN fut f USING (trade_date, symbol)
        WHERE t.use_in_analysis AND e.symbol IN (SELECT unnest(?::VARCHAR[]))
          AND e.trade_date BETWEEN ? AND ?
        ORDER BY trade_date, symbol
    """, [begin, end, symbols, symbols, begin, end]).fetchall()
    keys = ("open", "high", "low", "c", "prev_close", "vwap", "v", "dq", "dp", "oi", "doi", "near_expiry", "two_leg_oi")
    # The previous close is the price kernel's reference (market_pulse/price_kernel.py): the previous analysis close
    # in the row's own share terms, missing when its basis is unknown, so a day change is never a split read as a
    # crash. Splits and bonuses up to `end` are restated in the share terms of `end` (an action after it is not
    # applied, so a past day shows that day's prices); a stock's rows before a complex action or a basis break are
    # left out.
    registry = adjust.register()
    stocks = sorted({row[0] for row in stock_rows})
    try:
        kernel = price_kernel.load(db, stocks, begin, end, registry)
    except ValueError as exc:  # fail closed: no day change rather than one on an unknown basis
        print(f"Price kernel unavailable for the daily rows ({exc}); previous closes left empty.", flush=True)
        kernel = price_kernel.empty(stocks)
    where = ({d: i for i, d in enumerate(kernel.sessions)}, {s: j for j, s in enumerate(kernel.symbols)})
    reference = kernel.reference
    restart = price_kernel.restart_dates(end, registry, kernel.break_days())
    splits = {symbol: [(d, f) for d, f in events if d <= end]
              for symbol, events in adjust.share_count_events(registry).items()}
    for symbol, day, *values in stock_rows:
        if symbol in restart and day < restart[symbol]:
            continue
        row = dict(zip(keys, values))
        i, j = where[0].get(day), where[1].get(symbol)
        previous = reference[i, j] if i is not None and j is not None else float("nan")
        row["prev_close"] = float(previous) if previous == previous else None
        if symbol in splits:
            f = adjust.factor_on(splits[symbol], day)
            if f != 1.0:
                row.update({k: row[k] * f for k in PRICE_KEYS if row[k] is not None})
                row.update({k: row[k] / f for k in QUANTITY_KEYS if row[k] is not None})
            if any(day == ex_date for ex_date, _ in splits[symbol]):
                row["doi"] = None  # the OI change on the ex-date may be against the old share count
        cash[symbol][day.isoformat()] = {**row, "source": "NSE EOD"}
    benchmark = {"NIFTY 50": "NIFTY", "NIFTY BANK": "BANKNIFTY"}
    if set(symbols).intersection(benchmark.values()):
        for day, name, opening, high, low, close, change, volume in db.execute("""
            SELECT trade_date, upper(index_name), open, high, low, close, change_pts, volume
            FROM clean.index_eod_1d JOIN ref.trading_day USING (trade_date)
            WHERE use_in_analysis AND upper(index_name) IN ('NIFTY 50', 'NIFTY BANK')
              AND trade_date BETWEEN ? AND ?
        """, [begin, end]).fetchall():
            if benchmark[name] in symbols:
                cash[benchmark[name]][day.isoformat()] = {
                    "source": "NSE EOD", "open": opening, "high": high, "low": low, "c": close,
                    "prev_close": close - change if close is not None and change is not None else None, "v": volume,
                }
    expiries = {row[0] for row in db.execute("""
        SELECT expiry_date FROM ref.fo_expiry WHERE underlying_type='stock'
    """).fetchall()}
    return cash, expiries
