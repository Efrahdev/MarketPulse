"""Market Pulse Control Centre: one place to start, watch and stop every part of the app.

- instance.py   one copy of each process (OS file locks that cannot go stale) and the fixed ports
- clock.py      the NSE trading clock (open, closed, holiday) from config/market_calendar.json
- health.py     plain rules that turn raw facts into "process" and "data" health (no I/O, tested)
- kite_auth.py  Kite sign-in from the Control Centre page (credentials stay in memory only)
- services.py   inside the session process: starts and stops the collector, history, NSE update,
                engine slot and integrity check; answers /api/control/* on port 8766
- integrity.py  data completeness and freshness queries (DuckDB, run on demand)
- supervisor.py the Control Centre itself, a small separate process on port 8767 that never opens
                the database: it starts and stops the session process and shows what it reports
"""
