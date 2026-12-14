# Forward Atlas: preflight, hold criteria and rollback

The Atlas tab is read-only. It adds no database writer, no migration, no order path and no change to strategy, ranking or risk. The map is computed once per published daily generation, kept in memory as immutable bytes, and served only when it is current. The engine step reads only the database part (the tail after the warm-start boundary) on its own reader; the archive read, join and compute run on one low-priority background build that never holds the step lock (section 6). A browser never computes it.

Nothing here deploys. Run every step on an isolated copy or the offline preview, never against the live process.

## 1. Preflight (owner PC, from the repository root)

1. Unit tests (Python):

       .venv\Scripts\python.exe -m unittest tests.test_atlas tests.test_atlas_warmstart tests.test_atlas_publisher tests.test_phase4

   Every duckdb-gated class (Route, EngineRetry, Join, EngineOffTheLock) must run here, not skip.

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
- the status shows a model version, source fingerprint or publication time that does not match the run;
- any check in section 6 fails, in particular a live tick that waits for the map build.

## 3. Rollback (reversible, smallest first)

1. **Switch off the producer.** Set `"producer_enabled": false` in `config/atlas.json`. The route answers 503 "disabled" at once (the switch is read on every request, cached by file time), and on its next step the engine cancels a running build (it stops at its next pause point and its result is refused). No restart. An open tab shows the disabled reason and clears the map.
2. **Hide the tab.** Set `ATLAS_ENABLED = false` in `src/market_pulse/web/static/legacy/js/core.js`. The tab disappears and `#atlas` falls back to Rotation. Needs an owner-run app restart and a browser reload.
3. **Revert the code.** `git revert` the candidate commits on a branch. There are no database writes or migrations to undo, and the warm-start manifest lives under `data/` outside Git.

## 4. Rollback receipt

Record: the time (IST), which level was used, the commit checked out, the value of `producer_enabled`, the `/api/rotation/atlas/status` reply after the change, and confirmation that the Rotation tab still loads.

## 5. Local rollout and rollback plan (guidance only; owner-run, nothing here is automated)

**Approval: none recorded.** This section is guidance only. Rollout needs the owner's explicit approval, recorded outside this file.

**Reviewed code: not yet fixed.** `CAND` below is a placeholder on purpose. The PC release gate (sections 1–2 plus the ten-date UI and latency check) names the one tested runtime commit and its source build. Until both are filled in, every step below refuses to run. Never use a branch name, the docs head or "latest" in its place. The code must be built on `main` at `16842f230c2000cbd9c68339d3d53568b0c86e13` (BASE). One Atlas tab with two internal views (Rotation map, Evidence); End of day folded into Setup. No merge, no database change, no credential change, no order or strategy path.

**Backed by data:** the daily map, stock and sector R/L, trails and Discovery. Every other Evidence view stays visibly unavailable (swing, intraday, short, session records, ledger, notes, price and minute chart, per-input freshness, P03 class, 30-minute changes, minute replay). The release adds no forward-test function for them.

### 5.1 What the code supports, and the missing mechanism

- Every path resolves from the checkout the code runs from (`ROOT = Path(__file__).parents[...]`): the database `data/database/market_pulse.duckdb`, `runtime/` (logs, locks, history status), `data/backups/`, and the defaults in `config/atlas.json`. There is no environment variable, flag or setting for another data root.
- **Missing mechanism:** a supported data-root override. Without it, a side-by-side release folder cannot read the live database or runtime. A link or junction from a second folder to the live `data/` is not supported: it would put a second owner beside the Control Centre. So this plan does not use a second live-data folder.
- Supported routes are:
  - (a) isolated preflight in a separate clone against its own **copy** of the last verified nightly backup (sections 1–2);
  - (b) applying the candidate's code as a reversible patch to the live checkout's working tree, only when it touches none of the files that are already dirty there.
- The warm-start paths in `config/atlas.json` may be absolute (`atlas_warmstart.config()` resolves both forms). In the live checkout the defaults already point at the original archive, `data/nse/daily/cash_bhavcopy`, and at the manifest `data/atlas/warmstart_manifest.json`. Both are under the ignored `data/`.
- Static files are served from the source tree; there is no build step. Build identity is `perf.source_build()`, a hash of `.py .js .css .html .sql .json` under `src/market_pulse`, reported by `/api/build` and compared by `scripts\build_check.py`. Static assets are scanned when the server starts, so new files need a restart.

