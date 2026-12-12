# C05 reconciliation: proposed input-identity procedure

Status: **proposal for agreement** (12 December 2026). Research only. Nothing here is accepted until Arhaan and
the owners of the frozen Phase 5 checkpoint (Codex / ChatGPT Work, UP-1R9) agree it in writing.

## Why two identities

| Layer | What it names | Who can compute it |
|---|---|---|
| **Source digest** (`reconcile.source_digest`, procedure `c05-source-digest-v1`) | The database rows both sides start from | Anyone with the DuckDB file, in any language |
| **Input fingerprint** (`reconcile.input_fingerprint`) | The panel this engine actually built from those rows | This engine only (it hashes its own arrays) |

An independent database-to-panel reconciliation needs the first: both sides must show they read the same rows
before a cell comparison means anything. The second shows this engine did not change its inputs between runs.

## Source digest, exactly

For each table in `reconcile.SOURCES` (`clean.stock_eod_1d`, `clean.index_eod_1d`, `ref.trading_day`,
`ref.corporate_action`, `ref.symbol_change`, `intel.symbol_history`):

1. Columns: every column of the table, sorted by name.
2. Rows: for date-keyed tables, only rows with first session <= date <= last session of the panel window
   (the window includes warm-up); other tables in full.
3. Each value as text: NULL `\N`; floating point `float.hex()` (exact; `nan`, `inf`, `-inf`); date or timestamp
   ISO 8601; boolean `true` / `false`; anything else its plain string.
4. A row is its values joined by U+001F; rows are sorted by that text.
5. Table sha256 = SHA-256 over the column line, then each row, each followed by `\n`, UTF-8.
6. Combined sha256 = SHA-256 of the per-table records as JSON, keys sorted, separators `,` and `:`.

A missing table is listed as `present: false`, never skipped. The CLI writes `source_digest.json` beside
`cells_ours.csv` on every run.

## The pin (written by the checkpoint's owners, never by this tool)

```json
{
  "accepted_sha256": "sha256 of the accepted C05 CSV exactly as delivered",
  "source_fingerprint": "our input_fingerprint, recorded once the source digest is agreed",
  "source_digest": "combined source digest of the frozen database window",
  "cells": 50380,
  "keys_sha256": "sha256 of the sorted session,security_id lines",
  "first_session": "YYYY-MM-DD",
  "last_session": "YYYY-MM-DD"
}
```

## Order of work

1. Owners deliver the authenticated C05 reference package: the accepted CSV, its manifest and hashes, the
   column mapping to `reconcile.COLUMNS`, the panel's first and last session and the frozen database identity.
2. Both sides compute the source digest on the same database file and window; any table that differs is resolved
   before step 3.
3. Run reconcile without `--pin` to obtain our input fingerprint and cells; owners record the pin.
4. Run with `--pin`. Exact equivalence and investigation are reported separately; only the first is equivalence.
