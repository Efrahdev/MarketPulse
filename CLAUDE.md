# CLAUDE.md: Market Pulse Zerodha

Rules and current architecture for every agent. `AGENTS.md` only points here. History, measurements and the reasons behind past decisions are in [`docs/changelog.md`](docs/changelog.md); read it when you need the "why". Last checked against the code: 15 December 2026 (release-2026-12-14 plus tracker item 12).

Code lives under `src/market_pulse/`. Paths below are relative to it, except those starting with `config/`, `scripts/`, `tests/`, `docs/` or `data/`, which are relative to the project root.

## What this is

A local NSE analytics app for one Windows 11 laptop (i5-1335U, 16 GB RAM, NVMe SSD; Python 3.14 with the GIL; DuckDB 2.0.1). It reads Zerodha Kite one-minute candles (live WebSocket plus REST history) and official NSE end-of-day files into one DuckDB database and shows them as a dashboard and a fast chart.

- Root: `C:\Users\ayaan\Desktop\Market Pulse Zerodha`. Universe: 220 F&O stocks (cash and monthly futures), 5 indices, NIFTY and BANKNIFTY futures (`config/universe.json`).
- Top goal: **speed**. Chart and dashboard replies under 1 s; a new candle on screen within 1 s of the minute closing. Latency is the main cost to cut.
- Looks like TradingView, but faster. No drawing tools, indicator menu or saved layouts.
- Research only. The app never places orders.

## Key rules

- **Never place real orders.** No order API is called anywhere.
- **Credentials stay private**: never in files, logs, commits or published pages. The Kite key and secret are typed into the Control Centre and kept in memory only.
- The GitHub repository is **public**: never commit data, databases, keys, tokens, `.env`, credentials or `settings.local.json`. `.gitignore` already excludes `data/`, `runtime/`, `.venv/`, `backups/`, `*.zip`, `*.duckdb`.
- `C:\Users\ayaan\Desktop\NSE DATA` is a read-only source: copy from it, never write to it.
- **One DuckDB owner.** While the session runs, no other process can open the database, not even read-only. Read live data through the API, or stop the session first. Research reads a backup copy.
- **Speed first.** Never add work to a request path without measuring. Measure every performance change before and after with the stage timings, and keep it reversible.
- Use real data only. Keep source, interval, contract identity, missing values and revisions. Never invent or fill missing OI or minutes.
- Holidays and session times live in `config/market_calendar.json`, never in code. 2027 is provisional until NSE publishes its circular.
- Ask before replacing the production launch procedure or publishing anything externally. Do not republish the `gh-pages` web copy: it holds real snapshot data.
- Report measured results, not claims. Nothing is "ready" until the end-to-end checks pass.
- Pages show only data, labels, headings and status lines. Any text that explains goes behind a small (i) info icon (`mpInfo` in `web/static/perf.js`).
- Every stock name on the dashboard gets the tiny chart mark (`mpChartMark` in `perf.js`); clicking the name still opens the stock card.
- Trading costs (brokerage, taxes) belong in the backtest module only, not in the app: signals, odds and expected values are gross. One Zerodha cost function and the tax rules: `backtest/costs.py`, rates in dated eras in `config/zerodha_costs.json`; every era is marked verified with the day it was checked and its dated sources (plan B7), and exchange charges are NSE's total per side including the ₹10/crore IPFT contribution (₹307/crore cash, ₹183/crore futures, both eras). A new rate change needs a new era with its own sources, never an edit of an old one without a source. Slippage is a model in the same file (block `slippage`, `verified: false` until measured from Kite one-minute bars): per leg, half spread + k × daily volatility × √(order value / average daily traded value); `backtest/expectancy.net_r` uses it by default (`liquidity(features)` gives the traded value and volatility as of the signal close; without them only the half spread is charged and counted). Nothing outside `backtest/` imports it. The backtest data model (vendor file format, expiry calendar with the Thursday-to-Tuesday switch on 1 Sep 2025, point-in-time F&O list, register checks) is `backtest/data_model.py`, documented in `docs/backtest_data_model.md`. The evidence ledger (`backtest/evidence.py`, `docs/evidence_ledger.md`) judges an idea by next-day-open-to-close-h excess returns against the equal-weight F&O members, counts only independent dates or clusters, compares with shuffled scores, and grades with a Bonferroni bar over every trial it has recorded; it is insert-only in `data/research/evidence_ledger.duckdb` and refuses real data while `real_data_enabled` is false. Research protocols are pre-registered in `config/protocols/` before any real observation: each file's fingerprint is pinned in `backtest/protocols.py` and written to the ledger by `scripts/register_protocols.py`; a changed idea gets a new file and name, never an edited one. Shared exact statistics (Beta, Jeffreys interval, Spearman, bootstrap): `stats.py`.
- No backtests and no multi-year backfill until the owner chooses a data vendor.

