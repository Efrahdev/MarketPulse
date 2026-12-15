# Project working agreement

All project context and rules for every agent are in [CLAUDE.md](CLAUDE.md). Read it before any work, follow it, and update it after any change.

## Forward Atlas UI integration handoff

Scope: integrate the approved Rotation and Evidence design into the existing app for observation and forward testing. Preserve the existing UI and navigation behind a rollback switch. No order execution, strategy/risk/ranking changes, research PR merges, data-store migrations, or fictional live data.

| Owner | Next deliverable | State |
| --- | --- | --- |
| MPZ ChatGPT | Verified route and read-only field mapping; label unavailable inputs explicitly | Initial contract delivered |
| Claude | Pin the design revision; produce an isolated implementation and parity checks | In progress |
| Astra reviewer | Independently verify no strategy changes, real-versus-demo states, existing UI smoke and rollback | In progress |
| Coordinator | Relay contracts, run release gates and verify deployed behavior before announcing live | No deployment |

Use this UI integration branch separately from research PRs. Record baseline commit, changed files, verification evidence and rollback result as they become available. Keep private artifact and chat links, user data, credentials and production filesystem details out of this public repository.

### Workspace contract confirmed

Verified baseline source commit: `16842f230c2000cbd9c68339d3d53568b0c86e13`. Use the existing Rotation workspace, group and stock-intel GET routes. Preserve actual served session, as-of, provisional, replayed and stale states, and legacy stock-card navigation. Existing Rotation RS20 and acceleration values are not resilience/map coordinates; hold exact map placement and trails until their definitions and producer are verified. Keep unavailable policy evidence, fills and scorecards explicitly unavailable. Draft research producers are out of scope. Browser parity must exercise the real app asset routes and unchanged content security policy, as well as coverage, lag and unavailable cases.

Release remains on hold pending pinned design, verified candidate, independent smoke and rollback receipts. No production changes.

### Exact-map release gate

Use the pinned approved visual source (SHA-256 `11b1c98dfc4a9216a4cc36cd099e45fb02d69a5dbda4b9b2cbe6e8b20afef53c`). Preserve its visuals and interactions. Compute the verified display metrics from qualified dated inputs outside the request/browser path, publish versioned precomputed daily snapshots and trails through the existing app, and test against the established baseline. The demo classifier cannot be treated as production. A missing or unverified core map, or a measured latency regression, prevents rollout; an unavailable-state view is staging/degraded only. No trading or strategy policy changes.

### Canonical display binding selected

Use supported H40 episode resilience for X and the continuous H20 robust economic-peer relative-strength score for Y. Positive chart Y is not leadership classification: use the existing supported canonical state for the ring. Keep the approved chart's eligibility and median behavior and report coverage for each axis, including paired coverage. Do not bridge missing dates or present reconstructed history as a prior observed freeze. Reuse verified kernels and freeze snapshots ahead of requests. Verify input coverage, causal prefix parity, state parity, performance and rollback before rollout.

### Claude candidate 1: producer, read route and parity harness (no UI yet)

Changed: `intelligence/atlas.py` (payload contract `MarketPulse.atlas/1`, immutable in-memory store, atomic swap), `intelligence/atlas_inputs.py` (temporal reference, validated returns with the explicit corporate-action register, Phase L1 eligibility; read-only), `intelligence/atlas_pinned/` (byte-identical gate modules from rulebook commit `fea461acfd1d776d70574822e8b0dba68b55a1bb`, not activated otherwise), `engine.py` (publishes once after the daily snapshot is live, with admission pauses between kernel stages; skips when the input key is unchanged), `api.py` (`GET /api/rotation/atlas` and `/api/rotation/atlas/status`, memory only, 503 until published), `config/atlas.json` (producer switch), `tests/test_atlas.py`, `scripts/atlas_oracle_compare.py`.

Evidence in the isolated environment (no database driver there): pinned gate blobs match; strict JSON; coordinates only where the gate state is known; stage from gates, not score sign; separate per-axis sector medians with eligible, L-known, R-known and paired counts; future perturbation leaves earlier freezes unchanged. Against the private accepted reference (not in this repository): all 50,380 cells match on eligibility, states, reasons, category and scores within 1e-12. Against the independent aggregate oracle: 6 overlapping dates (30 Nov to 7 Dec), every daily and per-sector count, stage, null and median match (largest median difference 4.4e-16); 8 to 11 Dec not compared because those inputs are not available here.

Not verified yet: `atlas_inputs.from_database` against an immutable database copy (needs the PC), the dashboard tab, browser parity, latency, rollback receipt. Release remains on hold.

### Claude candidate 2: serve only the current map, retry on its own, dashboard tab

Stale or disabled serving fixed: `GET /api/rotation/atlas` returns the bytes only when the switch is the JSON literal `true`, the state is ready, and the map's own target (session and daily generation) and source fingerprint are the ones the status names. Otherwise it fails closed with 503 and a status that dates the last good map as not current (`pending`, `stale`, `failed`, `disabled`). A missing, malformed or non-boolean switch is off. The dashboard drops a refused map and shows the dated reason; the legacy Rotation tab is unchanged.

