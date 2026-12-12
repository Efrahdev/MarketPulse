"""Receipt times on ingested rows (fix 9): when this machine first had each row, kept from now on.

Point-in-time tests need two dates per fact: the date it is about and the moment it reached us. Every rulebook
input table now carries `received_at` (TIMESTAMPTZ), so a later check can refuse any row that arrived after the
evening that used it.

  rb.event                       the first write of the row (a later import that moves known_from earlier keeps
                                 the first receipt, and a row from before this change stays NULL)
  rb.price_band, rb.surveillance,
  rb.financing_rate, rb.dividend the latest write of the row (these tables are replaced on re-import), so the time
                                 is never earlier than the moment the row's current content arrived
  meta.file_load                 the downloaded file's own modification time (when it landed on disk), beside
                                 loaded_at (when it was imported)
  rb.capture.imported_at and rb.intraday_oi.captured_at already did this.

Rows written before this change keep NULL: unknown, never back-filled with a guess. Nothing reads the column in
the live path yet; it is recorded so the history built from today on can be audited.
"""
from __future__ import annotations

import datetime as dt
from pathlib import Path

TABLES = ("rb.event", "rb.price_band", "rb.surveillance", "rb.financing_rate", "rb.dividend", "meta.file_load")
COLUMN = "received_at"


def _exists(con, table) -> bool:
    schema, name = table.split(".")
    return bool(con.execute("SELECT count(*) FROM information_schema.tables WHERE table_schema=? AND table_name=?",
                            [schema, name]).fetchone()[0])


def ensure(con, tables=TABLES) -> list:
    """Add received_at to every listed table that exists and lacks it. No default, so existing rows stay NULL.
    Returns the tables changed. Idempotent."""
    changed = []
    for t in tables:
        if not _exists(con, t):
            continue
        schema, name = t.split(".")
        have = con.execute("SELECT count(*) FROM information_schema.columns WHERE table_schema=? AND table_name=? "
                           "AND column_name=?", [schema, name, COLUMN]).fetchone()[0]
        if not have:
            con.execute(f"ALTER TABLE {t} ADD COLUMN {COLUMN} TIMESTAMPTZ")
            changed.append(t)
    return changed


def file_received_at(path) -> dt.datetime:
    """A downloaded file's modification time as an aware UTC time: when it landed on this machine."""
    return dt.datetime.fromtimestamp(Path(path).stat().st_mtime, dt.timezone.utc)