## Git and releases

- Remote `origin` = `https://github.com/Efrahdev/MarketPulse.git`. **`main` is the only long-lived branch** (plus `gh-pages`, left alone). Old branches are kept as `archive/<name>` tags.
- Work: a short branch from `origin/main` → pull request → GitHub Actions green → merge to `main`. One tracker item per branch.
- Each release on `main` gets an annotated tag `release-YYYY-MM-DD[.n]`. `/api/build` shows the running commit, branch, `modified` flag and tag.
- Commit identity: `Efrahdev <354392088+Efrahdev@users.noreply.github.com>`. Do not commit or push unless asked.
- Laptop: Git for Windows at `C:\Program Files\Git\cmd` (not on PATH in every shell). To update: stop the app (04), `git fetch`, `git checkout -B main origin/main`, start it (01).
- Never merge PR #28's history; keep it isolated.

## Architecture (one process, one database)

`session.py` owns `data/database/market_pulse.duckdb` and runs everything as threads in one Python process:

1. **Live collector** (`connectors/kite/collector.py`): WebSocket ticks → one-minute candles (`source='kite_websocket'`, provisional). A separate writer thread commits every 2 s and retries on failure; nothing is dropped. Stops at 16:00 IST. Unsaved minutes are served from memory (`live_minutes.py`).
2. **Kite history** (`connectors/kite/history.py`): REST minute history with futures OI (`source='kite_historical'`), 45-day windows, gaps first, then instruments on screen, then the routine check; about 6 minutes a pass at 3 requests a second.
3. **Web server** (`web/server.py`): `ThreadingHTTPServer` on `127.0.0.1:8766` (backlog 128). Dashboard, chart and JSON API, the chart bar store, the dashboard pre-build thread and the rotation engine thread.
4. **Nightly NSE workflow** (`nse/pipeline.py`): download → load → clean → adjust → signals → strategy. Started from Setup → **Pull all data**. Today's unpublished reports wait for a later run; any other missing report stops the run and is named.

**Priorities** (`admission.py`): collector writes > a user's request > dashboard pre-builds (`snapshot`) > Kite history writes > chart warm-up > Atlas build. Background work pauses at safe points while urgent work runs. The Atlas build gives way to Kite history and chart warm-up (and the finished-day rebuild, which runs as history) for at most `ATLAS_BULK_WAIT` (60 s) in total per build, counting only the time when nothing but history or warm-up is active (re-read whenever work starts or stops); behind a request, pre-build or collector write it waits as before, up to 10 s at each pause point with no total cap.

**Control Centre** (`control/`, port 8767): never opens the database. Starts and stops the session, shows health (`control/health.py`), data integrity (`control/integrity.py`) and the engine slot. One copy only (OS file locks in `runtime/locks/`). Launchers in the root: `01 - START MARKET PULSE`, `02 - OPEN DASHBOARD`, `03 - CONTROL CENTRE`, `04 - STOP MARKET PULSE`, `05 - USER GUIDE`.

## Data (DuckDB)

