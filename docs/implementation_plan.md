# Complete application architecture and migration plan

Prepared 3 December 2026. All times are IST.
Delivery target is Friday 4 December evening, before the user's TradingView cancellation request.
The user authorised work to begin and delegated database selection on 3 December. docs/database_decision.md selects DuckDB and supersedes the base-interval proposal below. The final user-approved durable base interval is one minute. OHLCV and OI are the requested market fields. See storage_policy.md for proposed expiry-cycle retention and archiving. Folder separation is implemented.

## Outcome

A self-contained application on the local laptop that signs in to Kite, receives live market data, maintains a unified history, computes the approved indicators and strategies, and serves the Market Pulse dashboard.
The operating application uses one database inside this project. All required legacy code, reference files and data are copied into this project and adapted here.
The user learns each major decision through a brief explanation, a concrete demonstration and a validation checkpoint.

## Current evidence

- SBIN cash, December futures and January futures returned fresh quotes and futures OI on 3 December at 14:06 IST.
- The sign-in helper exits after that connection check. A persistent collector remains to be built.
- The relocated preliminary cash calculator aggregates completed one-minute candles into five-minute bars and computes minute-based typical-price VWAP. It has isolated logic checks and awaits validation against real input. It currently assumes the cash continuous session from 09:15 to 15:30.
- The legacy DuckDB contains NSE daily data from 1 September to 2 December across 63 stored dates. Excluded sessions must retain their exclusion flags.
- The legacy app holds 240 fifteen-minute scans and 253 five-minute scans at the earlier inventory point. Existing five-minute history covers only four sessions, including an incomplete current day.
- Existing strategy tests passed 52 checks. The existing dashboard suite reported 3 failures and 2 errors among 144 checks, including missing sample data and carry-over expectations. These require diagnosis in the new project's copied code.
- A full migration and tomorrow's readiness have yet to be verified.

## Architecture

Use Python for the server, collector and calculations, and reuse adapted copies of the current browser dashboard.
The same service owns sign-in, the live connection, calculation jobs, database access and the local dashboard API.
A bounded queue carries incoming updates to a single database writer. Database transactions commit coherent batches. Dashboard requests use controlled readers in the same process.
DuckDB is the proposed single database because the existing EOD calculations already use it and it suits historical aggregation.
The writer arrangement is a design constraint. A load test must verify responsiveness while live data is ingested. Conversion of the existing SQLite queries and journal is part of this migration.
Use a project-local Python environment with recorded dependency versions. The launcher checks prerequisites, starts the service, opens the dashboard and presents login and feed status.
Choose and validate a local port before integration. The successful helper currently uses the registered port 8765. The standalone application needs an agreed port and corresponding Kite redirect configuration.

### Unified database

The planned file is data/database/market_pulse.duckdb.

Logical tables in the same file cover the following.

| Data | Purpose |
| --- | --- |
| instruments and contracts | Stable exchange, symbol, expiry and contract identities, with dated Kite token mappings |
| sessions | Trading calendars, cash and futures session boundaries, auctions and exclusions |
| bars and bar revisions | Cash, futures and index bars at their true intervals, sources and completion states |
| daily official values | NSE close, settlement and other exchange end-of-day values |
| daily supplementary facts | Delivery, participant positions, market-wide limits, ban status and other NSE inputs |
| indicators and strategy results | Values linked to inputs, calculation version and quality flags |
| legacy observations | Imported screener outputs whose underlying minute history is unavailable |
| journal and application settings | Copied user records and operating configuration |
| import and data-quality records | Source hashes, row counts, gaps, corrections and processing progress |

One-minute bars become the durable base for new three-minute, five-minute, fifteen-minute, thirty-minute, seventy-five-minute and daily aggregations. Preserve the original interval of older history. See storage_policy.md for local retention and archive restoration.
Store each futures contract separately and resolve near/next month from dated contract mappings.
Key bars by stable instrument identity, start time and interval, with source revisions recorded separately. Repeated downloads must be idempotent, meaning that retrying the same import creates no duplicate bars.
On recovery, reconcile the affected interval and rebuild dependent aggregates and indicators.

### Intraday to daily

Daily open is the first eligible bar's open, high and low are the day's extrema, close is the last eligible bar's close, and volume is the sum of interval volumes.
OI is a level at a point in time. Use the applicable final observation for a daily level and calculate changes against the matching contract baseline.
Keep the derived last-trade close and official close or settlement as explicitly named fields. Auction/session treatment is effective-dated.
Retain original minute history as daily bars accumulate. An incomplete day stays marked incomplete.

NSE supplementary feeds still supply delivery, participant data and similar fields. Those values cannot be reconstructed from the Kite OHLCV/OI candle fields.
Official references
- https://kite.trade/docs/connect/v3/historical/
- https://kite.trade/docs/connect/v3/websocket/
- https://nsearchives.nseindia.com/web/mediaattachment/2026-11/FAQs_for_CM_and_FO_FOR_CAS_2.0_20261109152618.pdf

### Live data and gap recovery