Retry fixed: the map has its own target and `atlas.Retry` (60, 120, 300, 600, 900, 1800, 1800 s; eight attempts per target, then it waits for new daily data or a switch change). It runs after the intraday step, not in requests and not tied to the daily key, so a transient failure recovers without rebuilding the daily publication. An unchanged published target does no read or compute. Same inputs under new daily data are relabelled without recomputing.

Dashboard: `Atlas` tab (behind `ATLAS_ENABLED` in `core.js`), approved stylesheet scoped under `.atlas`, pure model `atlas-model.js`, synthetic producer fixture for UI tests only (`tests/fixtures/atlas_synthetic_payload.json`).

Known blocker (reported by the PC reviewer): the live database holds 69 sessions (from 1 Sep), which leaves every gate unknown. A verified pre-September warm-start is required before release; an empty map must not ship.

### Claude candidate 3: archive warm-start before the database history

`intelligence/atlas_warmstart.py`: the sessions before `history_start` come from the original cash bhavcopy ZIPs listed in a frozen manifest (private sidecar under git-ignored `data/atlas/`, made with `scripts/atlas_warmstart_manifest.py`). Each file is checked (present, same SHA-256, name date = inside date); a revised or extra archive file for a frozen session, or an archive session missing from the manifest, stops publication. Rows are made with the app's own reader (`nse/load_raw.read_udiff`, same numeric conversion) and the clean builder's series rule (EQ, BE, BZ). At publication the prefix and the database tail (read through the engine's own connection) are joined in a private in-memory DuckDB; the calendar must continue at the boundary, overlap sessions must match the database row for row, and a price break across the boundary must be a registered action. The unchanged `atlas_inputs.from_database` then reads the joined data. The payload's source says the prefix is reconstructed under the assumed current reference. A configured but unavailable warm-start publishes nothing, and `atlas.publish` refuses any map whose latest freeze has no stock with both L and R known (the 69-session database alone).

PC checks: `scripts/atlas_warmstart_check.py --db <copy> --through 2026-12-11` (database alone vs warm-start, counts and step timing) and `scripts/atlas_oracle_compare.py ... --db <copy> --warmstart`. Duckdb-dependent tests: `tests/test_atlas_warmstart.py` class `Join`.

### Claude candidate 4: open tabs follow the published map; honest empty history; broken trails

An open Atlas tab asks only for `/api/rotation/atlas/status` (memory read), only while visible: every 5, 10, 20, 40, then 60 s while not ready, every 60 s once ready. It drops a refused or replaced map at once and fetches a new map once per published map (`js/atlas-poll.js`). The status route now reports the effective state (a switched-off map reads disabled before the engine steps). With no sector or stock known on two consecutive freezes, the views say there is not enough comparable history instead of "no change". Trails are split at unknown freezes and their curve controls stay inside each run.

### Claude candidate 5: syntax gate; Atlas readiness on the existing version tick

Fixes the duplicate `const active` in `js/atlas.js` (da50bf87), which stopped the whole dashboard module graph before bootstrap. `tests/js_syntax.test.mjs` now parses every served JavaScript file through stdin with an explicit input type, because `node --check file.js` passes an ES module with a duplicate binding. The candidate-4 status polling is removed: `/api/version` (the dashboard's existing tick) carries a small in-memory `atlas` readiness, app.js passes it on before its unchanged-version return, and the visible Atlas tab fetches the map once per published map, retrying a failed fetch on later ticks only (at most 3 per map). No Atlas timer, interval or connection.

### Claude candidate 6: Evidence restored to the approved structure

The Evidence view now has the approved export's structure: replay bar (freeze days, minute rail, ⟨⟨ −5m +5m ⟩⟩ Latest), changed panel, sector cards, filters (All, Changed · 30 min, Union, Intraday cohort, Evidence gaps), the five-column tape, the inspector (header, chart area, Discovery 1 / Swing 2 / Intraday 3 / Record 4) and the record footer (Session, Ledger, Scorecard, Open contract items, Sources). Discovery is filled from the gate states (union, fresh union watch, R+ cohort, fresh resilience, last ten freezes, inputs with null reasons). Swing, intraday, short, session records, ledger, scorecard path rows, notes, prices and the minute chart have no verified producer or store on main: each shows its reason in place and its controls are disabled. Contract items C1–C8 keep the open question without the demo's conventions.

### Claude candidate 7: sector labels, click targets, ladder height

Long NSE sector names show as unique aliases (Auto, FMCG, IT, Financials, Oil & Gas, Metals, Media, Durables, Consumer Svcs, Constr. Materials, Telecom); ids and the payload are unchanged and the full name stays in tooltips and accessible text. Field labels are measured in the rendered font and placed by `placeLabels` (atlas-model.js) beside their point or further out with a leader line; points and scales never move. A click resolves to the label clicked, else the nearest point centre within reach, so a bubble drawn on top no longer takes a click aimed at another. On desktop only the ladder scrolls, capped so the ladder, pick and crossings fit beside the map.

### Claude candidate 8: End of day folded into Setup (owner, 13 Dec 2026)
- End of day is no longer a tab. Setup's Daily run already held the same run controls and the single 1.5 s status observer; it now also shows the saved close from `/api/setup` `snapshot_as_of` ("No saved close" when absent). `/api/eod` is not fetched for it and `renderEod` is not mounted (it stays on disk).
- `#eod`, `/eod` (query kept in the address) and a saved `eod` tab land on Setup at `su-run`, with no new history entry, on boot, hashchange (also while already on Setup) and Back/Forward. Arrival only scrolls: no day load, no scan change, no run.
- Gap: the tide, act, watchlist and rejected panels that only End of day drew no longer have a page. Code and API kept; the owner decides whether they belong anywhere.
- Tests: `tests/eod_setup.test.mjs`. Not verified here: a real browser (no Chromium in this environment).

### Claude candidate 9: phone replay bar, next-session copy, sector tiles, quadrant labels as obstacles
- PC review of 35b1a6dd and 078073d9 (390×844 and 1901 px). Phone: the replay bar is one column, not sticky, with a full-width track and the ten dates on one scrolling line; the minute-replay note wraps instead of overflowing.
- Copy: "Not in the R+ cohort for …" and "Next session" (or "Session <date>") replace the doubled "the".
- Evidence sector tiles keep the approved rows and scroll sideways, use the short alias (full name for screen readers and on hover), and carry no repeated unavailable sentence; one note above says intraday breadth is unavailable.
- Map labels treat the quadrant names and subtitles as fixed obstacles, measured with getBBox once per layout. Points and scales unchanged.
- Not verified here: a real browser. PC checks to repeat: label overlaps with quadrant text at 390×844 over ten freezes, Evidence heights at 1901 px and 390 px.

### Claude candidate 10: Atlas stock card pinned to the freeze in view
- PC review of 98b38c7: from the 1 Dec freeze, Stock card opened the 11 Dec live day (lookahead). Both Atlas buttons now open the dashboard's existing stock card on that freeze's own stored day (`freezeDayKey`, first non-demo dataset for that date, as the default-day rule), with no follow, scan or window carried over (`frozenCardHref`).
- A freeze whose date is not stored gets a disabled "Stock card · <date> unavailable" button; it never opens a later day. Stock card code and other tabs are unchanged.
- Not verified here: a real browser. PC checks: 1 Dec and 11 Dec freezes from the map and from Evidence, and a freeze date that is not stored.


### Claude candidate 11: Evidence containment (CSS only)
- PC review of 9818582: page scrollWidth 5019 vs 1901 (877 vs 371 on phone) from the sector tiles' screen-reader names escaping the scroller, a fixed 220 px mix bar in 156 px tiles, and nowrap unavailable labels in the Intraday checks (789 px in a 383 px pane).
- Fix: the tile scroller and each tile are positioned containing blocks; tile children take the tile width; inspector checks use `minmax(0,1fr)` and their long text wraps. Nothing is hidden or clipped. Not verified in a browser here.

### Release note correction (docs only)
- `docs/atlas_release.md` §5 no longer names a code candidate. `CAND` and `CAND_BUILD` are placeholders that fail closed until the PC release gate records the tested runtime commit and its source build; the clean build at `CAND` must hash to `CAND_BUILD`. No rollout approval is recorded. Only the daily map, stock and sector R/L, trails and Discovery are backed by data.
- PC status reported 13 Dec: 48 Python tests passed with no skips, 90 JS/Setup/syntax tests passed, six full-precision archive overlap dates clean. Ten-date UI and latency check still pending.

### Claude candidate 12: legacy global class inheritance in Atlas (CSS and class names only)
- PC review of 225328f: the legacy dashboard's global `.hl` (10 px, uppercase, nowrap) styled the Evidence key box `.box.hl`, so ABB's Intraday and Swing checks reached 789 and 428 px in a 383 px pane; the global `.nm` (nowrap, ellipsis) kept three sector tile names at 144 to 147 px in 141 px tiles at 360 px.
- Fix: Atlas no longer uses the `hl` class (key box is `ax-key`, ladder hover is `ax-hov`). Scoped resets under `.atlas` undo every property the legacy `.hl`, `.nm` and `.mix` set; inspector text is 12.5 px, sentence case, wrapping. No global rule changed, nothing hidden or clipped. A test reads the legacy rules and checks each property is reset.
- Residual risk: other generic legacy class names (`.panel`, `.pill`, `.chip`, `.btn`, `.tag`, `.empty`, `.legend` and others) are also used inside Atlas; only the three measured collisions are fixed. Not verified in a browser here.
- Timing (advice only, no engine change): the PC cold run showed the Atlas build (61 s read, 41 s compute) holding the engine step, and `published_at` stamped at compute start, 41 s before the swap. See the thread for the proposed order of fixes.

### Claude candidate 13: Atlas publication off the Rotation step lock (owner request, 13 Dec 2026; unreleased)
- PC cold run of 225328f: the map build (61 s read, 41 s compute) ran inside the engine step under its lock and "snapshot" admission slot, delaying the next live tick, and `published_at` was stamped at compute start, 41 s before the swap.
- Now: the step reads only the database part (`atlas_warmstart.snapshot`) on its own reader and hands it over whole; one daemon thread (`atlas_publisher.Publisher`) does the archive read, private in-memory join, compute and encoding as admission kind `atlas` (below chart warming). Single flight, latest target only, cancellable at pause points; the swap is one locked check (target, enabled period, daily bundle, warm-start stamp, not shut down). `published_at` is taken at the swap, in body and status together.
- Unchanged: kernels, gates, source fingerprints, cell values, warm-start checks, retry delays, 503 states, Rotation daily and intraday code, legacy tabs, data, schema, collector, brokers, launchers. No new process, connection, writer, timer or polling. `admission.py` gains one lowest kind; no other kind's budget changes.
- Remaining cost: the database part still runs inside the step (`snapshot_ms`), and the build competes for CPU between pause points (the pinned kernels have no inner pause points). Not measured here; `docs/atlas_release.md` §6 lists the PC checks.
- Tests: `tests/test_atlas_publisher.py` (24 pass here; 2 engine tests need DuckDB), `EngineRetry` rewritten for the asynchronous build, two `Join` split tests. Not run here: anything that needs DuckDB.


### Claude candidate 14: fixes for the candidate 13 release gate (14 Dec 2026; unreleased, held)
- Daily order: `Engine.daily` calls `Publisher.daily_gate(make_target, expose)`. Under the publisher lock the target moves to the next daily generation (old map refused, any running build cancelled), then the bundle is put; a build that finishes meanwhile waits for the lock and is then refused. An Atlas error in the gate holds the map ("held") and the bundle still goes out; the next step clears the hold. `atlas_step` failures are caught in the step.
- Store: matching, body, effective status and last good come from one read of `_view`. Status `bytes` is the length of the served body after the publication time is filled in.
- Thread start: if `spawn` raises, the active marker is cleared, only the map fails, and the usual backoff retries.
- Browser: `atlas-poll.js` keeps one request in flight; a status that arrives meanwhile is kept and the same flight acts on it. A map or refusal that the latest status no longer names is discarded. No timer; retries stay at 3 per published map.
- `model_version` is the real code digest and changes with every edit to `atlas.py`; do not expect an older digest. It must be the same in body, status and `/api/version` readiness. Source fingerprint, gates and cell values are what must not change.
- 360 px: the sector tile header wraps, so the quadrant badge drops below the name or wraps; nothing hidden.
- Tests added: `DailyGate`, `OneView`, `SpawnFailure`, `Identity` and an engine test of the daily order (DuckDB; skipped here), and deferred-promise follower tests plus a badge CSS test in `tests/atlas.test.mjs`. Not run here: anything that needs DuckDB, any browser. Light mode still to be retested on the PC.

### Claude candidate 15: shown map withdrawn at once (14 Dec 2026; unreleased, held)
- QA of fe66a5e8: with map A already shown, a newer ready B whose request hung (60 s GET timeout) left A on screen through a later disabled or pending status, and wrong-key answers for B left A shown as current indefinitely.
- Fix (`atlas-poll.js`): every status first withdraws a shown map it no longer names: not ready shows its reason at once; a ready status for another map shows "a newer map is loading" (one new `notCurrent` case in `atlas.js`). Wrong answers are discarded; when the 3 tries for the new map run out on them, a final error is shown. One request at most, no timer, no change on an unchanged ready key. A hidden tab also withdraws a superseded map, without a request.
- Tests: two loaded-map regressions (disabled and pending during a hung request), four wrong bodies, unchanged key, hidden tab. Not verified in a browser here.

### Independent release gate — candidate 13 remains held
- Daily/Atlas publication ordering must mark the previous map stale before exposing the new Daily bundle; prove that a deliberately paused post-publication warm cannot serve an old map as current.
- Use one immutable readiness view for the target, fingerprint, status and returned bytes; cover a publication swap during the read with a deterministic regression test. Measure body size from the actual emitted bytes.
- If worker startup fails, clear the active-job marker and fail only Atlas with bounded retry; legacy Rotation must continue. Keep changes isolated to this integration branch. Native paired timings and browser checks are still required after a distinct runtime candidate is available. Not released.
- A browser’s in-flight response must not replace a newer pending, disabled or ready state. Validate the returned generation against the latest readiness state; use a deferred-response regression test and reconcile without adding polling.
- Confirm the runtime code digest in response and readiness after each source change; do not expect a previous digest to remain valid.

### Remaining independent checks — candidate 15
- A final publication failure must be contained to Atlas and use bounded retry, as a worker-start or computation failure would. Cover a forced failure during the final swap, recovery, and coherent body/readiness.
- Use one explicit monotonic publication identity in readiness and body to distinguish consecutive publications. Add deterministic checks for same source version/fingerprint, equal clock values, and reordered responses.
- Full forward observation remains held. Map exact existing Swing and Intraday contracts to qualified read-only sources; do not substitute existing legacy strategy or trade routes. Plan a separate evidence-capture and storage contract before any persistence work. No new production writer or launch is authorised by this handoff.

### Claude proof 16: offline Atlas precompute into a read-only consumer (14 Dec 2026; FIXTURE-ONLY, not wired, held)
- Owner request: smallest fixture-only proof. `intelligence/atlas_offline.py` (producer) and `intelligence/atlas_view.py` (consumer); engineering invocation `scripts/atlas_offline_proof.py` (`synthetic`, `fixture`, `verify`). Nothing in the app imports either module; no schedule, startup hook, route, config or launcher.
- Still active for the dashboard: the legacy in-process path (`engine.py` -> `atlas_publisher.Publisher` -> `atlas.Store` -> `/api/rotation/atlas`). The consumer does not replace it.
- Producer: `atlas.prepare` (canonical kernels and pinned gates, same per-axis medians and gate states); binds contract, producer and code version, as-of target, evidence quality and a digest of full input pins (calendar, universe, returns, membership, provenance; on a fixture also prefix rows, normalised tail, observations, corporate-action register and the copy's bytes, not file times). Writes and validates the final bytes in a temp folder, renames it to `views/<id>-<sha12>`, checks the target and pointer are unchanged, then one `os.replace` of `CURRENT`. Monotonic id (above any id ever used, orphans included); the same evidence publishes nothing.
- Consumer: reads only its view root; refuses absent, malformed, truncated, stale, wrong source/digest/model/inputs, superseded, replaced-in-place and failed swaps against independent expected pins; never serves an old or computed map. Same GET / status / readiness shape as `atlas.Store`, plus `publication_id`, `bytes`, `sha256`.
- `atlas-poll.js` keys include the publication id when one is given (live keys unchanged without it), so equal-clock publications and reordered replies are told apart.
- Not done: the native fixture run (233 sessions, manifest 54e30bba…) and the anchor comparison are for the owner's independent validation; the live Store still has no publication id; no operational trigger exists or is proposed here.
- B1 inventory and specs: `docs/forward_observation_inventory.md` (P02, P04, C1–C8, journal capture and retention). Specs only; historical definitions are not approval; no persistence.

### Claude proof 17: detached consumer fails closed (14 Dec 2026; FIXTURE-ONLY, not wired, held)
- Owner QA of cf0ed0c8 found three fail-closed gaps; all fixed in `atlas_view.py` / `atlas_offline.py` only. Dashboard, engine, strategy, config, data and journal untouched. The live path is still `engine.py` -> `atlas_publisher.Publisher` -> `atlas.Store`.
- Races: consumer state is one immutable tuple (epoch, expected pins, high-water mark, cached view, last good). File reads and hashing run with no lock; a short lock guards only the compare-and-commit. `expect()` starts a new epoch, so a validation that began under older pins is judged again under the new ones, never served or cached. A late old validation below the high-water mark is refused as superseded and cannot replace a newer one. Expected pins and every returned status are private copies.
- Metadata: expected pins now also require `producer` and `evidence`. Producer, model, source, inputs digest, target, last session and evidence must agree across pins, metadata and body; the metadata's pins must hash to its inputs digest; nested types are checked. Pointer and metadata bytes are re-read each request (small) and are part of the cache key with the body's stat signature, so a warm and a fresh consumer give the same answer. Body read errors are refusals, not exceptions.
- Producer: "unchanged" now needs the current view to pass the consumer in full under the run's own pins; a truncated, missing, malformed or foreign view is replaced by a higher publication (`previous` in the outcome says why). Bound values are normalised once, so body and metadata carry the same evidence and target. Math, source fingerprint and `atlas.code_version()` unchanged.
- Tests: 10 new (races with deterministic barriers, private copies, warm-versus-fresh metadata refusals, consistent foreign producer and evidence, body read error, unchanged over bad views, failed final swap then recovery); each fails on cf0ed0c8.
- Docs: P04 entry condition (strict close above the high; aligned also both spreads > 1e-12; one first hit per policy and side; clock 09:35 reads through 09:34; fully observed no hit is observed, not missing), the 220-name historical roster versus coverage still to measure, and journal fields (stable instrument, event and decision ids, cutoff, publication watermark, completion and receipt times, explicit observed no hit). Specs only.

### Claude proof 18: warm-hit race closed (14 Dec 2026; FIXTURE-ONLY, not wired, held)
- Owner native QA of 0c5f5c4a: all refusal probes passed; one race remained. A warm hit on A that paused after `_hit` returned true could still return A/id 1 after B/id 2 had been accepted on another thread, because only the epoch was rechecked.
- Fix (`atlas_view.py` only): a cached view is served only if the whole state tuple is the same object it was read from. Any commit or `expect()` replaces the tuple, so a newer accepted publication or new pins send the reader back to the pointer (B is served, or 503). A commit of the view already committed keeps the tuple, so warm hits are not made to retry. No file IO under the lock.
- Tests: the paused warm hit across an accepted B, an unchanged key served warm without revalidation or a new tuple, and `expect()` during a paused warm hit. The first two fail on 0c5f5c4a.

### Claude candidate 19: Atlas routes on the validated offline view (14 Dec 2026; unreleased, held, default off)
- Owner request (after proof 18 passed native QA): bind the shipped routes to the offline read view behind a reversible default-off control, bypass every in-process producer, scheduling and warm-start path, bind expected values to a separate trusted daily pin.
- New: `intelligence/atlas_route.py` (`OfflineAtlas`, `ROUTE`, `reply`), `scripts/atlas_view_control.py` + `.cmd`, `scripts/atlas_route_check.py`, `tests/test_atlas_route.py`. Changed: `engine.py` (no `Publisher`, no `atlas_step`/`prepare_atlas`; `daily_gate` around the daily put; `atlas_refresh()` after each step), `api.atlas_reply`, `server.py` `/api/version`, `atlas_offline_proof.py verify --publication-id --pin-out`, `.gitignore`, `atlas-poll.js` and `atlas.js` (rollback state `unavailable`).
- Not changed: policy, ingest, signal production, legacy Rotation calculations, Atlas math, `atlas.code_version()`, legacy tabs, the EOD-in-Setup move, the Atlas design.
- Removed tests: `EngineRetry` (test_atlas.py) and `EngineOffTheLock` (test_atlas_publisher.py), which tested the bypassed producer; replaced by `test_atlas_route.EngineAndApi` (DuckDB, PC only).
- Gaps: no operational pin or refresh authority; a new pin after every daily publication and restart; the GET reads the body once per change on the request thread; DuckDB engine and api tests unverified in the build environment.

### Claude candidate 20: pin bound to the exact daily source and gate; prompt and in-flight withdrawal (14 Dec 2026; unreleased, held, default off)
- Owner native QA of 244b9c26 found three defects: (A) after a new same-day gate, rewriting the old pin's identical bytes re-admitted it, because admission used only the session and the file time; (B) a changed pin kept serving until the next refresh; (C) a GET paused after its view check still returned 200 after a disable.
- A: `daily_gate` draws a 128-bit receipt. The engine passes the daily snapshot's own fingerprint and model. A pin needs a `daily` part (session, generation, receipt, source fingerprint, model) equal to the gate, plus a mandatory body sha256 and the exact publication id. File times play no part. The verifier recomputes the Rotation daily identity read-only (`compute.run(load_inputs(..., "daily"))`, `snapshots.fingerprint`); `verify --pin-out` now needs `--sha256 --daily-generation --gate-receipt`. The receipt is anti-replay only; live data stays blocked without an operational verifier.
- B: GET, status and readiness recheck the control and the pin's stat signature (two stats, no lock, no body read) and refuse at once on a change, removal, disable or repoint.
- C: `_check_and_commit` rechecks control, pin and gate after the view check and before committing; `serve` checks again before returning bytes. An overtaken read commits nothing.
- Tests: `test_atlas_route` rewritten for receipts (ReplayAndSource, PromptWithdrawal, HeldReads incl. a real-thread pause); the mtime and future-file-time tests removed. `atlas_route_check.py` now has nine steps and needs `--db` and `--sha256`.
- Residual: a same-size in-place pin rewrite within timestamp granularity, keeping the inode, is not seen by the stat check. Rollback: `244b9c26` or `9e655f37`, or the control's `disable`.


### Claude candidate 21: latest completed EOD observation, in-process (14 Dec 2026; unreleased, no approval recorded)
- Owner scope (14 Dec 11:25 IST): ship only the latest completed EOD observation with the genuine H40/H20 warm-up; no Jan–Aug population extension or alternate-population replay as a gate; no production database copy or stop; no historic UI range as a prerequisite.
- Finding: candidate 20 cannot meet it. Its pin must be recomputed from a database copy whose Rotation daily fingerprint equals the live daily snapshot, after every daily publication and restart; the nightly backup is taken at the close, before the evening NSE import, so it never holds the live daily session.
- Change: the serving path returns to proof 18 (`9e655f37`: `engine.py` -> `atlas_publisher.Publisher` -> `atlas.Store`, daily gate before the daily put, background build, `producer_enabled` switch), keeping candidate 20's browser fail-closed `unavailable` state. Removed: `atlas_route.py`, `atlas_view_control.*`, `atlas_route_check.py`, `test_atlas_route.py`. New: `scripts/atlas_latest_check.py` and its test (one GET; latest-freeze counts and identity). Atlas math and `atlas.code_version()` unchanged.
- Roster for the view: current configuration, provenance assumed; history before history_start reconstructed from archived official cash files. Labelled reconstructed and assumed in the tab; no fixture data reachable.
- Open owner decisions: in-process (21) versus offline pin (20); earlier freezes visible or latest only; the pass mark for the latest-date reconciliation; section 6 PC checks as gates or receipts. Operator steps: `docs/atlas_release.md` section 7.
- Not verified here: DuckDB-gated engine tests and the live reconciliation (PC only). Rollback: `producer_enabled: false`, `ATLAS_ENABLED = false`, or the reverse patch; alternatives `440d5668` (offline pin) and `9e655f37`.

### Claude candidate 22: latest completed EOD freeze only (14 Dec 2026; unreleased, no approval recorded)

- Ask (owner cross-check, 11:51 IST): preflight the in-app candidate; expose exactly the latest completed EOD freeze by
  disabling time-dependent controls or showing them unavailable; Dec 11 reference 218 / 206 / 183 / 178 / 13 is the
  same-input bar, a difference only if traced to an explicit different input and verified; no production touch.
- Change on candidate 21: `atlas_latest.py` publishes one freeze (`atlas.build(freezes=1, baseline=0)`); engine uses
  it; `atlas-model.js` `latestOnly` and `atlas.js` show stepper, replay, trails, drift, since, crossings, headline
  changes and fresh union/resilience as unavailable; `atlas_browser_check.py` expects one freeze and disabled replay;
  `atlas_latest_check.py --db` reads an existing non-live backup read-only through the producer's code.
- Unchanged: kernels, gates, `atlas.code_version()`, approved markup apart from unavailable wording, legacy tabs.
- Not verified here (no DuckDB, no market data): DuckDB engine tests, the Dec 8 and Dec 11 reconciliations, the
  latest-only browser check. Steps and open decisions: `docs/atlas_release.md` section 7.

### Claude candidate 23: target-date guard (14 Dec 2026; unreleased, no approval recorded)

- Ask (owner, 12:22 IST, after candidate 22 passed the Dec 8 reconciliation exactly on Windows): refuse publication
  when the finalized inputs are empty or do not end on the target session, and when an identical-key relabel would
  carry a ready map for another date onto the target.
- Change: `atlas_latest.check_inputs` / `prepare(session=)` (`TargetMismatch`, before the skip test); engine passes
  the session; `atlas_publisher.date_mismatch` in `_finish` before put/retarget; `atlas_latest_check.py --db` passes
  `--through` as the session. Tests: `InputsEndOnTheTarget`, `TargetDate`, DuckDB `EngineOffTheLock` negative;
  fixtures end on their targets (`synthetic(end=)`).
- Unchanged: kernels, gates, `atlas.code_version()`, view, markup, legacy tabs. DuckDB tests must run on the PC.

### Claude candidate 24: map build starts at the daily publication (14 Dec 2026; unreleased, no approval recorded)

- Ask (owner, 12:43 IST, after a market-hours cutover of candidate 23 stayed pending for Dec 11 for about 104 s with no
  build or atlas admission line, then rolled back): schedule the latest map independently of the long pre-warm, add
  readiness and progress, and a cold test with a delayed pre-warm; same connection, background compute, no writer.
- Cause in code: `atlas_step` ran only at the end of `_step`, after `daily`'s warm-up and `warm_profile` and after
  `intraday`. Change: `Engine.atlas_now` right after the daily gate (once per step); `atlas_publisher` writes
  `progress` (queued, reading, building, failed) into the not-ready status and logs each phase.
- Tests: `Progress`, the engine order check in `test_atlas_latest`, DuckDB cold test in `EngineOffTheLock`.
- Unchanged: kernels, gates, `atlas.code_version()`, serving rules, admission order. Finish time is not bounded.

### Claude candidate 25: Atlas under the map in a latest-only release (15 Dec 2026; unreleased, no approval recorded)

- Ask (owner, live check of the visual refactor): remove the explanatory text and dead space under the radar, keep
  the guidance in the existing (i), keep one concise data notice, keep Sectors by stage and Leadership Migration.
- Change (view and CSS only): `#crossSec` hidden when `M.latestOnly`, `.rlow` hidden when the pick card is also
  hidden, a lone pick card takes the full row; `#fleg` gap lines become one notice; latest-only reason added to the
  map's (i) note. Tests in `tests/atlas.test.mjs`.
- Unchanged: kernels, gates, `atlas.code_version()`, publication, routes, ladder, Not plotted list, Evidence.
- Open: the live overlay's own `atlas.js` was not in the repository; confirm on the PC that it matches the branch
  base before applying.

### Claude candidate 26: Home RVOL, Price expand and Stocks ranked row actions (15 Dec 2026; unreleased, no approval recorded)

- Ask (owner, after Dot's copied-data Windows run of PR #49 with the PR #50 harness): a narrow release candidate for
  RVOL, the NIFTY Price expand and the Stocks ranked Chart and Stock card actions, apart from the unproven stock-card
  speed change, with the patch, prerequisite and object hashes, a validation checklist and rollback steps.
- Change: branch `release/owner-three-rc` = PR 48's head `d701361` + PR #49's first three commits + docs. Files:
  `market_view.py`, `approved-pulse.js`, `approved-pulse-style.js`, `rotation.js`, `rs-desk.js`,
  `rotation-desk.css`, `perf.js`, new `scripts/rvol_trace.py`, and their tests.
- Unchanged: `server.py`, `shared_reads.py`, `stocks.js`, `stockcharts.js`, `app.js`, Setup, Atlas, headings and type.
  The stock-card speed change stays in draft (PR #49 and #50).
- Apply only where each changed file's live blob equals its `d701361` blob; otherwise a three-way merge and review.
  The build id changes, so stored finished days rebuild once (again on rollback). Rollback: the reverse patch or the
  backed-up files, then the usual restart. Production apply, restart and validation are Dot's.
- RVOL follow-up (owner, mixed reference history): the legacy value is kept wherever defined; only a scan blank
  because of an earlier gap today gets a coverage-matched value (`rvol_recovered`); OI unchanged. Supersedes the
  per-bucket RVOL in PR #49's first commit; the patch and hashes of the first cut of this candidate are void.

### Claude candidate 27: Stocks ranked readiness (15 Dec 2026; unreleased, no approval recorded)

- Ask (owner): a durable fix for Stocks ranked readiness, not a UI workaround; find the real source of the Atlas 503
  seen beside a 200 workspace in the 14 Dec preview; keep the gate; clear reasons instead of an empty table; never mix
  snapshots; tests for publish, restart, stale or mismatched data and recovery; Chart, Stock card and + on a
  populated ranking. Separate from RVOL, the NIFTY modal and the stock-card speed work.
- Cause (code): four 503 reasons in `atlas.Store._reply`; after a restart the map is rebuilt in memory, and the build
  waited up to 10 s at each pause point behind `history`/`warm` with no total cap (the day store refiles every
  finished day under `history` after a new build). The preview's own body is still to be read on Windows.
- Design: cap only the Atlas build's total wait behind bulk work (60 s); keep its yield to requests, pre-builds and
  the collector; expose build progress on the version tick; name phase, times and failure reasons on the page; clear
  earlier rows on refusal. Rejected: persisting the map across restarts (its inputs cannot be re-checked without the
  full read, so it could show older data as current) and loosening the gate.
- Branch `fix/rs-ranked-readiness` on `release/owner-three-rc` (`d3bbbf2`); code commit `53bf60f`. Files:
  `admission.py`, `intelligence/atlas.py`, `rs-model.js`, `rs-desk.js`, tests. Receipts and rollback in the changelog.
- Review follow-up (independent review, 15 Dec): the bulk budget is now charged per stretch of the wait, re-read as
  work starts and stops (the first cut classified a pause once). The per-pause 10 s limit behind requests, pre-builds
  and the collector is unchanged and is now stated as such. Five mixed-workload tests added. Whether this delay caused
  the 14 Dec 503 stays unproven until the preview's refusal body is read.
### Claude candidate 28: RVOL forming-bucket contract, versioned and opt-in (15 Dec 2026; unreleased, no approval recorded)

- Ask (owner): keep the MPZ-verified RVOL candidate `d3bbbf2` as it is; separately design and test a durable
  forming-bucket contract that tells an in-progress bucket from a historical gap and keeps the current session out of
  historical references; report exact differences and propose a versioned migration rather than change the metric.
- Cause: contract 1 counts any short newest bucket by the minute (`bar is bars[-1]`), also after its slot ended or the
  session closed, and its forming reference reads `volumes[slot - 1]`, which already ends with today's own value.
- Design: `rvol_contract()` (config `"rvol_contract"`, default 1, unchanged). Contract 2 counts by the minute only
  while the slot is open in the live session, blanks other short buckets, and drops today's entry from the forming
  reference; RVOL only. A non-default contract joins the day-store fingerprint (`day_store.build_parts`).
- Branch `fix/rvol-forming-bucket` on `d3bbbf2`; code commit `3539f6b`. Tests: `tests/test_rvol_contract.py` 13/13,
  `tests/test_rvol.py` 14/14; the related suites' DuckDB-only errors are the same 44 before and after.
- Migration and rollback: merge with contract 1 (no value changes); Dot runs `scripts/rvol_trace.py --backup
  --contracts` on a backup copy; with the owner's approval set the key to 2 and restart (stored days rebuild once);
  roll back by removing the key and restarting. Production apply, restart and validation are Dot's.