### 5.2 Prerequisites that this repository cannot satisfy by itself

- The live checkout's `HEAD` equals the base above. Otherwise the patch may not apply: hold and report.
- No dirty or untracked file in the live checkout collides with the patch's files (candidate 24: 32 files, 9 modified, 23 new; recount with `git diff --name-status %BASE% %CAND% -- src config scripts`) under `src`, `config` and `scripts`. Docs and tests are deliberately left out of the patch, because `CLAUDE.md` and `AGENTS.md` are likely dirty there.
- DuckDB-gated tests pass on the PC (they cannot run in the build environment).
- Git for Windows, `curl` and PowerShell are present (all three are standard on Windows 10+). No package install.

### 5.3 Variables (cmd)

    set L=<live checkout folder>
    set C=%TEMP%\mp-candidate
    set R=%USERPROFILE%\mp-rollout-YYYYMMDD
    set BASE=16842f230c2000cbd9c68339d3d53568b0c86e13
    set CAND=<REVIEWED_RUNTIME_SHA>
    set CAND_BUILD=<REVIEWED_SOURCE_BUILD>
    mkdir "%R%"

`R` is outside both trees. Never run `reset`, `stash`, `clean` or `checkout` in `%L%`.

### 5.4 Build the patch outside the live tree (public repo, no credentials)

Fail closed first: both values must be the ones the PC release gate recorded.

    powershell -NoProfile -Command "if ($env:CAND -notmatch '^[0-9a-f]{40}$') { 'STOP: CAND is not a reviewed 40-character commit SHA'; exit 1 }; if ($env:CAND_BUILD -notmatch '^[0-9a-f]{12}$') { 'STOP: CAND_BUILD is not a 12-character build id'; exit 1 }; 'reviewed values present'"
    git clone --no-checkout https://github.com/Efrahdev/MarketPulse "%C%"
    git -C "%C%" cat-file -e "%CAND%^{commit}"
    git -C "%C%" merge-base --is-ancestor %BASE% %CAND%
    git -C "%C%" checkout -q --detach %CAND%
    "%L%\.venv\Scripts\python.exe" -B -c "import sys; sys.path.insert(0, r'%C%\src'); from market_pulse.perf import source_build; b = source_build(); print(b); sys.exit(0 if b == r'%CAND_BUILD%' else 1)"

Stop if any of these exits non-zero. The last line proves that the clean code at `CAND` hashes to the build the gate tested. `%C%` is a scratch clone, never the live folder.

    git -C "%C%" diff --binary %BASE% %CAND% -- src config scripts > "%R%\atlas-candidate.patch"
    certutil -hashfile "%R%\atlas-candidate.patch" SHA256 > "%R%\patch.sha256"

### 5.5 Read-only checks on the live checkout (any time; the app may keep running)

    git -C "%L%" rev-parse HEAD > "%R%\head_before.txt"
    git -C "%L%" status --porcelain=v1 -uall > "%R%\dirty_before.txt"
    git -C "%L%" apply --numstat "%R%\atlas-candidate.patch" > "%R%\patch_files.txt"
    git -C "%L%" apply --check "%R%\atlas-candidate.patch"
    powershell -NoProfile -Command "Set-Location $env:L; Get-Content $env:R\dirty_before.txt | ForEach-Object { $_.Substring(3) -replace '^.* -> ','' } | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | ForEach-Object { (Get-FileHash -LiteralPath $_ -Algorithm SHA256).Hash + '  ' + $_ } | Set-Content $env:R\dirty_before.sha256"
    powershell -NoProfile -Command "$p = Get-Content $env:R\patch_files.txt | ForEach-Object { ($_ -split \"`t\")[2] }; $d = Get-Content $env:R\dirty_before.txt | ForEach-Object { $_.Substring(3) -replace '^.* -> ','' }; $x = $p | Where-Object { $d -contains $_ }; if ($x) { 'OVERLAP:'; $x; exit 1 } else { 'no overlap' }"

Hold the rollout if `head_before.txt` is not `%BASE%`, `apply --check` fails, or the overlap check prints any file.

