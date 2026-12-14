# Storage, backup and archive policy

Status on 14 December 2026
One-minute OHLCV and OI storage is approved and **permanent** (owner's decision, 14 Dec 2026, tracker item 22).
Nothing evicts one-minute history from the laptop. An external archive destination will be selected later, for backup only.

## Active data

Keep every Kite one-minute candle (price, volume and open interest) for every instrument, forever, in `market.bars_1m`.
Different futures contracts keep their own identities. Both sources of a minute (WebSocket and Kite history) stay stored, and readers apply the source rule.
Every coarser view (3, 15 and 75 minutes, daily) is derived from the one-minute rows on read or kept in memory; none is a second stored copy that could drift.
Keep the daily history, NSE supplementary facts and the user journal as well.

The earlier proposal (a rolling window of one monthly expiry cycle) is withdrawn: the minutes are the raw material for backtests and cannot be fetched again from Kite beyond its history limits.

## Daily procedure

1. Reconcile completed candles and flag remaining gaps.
2. Build and verify the higher-interval and daily aggregates.
3. Export closed one-minute partitions to Parquet with ZSTD compression.
4. Verify schema, row counts, instrument/session coverage and content against the database snapshot. Hash each finished file.
5. Record source versions, export time, schema version and checksum in an archive manifest.
6. Make a consistent recovery backup of the operating database and configuration.
7. Keep the latest two verified recovery snapshots locally as a proposed default. Rotate an older copy only after the replacement and restoration checks pass.

Steps 6 and 7 for the database are implemented in src/market_pulse/storage/backup.py (7 December 2026). After live collection ends, the session runs a CHECKPOINT, copies the database file to data/backups/market_pulse_YYYYMMDD.duckdb.partial, opens the copy read-only and compares its one-minute candle count with the live database. Only then does it rename the copy, write a JSON manifest and delete copies beyond the newest two. If Windows refuses the file copy, it copies through DuckDB with COPY FROM DATABASE. It waits for the NSE workflow lock and is skipped while that workflow runs; the next close or the next day retries. A separate-disk copy is not required (user decision, 7 December 2026).

Use partition files grouped by exchange, trading date and dataset, with instrument identity in rows.
Use versioned partitions for corrections and update the manifest atomically. An old partition is superseded explicitly.
Avoid one tiny file per symbol and minute.

## External transfer

External destination is presently unconfigured.
After the user selects it, upload a finished archive, verify the destination checksum and perform a read-back/restore check.
A verified external copy is a backup. It never makes local one-minute rows eligible for deletion.
If the destination is unavailable or verification fails, report pending storage.
Account for local backups and staged Parquet copies when calculating total space.

## Returning disk space

Only relevant if a later decision ever deletes rows; one-minute market history is not deleted.

Deleting records can leave reusable blocks inside a DuckDB file. A checkpoint can reclaim some space, depending on database version and layout.
Measure actual file size after retention. When filesystem reclamation is needed, create a compact database containing the retained records, verify it, close connections and replace the operating file during a maintenance window.
Keep a recoverable previous version until the new file opens and passes integrity checks.
Reserve enough temporary space for this operation before starting.
Validate the installed DuckDB version's behaviour; VACUUM alone does not reclaim disk space.

## Backup and archive distinction

A recovery backup restores application state, settings, journal and active data.
An archive preserves older market history in portable partitions.
Test both recovery paths. A Parquet export of only market bars cannot restore the complete application.

## Storage monitoring

Report live database bytes, recovery copies, staged archives, logs, temporary working space and available drive space separately.
Measure bytes per session and forecast the next expiry cycle from real data.
Notify the user before the forecast exceeds the chosen budget. Final warning thresholds follow the real-data measurement and user validation.

## Sources

- https://duckdb.org/docs/stable/sql/statements/checkpoint
- https://duckdb.org/docs/stable/sql/statements/vacuum
- https://duckdb.org/docs/stable/data/parquet/overview