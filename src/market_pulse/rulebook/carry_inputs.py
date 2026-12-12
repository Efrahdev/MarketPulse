"""Inputs for the carry-adjusted basis (build plan step 21): the financing rate and announced dividends.

Financing rate: the RBI's 91-day Treasury bill cut-off yield (Step 0 choice). Imported from inbox files named
tbill91_YYYYMMDD_YYYYMMDD.csv (any CSV with a date column and a yield column, in per cent), each row known from
its auction date. On an evening the rate is the latest auction on or before that session; older than
RATE_MAX_AGE sessions it is unknown, never carried forward silently.

Dividends: NSE's corporate-actions list (CSV saved from NSE's corporate filings page) imported from inbox files
named corporate_actions_YYYYMMDD_YYYYMMDD.csv, complete for ex-dates in that span. Rows whose purpose names a
dividend are kept with their amount per share (every "Rs X" or "Re X" after the word dividend, summed). A row is
known from its announcement or broadcast date when the file has one; otherwise from DIVIDEND_NOTICE_SESSIONS
sessions before the ex-date. SEBI's LODR Regulation 42 requires at least seven working days' notice of the
record date (the ex-date under T+1), so five sessions assumes the market learnt of it later than it must have.
A session's dividend term is known only when the captured spans cover every ex-date from the next session to
the near expiry; otherwise the carry-adjusted basis is unknown and only the separately named
dividend-unadjusted basis is logged.
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import events, receipts

DDL = """
CREATE SCHEMA IF NOT EXISTS rb;
CREATE TABLE IF NOT EXISTS rb.financing_rate (            -- one row per auction
    rate_date      DATE NOT NULL,                          -- auction date; known from this evening
    rate_pct       DOUBLE NOT NULL,                        -- annual yield, per cent
    series         VARCHAR NOT NULL,                       -- 'tbill91'
    source         VARCHAR NOT NULL,
    received_at    TIMESTAMPTZ,                            -- fix 9: latest write
    PRIMARY KEY (series, rate_date)
);
CREATE TABLE IF NOT EXISTS rb.dividend (
    symbol         VARCHAR NOT NULL,
    ex_date        DATE NOT NULL,
    amount         DOUBLE NOT NULL,                        -- rupees per share
    announced_on   DATE,                                   -- NULL when the file did not say
    known_from     DATE NOT NULL,
    purpose        VARCHAR,
    source         VARCHAR NOT NULL,
    received_at    TIMESTAMPTZ,                            -- fix 9: latest write
    PRIMARY KEY (symbol, ex_date)
);
"""

RATE_SERIES = "tbill91"
RATE_MAX_AGE = 10                 # sessions; T-bills are auctioned weekly
DIVIDEND_NOTICE_SESSIONS = 5
AMOUNT = re.compile(r"\b(?:rs|re|inr)\.?\s*([0-9]+(?:\.[0-9]+)?)", re.I)


def apply(con):
    from . import receipts
    con.execute(DDL)
    receipts.ensure(con, ("rb.financing_rate", "rb.dividend"))
    receipts.apply_revisions(con)


def dividend_amount(purpose: str):
    """Rupees per share named in a corporate-action purpose, or None if it is not a dividend."""
    text = purpose or ""
    at = text.lower().find("dividend")
    if at < 0:
        return None
    amounts = [float(x) for x in AMOUNT.findall(text[at:])]
    return sum(amounts) if amounts else None


def import_financing_rate(con, text: str, name: str, covers_from: dt.date, covers_to: dt.date) -> int:
    receipts.apply_revisions(con)
    n = 0
    for row in events._rows(_with_symbol_header(text)):
        day = events._date(events._pick(row, "date", "auction_date", "rate_date") or "")
        raw = events._pick(row, "yield", "cut_off_yield", "cutoff_yield", "yield_pct", "rate", "rate_pct")
        try:
            pct = float(str(raw).replace("%", "")) if raw else None
        except ValueError:
            pct = None
        if day is None or pct is None or not (covers_from <= day <= covers_to):
            continue
        if receipts.keep_old(con, "rb.financing_rate", dict(series=RATE_SERIES, rate_date=day),
                             dict(rate_pct=pct), name) != "same":
            con.execute("INSERT OR REPLACE INTO rb.financing_rate VALUES (?,?,?,?, now())",
                        [day, pct, RATE_SERIES, name])
        n += 1
    events._record(con, RATE_SERIES, text, name, covers_from, covers_to, n)
    return n


def _with_symbol_header(text: str) -> str:
    # events._rows finds the header by a 'symbol' column; rate files have none, so add an empty one
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return "symbol\n"
    head = next((i for i, ln in enumerate(lines) if "date" in ln.lower()), 0)
    return "\n".join(["symbol," + lines[head]] + ["," + ln for ln in lines[head + 1:]])


def import_corporate_actions(con, text: str, name: str, sessions, covers_from: dt.date, covers_to: dt.date) -> int:
    receipts.apply_revisions(con)
    n = 0
    for row in events._rows(text):
        symbol = (events._pick(row, "symbol") or "").upper()
        purpose = events._pick(row, "purpose", "subject", "action") or ""
        ex = events._date(events._pick(row, "ex_date", "exdate") or "")
        amount = dividend_amount(purpose)
        if not symbol or ex is None or amount is None or not (covers_from <= ex <= covers_to):
            continue
        announced = events._date(events._pick(row, "broadcast_date", "announcement_date", "announced_on") or "")
        if announced is not None and announced > ex:
            continue                   # announced after the ex-date: never known in advance
        known = announced if announced is not None else events._sessions_before(sessions, ex, DIVIDEND_NOTICE_SESSIONS)
        if receipts.keep_old(con, "rb.dividend", dict(symbol=symbol, ex_date=ex),
                             dict(amount=amount, announced_on=announced, known_from=known, purpose=purpose),
                             name) != "same":
            con.execute("INSERT OR REPLACE INTO rb.dividend VALUES (?,?,?,?,?,?,?, now())",
                        [symbol, ex, amount, announced, known, purpose, name])
        n += 1
    events._record(con, "corporate_actions", text, name, covers_from, covers_to, n)
    return n


INBOX_PATTERNS = (
    (re.compile(r"tbill91_(\d{8})_(\d{8})\.csv$", re.I), "rate"),
    (re.compile(r"corporate_actions_(\d{8})_(\d{8})\.csv$", re.I), "corporate_actions"),
)


def import_inbox(con, folder: Path, sessions) -> dict:
    """Import tbill91_FROM_TO.csv and corporate_actions_FROM_TO.csv files (same content is skipped)."""
    done = {}
    for path in sorted(Path(folder).glob("*.csv")):
        for pattern, kind in INBOX_PATTERNS:
            m = pattern.search(path.name)
            if not m:
                continue
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            a, b = (dt.datetime.strptime(g, "%Y%m%d").date() for g in m.groups())
            source = RATE_SERIES if kind == "rate" else "corporate_actions"
            if events._seen(con, source, text, a):
                done[path.name] = 0
            elif kind == "rate":
                done[path.name] = import_financing_rate(con, text, path.name, a, b)
            else:
                done[path.name] = import_corporate_actions(con, text, path.name, sessions, a, b)
            break
    return done


@dataclass
class Dividends:
    records: tuple          # (column j, known from, ex_date, rupees per share, last session it holds or None,
                            #  evidence): one record per version of an announcement, valid for the evenings whose
                            #  deadline saw that version (review 3, point 6; Track B)
    spans: tuple            # (covers_from, covers_to) ex-date spans captured complete, or, selected by receipt
                            # time (B.2), (covers_from, covers_to, first evening it was known, None = always)
    strict: bool = True     # False: a span imported after an evening still covers it, as reconstructed history


def _first_evening(at):
    """The first session date whose 23:59 IST deadline is at or after `at`."""
    from . import hashing
    local = at.astimezone(hashing.IST)
    d = local.date()
    return d if local <= hashing.deadline(d) else d + dt.timedelta(days=1)


def _last_evening(at):
    """The last session date whose deadline is before `at`."""
    from . import hashing
    local = at.astimezone(hashing.IST)
    d = local.date()
    return d if hashing.deadline(d) < local else d - dt.timedelta(days=1)


def rate_series(con, sessions, *, as_of="deadline", strict=False, received_by=None, evidence=None) -> np.ndarray:
    """[T] annual financing rate as a decimal; unknown before the first auction or when stale.

    Track B (review 3, point 6): with as_of="deadline" each evening uses the auctions, in the version, that had
    arrived by its 23:59 IST deadline (and by `received_by`, the run's start); an auction fetched later is
    reconstructed history (left out with `strict`). as_of="latest" reads the stored rows as they are. `evidence`,
    when given, records for each evening the auction used and how it was known."""
    from . import hashing
    if as_of not in ("deadline", "latest"):
        raise ValueError("as_of must be deadline or latest")
    if as_of == "latest":
        rows = con.execute("SELECT rate_date, rate_pct FROM rb.financing_rate WHERE series = ? ORDER BY rate_date",
                           [RATE_SERIES]).fetchall()
        return rate_on_sessions(sessions, rows)
    receipts.apply_revisions(con)
    vs = receipts.versions(con, "rb.financing_rate", where="series = ?", params=[RATE_SERIES], cutoff=received_by)
    win = {k[1]: receipts.windows(v, strict) for k, v in vs.items()}       # rate_date -> windows
    dates = sorted(win)
    out = np.full(len(sessions), np.nan)
    import bisect
    for t, day in enumerate(sessions):
        by = hashing.deadline(day) if received_by is None else min(hashing.deadline(day), received_by)
        k = bisect.bisect_right(dates, day) - 1
        while k >= 0:
            hit = next(((c, e) for c, a, b, e in win[dates[k]]
                        if (a is None or a <= by) and (b is None or by < b)), None)
            if hit is not None:
                break
            k -= 1
        if k < 0:
            continue
        chosen, (content, kind) = dates[k], hit
        if evidence is not None:
            evidence.setdefault(day, {}).setdefault("rb.financing_rate", {})[(RATE_SERIES, str(chosen))] = kind
        if _fresh(sessions, t, chosen):
            out[t] = content["rate_pct"] / 100.0
    return out


def _fresh(sessions, t, auction) -> bool:
    age = sum(1 for s in sessions[max(0, t - RATE_MAX_AGE - 1):t + 1] if s > auction)
    return age <= RATE_MAX_AGE


def rate_on_sessions(sessions, rows) -> np.ndarray:
    out = np.full(len(sessions), np.nan)
    dates = [d for d, _ in rows]
    j = -1
    for t, day in enumerate(sessions):
        while j + 1 < len(dates) and dates[j + 1] <= day:
            j += 1
        if j < 0:
            continue
        if _fresh(sessions, t, dates[j]):
            out[t] = rows[j][1] / 100.0
    return out


def dividends(con, panel, *, as_of="deadline", strict=False, received_by=None, evidence=None) -> Dividends:
    """The announced dividends of the panel's stocks.

    Track B (review 3, point 6): with as_of="deadline" each version of an announcement counts only for the evenings
    whose deadline saw it (from its receipt, never before its own known_from date, until it was replaced); a
    version fetched after the fact is reconstructed history (left out with `strict`). as_of="latest" reads the
    stored rows as they are. `evidence`, when given, counts the records by how they were known."""
    if as_of not in ("deadline", "latest"):
        raise ValueError("as_of must be deadline or latest")
    sym = np.array(panel.symbol, dtype=object)
    last = {}
    for t in range(panel.T):
        for j, s in enumerate(sym[t]):
            if s:
                last[s] = j
    if as_of == "latest":
        spans = tuple(con.execute("SELECT covers_from, covers_to FROM rb.capture WHERE source = 'corporate_actions'"
                                  ).fetchall())
        recs = tuple((last[s], k, e, a, None, "latest") for s, e, a, k in con.execute(
            "SELECT symbol, ex_date, amount, known_from FROM rb.dividend").fetchall() if s in last)
        return Dividends(recs, spans, strict=False)
    spans = coverage(con, received_by=received_by)
    receipts.apply_revisions(con)
    recs = []
    for (s, ex), vs in receipts.versions(con, "rb.dividend", cutoff=received_by).items():
        if s not in last:
            continue
        for content, start, end, kind in receipts.windows(vs, strict):
            known = content["known_from"]
            if start is not None:
                known = max(known, _first_evening(start))
            until = None if end is None else _last_evening(end)
            if until is not None and until < known:
                continue
            recs.append((last[s], known, ex, content["amount"], until, kind))
            if evidence is not None:
                evidence[kind] = evidence.get(kind, 0) + 1
    return Dividends(tuple(sorted(recs, key=lambda r: (r[0], r[2], r[1]))), spans, strict=strict)


def coverage(con, *, received_by=None) -> tuple:
    """Receipt-qualified coverage of the corporate-actions captures (B.2): (covers_from, covers_to, known_from), one
    per capture, where known_from is the first evening whose 23:59 IST deadline the capture had arrived by. An
    evening may treat "no dividend record" as "no dividend announced" only for ex-dates inside a span known by that
    evening; anywhere else the dividend term is unknown, never zero. A capture that arrived after `received_by`
    does not exist for this run."""
    rows = con.execute("SELECT covers_from, covers_to, imported_at FROM rb.capture "
                       "WHERE source = 'corporate_actions'" + (" AND imported_at <= ?" if received_by else ""),
                       [received_by] if received_by else []).fetchall()
    return tuple(sorted((a, b, _first_evening(at)) for a, b, at in rows))
