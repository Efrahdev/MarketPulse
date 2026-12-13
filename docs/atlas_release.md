# Forward Atlas: preflight, hold criteria and rollback

The Atlas tab is read-only. It adds no database writer, no migration, no order path and no change to strategy, ranking or risk. The map is computed once per published daily generation by the engine's background thread, kept in memory as immutable bytes, and served only when it is current. A browser never computes it.

Nothing here deploys. Run every step on an isolated copy or the offline preview, never against the live process.

## 1. Preflight (owner PC, from the repository root)

1. Unit tests (Python):

       .venv\Scripts\python.exe -m unittest tests.test_atlas tests.test_atlas_warmstart

   Every duckdb-gated class (Route, EngineRetry, Join) must run here, not skip.

2. Frontend tests:

       node --test tests\atlas.test.mjs tests\js_syntax.test.mjs

   `js_syntax` parses every served JavaScript file as a module or script, the way the browser loads it. A failure here holds the release.

3. Freeze the warm-start manifest from the private cash ZIPs (writes under `data/`, which Git ignores):

       .venv\Scripts\python.exe -B scripts\atlas_warmstart_manifest.py

   Record the printed sha256.

4. Warm-start check on a **copy** of the database, never the live file:

       .venv\Scripts\python.exe -B scripts\atlas_warmstart_check.py --db <copy>.duckdb --through 2026-12-11

   Exit 0 required. The "database alone" row is expected to be empty (69 sessions); the "warm-start" row must show non-zero L-known, R-known, paired and plotted sectors.

5. Oracle comparison (private test files, never committed or used as app data):

       .venv\Scripts\python.exe -B scripts\atlas_oracle_compare.py --evidence <private>\atlas_sector_evidence.json --receipt <private>\verification_receipt.json --db <copy>.duckdb --through 2026-12-11 --assume-current-reference --warmstart

   Every date must PASS.

6. Isolated preview (offline; does not start the collector):

       scripts\start_preview.cmd

7. Browser check against the preview (uses the installed Chrome; writes screenshots and `receipt.json` under `runtime/performance/atlas`, which Git ignores):

       .venv\Scripts\python.exe -B scripts\atlas_browser_check.py --base http://127.0.0.1:8766

   Checks 1217, 1920, 390 and 360 px in dark and light themes: sector ladder matches the API, axis titles, no `%` on the field, keyboard freeze steps, Evidence toggle, honest refusal text, no overflow, console errors, CSP violations or failed static assets. It also times the cold open and the warm return.

8. Latency:

       .venv\Scripts\python.exe -B scripts\atlas_benchmark.py --base http://127.0.0.1:8766 --n 50

   Warm p95 of `/api/rotation/atlas` must be at most 50 ms.

## 2. Hold criteria

Hold the release if any of these is true:

- any preflight step fails, or a duckdb-gated test skips;
- the warm-start check or the map status reports zero paired stocks, or `/api/rotation/atlas` answers 503 on the preview after the first publication;
- any oracle date fails;
- the browser check reports a layout, console, CSP or asset failure on any viewport;
- warm map p95 is above 50 ms;
- the status shows a model version, source fingerprint or publication time that does not match the run.

## 3. Rollback (reversible, smallest first)

1. **Switch off the producer.** Set `"producer_enabled": false` in `config/atlas.json`. The route answers 503 "disabled" at once (the switch is read on every request, cached by file time), and the engine stops publishing on its next step. No restart. An open tab shows the disabled reason and clears the map.
2. **Hide the tab.** Set `ATLAS_ENABLED = false` in `src/market_pulse/web/static/legacy/js/core.js`. The tab disappears and `#atlas` falls back to Rotation. Needs an owner-run app restart and a browser reload.
3. **Revert the code.** `git revert` the candidate commits on a branch. There are no database writes or migrations to undo, and the warm-start manifest lives under `data/` outside Git.

## 4. Rollback receipt

Record: the time (IST), which level was used, the commit checked out, the value of `producer_enabled`, the `/api/rotation/atlas/status` reply after the change, and confirmation that the Rotation tab still loads.
