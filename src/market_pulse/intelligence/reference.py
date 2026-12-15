"""L1 reference data: who a security is, which group it belongs to, and how its prices were adjusted.

- Identity: the ISIN is the permanent id of a security (`security_master`); symbols change and are kept
  with dates (`symbol_history`); Kite instrument tokens are kept with dates too and never used as ids.
- Taxonomy: NSE's four levels (macro-economic sector, sector, industry, basic industry) from
  config/stock_reference.csv + config/nse_industries.csv + config/nse_macro_sectors.csv. Changes are
  recorded with dates in `classification_history`, so a past session is grouped as it was then known.
  Sessions before the first record use the first record; that assumption is labelled in every snapshot.
- Price adjustments: `ref.corporate_action` is used when it has rows. A previous close that differs from
  the stored close of the session before by more than ADJUSTMENT_TOLERANCE is recorded here as a detected
  difference, for reference only: returns come from the one price kernel (market_pulse/price_kernel.py),
  which applies only the corporate-action register and blocks a day whose previous-close basis it cannot state.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
import json

from .settings import ROOT
from ..taxonomy import UNMAPPED

ADJUSTMENT_TOLERANCE = 0.02
UNCLASSIFIED = UNMAPPED   # one label for "no classification" (market_pulse.taxonomy)


@dataclass(frozen=True, slots=True)
class Classification:
    symbol: str
    company: str
    industry_code: str
    macro_sector: str
    sector: str
    industry: str
    basic_industry: str


def _rows(name):
    with (ROOT / "config" / name).open(newline="", encoding="utf-8-sig") as file:
        return [row for row in csv.DictReader(file) if not (row.get(next(iter(row))) or "").startswith("#")]


@lru_cache(maxsize=1)
def configured_universe():
    """The tracked stocks (config/universe.json), in file order."""
    return tuple(json.loads((ROOT / "config/universe.json").read_text(encoding="utf-8-sig"))["stocks"])


def taxonomy():
    """Current classification of every configured stock (re-read each call: the file can be refreshed)."""
    industries = {r["industry_code"]: r for r in _rows("nse_industries.csv")}
    macros = {r["macro_code"]: r["macro_sector"] for r in _rows("nse_macro_sectors.csv")}
    reference = {r["symbol"]: r for r in _rows("stock_reference.csv")}
    result = {}
    for symbol in configured_universe():
        row = reference.get(symbol, {})
        code = row.get("industry_code") or ""
        industry = industries.get(code)
        result[symbol] = Classification(
            symbol, row.get("company") or symbol, code,
            macros.get(code[:4], UNCLASSIFIED) if industry else UNCLASSIFIED,
            industry["sector"] if industry else UNCLASSIFIED,
            industry["industry"] if industry else UNCLASSIFIED,
            row.get("basic_industry") or UNCLASSIFIED)
    return result


def sync_classification(conn, today: date, *, current=None):
    """Record today's classification; close the previous record of any stock whose group changed.
    Returns the number of stocks whose classification is new or changed."""
    current = taxonomy() if current is None else current
    open_rows = {r[0]: r[1:] for r in conn.execute("""
        SELECT symbol, industry_code, macro_sector, sector, industry, basic_industry, valid_from
        FROM intel.classification_history WHERE valid_to IS NULL""").fetchall()}
    changed = 0
    for symbol, c in current.items():
        values = (c.industry_code, c.macro_sector, c.sector, c.industry, c.basic_industry)
        previous = open_rows.get(symbol)
        if previous is not None and tuple(previous[:5]) == values:
            continue
        if previous is not None:
            if previous[5] == today:  # changed twice in one day: today's record is simply replaced
                conn.execute("DELETE FROM intel.classification_history WHERE symbol=? AND valid_from=?",
                             [symbol, today])
            else:
                conn.execute("UPDATE intel.classification_history SET valid_to=? WHERE symbol=? AND valid_to IS NULL",
                             [today - timedelta(days=1), symbol])
        conn.execute("INSERT INTO intel.classification_history VALUES (?,?,?,?,?,?,?,NULL,?)",
                     [symbol, *values, today, "config/stock_reference.csv"])
        changed += 1
    return changed


def classification_as_of(conn, day: date):
    """Classification of each configured stock as it was recorded on `day`.

    Returns (mapping, assumed): `assumed` lists stocks whose first record is later than `day` (their first
    record is used, and the snapshot says so)."""
    names = {c.symbol: c.company for c in taxonomy().values()}
    rows = conn.execute("""
        SELECT symbol, industry_code, macro_sector, sector, industry, basic_industry, valid_from
        FROM intel.classification_history
        QUALIFY row_number() OVER (PARTITION BY symbol ORDER BY
            CASE WHEN valid_from <= ? AND (valid_to IS NULL OR valid_to >= ?) THEN 0 ELSE 1 END, valid_from) = 1
    """, [day, day]).fetchall()
    mapping, assumed = {}, []
    for symbol, code, macro, sector, industry, basic, valid_from in rows:
        if symbol not in names:
            continue
        mapping[symbol] = Classification(symbol, names[symbol], code, macro, sector, industry, basic)
        if valid_from > day:
            assumed.append(symbol)
    for symbol, c in taxonomy().items():  # never recorded yet (first start): today's file
        if symbol not in mapping:
            mapping[symbol] = c
            assumed.append(symbol)
    return mapping, sorted(assumed)


def sync_identity(conn):
    """Security master and symbol history from the NSE cash bhavcopy (ISIN per symbol per session)."""
    if not _has(conn, "raw", "cash_bhavcopy_1d"):
        return 0
    symbols = list(configured_universe())
    olds = [r[0] for r in conn.execute("SELECT old_symbol FROM ref.symbol_change").fetchall()] \
        if _has(conn, "ref", "symbol_change") else []
    conn.execute("""
        CREATE OR REPLACE TEMP TABLE intel_seen AS
        SELECT isin, tckr_symb AS symbol, min(trad_dt) AS first_seen, max(trad_dt) AS last_seen,
               arg_max(fin_instrm_nm, trad_dt) AS company
        FROM raw.cash_bhavcopy_1d
        WHERE scty_srs IN ('EQ', 'BE', 'BZ') AND isin IS NOT NULL
          AND tckr_symb IN (SELECT unnest(?::VARCHAR[]))
        GROUP BY isin, tckr_symb""", [symbols + olds])
    conn.execute("""
        INSERT OR REPLACE INTO intel.security_master
        SELECT isin, substr(isin, 3, 5), arg_max(symbol, last_seen), arg_max(company, last_seen),
               min(first_seen), max(last_seen)
        FROM intel_seen GROUP BY isin""")
    conn.execute("""
        INSERT OR REPLACE INTO intel.symbol_history
        SELECT isin, symbol, first_seen,
               CASE WHEN last_seen < (SELECT max(last_seen) FROM intel_seen) THEN last_seen END
        FROM intel_seen""")
    count = conn.execute("SELECT count(*) FROM intel_seen").fetchone()[0]
    conn.execute("DROP TABLE intel_seen")
    return count


def sync_contracts(conn):
    """Every futures contract seen (from the F&O bhavcopy) and every Kite token mapping (with dates)."""
    if _has(conn, "clean", "futures_1d"):
        conn.execute("""
            INSERT OR REPLACE INTO intel.instrument_contracts
            SELECT underlying, expiry_date, arg_max(lot_size, trade_date), min(trade_date), max(trade_date)
            FROM clean.futures_1d GROUP BY underlying, expiry_date""")
    if _has(conn, "market", "instruments"):
        has_map = _has(conn, "market", "instrument_underlying")
        join = "LEFT JOIN market.instrument_underlying u USING (instrument_id)" if has_map else ""
        underlying = "u.underlying" if has_map else "NULL"
        conn.execute(f"""
            INSERT INTO intel.instrument_token_history
            SELECT i.instrument_id, i.instrument_token, {underlying}, i.expiry, i.lot_size, i.mapped_on, i.mapped_on
            FROM market.instruments i {join}
            WHERE i.instrument_token IS NOT NULL
            ON CONFLICT (instrument_id, instrument_token) DO UPDATE SET
                last_seen = greatest(intel.instrument_token_history.last_seen, excluded.last_seen),
                lot_size = excluded.lot_size""")


def sync_adjustments(conn):
    """Record corporate-action factors: ref.corporate_action rows, and NSE previous-close differences."""
    if _has(conn, "ref", "corporate_action"):
        conn.execute("""
            INSERT OR REPLACE INTO intel.price_adjustment
            SELECT symbol, ex_date, price_factor, 'ref.corporate_action', action_type || ': ' || coalesce(detail, '')
            FROM ref.corporate_action WHERE price_factor IS NOT NULL AND price_factor <> 1""")
    if not _has(conn, "clean", "stock_eod_1d"):
        return 0
    rows = conn.execute(f"""
        WITH days AS (
            SELECT trade_date, symbol, close, prev_close,
                   lag(close) OVER (PARTITION BY symbol ORDER BY trade_date) AS stored_previous
            FROM clean.stock_eod_1d
            WHERE symbol IN (SELECT unnest(?::VARCHAR[])) AND series IN ('EQ', 'BE', 'BZ')
        )
        SELECT symbol, trade_date, prev_close / stored_previous AS factor, prev_close, stored_previous
        FROM days
        WHERE stored_previous > 0 AND prev_close > 0 AND abs(prev_close / stored_previous - 1) > {ADJUSTMENT_TOLERANCE}
    """, [list(configured_universe())]).fetchall()
    for symbol, day, factor, previous, stored in rows:
        conn.execute("INSERT OR REPLACE INTO intel.price_adjustment VALUES (?,?,?,?,?)",
                     [symbol, day, factor, "nse_previous_close",
                      f"NSE previous close {previous:g} vs stored close {stored:g}"])
    return len(rows)


def _has(conn, schema, table):
    return bool(conn.execute("""SELECT count(*) FROM information_schema.tables
                                WHERE table_schema=? AND table_name=?""", [schema, table]).fetchone()[0])


def has_table(conn, schema, table):
    return _has(conn, schema, table)


def now_utc():
    return datetime.now(timezone.utc)
