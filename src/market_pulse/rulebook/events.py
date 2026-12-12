"""Results dates and trading restrictions, point in time (R2, R7, R8).

The rules that use them:
- R2 / R8: a stock in a 2% or 5% price band, in trade-for-trade, on an ASM or GSM surveillance list,
  or suspended, cannot be newly bought, and a holding that enters one is sold at the next open.
- R7 / R8: no new entry, and no keep at review, if the stock's results board meeting falls within
  the next 5 sessions.

Where each fact comes from, and what was known when:
- Trade-for-trade is the BE or BZ series in that day's bhavcopy: known for every past day.
- Not traded today (which includes suspended) is a missing bhavcopy row: known for every past day.
- Price bands come from NSE's security list (sec_list), captured daily. A snapshot dated d is the band
  in force for trading on the next session, so the evening run of d reads the snapshot of d.
- ASM and GSM lists are captured daily from files saved in the inbox (NSE serves them only on pages
  that need a browser session).
- Results board meetings come from NSE's board-meeting announcements. A meeting is known from the day
  it was announced. When the file has no announcement date, it is treated as known 3 sessions before
  the meeting: SEBI's listing rules require at least 2 clear working days' notice for a results
  meeting, so this is the latest it could have been public, never earlier than it was.
- Each import records the span it covers. Outside a covered span the answer is "unknown".

Unknown is not clear. The live rule (`unknown="block"`) treats an unknown band, list or results check
as a reason not to buy. Before daily capture started there is no band, ASM or GSM history, so a replay
of those years must run with `unknown="allow"`; every such day is counted and the replay report states
it as a bias in the backtest's favour.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import re
from dataclasses import dataclass
from pathlib import Path

from market_pulse.intelligence.reference import has_table

from . import receipts

DDL = """
CREATE SCHEMA IF NOT EXISTS rb;