| Schema | Holds |
|---|---|
| `market` | `bars_1m` (OHLCV + OI per instrument, minute and source), instruments, history ledger; view `candles_1m` |
| `raw`, `ref`, `clean`, `sig`, `feed`, `meta` | NSE end-of-day shelves (`nse/eod_schema.sql`) |
| `strategy` | End-of-day strategy results (`nse/strategy_schema.sql`) |
| `intel` | Rotation engine: reference history, snapshots (never changed), signal journal, live shortlist |

- **One-minute OHLCV + OI is the durable base, kept forever** (owner, 14 Dec 2026; `config/storage_policy.json` `minute_retention: permanent`). Nothing deletes `market.bars_1m`, and no coarser interval is stored as a second copy: every 3, 15, 75-minute or daily view is derived from it (`tests/test_minute_retention.py`).
- **Source rule** (above `PREFERRED_CANDLES` in `connectors/kite/history.py`, and the `candles_1m` view): Kite history beats the WebSocket minute, then the newest `last_observed_at`. Rows are never changed or deleted.
- **Change counters** (`revisions.py`): writers bump after COMMIT; readers freeze them before reading, so a reply is never labelled newer than its data.
- **Prices and corporate actions**: one register, `config/quant_corporate_actions_2026_research.json` (`intelligence/corporate_actions.REGISTER`), and one price kernel, `price_kernel.py` (`VERSION`, in the Rotation model version). Every daily return (Rotation, Atlas, the strategy, PWM and dashboard day changes, the live row) is the close against the previous close restated by the register, accepted only when NSE's previous close states the basis (raw, or adjusted on an ex-date), no complex action falls that day, OHLC is complete and the move is within 25% unless the register verifies it; a Muhurat session folds into the next analysis day. A blocked day blocks every return window across it; a basis break (unknown basis, complex action, mismatch) also restarts the stock's level history. Displays show the move on a stated basis even when it is not accepted. Levels and quantities are restated in the share terms of a cut-off (prices × factor, quantities ÷ factor, ex-date OI change empty); an action after the cut-off is not applied, so a past day shows its own prices. The nightly check lists unexplained previous-close jumps and unrecorded moves beyond 25%: add each to the register. Stored `clean` rows stay raw.
- **Sector and industry names**: one list, `taxonomy.py` (NSE names from `config/nse_industries.csv`; short codes in `web/legacy_reference/config.json` `sector_codes`). Chips and chart labels show the code, sentences the full name. No classification = "Unmapped" everywhere. Never add a second alias table.
- **Forward log** (`forward_log.py`, schema `forward`): after the close, before the backup, the session freezes the day's steady build-up (`/api/strategy` intraday) and the `/api/day` board (per stock: last-scan readings, unusual adds `add_k` and cuts `red_k`, patterns) once, insert-only, with the build and commit. A frozen session is never rewritten, even by newer code: it is the record of what the app said that day.
- **Decision journal** (`journal.py`, schema `journal`, plan B1): insert-only, one row per decision (each nightly strategy run; each published Rotation reading, daily and intraday) with session, decision time, data cut-off, feed revision, calculation version, settings hash, build and commit, and one row per candidate (instrument NSE cash, side, stage, state, reasons, features, coverage). Its selected / rejected / vetoed / pending counts must equal the counts of the reply the screen is served (`record` refuses otherwise); filled / unfilled are the strategy's morning execution records made in that run (plan B3; null for Rotation). A Rotation reading that repeats the previous candidates points at their rows (`candidates_from`). Outcomes are added later in `journal.outcome`, never by changing a decision. The strategy reply puts every candidate on exactly one list (act, watch, rejected). A journal failure never blocks a Rotation reading: it is logged in `intel.engine_run` (clock `journal`).
- **Backup** (`storage/backup.py`): after collection ends, CHECKPOINT → copy to `data/backups/market_pulse_YYYYMMDD.duckdb` → verify → keep the newest 2. There is no eviction.
- **Research reads the backup** (`storage/research.py`): every research or check script opens its database with `research.connect(path=None)`: the newest verified nightly backup (its manifest has a candle count), read-only. The live file is refused however its path is spelled. Only the launcher's `startup_history_check.py` opens the live file, read-only, before the app starts (`tests/test_research_db.py`).

## Signals

