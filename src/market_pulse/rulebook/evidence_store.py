"""Immutable, receipt-qualified restriction evidence snapshots (Track B.2): calculate once, reuse while nothing that
could change the answer has changed.

The restriction rule (events.restrictions) for the evening of session t, read as of a cutoff, depends only on:

  * the rule itself and its constants (the policy identity: a hash of the function's source and constants, so a
    change to the code or a constant is a new policy and every snapshot made under the old one is ignored);
  * the evening's parameters: session t, the cutoff (the evening's 23:59 IST deadline, or the run's start when
    earlier), strict, the unknown policy, the end of the 5-session results window and the oldest snapshot still
    fresh, and the exact symbol set asked about;
  * the source rows those parameters can reach, in every version stored: band and surveillance snapshots dated
    from the oldest fresh snapshot to t, results events dated after t to the window's end, capture records that
    begin on or before the window's end, that day's traded series, and every rb.revision row for those keys.

The watermark is a digest of exactly those rows (current rows with their receipt times, and revision rows with
their old content and replacement times), built from one grouped query per table per run and combined per evening
in Python. Any insert, change, revision or deletion inside an evening's reach changes its watermark, so its
snapshot is no longer found and the evening is calculated again; rows outside its reach (tonight's new files,
later dates) leave it alone. A snapshot is never updated: a changed input makes a new key.

Snapshots save work; they are not evidence beyond what they store. Full recalculation stays available
(`restrict_from_db(..., snapshots=False)`) as the independent audit, and a test checks that both give the same
answer. Research and paper only.
"""
from __future__ import annotations

import bisect
import datetime as dt
import hashlib
import inspect
import json

DDL = """
CREATE SCHEMA IF NOT EXISTS rb;
CREATE TABLE IF NOT EXISTS rb.evidence_snapshot (
    key_sha256     VARCHAR PRIMARY KEY,           -- hash of policy, parameters, symbols and watermark
    session_date   DATE NOT NULL,
    policy         VARCHAR NOT NULL,              -- hash of the restriction rule's source and constants
    cutoff         TIMESTAMPTZ,                   -- NULL: stored rows as they are (as_of="latest")
    watermark      VARCHAR NOT NULL,              -- digest of every source row version the evening can reach
    checks_json    VARCHAR NOT NULL,              -- {symbol: [status, [reasons]]}
    evidence_json  VARCHAR NOT NULL,              -- {table: [[key...], evidence]} the rows the rule used (G2)
    sha256         VARCHAR NOT NULL,              -- of checks_json and evidence_json
    created_at     TIMESTAMPTZ NOT NULL
);
"""

SCHEMA_VERSION = 1


def apply(con):
    con.execute(DDL)


def policy() -> str:
    """Identity of the restriction rule: its source code, its helpers' and its constants."""
    from . import events, receipts
    parts = [str(SCHEMA_VERSION), inspect.getsource(events.restrictions), inspect.getsource(receipts.as_of),
             repr((events.RESULTS_WINDOW, events.SNAPSHOT_MAX_AGE, events.TRADE_FOR_TRADE, events.RESTRICTED_BANDS,
                   receipts.POINT_IN_TIME, receipts.RECONSTRUCTED))]
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def _has(con, schema, table) -> bool:
    return con.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema = ? AND table_name = ?",
                       [schema, table]).fetchone()[0] > 0