CREATE TABLE IF NOT EXISTS rb.event (                     -- results and other board meetings
    symbol         VARCHAR NOT NULL,                      -- NSE symbol as announced
    kind           VARCHAR NOT NULL CHECK (kind IN ('results', 'board_meeting')),
    event_date     DATE NOT NULL,
    announced_on   DATE,                                  -- NULL when the source did not say
    known_from     DATE NOT NULL,                         -- the first evening the rule may use it
    purpose        VARCHAR,
    source         VARCHAR NOT NULL,
    received_at    TIMESTAMPTZ,                           -- fix 9: first write; NULL for rows from before it
    PRIMARY KEY (symbol, kind, event_date)
);
CREATE TABLE IF NOT EXISTS rb.capture (                   -- one row per imported file: what it covers
    source         VARCHAR NOT NULL,                      -- board_meetings | sec_list | asm | gsm
    file_sha256    VARCHAR NOT NULL CHECK (length(file_sha256) = 64),
    file_name      VARCHAR NOT NULL,
    covers_from    DATE NOT NULL,
    covers_to      DATE NOT NULL,
    rows           INTEGER NOT NULL,
    imported_at    TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (source, file_sha256, covers_from),     -- the same list on another day is a new capture
    CHECK (covers_from <= covers_to)
);
CREATE TABLE IF NOT EXISTS rb.price_band (                -- NSE security list, one snapshot per day
    snapshot_date  DATE NOT NULL,
    symbol         VARCHAR NOT NULL,
    series         VARCHAR NOT NULL,
    band_pct       DOUBLE,                                -- 2, 5, 10, 20; NULL = no band
    received_at    TIMESTAMPTZ,                           -- fix 9: latest write
    PRIMARY KEY (snapshot_date, symbol, series)
);
CREATE TABLE IF NOT EXISTS rb.surveillance (              -- ASM / GSM lists, one snapshot per day
    snapshot_date  DATE NOT NULL,
    list_name      VARCHAR NOT NULL CHECK (list_name IN ('asm', 'gsm')),
    symbol         VARCHAR NOT NULL,
    stage          VARCHAR,
    received_at    TIMESTAMPTZ,                           -- fix 9: latest write
    PRIMARY KEY (snapshot_date, list_name, symbol)
);
"""

RESULTS_WINDOW = 5            # sessions (R7, R8)
NOTICE_SESSIONS = 3           # results meeting known at least this many sessions before it (SEBI LODR)
SNAPSHOT_MAX_AGE = 3          # a band or list snapshot older than this many sessions is stale: unknown
TRADE_FOR_TRADE = ("BE", "BZ")
RESTRICTED_BANDS = (2.0, 5.0)
RESULTS_WORDS = re.compile(r"financial result|results", re.I)


def apply(con):
    from . import receipts
    con.execute(DDL)
    receipts.ensure(con, ("rb.event", "rb.price_band", "rb.surveillance"))
    receipts.apply_revisions(con)


# ----------------------------------------------------------------------------- reading NSE files
def _rows(text: str) -> list[dict]:
    lines = [ln for ln in text.splitlines() if ln.strip()]
    header_at = next((i for i, ln in enumerate(lines) if "symbol" in ln.lower()), None)
    if header_at is None:
        raise ValueError("No header row with a Symbol column")
    reader = csv.DictReader(io.StringIO("\n".join(lines[header_at:])))
    return [{_key(k): (v or "").strip() for k, v in r.items() if k} for r in reader]


def _key(k: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", k.strip().strip('"').lower()).strip("_")


def _date(value: str):
    value = (value or "").strip()
    if not value or value == "-":
        return None
    value = value.split(" ")[0] if re.match(r"\d{1,2}-[A-Za-z]{3}-\d{4} ", value) else value
    for fmt in ("%d-%b-%Y", "%d-%m-%Y", "%Y-%m-%d", "%d/%m/%Y", "%d-%b-%y"):
        try:
            return dt.datetime.strptime(value.title() if "%b" in fmt else value, fmt).date()
        except ValueError:
            pass
    return None


def _pick(row: dict, *names):
    for n in names:
        if row.get(n):
            return row[n]
    return None


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _record(con, source, text, name, covers_from, covers_to, rows):
    sha = _sha(text)
    if _seen(con, source, text, covers_from):
        return False
    con.execute("INSERT INTO rb.capture VALUES (?,?,?,?,?,?, now())",
                [source, sha, name, covers_from, covers_to, rows])
    return True


def import_board_meetings(con, text: str, name: str, sessions, covers_from: dt.date, covers_to: dt.date):
    """NSE board-meeting announcements (CSV saved from NSE's corporate filings page, or any CSV with a
    symbol, a meeting date and a purpose). `covers_from`..`covers_to` is the announcement span the file is
    complete for. `sessions` is the list of trading sessions, to place the 3-session notice rule."""
    apply(con)
    if _seen(con, "board_meetings", text, covers_from):
        return 0
    sessions = sorted(sessions)
    n = 0
    for r in _rows(text):
        symbol = _pick(r, "symbol")
        meeting = _date(_pick(r, "meeting_date", "board_meeting_date", "bm_date", "date"))
        if not symbol or meeting is None:
            continue
        purpose = _pick(r, "purpose", "bm_purpose", "details", "subject") or ""
        kind = "results" if RESULTS_WORDS.search(purpose) else "board_meeting"
        announced = _date(_pick(r, "broadcast_date_time", "broadcast_date", "date_of_announcement",
                                "announcement_date", "intimation_date"))
        known = announced if announced is not None else _sessions_before(sessions, meeting, NOTICE_SESSIONS)
        if announced is not None and announced > meeting:
            continue               # an announcement after the meeting tells the rule nothing in advance
        key = dict(symbol=symbol.upper(), kind=kind, event_date=meeting)
        old = receipts.current(con, "rb.event", key, ["known_from", "announced_on"])
        if old is not None:                # the row after the merge below: earliest known_from, first announced_on
            receipts.keep_old(con, "rb.event", key, dict(
                known_from=min(old["known_from"], known), announced_on=old["announced_on"] or announced), name, old)
        con.execute("""INSERT INTO rb.event VALUES (?,?,?,?,?,?, 'nse_board_meetings', now())
                       ON CONFLICT (symbol, kind, event_date) DO UPDATE SET
                         received_at = rb.event.received_at,              -- the first write stays (NULL stays NULL)
                         known_from = least(rb.event.known_from, excluded.known_from),
                         announced_on = coalesce(rb.event.announced_on, excluded.announced_on)""",
                    [symbol.upper(), kind, meeting, announced, known, purpose[:300]])
        n += 1
    _record(con, "board_meetings", text, name, covers_from, covers_to, n)
    return n


def import_sec_list(con, text: str, name: str, snapshot_date: dt.date):
    """NSE security list with price bands (columns Symbol, Series, Band; 'No Band' or blank = none)."""
    apply(con)
    if _seen(con, "sec_list", text, snapshot_date):
        return 0
    n = 0
    for r in _rows(text):
        symbol, series = _pick(r, "symbol"), _pick(r, "series") or "EQ"
        if not symbol:
            continue
        band = _pick(r, "band", "price_band", "price_band_percent")
        value = None
        if band and re.fullmatch(r"\d+(\.\d+)?", band.replace("%", "").strip()):
            value = float(band.replace("%", ""))
        if receipts.keep_old(con, "rb.price_band", dict(snapshot_date=snapshot_date, symbol=symbol.upper(),
                                                        series=series.upper()), dict(band_pct=value), name) != "same":
            con.execute("INSERT OR REPLACE INTO rb.price_band VALUES (?,?,?,?, now())",
                        [snapshot_date, symbol.upper(), series.upper(), value])
        n += 1
    _record(con, "sec_list", text, name, snapshot_date, snapshot_date, n)
    return n


def import_surveillance(con, text: str, name: str, snapshot_date: dt.date, list_name: str):
    """An ASM or GSM list saved from NSE (any CSV with a Symbol column; a stage column is kept)."""
    if list_name not in ("asm", "gsm"):
        raise ValueError("list_name must be asm or gsm")
    apply(con)
    if _seen(con, list_name, text, snapshot_date):
        return 0
    n = 0
    for r in _rows(text):
        symbol = _pick(r, "symbol", "nse_symbol")
        if not symbol:
            continue
        stage = _pick(r, "stage", "asm_stage", "gsm_stage", "current_stage", "stage_of_asm", "list")
        if receipts.keep_old(con, "rb.surveillance", dict(snapshot_date=snapshot_date, list_name=list_name,
                                                          symbol=symbol.upper()), dict(stage=stage), name) != "same":
            con.execute("INSERT OR REPLACE INTO rb.surveillance VALUES (?,?,?,?, now())",
                        [snapshot_date, list_name, symbol.upper(), stage])
        n += 1
    _record(con, list_name, text, name, snapshot_date, snapshot_date, n)
    return n


def _seen(con, source, text, covers_from):
    return con.execute("SELECT count(*) FROM rb.capture WHERE source = ? AND file_sha256 = ? AND covers_from = ?",
                       [source, _sha(text), covers_from]).fetchone()[0] > 0


INBOX_PATTERNS = (
    (re.compile(r"sec_list_(\d{8})\.csv$", re.I), "sec_list"),
    (re.compile(r"asm_(\d{8})\.csv$", re.I), "asm"),
    (re.compile(r"gsm_(\d{8})\.csv$", re.I), "gsm"),
    (re.compile(r"board_meetings_(\d{8})_(\d{8})\.csv$", re.I), "board_meetings"),
)


def import_inbox(con, folder: Path, sessions) -> dict:
    """Import every file in the inbox whose name says what it is and which day it covers:
    sec_list_YYYYMMDD.csv, asm_YYYYMMDD.csv, gsm_YYYYMMDD.csv (the evening of that day), and
    board_meetings_YYYYMMDD_YYYYMMDD.csv (announcements from the first date to the second, complete).
    Files already imported (same content) are skipped."""
    done = {}
    for path in sorted(Path(folder).glob("*.csv")):
        for pattern, source in INBOX_PATTERNS:
            m = pattern.search(path.name)
            if not m:
                continue
            text = path.read_text(encoding="utf-8-sig", errors="replace")
            days = [dt.datetime.strptime(g, "%Y%m%d").date() for g in m.groups()]
            if source == "board_meetings":
                n = import_board_meetings(con, text, path.name, sessions, days[0], days[1])
            elif source == "sec_list":
                n = import_sec_list(con, text, path.name, days[0])
            else:
                n = import_surveillance(con, text, path.name, days[0], source)
            done[path.name] = n
            break
    return done


def _sessions_before(sessions, day: dt.date, k: int) -> dt.date:
    earlier = [s for s in sessions if s < day]
    if len(earlier) >= k:
        return earlier[-k]
    return day - dt.timedelta(days=7 * k)      # before the session list starts: well before the meeting


# ----------------------------------------------------------------------------- the rule
@dataclass(frozen=True, slots=True)
class Check:
    status: str                # "clear", "restricted" or "unknown"
    reasons: tuple             # why restricted or unknown

    @property
    def buyable(self):
        return self.status == "clear"


def restrictions(con, t: dt.date, symbols, sessions, unknown: str = "block") -> dict:
    """symbol -> Check for the evening of session t. `sessions` are the analysis sessions (for the
    5-session results window and snapshot age). Nothing dated after t is read, except meeting dates
    already announced by t (that is the point of the results check)."""
    if unknown not in ("block", "allow"):
        raise ValueError("unknown must be block or allow")
    apply(con)
    sessions = sorted(sessions)
    k = sessions.index(t)
    window_end = sessions[k + RESULTS_WINDOW] if k + RESULTS_WINDOW < len(sessions) else None
    oldest_ok = sessions[max(0, k - SNAPSHOT_MAX_AGE)]

    series = dict(con.execute("SELECT symbol, series FROM clean.stock_eod_1d WHERE trade_date = ?",
                              [t]).fetchall()) if has_table(con, "clean", "stock_eod_1d") else {}
    band_day = con.execute("SELECT max(snapshot_date) FROM rb.price_band WHERE snapshot_date <= ?",
                           [t]).fetchone()[0]
    bands = {}
    if band_day is not None and band_day >= oldest_ok:
        bands = {(s, sr): b for s, sr, b in con.execute(
            "SELECT symbol, series, band_pct FROM rb.price_band WHERE snapshot_date = ?", [band_day]).fetchall()}
    lists = {}
    for name in ("asm", "gsm"):
        day = con.execute("SELECT max(snapshot_date) FROM rb.surveillance WHERE list_name = ? "
                          "AND snapshot_date <= ?", [name, t]).fetchone()[0]
        if day is None:
            day = con.execute("SELECT max(covers_to) FROM rb.capture WHERE source = ? AND covers_to <= ?",
                              [name, t]).fetchone()[0]     # an imported list that happened to be empty
        lists[name] = (None if day is None or day < oldest_ok else {s for (s,) in con.execute(
            "SELECT symbol FROM rb.surveillance WHERE list_name = ? AND snapshot_date = ?", [name, day]).fetchall()})
    covered = con.execute("SELECT count(*) FROM rb.capture WHERE source = 'board_meetings' "
                          "AND covers_from <= ? AND covers_to >= ?", [t, t]).fetchone()[0] > 0
    results = {}
    if window_end is not None:
        for s, d in con.execute("""SELECT symbol, min(event_date) FROM rb.event
                                   WHERE kind = 'results' AND known_from <= ? AND event_date > ?
                                     AND event_date <= ? GROUP BY 1""", [t, t, window_end]).fetchall():
            results[s] = d

    out = {}
    for sym in symbols:
        restricted, unknown_why = [], []
        sr = series.get(sym)
        if sr is None:
            restricted.append("not traded today (or suspended)")
        elif sr in TRADE_FOR_TRADE:
            restricted.append(f"trade-for-trade ({sr})")
        if not bands:
            unknown_why.append("price band unknown")
        elif sr is not None:
            if (sym, sr) not in bands:
                unknown_why.append("not in the security list")
            elif bands[(sym, sr)] in RESTRICTED_BANDS:
                restricted.append(f"{bands[(sym, sr)]:g}% price band")
        for name in ("asm", "gsm"):
            if lists[name] is None:
                unknown_why.append(f"{name.upper()} list unknown")
            elif sym in lists[name]:
                restricted.append(f"on the {name.upper()} list")
        if sym in results:
            restricted.append(f"results meeting on {results[sym].isoformat()}")
        elif window_end is None:
            unknown_why.append("next 5 sessions not in the calendar yet")
        elif not covered:
            unknown_why.append("results calendar not captured for today")
        if restricted:
            out[sym] = Check("restricted", tuple(restricted + unknown_why))
        elif unknown_why and unknown == "block":
            out[sym] = Check("unknown", tuple(unknown_why))
        else:
            out[sym] = Check("clear", tuple(f"assumed clear: {w}" for w in unknown_why))
    return out