- **Relative strength**: one kernel, `relative_strength.py`. Every RS number is a sum of daily log relative returns against the **equal-weight F&O market** (stocks in F&O at the previous close), or against leave-one-out industry, then sector, then market peers with at least 3 others. Used by the rotation engine (`intelligence/features.py`) and the Short-term strategy (`nse/signals.py`, `nse/engine.py`). Nifty 50 is context only. RS, resilience and peer strength each keep their own visual, even where a combined score exists.
- **Rotation engine** (`intelligence/`, config `config/rotation_model.json`, its hash = the model version): point-in-time panel → universe → features → scores 0–100 → group states → snapshots. Daily step when NSE data changes; intraday once per completed 15-minute slot. Selection rules in `config/rotation_selection.json`. Scores: Momentum, Emergence, Participation, Entry quality, Risk and **Data coverage** (D: the share of inputs present and fresh; called Confidence until 15 Dec 2026, never a win probability; stored column `intel.snapshot_entity.data_coverage`, renamed in place by `intelligence/schema.ensure`). Replies served from memory (`intelligence/api.py`, `/api/rotation/*`).
- **Forward Atlas** (`intelligence/atlas*.py`, pins in `intelligence/atlas_pinned/`): R = H40 resilience, L = H20 peer strength, and `x5`/`x20` = RS over 5 and 20 sessions from the one RS kernel on the Atlas's own returns and eligibility (sector `x5`/`x20` = the median over the same eligible members as R). Publishes only the latest completed session's freeze, built in-process after the daily publication. Warm start from a frozen manifest (`config/atlas.json`); fails clearly, no fallback.
- **Price-OI states**: four neutral names from the two signs of the day's price and futures OI change, `oi_states.py`: `price_up_oi_up`, `price_down_oi_up`, `price_up_oi_down`, `price_down_oi_down`. Code, columns and API fields use only these; "Long build-up", "Short covering" and the rest are display labels (`oi_states.LABEL`, the pages' label maps), because the data cannot say who opened or closed a contract. `nse/pipeline.migrate` renamed the old stored columns and values in place.
- **Short-term strategy** (`nse/engine.py`, `strategy.py`, config `config/nse_strategy.json`): four ingredients (energy, absorption, sponsorship, ignition) blend into conviction; playbooks coiled breakout, shakeout reclaim, markup pullback, steady build-up. Fuel and the trapped-side cost basis, the trapped-short squeeze, Algo Trail and the Last 90 lens were removed (tracker 19): the data cannot identify who is trapped or which flow is an algorithm. Do not bring them back without evidence from the ledger.
- **Odds** (`nse/engine.py` `independent`, `odds_table`, `lookup_odds`): trades whose holding windows overlap count as one independent case; each trade's win probability starts at its break-even rate 1 / (1 + R:R), worth `odds.prior_strength` cases, and only the playbook's independent cases move it (Jeffreys interval, `stats.py`). No playbook acts below 30 independent cases.
- **Act is frozen** (`odds.act_frozen`, tracker 17): until a backtest on real data shows evidence for a playbook, a plan that passes every test is decided `frozen` and stays on the watch list; the authorised state stays empty. Thresholds are provisional and uncalibrated; treat every setup as a watch list.
- **Cash is the execution instrument; futures data is evidence only** (plan B2). Every strategy candidate has one of four nested states (`engine.STATES`, table `strategy.candidate_state`): observed, qualified (passes every analytical test), hypothetical (a whole-share cash size inside capital, total open risk and sector limits: paper only), authorised (empty while act is frozen). Sizing and limits never remove a candidate; a short is not sized (a cash short cannot be held overnight). The F&O ban and thin futures turnover are futures flags (`fno_ban`, `thin_futures`; Rotation reason `futures_flag_fno_ban`), never vetoes, event risk or gates. The pump veto's "thin stock" test reads cash turnover.
- **Evening plan and morning execution** (`nse/execution.py`, config `execution`, plan B3): the evening plan (entry reference = the signal close, stop, target, time stop) uses data up to the close only (`tests/test_execution.py` recomputes it from inputs cut at the signal day). The morning execution record is made at the next session's official open (the pre-open auction price, known before 09:15) under `B3 execution rule v1`: decided at that price, a market order at 09:15, filled at the official open; no fill on a missing open, an open at or through the stop or beyond the target, or reward to risk at the open below `min_rr_at_entry` (close 100, stop 95, target 110, open 108: 0.154R, skipped). Past cases and tomorrow's hypothetical plans follow the same rule. A plan's expected value is the realised mean R per signal of its playbook's past cases known that evening (no-fills 0 R, time and gap exits at their real R), with a date-block interval; it is gross. Net R (dated delivery charges per leg, slippage by order size) is computed in `backtest/expectancy.py` only.
- **Coverage and unknowns** (plan B4): conviction carries `conviction_coverage_<side>` (the share of the four ingredients, by blend weight, that have a score) and is ranked against complete scores of eligible stocks over a fixed `percentile.conviction_rank_sessions` (60) sessions; an incomplete score is ranked, flagged and vetoed below `vetoes.min_conviction_coverage` (100%), never pooled as equal. Each candidate stores its coverage, the blend weights it really used and a results event state (`engine.event_state`): detected (veto), verified_none (the calendar lists the next result after the holding window) or unknown (empty calendar or no later date; shown, never authorised). Rotation: a stock's group breadth tests use its peers only (leave-one-out) and need `min_confirming_peers` (3); the group's own breadth keeps every member.

