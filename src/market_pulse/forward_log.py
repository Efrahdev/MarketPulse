"""Forward log (tracker item 23): freeze each session's intraday OI signal outputs once, after the close.

Backtests judge rules on history; a forward log judges what the app actually said on the day, with the code that
said it. After the regular session closes (before the nightly backup, so the backup holds it), the session process
builds the day's two intraday OI products exactly as the dashboard serves them and writes them here:

  steady   /api/strategy "intraday": the steady build-up reading per stock at the day's last scan
  day      /api/day: the whole board; per stock, the last scan's readings and OI events (unusual adds `add_k`,
           unusual cuts `red_k`, of `ev_den` candles; patterns shock / steady / conviction / unwinding)

Tables (schema `forward`), insert-only: a session already frozen is never rewritten, even by newer code, so a later
fix cannot improve yesterday's record. Each row carries the build id and git commit that produced it.

  forward.frozen_product (session, product)   the whole reply, gzip JSON, with its sha256
  forward.signal (session, product, symbol)   one row per stock: the values a later judgement needs, as JSON
"""
from __future__ import annotations

import gzip
import hashlib
import json
from datetime import date, datetime

DDL = """
CREATE SCHEMA IF NOT EXISTS forward;
CREATE TABLE IF NOT EXISTS forward.frozen_product (
    session DATE NOT NULL, product VARCHAR NOT NULL, frozen_at TIMESTAMPTZ NOT NULL,
    build VARCHAR, git_commit VARCHAR, sha256 VARCHAR NOT NULL, rows INTEGER NOT NULL, body BLOB NOT NULL,
    PRIMARY KEY (session, product)
);
CREATE TABLE IF NOT EXISTS forward.signal (
    session DATE NOT NULL, product VARCHAR NOT NULL, symbol VARCHAR NOT NULL, payload VARCHAR NOT NULL,
    PRIMARY KEY (session, product, symbol)
);
"""
PRODUCTS = ("steady", "day")


def ensure(db):
    db.execute(DDL)


def _last(series):
    return series[-1] if isinstance(series, list) and series else None


def rows_of(product: str, reply: dict) -> dict[str, dict]:
    """{symbol: payload} for one reply. Only data the reply itself holds; nothing is recomputed."""
    if not reply:
        return {}
    if product == "steady":
        return {r["symbol"]: {k: v for k, v in r.items() if k not in ("symbol", "tv_symbol")}
                for r in reply.get("steady") or [] if r.get("symbol")}
    if product == "day":
        scans = reply.get("scans") or []
        out = {}
        for s in reply.get("stocks") or []:
            if not s.get("sym") or not _last(s.get("pres")):
                continue
            out[s["sym"]] = {"scan": _last(scans).get("time") if scans and isinstance(_last(scans), dict) else None,
                             "sector": s.get("sector"), "industry": s.get("industry"),
                             "m": {k: _last(v) for k, v in (s.get("m") or {}).items()},
                             "d": {k: _last(v) for k, v in (s.get("d") or {}).items()}}
        return out
    raise ValueError(f"unknown forward product {product!r}")


def frozen(db, session: date) -> set[str]:
    ensure(db)
    return {r[0] for r in db.execute("SELECT product FROM forward.frozen_product WHERE session = ?", [session]).fetchall()}


def freeze(db, session: date, replies: dict[str, dict | None], *, build: str | None, commit: str | None,
           now: datetime) -> dict[str, int | None]:
    """Write each product not yet frozen for `session`. Returns {product: rows written, or None if already frozen
    or empty}. One transaction per product, so a product is either fully frozen or not at all."""
    ensure(db)
    done = frozen(db, session)
    result = {}
    for product, reply in replies.items():
        rows = rows_of(product, reply)
        if product in done or not rows:
            result[product] = None
            continue
        body = gzip.compress(json.dumps(reply, separators=(",", ":"), default=str, allow_nan=False).encode(), mtime=0)
        db.execute("BEGIN TRANSACTION")
        try:
            db.execute("INSERT INTO forward.frozen_product VALUES (?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING",
                       [session, product, now, build, commit, hashlib.sha256(body).hexdigest(), len(rows), body])
            db.executemany("INSERT INTO forward.signal VALUES (?,?,?,?) ON CONFLICT DO NOTHING",
                           [[session, product, sym, json.dumps(p, default=str, allow_nan=False)] for sym, p in sorted(rows.items())])
            db.execute("COMMIT")
        except Exception:
            db.execute("ROLLBACK")
            raise
        result[product] = len(rows)
    return result


def read(db, session: date, product: str) -> dict | None:
    """The frozen reply as it was written, or None."""
    ensure(db)
    row = db.execute("SELECT body FROM forward.frozen_product WHERE session = ? AND product = ?", [session, product]).fetchone()
    return json.loads(gzip.decompress(row[0])) if row else None


def freeze_day(db, day: date, now: datetime, *, log=print) -> dict:
    """Build today's two products as the server does and freeze them. Called by the session after the close."""
    from market_pulse import perf
    from market_pulse.connectors.kite import history
    from market_pulse.web import legacy_view
    from market_pulse.web.market_view import DashboardData, watchlist
    from market_pulse.web.server import list_instruments

    if frozen(db, day) >= set(PRODUCTS):
        return {p: None for p in PRODUCTS}
    conn = db.cursor()
    try:
        start = history.session_time(day, history.OPEN)
        seen = conn.execute("SELECT 1 FROM market.bars_1m WHERE closed AND bar_start >= ? LIMIT 1", [start]).fetchone()
        if not seen:
            log(f"Forward log: no closed minutes for {day}; nothing to freeze.")
            return {p: None for p in PRODUCTS}
        data = DashboardData(conn, watchlist(list_instruments(conn)), day, now, compact_history=True)
        steady, board = data.live_steady(), legacy_view.day_data("/api/day", data, "")
    finally:
        conn.close()
    out = freeze(db, day, {"steady": steady, "day": board}, build=perf.IDENTITY.get("build"),
                 commit=perf.IDENTITY.get("commit"), now=now)
    log(f"Forward log for {day}: " + ", ".join(f"{p} {'already frozen or empty' if n is None else f'{n} stocks'}"
                                              for p, n in out.items()) + ".")
    return out
