"""Receipt times on ingested rows (fix 9): when this machine first had each row, kept from now on.

Point-in-time tests need two dates per fact: the date it is about and the moment it reached us. Every rulebook
input table now carries `received_at` (TIMESTAMPTZ), so a later check can refuse any row that arrived after the
evening that used it.

  rb.event                       the first write of the row (a later import that moves known_from earlier keeps
                                 the first receipt, and a row from before this change stays NULL)
  rb.price_band, rb.surveillance,
  rb.financing_rate, rb.dividend when the row's current content first arrived: a re-import with the same content
                                 leaves the row alone, and one with new content replaces it (the old content goes
                                 to rb.revision, below)
  meta.file_load                 the downloaded file's own modification time (when it landed on disk), beside
                                 loaded_at (when it was imported)
  rb.capture.imported_at and rb.intraday_oi.captured_at already did this.

Rows written before this change keep NULL: unknown, never back-filled with a guess. Nothing reads the column in
the live path yet; it is recorded so the history built from today on can be audited.

Revisions (review 2, P0.1): a re-import that changes a row's content no longer loses what was there. Before the
row is replaced, the old content goes to rb.revision with its receipt time and the moment it was replaced, so the
value an evening could have seen can be rebuilt. A re-import with the same content writes nothing. Only content
columns are compared (not the source file's name or the receipt time). The live path still reads the latest row;
the nightly ledger keeps what was actually used.
"""
from __future__ import annotations

import datetime as dt
import json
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


REVISION_DDL = """
CREATE SCHEMA IF NOT EXISTS rb;
CREATE TABLE IF NOT EXISTS rb.revision (                   -- review 2, P0.1: a replaced row's old content
    table_name       VARCHAR NOT NULL,
    row_key          VARCHAR NOT NULL,                      -- JSON of the primary key
    old_row          VARCHAR NOT NULL,                      -- JSON of the content columns before
    new_row          VARCHAR NOT NULL,                      -- JSON of the content columns after
    old_received_at  TIMESTAMPTZ,                           -- when the old content arrived (NULL: before fix 9)
    replaced_at      TIMESTAMPTZ NOT NULL,
    file_name        VARCHAR                                -- the file whose import replaced it
);
"""


def apply_revisions(con):
    con.execute(REVISION_DDL)


def _json(d) -> str:
    return json.dumps(d, default=str, sort_keys=True)


def current(con, table, key: dict, columns) -> dict | None:
    """The stored content columns (and received_at, when the table has it) of one row, or None."""
    where = " AND ".join(f"{k} = ?" for k in key)
    cols = list(columns) + [COLUMN]
    try:
        row = con.execute(f"SELECT {', '.join(cols)} FROM {table} WHERE {where}", list(key.values())).fetchone()
    except Exception:                                   # a table from before fix 9, without received_at
        row = con.execute(f"SELECT {', '.join(columns)} FROM {table} WHERE {where}", list(key.values())).fetchone()
        return None if row is None else {**dict(zip(columns, row)), COLUMN: None}
    return None if row is None else dict(zip(cols, row))


def keep_old(con, table, key: dict, new: dict, file_name=None, old: dict | None = None) -> str:
    """Before `table`'s row at `key` is replaced by content `new`: "new" when there is no row, "same" when the
    content is unchanged (the caller leaves the row and its receipt time alone), "changed" after the old content
    was copied to rb.revision. `old` may be passed when the caller already read it."""
    old = current(con, table, key, list(new)) if old is None else old
    if old is None:
        return "new"
    before = {k: old.get(k) for k in new}
    if _json(before) == _json(new):
        return "same"
    con.execute("INSERT INTO rb.revision VALUES (?,?,?,?,?, now(), ?)",
                [table, _json(key), _json(before), _json(new), old.get(COLUMN), file_name])
    return "changed"