## Dashboard and chart

- **Dashboard** (`web/static/legacy/`): tabs Home, Relative Strength (internal id `rotation`), Atlas, Sectors, All Stocks, Setup, plus the stock card. The date picker opens every stored session.
- **Type and layout** (owner brief, 15 Dec 2026): `legacy/type.css`, linked last, is the one type system for every tab: numbers in 'MP Digits' (the computer's own Arial Bold, digits only, as on the Home timeline), text in Rubik, one size scale and one page-heading token. Explanations sit behind small (i) notes (`pulseInfo` in `util.js`), not on the page. Home: Momentum, Participation, a compact Price card (NIFTY 50's own 15-minute candles with the median stock line), then OI · RVOL; one PD strip (PDH, PDV, PDL, RVOL) above the cards. Atlas: the map beside Sectors by stage (every sector, no inner scroll, matching edges), an expand button opens the map at about 90% of the screen. Home's Price card has the same expand button: the same chart element moves into a dialog of about 75% of the screen (96 × 86% under 900 px), with no new request; X, Escape or the backdrop put it back and return focus and scroll.
- **RVOL** (`market_view.fill_stock`, 15 Dec 2026): the legacy value (cash volume from 09:15 ÷ the mean of up to 20 earlier sessions whole from 09:15 to the same point, `rvol_reference`) is kept wherever it is defined. Only where it is blank because an earlier bucket of today is missing, short or of unknown volume does a later valid scan get a coverage-matched value (`rvol_recovered`): today's observed buckets ÷ the mean of the same buckets in up to 20 earlier sessions where all of them are whole, blank under 5, never today's own data. The missing bucket stays blank; OI, volume and VWAP are not touched. `scripts/rvol_trace.py` traces it read-only (`--base` a running server, `--backup` the newest backup).
- **Refresh**: `legacy_view.version` moves once per `dashboard_refresh_minutes` (5, `config/dashboard_rules.json`) during the session, and on corrections, uploads, nightly runs and restarts.
- **Publish before showing** (`web/prebuild.py`): when the version moves, the products pages asked for in the last 15 minutes are rebuilt in the background. Pages see the new version only once those are built (`Prebuild.shown`, at most a 90 s hold), so a reload is answered from memory.
- **Kept replies** (`server.plan`), **day store** (`web/day_store.py`, finished days kept on disk by fingerprint), **kept walk** (`market_view.PastFold`) and **shared reads** (`web/shared_reads.py`, one build per lane) keep request-time work small.
- **Relative Strength tab** (`legacy/js/rs-*.js`): one scatter, X = RS 5 or 20 sessions, Y = Atlas R, both from the same Atlas map (one universe, one return definition, one freeze). The Rotation workspace for that freeze supplies names, industries and the sector roster only; a map without `x5`/`x20` is refused. Every Stocks ranked row has Chart (`mpChartMark.open`) and Stock card buttons, each opening a new tab and changing nothing on the page; + only pins. A refusal shows the server's own reason (the Atlas build phase with its times, or a failed build's reason and next try) and leaves no rows of an earlier reading; a matching reading with no rows says so in the table.
- **Setup** (`legacy/js/setup.js`): End of day data (one Pull all data button, run state, one bullet per NSE report for 5 weekdays, last run folded) and From Zerodha (rows received per session, last 15 days). Nothing else.
- **Chart** (`/chart`, `web/bar_store.py`, `web/static/chart/`, Lightweight Charts 5.3.0): 3, 15 and 75 minutes; candles, VWAP, volume, the **OI change pane directly under price** (more important to the owner than raw OI), OI pane, gap zones. Bars are built once per instrument and kept in memory (300 MB budget); live updates are pushed over Server-Sent Events (`/api/stream`).

