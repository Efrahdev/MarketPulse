"""Receipt times on ingested rows (fix 9): when this machine first had each row, kept from now on.

Point-in-time tests need two dates per fact: the date it is about and the moment it reached us. Every rulebook
input table now carries `received_at` (TIMESTAMPTZ), so a later check can refuse any row that arrived after the
evening that used it.

  rb.event                       when the row's current content first arrived (review 3: a later import that moves
                                 known_from earlier is new content, so it gets a new receipt and the old content goes
                                 to rb.revision; before review 3 the first receipt was kept)
  rb.price_band, rb.surveillance,
  rb.financing_rate, rb.dividend when the row's current content first arrived: a re-import with the same content
                                 leaves the row alone, and one with new content replaces it (the old content goes
                                 to rb.revision, below)
  meta.file_load                 the downloaded file's own modification time (when it landed on disk), beside
                                 loaded_at (when it was imported)
  rb.capture.imported_at and rb.intraday_oi.captured_at already did this.

Rows written before this change keep NULL: unknown, never back-filled with a guess. Nothing reads the column in
the live path before review 3; `as_of` below now selects by it.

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


# ------------------------------------------------------------------------------------------- point in time (review 3)
# Review 3, point 6: the receipt times and the revision log above now decide which version of a row an evening
# sees. For a moment `by`, each row's version is the one that had arrived by then and had not yet been replaced:
# that is point-in-time evidence. A row that had not arrived by `by` (a historical archive downloaded later) or whose
# receipt is unknown (written before fix 9) is reconstructed history: in the default mode the earliest version we
# hold is used and counted as reconstructed; in strict mode it is left out (the rule then sees "unknown").
POINT_IN_TIME, RECONSTRUCTED = "point_in_time", "reconstructed"

SPECS = {   # table -> (key columns with types, content columns with types), as keep_old records them
    "rb.price_band": ((("snapshot_date", "DATE"), ("symbol", "VARCHAR"), ("series", "VARCHAR")),
                      (("band_pct", "DOUBLE"),)),
    "rb.surveillance": ((("snapshot_date", "DATE"), ("list_name", "VARCHAR"), ("symbol", "VARCHAR")),
                        (("stage", "VARCHAR"),)),
    "rb.event": ((("symbol", "VARCHAR"), ("kind", "VARCHAR"), ("event_date", "DATE")),
                 (("known_from", "DATE"), ("announced_on", "DATE"))),
    "rb.financing_rate": ((("series", "VARCHAR"), ("rate_date", "DATE")), (("rate_pct", "DOUBLE"),)),
    "rb.dividend": ((("symbol", "VARCHAR"), ("ex_date", "DATE")),
                    (("amount", "DOUBLE"), ("announced_on", "DATE"), ("known_from", "DATE"), ("purpose", "VARCHAR"))),
}


def as_of(table: str, by, *, strict: bool = False, where: str = "TRUE", params=()) -> tuple[str, list]:
    """(SQL for a derived table, its parameters): `table`'s key and content columns plus `evidence`, each row in
    the version an evening at moment `by` could have seen. `where` filters on key or content columns (applied before
    a version is picked). `by=None` reads the stored rows as they are, with evidence NULL (no selection)."""
    keys, content = SPECS[table]
    cols = [c for c, _ in keys + content]
    if by is None:
        return f"(SELECT {', '.join(cols)}, CAST(NULL AS VARCHAR) AS evidence FROM {table} WHERE {where})", list(params)
    rev = ", ".join([f"CAST(json_extract_string(row_key, '$.{c}') AS {ty}) AS {c}" for c, ty in keys] +
                    [f"CAST(json_extract_string(old_row, '$.{c}') AS {ty}) AS {c}" for c, ty in content])
    part = ", ".join(c for c, _ in keys)
    keep = "late = 0 AND r_from IS NOT NULL" if strict else "TRUE"
    sql = f"""(SELECT {', '.join(cols)},
                      CASE WHEN late = 0 AND r_from IS NOT NULL THEN '{POINT_IN_TIME}' ELSE '{RECONSTRUCTED}' END
                        AS evidence
               FROM (SELECT *, row_number() OVER (PARTITION BY {part}
                                                  ORDER BY late, r_to ASC NULLS LAST, r_from ASC NULLS FIRST) AS rn
                     FROM (SELECT *, CASE WHEN (r_from IS NULL OR r_from <= ?) AND (r_to IS NULL OR r_to > ?)
                                          THEN 0 ELSE 1 END AS late
                           FROM (SELECT {', '.join(cols)}, received_at AS r_from,
                                        CAST(NULL AS TIMESTAMPTZ) AS r_to FROM {table}
                                 UNION ALL
                                 SELECT {rev}, old_received_at AS r_from, replaced_at AS r_to
                                 FROM rb.revision WHERE table_name = '{table}') v
                           WHERE {where}) w) x
               WHERE rn = 1 AND {keep})"""
    return sql, [by, by] + list(params)


def versions(con, table: str, *, where: str = "TRUE", params=(), cutoff=None) -> dict:
    """{key tuple: [(content dict, r_from, r_to)]}: every version of every row of `table` that we hold, the stored
    row (r_to None) and the old contents in rb.revision. With `cutoff` (the run's start), versions that arrived
    after it are left out and replacements after it are ignored: at the run they had not happened."""
    keys, content = SPECS[table]
    kc, cc = [c for c, _ in keys], [c for c, _ in content]
    out = {}
    base = con.execute(f"SELECT {', '.join(kc + cc)}, received_at FROM {table} WHERE {where}", list(params)).fetchall()
    rows = [(r[:len(kc)], r[len(kc):len(kc) + len(cc)], r[-1], None) for r in base]
    if _exists(con, "rb.revision"):
        named = ", ".join([f"CAST(json_extract_string(row_key, '$.{c}') AS {ty}) AS {c}" for c, ty in keys] +
                          [f"CAST(json_extract_string(old_row, '$.{c}') AS {ty}) AS {c}" for c, ty in content])
        got = con.execute(f"SELECT * FROM (SELECT {named}, old_received_at, replaced_at FROM rb.revision "
                          f"WHERE table_name = ?) v WHERE {where}", [table] + list(params)).fetchall()
        rows += [(r[:len(kc)], r[len(kc):len(kc) + len(cc)], r[-2], r[-1]) for r in got]
    for k, c, a, b in rows:
        if cutoff is not None:
            if a is not None and a > cutoff:
                continue
            if b is not None and b > cutoff:
                b = None
        out.setdefault(tuple(k), []).append((dict(zip(cc, c)), a, b))
    return out


def pick(vs: list, by, strict: bool = False):
    """(content, evidence) of the version an evening at moment `by` saw, or None: the same rule as `as_of` (a test
    checks the two agree), for inputs read in Python rather than SQL."""
    def late(v):
        return 0 if (v[1] is None or v[1] <= by) and (v[2] is None or v[2] > by) else 1
    best = min(vs, key=lambda v: (late(v), v[2] is None, v[2] or by, v[1] is not None, v[1] or by))
    ev = POINT_IN_TIME if late(best) == 0 and best[1] is not None else RECONSTRUCTED
    if strict and ev == RECONSTRUCTED:
        return None
    return best[0], ev


def windows(vs: list, strict: bool = False) -> list:
    """[(content, start, end, evidence)]: the version `pick` returns for every moment, as half-open time windows
    [start, end) (None: unbounded). Exact, because `pick` can change only at a receipt or replacement time."""
    points = sorted({t for _, a, b in vs for t in (a, b) if t is not None})
    if not points:
        got = pick(vs, dt.datetime(2000, 1, 1, tzinfo=dt.timezone.utc), strict)
        return [] if got is None else [(got[0], None, None, got[1])]
    probes = [(None, points[0], points[0] - dt.timedelta(microseconds=1))]
    probes += [(points[i], points[i + 1] if i + 1 < len(points) else None, points[i]) for i in range(len(points))]
    out = []
    for start, end, at in probes:
        got = pick(vs, at, strict)
        if got is None:
            continue
        if out and out[-1][0] == got[0] and out[-1][3] == got[1] and out[-1][2] == start:
            out[-1] = (out[-1][0], out[-1][1], end, got[1])
        else:
            out.append((got[0], start, end, got[1]))
    return out


def summarise(used: dict, days=None) -> dict:
    """Counts from the exact rows the restriction rule used (G2). `used` is {day: {table: {row key: evidence}}} as
    universe.restrict_from_db records it; `days` limits the count to those evenings. A row used on two evenings
    counts on each, because each evening's decision rests on it. The report and the calculation share one source."""
    days = sorted(used) if days is None else [d for d in days if d in used]
    out = {}
    for d in days:
        for table, rows in used[d].items():
            t = out.setdefault(table, {})
            for kind in rows.values():
                t[kind] = t.get(kind, 0) + 1
    return {"evenings": len(days), "rows": out}


NOTE = ("point_in_time: the row had arrived by the evening's deadline (or the run, if earlier); reconstructed: a "
        "historical archive fetched later, or a row with no receipt time; latest: read without receipt selection. "
        "Counted from the rows each evening's rule actually used.")