class Watermarks:
    """Per-date digests of the restriction sources, read once; `of(...)` combines them for one evening."""

    def __init__(self, con):
        self.band = self._dated(con, "rb.price_band", "snapshot_date",
                                "hash(symbol, series, band_pct, received_at)")
        self.surv = self._dated(con, "rb.surveillance", "snapshot_date",
                                "hash(list_name, symbol, stage, received_at)")
        self.event = self._dated(con, "rb.event", "event_date",
                                 "hash(symbol, kind, announced_on, known_from, purpose, source, received_at)")
        self.capture = self._rows(con, "SELECT covers_from, bit_xor(hash(source, file_sha256, covers_to, rows, "
                                       "imported_at)), count(*) FROM rb.capture GROUP BY covers_from")
        self.series = self._rows(con, "SELECT trade_date, bit_xor(hash(symbol, series)), count(*) "
                                      "FROM clean.stock_eod_1d GROUP BY trade_date") \
            if _has(con, "clean", "stock_eod_1d") else ([], {})

    def _dated(self, con, table, column, digest):
        rows = {}
        for d, x, n in con.execute(f"SELECT {column}, bit_xor({digest}), count(*) FROM {table} GROUP BY {column}"
                                   ).fetchall():
            rows[d] = [x, n]
        if _has(con, "rb", "revision"):
            for d, x, n in con.execute(
                    f"SELECT CAST(json_extract_string(row_key, '$.{column}') AS DATE), "
                    f"bit_xor(hash(row_key, old_row, new_row, old_received_at, replaced_at)), count(*) "
                    f"FROM rb.revision WHERE table_name = ? GROUP BY 1", [table]).fetchall():
                cur = rows.setdefault(d, [0, 0])
                cur[0] ^= (x or 0) * 3 + 1          # keep revision digests apart from current-row digests
                cur[1] += n
        return self._index(rows)

    def _rows(self, con, sql):
        return self._index({d: [x, n] for d, x, n in con.execute(sql).fetchall()})

    @staticmethod
    def _index(rows: dict):
        days = sorted(d for d in rows if d is not None)
        return days, rows

    @staticmethod
    def _range(idx, lo, hi, lo_open=False) -> tuple:
        """(xor, count) over dates in [lo, hi] ((lo, hi] when lo_open); lo None means from the start."""
        days, rows = idx
        a = 0 if lo is None else (bisect.bisect_right(days, lo) if lo_open else bisect.bisect_left(days, lo))
        b = bisect.bisect_right(days, hi)
        x, n = 0, 0
        for d in days[a:b]:
            x ^= rows[d][0] or 0
            n += rows[d][1]
        return x, n

    def of(self, t, oldest_ok, window_end) -> str:
        reach_end = window_end or t                # captures that matter begin on or before t (lists end by t,
        parts = (self._range(self.band, oldest_ok, t), self._range(self.surv, oldest_ok, t),
                 self._range(self.event, t, reach_end, lo_open=True) if window_end else (0, 0),
                 self._range(self.capture, None, t), self._range(self.series, t, t))   # the calendar covers t)
        return hashlib.sha256(repr(parts).encode()).hexdigest()


class Store:
    """The snapshots of one policy, loaded once per run; writes are skipped on a read-only database."""

    def __init__(self, con, first=None, last=None):
        self.con, self.policy = con, policy()
        self.writable = True
        try:
            apply(con)
        except Exception:                                # a read-only database: compute, do not store
            self.writable = False
        self.marks = Watermarks(con)
        self.rows = {}
        if _has(con, "rb", "evidence_snapshot"):
            where, prm = "policy = ?", [self.policy]
            if first is not None:
                where += " AND session_date BETWEEN ? AND ?"
                prm += [first, last]
            for k, c, e, h in con.execute(f"SELECT key_sha256, checks_json, evidence_json, sha256 "
                                          f"FROM rb.evidence_snapshot WHERE {where}", prm).fetchall():
                self.rows[k] = (c, e, h)
        self.hits = self.misses = 0

    def key(self, t, cutoff, strict, unknown, oldest_ok, window_end, symbols) -> tuple[str, str]:
        mark = self.marks.of(t, oldest_ok, window_end)
        ident = json.dumps([self.policy, t.isoformat(), None if cutoff is None else cutoff.isoformat(), strict,
                            unknown, oldest_ok.isoformat(), None if window_end is None else window_end.isoformat(),
                            hashlib.sha256("\x1f".join(sorted(map(str, symbols))).encode()).hexdigest(), mark])
        return hashlib.sha256(ident.encode()).hexdigest(), mark

    def get(self, key):
        """(checks, evidence) or None. A stored snapshot whose content does not match its hash is ignored."""
        from .events import Check
        got = self.rows.get(key)
        if got is None:
            return None
        c, e, h = got
        if hashlib.sha256((c + "\n" + e).encode()).hexdigest() != h:
            return None
        checks = {s: Check(st, tuple(rs)) for s, (st, rs) in json.loads(c).items()}
        evidence = {table: {tuple(k): v for k, v in rows} for table, rows in json.loads(e).items()}
        return checks, evidence

    def put(self, key, t, cutoff, mark, checks: dict, evidence: dict):
        c = json.dumps({s: [ck.status, list(ck.reasons)] for s, ck in sorted(checks.items())}, sort_keys=True)
        e = json.dumps({table: sorted([list(k), v] for k, v in rows.items()) for table, rows in
                        sorted(evidence.items())}, sort_keys=True)
        h = hashlib.sha256((c + "\n" + e).encode()).hexdigest()
        self.rows[key] = (c, e, h)
        if not self.writable:
            return
        try:
            self.con.execute("INSERT OR IGNORE INTO rb.evidence_snapshot VALUES (?,?,?,?,?,?,?,?, now())",
                             [key, t, self.policy, cutoff, mark, c, e, h])
        except Exception:                                # read-only or locked: keep the answer, skip the store
            self.writable = False


def context(sessions, t):
    """(oldest fresh snapshot date, end of the results window or None) exactly as events.restrictions derives them."""
    from . import events
    sessions = sorted(sessions)
    k = sessions.index(t)
    window_end = sessions[k + events.RESULTS_WINDOW] if k + events.RESULTS_WINDOW < len(sessions) else None
    return sessions[max(0, k - events.SNAPSHOT_MAX_AGE)], window_end


def deadline_of(t: dt.date):
    from . import hashing
    return hashing.deadline(t)
