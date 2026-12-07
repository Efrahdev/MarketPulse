# Database and one-minute storage decision

Updated 3 December 2026 following the user's final interval decision.

## Selected architecture

One DuckDB operating database, owned by one local Python application service.
The service coordinates live ingestion, historical repairs, EOD imports, indicator calculation and dashboard queries.
Use transactional batch writes and controlled readers within the owning process.
DuckDB's native storage is columnar and compressed. Parquet with ZSTD supplies portable archive partitions.
Concurrency, real-data performance and crash recovery must pass before production cutover.

## Stored market values

Store open, high, low, close, volume and OI for each one-minute candle.
These are six numeric values. OI is nullable for cash and index instruments.
Store instrument identity, candle start, interval, source, revision, session type and quality alongside them.
Receive the required live quote fields to construct candles. Persistent market-depth storage is outside the requested scope.
Preserve historical imports at their original intervals.

## Calculations

One-minute candles support three-, five-, fifteen-, thirty- and seventy-five-minute aggregations.
Anchor buckets to the applicable session opening time and mark incomplete session-ending buckets.
Price open and close are the first and last eligible values. High and low use extrema. Volume is summed. OI uses the final valid observation and retains its observation timestamp.
Compute the existing Pine-style VWAP from one-minute typical prices weighted by minute volume. Daily official close and settlement values remain explicitly distinct from the last candle close.
An OI field in a quote does not establish a fresh exchange OI calculation. Preserve freshness and missing-data information.
NSE supplementary facts such as delivery and participant data continue in the same database.

## Capacity evidence

Planning example for 600 instruments and 375-minute sessions
600 x 375 x 20 = 4,500,000 one-minute candles.
Actual rows depend on the approved universe, cash/futures sessions and missing trading activity.

An isolated synthetic test with 4,500,000 rows containing identifiers, timestamps, six numeric market fields and two small metadata fields produced a 73.5 MiB DuckDB file and a 77.4 MiB ZSTD Parquet export.
Loading and checkpointing took 2.19 seconds and export took 0.75 seconds.
The test used generated data with independent random values and has been removed from temporary storage.
These figures exclude indexes, revisions, strategy results and backups. They establish a rough size check, not a production capacity guarantee.
Track actual bytes per session after importing real data and receiving a complete trading session.

## Retention and recovery

See storage_policy.md for the expiry-cycle retention proposal, backups, verified archiving and reclamation.
The external archive destination is undecided by the user. Record archives locally and enable local eviction only once an external destination and verification procedure are approved.
One operating database holds current data and useful aggregates. Backups and archives are recoverable copies.