# Market Pulse Zerodha

Independent local application and migration project for replacing TradingView.

## Daily use

Double-click the numbered files in this folder: **01 - START MARKET PULSE**, **02 - OPEN DASHBOARD**, **03 - CONTROL CENTRE**, **04 - STOP MARKET PULSE**. **05 - USER GUIDE** explains everything in plain English. The Control Centre (http://127.0.0.1:8767/) starts, stops and checks every part; nothing is ever started twice.

## First-time setup

Run [setup_environment.cmd](scripts/setup_environment.cmd) once. It creates a private Python environment in `.venv`, installs the exact package versions in [requirements.txt](requirements.txt) and records everything installed in `requirements.lock.txt`. All launchers use that environment through [python.cmd](scripts/python.cmd). If `.venv` is missing they fall back to the system Python 3.14, as before. Run the setup again after changing requirements.txt.

## Preview the app now

Open [start_preview.cmd](scripts/start_preview.cmd) to launch the dashboard using stored data. This mode does not require Kite sign-in. Close its console before starting the live session so the live process can open the operating database.

The five retained views use the official NSE close where Zerodha minutes are unavailable. **Setup** runs the nightly NSE download, DuckDB import and strategy rebuild and shows the local EOD inbox. Use **Import delivery report** for an NSE security-wise delivery CSV.

## Run the integrated session

Open [start_session.cmd](scripts/start_session.cmd) to use the existing collector, the Kite minute backfill and the five-page Market Pulse dashboard in one process. See [Zerodha session and backfill](docs/zerodha_session.md) for operating modes, delivery coverage and TradingView comparison.

The session owns the DuckDB connection. Tabs share completed API replies in a bounded in-memory cache. The server also shares calculations already in progress and limits how many distinct reads can run or wait. The current market overview, chart prices and chart indicators have separate capacity. Feed status comes directly from the collector's status file.

Open [/chart](http://127.0.0.1:8766/chart) for the standalone chart: 3- and 15-minute bars with VWAP, previous-day VWAP, volume, open interest and **Gaps** (price gaps shaded until price trades back across them). The service keeps these bars pre-built in memory (`web/bar_store.py`), so a chart opens in a fraction of a second; after that the page asks once a second for only the bars that changed. **Style** (or the gear beside any legend line) sets colour, transparency, line style and type for every series; the choice is saved in the browser. Type a symbol anywhere on the chart to search. If the dashboard cannot start, **Retry dashboard** repeats the original request and **Open chart** remains available.

## Holidays, closing times and backups

NSE holidays and closing times live in [market_calendar.json](config/market_calendar.json). Add each new year's holidays from the NSE circular and set its status to `official`. The session prints a warning from December onwards while next year is still provisional or missing.

After live collection ends, the session saves one verified copy of the database per trading day in data/backups, keeps the newest two and writes a small manifest next to each copy. Settings are under `nightly_backup` in [storage_policy.json](config/storage_policy.json).

## Folders

- config holds application settings and the approved market universe.
- src/market_pulse/connectors holds Kite and NSE input code.
- src/market_pulse/storage holds the database schema, import and revision logic.
- src/market_pulse/calculations holds candles and indicator calculations.
- src/market_pulse/strategies holds the strategy implementations.
- src/market_pulse/web holds the local dashboard and its API.
- scripts holds user launchers and maintenance commands.
- data/imports holds copied legacy source material.
- data/database will hold the single operating market_pulse.duckdb database.
- data/backups holds the two newest nightly copies of that database.
- runtime holds connection status, logs and temporary state.
- tests holds the migration and application checks.
- migration holds the source inventory and verified relocation record.
- docs holds the implementation plan, approved decisions and operating instructions.

## Run the existing connection check

Open scripts/start_live_check.cmd from File Explorer, or run this in Command Prompt.

    python -I "C:\Users\ayaan\Desktop\Market Pulse Zerodha\src\market_pulse\connectors\kite\live_check.py"

The registered callback remains http://127.0.0.1:8765/kite/callback.
The helper asks for the API Key and API Secret locally, opens Kite login and checks SBIN cash plus the two nearest futures.
The --history option checks a small sample of today's completed five-minute candles.
## NSE sector and industry classifications

The dashboard resolves company classifications from the NSE quote reference in config/stock_reference.csv and the official industry codes in config/nse_industries.csv. Stocks awaiting NSE verification appear as Unclassified and continue to count in market-wide breadth and stock views.

Run `python scripts/refresh_nse_classifications.py` from the project root to refresh the configured universe, or append individual NSE symbols. Successful lookups replace the previous values and are visible on the next dashboard request. Failed lookups retain the last verified value. The refresh reads NSE’s equity quote feed and resolves its sector and industry against the published hierarchy. The July 2023 taxonomy is linked from the [NSE Indices industry classification page](https://www.niftyindices.com/resources/industry-classification).