Validate the existing instrument universe before extending subscriptions beyond the three verified instruments.
Use WebSocket updates for timely prices and provisional candles. Check timestamps, feed freshness, duplicate updates and cumulative-volume differences.
A received update is a feed observation. WebSocket delivery can miss individual trades, so reconcile completed candles against Kite historical candles and record corrections.
After a disconnect, reconnect, restore subscriptions, identify affected intervals and repair available candle gaps.
Historical candles do not reproduce every missed intraminute OI observation. Preserve quality flags where the source cannot reconstruct a required metric.
Approve a retention policy appropriate to Kite's terms before retaining a new market-data archive. Existing copied user history remains available for development.
Kite's continuous expired-futures history is daily. Check availability by actual contract before promising intraday backfills.

### Calculations and strategies

Create a field-by-field mapping of the user's current Pine code to Python, including warm-up history, session resets, missing values, futures rolls, precision and output timing.
Reuse and test existing Python implementations where their behaviour matches the current Pine specification.
Calculate Pine-style VWAP from one-minute typical price times minute volume. Preserve the distinction between that indicator and exchange traded-value VWAP.
Relative volume needs historical volume at the same point in previous sessions. Daily volume alone cannot reconstruct that curve.
Validate price levels, VWAP, RVOL, OI levels and changes, OI averages, futures volume ratios, sector breadth, momentum, OIC, Last 90 and Algo Trail.
Check outputs against recorded Pine results on comparable inputs. Explain differences caused by data source, incomplete coverage or deliberate rule changes.
Present each proposed rule or threshold change to the user.

### Dashboard and operations

Copy the current UI and required calculation code into this project, map every screen and API to its required data, and implement the unified database access layer.
Show login state, last data time, feed disconnection and incomplete data clearly.
Run the complete local dashboard from a single launcher. Provide restart, shutdown, backup and recovery instructions.
Verify secrets stay out of logs, exports and version control. Re-login follows Kite's daily token expiry.
Scope remote access and the existing public web copy with the user. Kite's terms restrict public live-data redistribution.
TradingView-dependent inputs, exports and links are included in the final dependency audit.

## Milestones and acceptance

| Milestone | Target | Inspectable result | Acceptance |
| --- | --- | --- | --- |
| 1 Independent project and agreed architecture | Today, now | Folder tree, moved helper, this plan | User validates the full design and first build step |
| 2 Persistent live feed | Today before market close | Status screen, complete symbol mapping and timestamped reception results | Required cash, futures and indices report, reconnect is exercised and missing symbols are named |
| 3 Copied history and unified database | Today evening | Import manifest, single database and coverage report | Legacy source copies verified, row counts and date/symbol coverage reconciled, source/interval preserved |
| 4 Pine calculations and strategies | Tonight | Formula mapping and comparison results | Required calculations checked with adequate history, source differences explained, missing results flagged |
| 5 Integrated local application | Tomorrow before market open target | One launcher, login and usable dashboard | All required screens and journal work from the new database and project alone |
| 6 Full live rehearsal and release | Tomorrow during and after market | Feed, indicators, restart/recovery and EOD checks | Fresh complete bars and outputs reconcile, late-session logic checked, critical defects resolved |
| 7 Cutover and cancellation evidence | Tomorrow evening before user's deadline | Readiness report and operating guide | User reviews remaining issues and confirms cutover; cancellation request is handled explicitly |

These are target milestones. Today’s three-instrument success verifies connection access. The remaining work includes persistent collection, database consolidation and the complete UI integration.
Report any threat to tomorrow's target as soon as it is evidenced. The cancellation deadline is a user constraint independent of a pass/fail assessment.
The exact Friday cancellation time remains to be confirmed.

## Migration sequence

1. Approve the architecture and current instrument universe.
2. Inventory the legacy code, both databases, configuration, source files and required dashboard features.
3. Copy the selected material consistently into data/imports and migration/reference. Verify hashes and row counts.
4. Build the unified schema and adapters, import into a new database and reconcile counts and values.
5. Connect collection, calculations, strategies and UI in this project.
6. Run offline replays, then Friday's full live session. Record feed and calculation differences.
7. Back up the new database, verify restore, and approve the new launcher for daily use.

Legacy SQLite and DuckDB snapshots are migration input artifacts. The new application opens its single operating database.
Raw import files and backup snapshots support traceability and recovery.

## Decisions for user validation

- Approve Python and one DuckDB database with one application service owning writes.
- Approve copying and adapting the current dashboard, strategies and selected history into this independent project.
- Approve minute history as the basis for derived bars, with official and supplementary NSE fields stored alongside.
- Confirm local-laptop access for the initial cutover and the exact Friday cancellation deadline.
- Validate instrument coverage, source/retention policy and session rules at their implementation checkpoints.

## Learning and validation

Before each major milestone, explain what it provides, why it is needed, and the main tradeoff.
Show a concrete result, then record the user's validation and the next step.
The user approves architecture, formula changes, historical substitutions, retention, public publishing and production cutover.