## Build identity and timings

- `perf.py` hashes the code at start-up (build id, `X-Market-Pulse-Build` header). `GET /api/build` adds commit, branch, `modified` and release tag. A red bar asks open tabs to reload after a restart with new code.
- Every `/api/*` reply has a `Server-Timing` header (`wait`, `lock`, `sql`, `json`, `py`, `total`). `GET /api/perf` gives p50/p95/p99 per route; `scripts\perf_baseline.py` makes a repeatable baseline.

## How to run

| Need | Run |
|---|---|
| Daily use | `01 - START MARKET PULSE.cmd`, then `02` dashboard, `03` Control Centre, `04` graceful stop |
| First time or new requirements | `scripts\setup_environment.cmd` |
| Console session | `scripts\start_session.cmd` (`--managed`, `--offline`, `--history-only`, `--until HH:MM`, `--port`, `--no-browser`) |
| Stored data, no sign-in | `scripts\start_preview.cmd` |
| Running build vs files on disk | `scripts\build_check.py` |
| What is running | `scripts\control.py status` |

## Tests

GitHub Actions (`.github/workflows/tests.yml`) runs both suites on every push and pull request. The tests make their own synthetic data; no database or keys are needed.

    python -m unittest discover -s tests
    node --test tests/*.mjs

Browser checks against a running copy: `scripts/rs_browser_check.py`, `scripts/atlas_browser_check.py`, `scripts/ui_refactor_browser_check.py --base <offline preview> --compare <main preview>` (type, Home cards, PD strip, Price candles, Atlas panel and expanded map, numeric and latency parity with main; screenshots in both themes); `scripts/ui_refactor_preview.py` builds the two isolated previews.

### Relative Strength: isolated QA

Never test against the live checkout, live database, sign-in or orders. Use a fresh clone with a copy of a backup at `data/database/market_pulse.duckdb` (plus `data/atlas/` and `data/nse/daily/cash_bhavcopy/` for the Atlas warm start), on port 8768 (candidate) or 8769 (baseline), never 8766 or 8767. Never start a QA session by hand: run each check through `scripts/qa_session.py`, which starts `session.py --offline --port <port> --no-browser --lifeline` in the clone, runs the command and stops the session however the command ends (pass, fail, Ctrl+C, a terminate signal, or the wrapper killed outright, through the closed stdin pipe). For example `python -B scripts/qa_session.py --session 8768 --session 8769=<baseline clone> -- python -B scripts/rs_check.py --base http://127.0.0.1:8768 --legacy-base http://127.0.0.1:8769`. With no command it holds the sessions until Ctrl+C. Stop a leftover with `qa_session.py --stop <port>`.

## Keeping this file current

After any change to code, config, launchers or decisions, update the matching section here in the same piece of work and delete anything it makes untrue. Keep this file to rules and current architecture (about 10 KB). Put history, measurements and reasons in `docs/changelog.md`, newest first.