### 5.6 Rollout window and owner

Roll out after the session has stopped for the day and after the nightly run has finished, or before 09:00 IST. Never between 09:15 and 15:30. The Control Centre stays the only owner of the database, Kite and the managed dashboard.

1. Record the running build: `"%L%\.venv\Scripts\python.exe" "%L%\scripts\build_check.py" > "%R%\build_before.txt"`.
2. Stop gracefully with `04 - STOP MARKET PULSE.cmd`. Confirm that `"%L%\.venv\Scripts\python.exe" "%L%\scripts\control.py" status` reports no session and that nothing answers on 8766. Do not start the preview, a history-only run or a second console session.

### 5.7 Apply (working tree only; nothing is committed in the live checkout)

    git -C "%L%" apply "%R%\atlas-candidate.patch"
    git -C "%L%" apply -R --check "%R%\atlas-candidate.patch"
    powershell -NoProfile -Command "Set-Location $env:L; Get-Content $env:R\dirty_before.sha256 | ForEach-Object { $h,$f = $_ -split '  ',2; if ((Get-FileHash -LiteralPath $f -Algorithm SHA256).Hash -ne $h) { 'CHANGED: ' + $f; $bad = 1 } }; if ($bad) { exit 1 } else { 'dirty files unchanged' }"

The second line proves that the change can be reversed exactly. The third proves that every file dirty before is byte-identical. Then freeze the warm-start manifest. It reads the ZIPs only and writes one file under the ignored `data/atlas/`:

    "%L%\.venv\Scripts\python.exe" -B "%L%\scripts\atlas_warmstart_manifest.py"

Record the printed sha256 in `%R%\manifest.txt`. It must match the sha256 recorded in preflight step 3. Compute the build expected on disk:

    "%L%\.venv\Scripts\python.exe" -B -c "import sys; sys.path.insert(0, r'%L%\src'); from market_pulse.perf import source_build; print(source_build())" > "%R%\build_expected.txt"

This includes any dirty files under `src/market_pulse`, so it is compared with the running server, not with the clean candidate.

### 5.8 Start, morning sign-in and smoke checks

