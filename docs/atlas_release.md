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

From candidate 19 the routes read only the validated offline view (section 7); the in-process producer and its
`producer_enabled` switch are no longer on this path.

1. **Switch off the offline view.** `scripts\atlas_view_control.cmd disable`, or delete `config\atlas_view.local.json`. The routes answer 503 "disabled" at the next request (the control is checked by file time on every request) and `/api/version` says the same. No restart. An open tab drops the map on its next feed tick and shows the reason.
2. **Hide the tab.** Set `ATLAS_ENABLED = false` in `src/market_pulse/web/static/legacy/js/core.js`. The tab disappears and `#atlas` falls back to Rotation. Needs an owner-run app restart and a browser reload.
3. **Revert the code.** Check out `9e655f3758635d6149e94ec6a697a8033e305e0b` (proof 18, the in-process producer path) or `git revert` the candidate 19 commit on a branch. There are no database writes or migrations to undo; the control, the views and the pins live outside Git. A browser left open on a server reverted to `main` (no `atlas` in `/api/version`) withdraws the map on its next feed tick and asks for a page refresh (section 7.5).

## 4. Rollback receipt

Record: the time (IST), which level was used, the commit checked out, `scripts\\atlas_view_control.cmd status` (booleans only), the `/api/rotation/atlas/status` reply after the change, and confirmation that the Rotation tab still loads.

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
- No dirty or untracked file in the live checkout collides with the patch's 25 files (8 modified, 17 new) under `src`, `config` and `scripts`. Docs and tests are deliberately left out of the patch, because `CLAUDE.md` and `AGENTS.md` are likely dirty there.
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

## 6. Publication scheduling: what the PC must validate (superseded by section 7 on this branch)

Kept as the record of proof 18 and earlier. From candidate 19 the engine runs no Atlas producer, so these checks apply only after a code rollback to `9e655f37`.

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

## 7. Offline view mode (candidates 19 and 20; unreleased, held, default off)

**Approval: none recorded. Not a partial live release.** Only the daily map and Discovery are backed by data; every other Evidence view stays visibly unavailable.

### 7.1 What serves the routes

`/api/rotation/atlas`, `/api/rotation/atlas/status` and the `atlas` part of `/api/version` are answered by `intelligence/atlas_route.py` from an offline view published by `atlas_offline.py` and checked by `atlas_view.Consumer`. The engine computes, schedules and warm-starts no Atlas map, on success or failure; it passes only the daily identity it already has: session, the generation of the daily put, and the daily snapshot's own input fingerprint and model version. There is no fallback: anything off, missing or wrong is a 503 with the reason.

