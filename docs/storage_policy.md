# Storage, backup and archive policy

Status on 3 December 2026
One-minute OHLCV and OI storage is approved.
An external archive destination will be selected later.
The retention details below are proposed operating defaults. Automatic data eviction is disabled.

## Active data

Keep a rolling window of one monthly stock-futures expiry cycle of one-minute history.
Interpret one cycle as the trading-session count between the two latest completed monthly stock-futures expiries, applied as a rolling window ending on the latest session.
Read the actual expiry calendar and trading sessions. Different futures contracts preserve their own identities.
This interpretation keeps a useful window across rollover instead of emptying history immediately after an expiry.
Before finalising this rule, validate it with the user and check every indicator's lookback.

Keep the daily history, NSE supplementary facts, user journal and approved three/five/fifteen/thirty/seventy-five-minute aggregates needed by the dashboard.
Retain enough historical intraday aggregates and warm-up state for RVOL and OI averages. Older lookbacks must continue to work after minute data leaves the laptop.
Fetch and restore archive partitions for investigations that need older minute-level evidence.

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

## External transfer and local eviction

External destination is presently unconfigured.
After the user selects it, upload a finished archive, verify the destination checksum and perform a read-back/restore check.
Only then mark the corresponding local source range eligible for eviction under the approved rolling-window policy.
If the destination is unavailable or verification fails, keep the local data and report pending storage.
Account for local backups and staged Parquet copies when calculating total space.
A synced local folder only frees laptop space after its provider confirms the data is safely remote and its local copy is evicted.

## Returning disk space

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