1. Start with `01 - START MARKET PULSE.cmd` (or **Start** in the Control Centre). Sign in to Kite on the Control Centre page as every morning. The key and secret stay in memory, never in a file.
2. Build identity: `"%L%\.venv\Scripts\python.exe" "%L%\scripts\build_check.py"` must exit 0, with the build equal to `build_expected.txt`.
3. Static identity, one line per file (the two hashes must match):

        for %f in (js/atlas.js js/atlas-model.js js/atlas-poll.js js/app.js js/core.js js/links.js js/setup.js atlas.css) do @(curl -s http://127.0.0.1:8766/static/%f | git hash-object --stdin & git -C "%C%" rev-parse %CAND%:src/market_pulse/web/static/legacy/%f)

4. Readiness without any extra request loop: `curl -s http://127.0.0.1:8766/api/version` shows an `atlas` object. Within about a minute of start (the engine's first step is 8 s after start, then every 20 s), `curl -s http://127.0.0.1:8766/api/rotation/atlas/status` shows the current state with `model_version`, `source_fingerprint` and `published_at`, and `/api/rotation/atlas` answers 200.
5. Browser, by looking only and pressing no run button:
   - Rotation, Sectors, Stocks and Setup load.
   - Setup's Daily run shows "NSE close · <date>" and one set of three buttons.
   - `#eod` lands there.
   - Atlas opens both views, and a historical freeze's Stock card opens that freeze's day.
   - The console shows no errors.
6. Control Centre: the session is running, the collector is running after sign-in, and Data Integrity has no new warning.

Any failure: go to 5.9 level 1, then decide.

### 5.9 Rollback (no database or warehouse rewrite at any level)

The candidate writes nothing to the database. The producer keeps immutable bytes in memory, and the engine change only calls it. So rollback is code only.

1. **Producer off, no restart:** set `"producer_enabled": false` in `%L%\config\atlas.json`. Set it back to `true` before level 3, or the reverse patch will refuse that file.
2. **Tab hidden:** `ATLAS_ENABLED = false` in `core.js`, then a restart. Undo this edit before level 3 for the same reason.
3. **Original code:**
   1. Stop with `04 - STOP MARKET PULSE.cmd`.
   2. Run `git -C "%L%" apply -R --check "%R%\atlas-candidate.patch"`, then `git -C "%L%" apply -R "%R%\atlas-candidate.patch"`.
   3. Re-run the dirty-file hash check from 5.7.
   4. Start with `01`.
   5. `build_check.py` must exit 0, with the build equal to the one in `build_before.txt`.

   The manifest under `data/atlas/` may stay: it is ignored and read only by the Atlas code.

Record the rollback receipt from section 4, plus `head_before.txt`, the patch sha256 and both build ids.

## 6. Publication scheduling: what the PC must validate (unreleased candidate)

What changed: `intelligence/atlas_publisher.py`. The engine step decides with the unchanged `atlas.Retry` policy and, when a build is due, reads only `atlas_warmstart.snapshot` (database tail, reference observations) on its own reader. That evidence is handed over whole. One daemon thread (`atlas-publish-N`) does the archive prefix, the private in-memory join, `compute` and the encoded body, as admission kind `atlas` (below `warm`, no total wait cap, at most 10 s per pause point). At most one build runs; a newer target cancels it at its next pause point and is the only one pending. The swap is one locked check: same target, same enabled period, same daily bundle, same warm-start file stamp, not shut down. `published_at` is taken at that swap and written into the body and the status together; `build_started_at`, `snapshot_ms`, `read_ms`, `compute_ms` and `encode_ms` sit beside it in the status.

What it does not change: kernels, gates, source fingerprints, cell values, warm-start checks, retry delays, the 503 states, Rotation daily or intraday code, legacy tabs, data, schema, collector, brokers and launchers. No new process, connection, writer, timer or polling.

What it does change: `model_version`. It is `atlas.code_version()`, a sha256 over `atlas.py`, the pinned gate files and the kernels they read, so every edit to `atlas.py` gives a new value. That is intended, and the old value is not carried over. Candidate 12 (`c0a0a7df`) gives `a7b05960…`; candidate 13 (`3aed1e1b`) gives `a119a183…`; each later candidate gives its own, recorded in the AGENTS.md handoff.

Checks (record numbers, not pass or fail only):

1. **Tests:** the suites in section 1, with `EngineOffTheLock` and `Join.test_split_hand_over_*` running, not skipped.
2. **Parity:** the oracle comparison (section 1, step 5) and the ten-date map check give the same `source_fingerprint`, gate states and cell values as the previous candidate for every date. `model_version` is expected to differ from the previous candidate; it must be the same value in the body (`model.version`), the status (`model_version`) and the `/api/version` readiness (`model_version`), and equal to `python -c "from market_pulse.intelligence import atlas; print(atlas.code_version())"` run on the candidate's own files.
3. **Cold start on an isolated copy:** from start, log the times of the first live tick, the next three ticks, the `Atlas build N ... published` line and the status `published_at`. The ticks must not wait for the build. Report each tick's duration during the build against the same ticks with `"producer_enabled": false`.
4. **Engine-thread part:** `snapshot_ms` in `/api/rotation/atlas/status`. This read still runs inside the step, so it is the remaining step cost. Report it cold and warm.
5. **Timestamp:** `published_at` in the body equals the status and the readiness on `/api/version`, and is not earlier than the log line for that build.
6. **Supersede:** while a build runs, publish newer daily data (or touch the warm-start manifest on the copy). The old build logs `discarded`, nothing old is served, and one new build follows.
7. **Switch:** turn `producer_enabled` off during a build, then on. The route answers 503 disabled at once, the old build logs `discarded`, and a fresh build publishes after it is turned on.
8. **Shutdown:** stop with `04 - STOP MARKET PULSE.cmd` during a build. The log shows the build discarded or no publication after the stop, and the stop is not delayed beyond its usual time.
9. **Contention:** a running build still takes CPU between pause points (the pinned kernels have no inner pause points), so measure chart-open and request latency during a cold build against the same with the producer off. This is the remaining cost; it is not zero.
10. **Memory:** peak process memory during a cold build against the previous candidate. The tail frame now lives until the build ends.


## 7. Candidate 24: latest completed EOD freeze only, target-date guarded, started at the daily publication (14 Dec 2026; no approval recorded)

**Approval: none recorded.** Owner scope of 14 Dec 11:25 IST: ship the latest completed EOD observation only, with
the genuine warm-up H40 and H20 need; no January–August population extension or alternate-population replay as a
gate; no production database copy or stop; no historic UI range as a prerequisite. Release cross-check of 14 Dec
11:51 IST: preflight the in-app candidate (not the hand-pinned one), expose exactly the latest completed EOD freeze,
and treat 218 / 206 / 183 / 178 / 13 as the independent same-input Dec 11 reference. Candidate 22 (`78f220c3`)
passed the Dec 8 same-input reconciliation exactly on Windows (owner, 12:22 IST). Candidate 23 adds only the
target-date guard of section 7.5 (owner, 12:22 IST: an empty or mismatched input tail, or a retarget whose ready map is
for another date, must refuse publication).

### 7.1 Why the offline view of candidates 19 and 20 is not this release

Candidate 20 admits a map only with a pin a person writes from an immutable copy whose Rotation daily fingerprint
equals the live daily snapshot, and every daily publication and every restart needs a new pin. The nightly backup is
taken at the market close, before that evening's NSE import, so it never holds the daily session while that session
is live (the Dec 9 backup ends at Dec 8). Without a new production copy, which this scope forbids, no pin can match the
live daily data. It stays reachable as `440d5668aedfe8326936733654233b077990c539`.

### 7.2 What candidate 22 is

Candidate 21 (`07d0894d`: the proof 18 in-app path with candidate 20's browser fail-closed change) plus latest-only:
- **Latest-only map.** `atlas_latest.prepare` publishes exactly one freeze, the latest completed EOD session
  (`atlas.build` with `freezes=1`, `baseline=0`). The kernels still run over the whole input window, so H40 and H20
  keep their genuine warm-up. The values at that freeze equal the last row of the ten-freeze map
  (`tests/test_atlas_latest.py`). The axis ranges follow the same rule as before (99th percentile of the values
  sent, padded), now over the one freeze sent.
- **Browser.** A one-freeze map is read as latest-only (`atlas-model.js` `latestOnly`): the stepper holds one freeze,
  replay is disabled, arrow keys stay on it, and every reading that needs an earlier freeze says it is unavailable:
  trails, the 5-day drift, "since", crossings, the headline's stage changes, Evidence's last-ten-freezes strip, and
  fresh union or fresh resilience (unknown, never "no"). The approved HTML, CSS and layout are otherwise unchanged.
- **After each daily publication** the engine's `daily_gate` refuses the previous map before the new daily bundle is
  visible, then reads only the database tail on its own reader (the app's existing connection; no second handle),
  and one low-priority background thread (`atlas_publisher.py`, admission kind `atlas`) joins the frozen warm-start
  archive, runs the pinned kernels and encodes the body. The route serves it only while its target (session, daily
  generation, warm-start stamp) is current. Same-generation or older results are refused; a re-published daily with
  identical inputs is relabelled without recompute; changed inputs rebuild.
- **After a restart** the first daily step builds a new map by itself; nothing is served until it is ready (503 pending).
- **Browser fail-closed:** a successful `/api/version` reply without a valid `atlas` status (a server rolled back to
  `main`) counts as `unavailable`; the shown map and any request in flight are withdrawn.
- **Roster:** the current configuration (`config/universe.json` and the reference CSVs, via
  `membership_history.runtime_observation`), provenance **assumed** on every row. History before the database's
  `history_start` is reconstructed from the archived official cash bhavcopy files. The tab says "Daily map ·
  reconstructed · no orders"; nothing is labelled as an as-observed historical roster. No fixture or synthetic data
  is reachable from the app.
- **Unchanged:** Atlas math, pinned gates, `atlas.code_version()` (`23182527…`), legacy tabs, the EOD-in-Setup move,
  policy, ingest, data, schema, brokers, orders, risk.
- **Check script** `scripts/atlas_latest_check.py`: `--base` (one GET of the running app), `--body` (a saved body) or
  `--db FILE --through DATE` (an existing non-live database file such as a nightly backup, opened read-only, run
  through the producer's own `atlas_warmstart.inputs` and `atlas_latest.prepare`; refuses the operating database
  file; prints sha256 prefixes of the roster files it read).

### 7.3 Qualification on Windows without touching production

Everything below runs in a **separate clone** at the candidate SHA. Nothing stops, copies or writes the live
process, its database or its checkout. Paths in `<…>` are the owner's.

1. Tests in the clone (section 1 steps 1–2) plus
   `python -m unittest tests.test_atlas_latest tests.test_atlas_latest_check tests.test_atlas_offline`. Every DuckDB
   class must run, not skip: Route, EngineRetry, EngineOffTheLock (old map never beside new daily data; stop cancels
   a running build; inputs ending on another date are never served). These exercise the in-app path on the synthetic fixture database, not market data.
2. Roster parity: the clone's roster files must equal the live checkout's. Compare the `roster` line printed by step 3
   with `certutil -hashfile <live>\config\universe.json SHA256` (and the three CSVs). A difference is an explicit
   different input and must be resolved before step 3 counts.
3. Same-input reconciliation, read-only, through the in-app code. `<backup>` is an existing routine nightly backup in
   `<live>\data\backups` (no new copy; the tool refuses the operating file):

       .venv\Scripts\python.exe -B scripts\atlas_latest_check.py --db <backup> --through <session> --manifest <live>\data\atlas\warmstart_manifest.json --zips <live>\data\nse\daily\cash_bhavcopy --expect <reference>

   - Available now: the Dec 9 backup ends at Dec 8. Expect the owner's earlier assumed-roster receipt
     `session=2026-12-08,eligible=218,L=183,R=205,paired=177` (sectors not in that receipt; record it). Candidate 22
     passed exactly: 218, R205, L183, paired 177, 13 sectors, backup hash unchanged. With candidate 23 `--through` must
     be the backup's last session: any other date is refused (section 7.5), never answered with another day's map.
   - Dec 11: the first routine backup holding the Dec 11 import is the one taken at Monday 14 Dec's close (before that
     evening's import). Expect `session=2026-12-11,eligible=218,R=206,L=183,paired=178,sectors=13`.
   PASS, or a difference traced to an explicit different input and verified, is required; the bar is not lowered.
   The known candidate for such an input is the roster (the reference used a reconstructed historical roster; this
   path uses the current configuration as assumed). Record the identity and roster lines.
4. Latest-only browser view: needs a preview with real data, which needs a writable database in the clone. Copying a
   backup into the clone is a production database copy under this scope, so this step waits for the owner's word
   (section 7.7). With it: `scripts\start_preview.cmd --port 8767 --no-browser` in the clone, then
   `atlas_browser_check.py --base http://127.0.0.1:8767` (one freeze, replay disabled, arrows stay) and
   `atlas_latest_check.py --base http://127.0.0.1:8767 --expect …` (must equal step 3), restart the preview (status
   pending then ready, same source fingerprint), then `"producer_enabled": false` in the clone's `config/atlas.json`
   (503 disabled at once) and back.
5. Same-generation stale refusal on market data needs a new daily publication into a database, so before rollout it is
   covered only by the tests in step 1 (DailyGate, StaleAndSwitch, EngineOffTheLock). After an approved rollout, the
   first evening import is the live drill: status `pending` at once, then `ready` for the new session.

### 7.5 Candidate 23: the map must end on the target session

The gap (found by the owner in the Windows engine fixture, synthetic, not a production incident): a job targeted one
session, its built map ended on another, and the Store served it, because `Store.matches` checks the target stamp and
fingerprint but not the map's own last session; and the identical-key fast relabel could carry a ready map onto a
target for a different session. Two narrow guards, both fail closed (no publication, status failed, 503, bounded retry):
- **Inputs.** `atlas_latest.prepare(..., session=)` (the engine passes the target session) refuses with
  `TargetMismatch` before the key test, so before any skip, when the finalized inputs are empty or their last session
  is not the target session; after the build it also refuses when the one freeze is not that session.
- **Publication.** `atlas_publisher.date_mismatch` runs in `Publisher._finish` before any `Store.put`/`retarget`: a
  built map whose `last_session` differs from the target session is refused, and so is a relabel (`skip`) whose
  current ready map's `last_session` differs. A relabel now happens only within the same session (a new daily
  generation with identical inputs); a new session with identical inputs is refused, never relabelled.
- Tests: `tests/test_atlas_latest.py` `InputsEndOnTheTarget` (match publishes; ending before or after, and empty,
  refused; the identical-key skip cannot pass a wrong date); `tests/test_atlas_publisher.py` `TargetDate` (relabel
  never crosses sessions; a built map for another session is refused; matching dates publish; the rule itself) and
  the DuckDB `EngineOffTheLock` negative. Test fixtures now end on their target sessions (`synthetic(end=…)`), so
  the earlier synthetic Nov 18 / Dec 4 mismatch is gone from the passing tests.
- Unchanged: kernels, gates, `atlas.code_version()` (`23182527…`), the latest-only view, markup, legacy tabs.

### 7.6 Candidate 24: the map starts at the daily publication, with readiness and progress

The observation (owner, 14 Dec 12:34–12:36 IST, market-hours cutover of candidate 23, then rolled back): status stayed
pending for Dec 11 for about 104 s, with no Atlas build line and no `admission, atlas` wait in the log. The code path:
on a cold start the first engine step runs setup, the daily calculation and the daily gate (which sets the map
pending), then, still inside `daily`, the workspace warm-up, the intraday prune and the volume-profile pre-read
(`warm_profile`: 20 sessions of minute buckets), then the intraday refresh; only after all of them did `_step` reach
`atlas_step`. So the build could not start until that post-publication work finished; with charts, pre-builds and
strategy requests competing for the one Python process, it did not finish inside the window.

The change, nothing else:
- `Engine.daily` calls `atlas_now(conn)` right after the daily gate, before the warm-up, the pre-read and the intraday
  refresh. It is the same Atlas share as before (`atlas_step`: the database tail on this step's own connection, then
  the build on its own lowest-priority thread). The end of `_step` runs it only when the daily step did not (unchanged
  daily data: retries and switch changes), so it runs once per step.
- Readiness and progress: while the map for the current target is not ready, the status (GET
  `/api/rotation/atlas/status`, and the map route's 503 body) carries `progress` = phase (`queued` at the daily gate,
  `reading` during the database part, `building` once the thread has started, `failed`), `at`, `queued_at`,
  `target_session`, and the job number and database-read time; the pending detail says the same in words. A ready map
  carries none. Each phase is logged once: `Atlas map for <session>: <phase> at <time> (queued <time>…)`.
- Tests: `Progress` (phases to ready; failure keeps its reason; a ready map or another target is never annotated;
  same target keeps its queue time; switched off is not annotated); `test_atlas_latest` order check (gate, then
  start, then warm-up and pre-read; intraday after; once per step); DuckDB `EngineOffTheLock`
  `test_cold_start_schedules_the_map_before_the_slow_pre_warm_and_intraday` (the pre-warm is held; the build must
  start on the background thread, its database read on the stepping thread, before the pre-warm is released).
- Unchanged: kernels, gates, `atlas.code_version()`, the target and serving rules, admission order (the build stays
  below every other kind), no new writer, connection, thread kind, poll or route.

Readiness bounds (what this candidate guarantees, and what only a PC run can measure):
- Start: in the same engine step as the daily publication, after it and before any post-publication work. On a cold
  start that is the 8 s start-up wait, then setup, the daily calculation and the database-tail read; none of these
  wait for the pre-read, the warm-up or the intraday refresh. The log line `building at …` with `snapshot_ms` dates it.
- Finish: not bounded by this change. The build is lowest priority (admission `atlas`: up to 10 s per pause point,
  no total cap), so under market-hours load it finishes later than when idle. `queued_at`, the `building` time and the
  published map's `published_at` measure it on the PC.

### 7.7 Open acceptance decisions (owner; implementation does not settle these)

- Whether the Monday 14 Dec routine backup may be read (read-only, no copy) for the Dec 11 same-input check in step 3.
- Whether a backup may be copied into the separate clone for the latest-only browser, restart and rollback drills in
  step 4, or those drills wait for an approved rollout.
- The axis range now follows the one freeze sent (same rule as before); keep, or pin it to the ten-freeze range.
- The section 6 PC checks (cold start, tick timing during a build, memory, contention) as release gates or receipts.