Three inputs, none derived from another:
- the control `config\atlas_view.local.json` (git-ignored; absent means off), written only by `scripts\atlas_view_control.cmd enable|disable|status`;
- the view root (an offline publication's `CURRENT` and `views/`), outside the repository;
- the trusted daily pin, written only by the verifier (`atlas_offline_proof.py verify ... --publication-id N --sha256 S --daily-generation G --gate-receipt R --pin-out FILE`). The verifier recomputes from the copy itself: contract, producer, model version, source fingerprint, inputs digest, as-of target, evidence (receipt) quality, and the Rotation daily identity (the engine's own `compute.run(load_inputs(...,"daily"))` and `snapshots.fingerprint`, read-only). The exact publication id and body sha256 come from the fixture run's output, never from `CURRENT` or the view's metadata. G and R come from the route's status (anti-replay only, see 7.2).

### 7.2 Binding to the daily data (candidate 20)

- At each daily publication the engine calls `daily_gate`: under the route's lock the prior view is withdrawn and a fresh random gate receipt (128 bits) is drawn, before the new daily bundle becomes visible. The status shows `daily: {session, daily_generation, receipt}` so the verifier's operator can pass G and R.
- A pin is admitted only when its `daily` part equals the current gate exactly: session, generation, receipt, Rotation daily source fingerprint and model version. File times play no part.
- So a pin copied or rewritten byte for byte after a newer gate is refused (its receipt is the old gate's); a pin carrying the new receipt but computed from other or older daily data is refused (fingerprint or model differ); the body sha256 and publication id must match exactly. **A new pin is needed after every daily publication, including after every app restart.**
- The receipt is anti-replay only, not truth: anyone who can read the status can copy it. Truth is the recomputed fingerprint and the exact sha256 and id. That is why live data stays blocked (7.6).
- After admission, every GET, status and `/api/version` read re-checks the control (enabled, same view root and pin path) and the pin's stat signature (size, mtime, ctime, inode, device). A changed or removed pin, a disable or a repoint refuses at once, without waiting for the engine's refresh.
- A GET already past its view check rechecks control, pin and gate before committing its result, and once more before returning the bytes. An overtaken read commits nothing and returns 503.
- Refused: disabled, no pin, a pin for another gate, receipt, generation, source or model, wrong producer, model, source, inputs digest, target or evidence, wrong kind or label, publication id or sha256 other than the pinned one, a publication below the highest already served (superseded), a later or earlier session, a future `published_at`, a corrupt, truncated or missing view, a control naming another view, a pin changed or removed since admission.
- Residual: the pin's change check is a stat signature. A same-size rewrite in place within the filesystem's timestamp granularity, keeping the inode, is not seen until the next refresh after another change. NTFS and ext4 record 100 ns or finer; the tests give each write a unique time.

### 7.3 Request cost

`/api/version` and the status route read memory plus two stats (control, pin). No file is opened and no body is hashed per poll, and no I/O runs under the route's lock. GET re-checks the view through the consumer: pointer and metadata (small), the body's stat, and the body read and hashed once per publication change, outside every lock, on the request thread. No new polling, connection, timer, thread or writer. The browser keeps one map request at most, bounded retries, and no redraw on an unchanged ready key.

### 7.4 Native QA (engineering fixture; isolated; nothing operational)

On the sealed 233-session proof copy, from a separate clone of the branch (not the live checkout). `<private>` folders are outside the repository. Pins from candidate 19 are invalid (no daily part); write new ones.

1. Publish the view: `.\.venv\Scripts\python.exe -B scripts\atlas_offline_proof.py fixture --db <immutable copy>.duckdb --through 2026-12-11 --assume-current-reference --manifest-sha256 <pinned> --out <private>\atlas_view`. Note the printed `publication_id` and `sha256`.
2. Route check, one command: `.\.venv\Scripts\python.exe -B scripts\atlas_route_check.py --work <private>\route_qa -- --db <immutable copy>.duckdb --through 2026-12-11 --assume-current-reference --manifest-sha256 <pinned> --out <private>\atlas_view --publication-id <id> --sha256 <sha256>`. It runs `api.handle` and the packaged control with a control file in `--work` (never `config\`), simulates the engine's daily gate with the Rotation daily identity recomputed read-only on the same copy, has the verifier write pins from the receipt in the status, and prints PASS or FAIL for nine steps: default off; a pin for no gate refused; a pin for the gate admitted with GET, status and readiness agreeing on publication, sha256 and bytes; disable, re-enable and control deletion; a changed same-day daily withdrawn inside the gate, the old pin refused even when rewritten byte for byte, a pin for other daily data refused; recovery by a new pin; a changed or removed pin refused at once with no refresh; a held GET overtaken by a disable refused, and recovery; the old producer never called. Exit 0 means all passed. If the read-only Rotation daily recomputation fails on the copy, the verifier prints FAILED and writes no pin, so the map stays refused.
3. Compare the served body with the independent anchors (section 1, step 5) as before.
4. Tests: `tests/test_atlas_route.py` (including the DuckDB `EngineAndApi` class, which only runs on the PC), `tests/test_atlas_offline.py`, `node --test tests/atlas.test.mjs`.

### 7.5 Browser after a server rollback

`status()` is called only after a successful `/api/version` reply. A reply without a valid `atlas` object (no state, or a ready state naming no map), as from a server reverted to `main`, counts as `unavailable`: the shown map and any map request in flight are withdrawn at once, the tab says the server did not report the map's status and to refresh once the server is updated, and the next valid status recovers on its own. Entry before the first reply still fetches the map once.

### 7.6 Missing operational mechanisms (not built; needed before any live use)

- **No operational pin authority, so live data stays blocked.** Only the engineering verifier writes pins, by hand, for a fixture copy. On live data the gate's source fingerprint is the live daily snapshot's; a pin computed from the fixture copy names another fingerprint and is refused. No independent production verifier exists to recompute the live daily identity, so the map cannot be admitted on live data, by design.
- **No refresh authority.** Nothing writes a new view or pin when the daily data changes; the route only refuses until someone does. No scheduler, startup hook or writer was added, by design.
- **External preparation and live activation are separate:** preparing a view and pin needs the verifier on an isolated copy; activation needs the owner's approval, the local control and a restart into this code, none recorded.
