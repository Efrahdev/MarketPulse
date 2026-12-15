# PR #49 · read-path integration contract (server.py, shared_reads.py)

For merging PR #49's stock-card read path into a tree that already has other read-path changes. Written against PR
#49's base (d701361); the live tree may differ. Rule for every region: **the live tree wins**, and PR #49 adds only
the pieces below. Never take either file whole from PR #49.

## What PR #49 adds, as units

### shared_reads.py

| Unit | Add | Keep from the live tree |
|---|---|---|
| S1 lane | `STOCK_LANE_SLOTS = 3` after `LANE_WAIT`, and `"stock": STOCK_LANE_SLOTS` in the `slots` dict of `SharedReads.__init__` | every other lane, its slot count and every `LANE_WAIT` entry. Do not add `stock` to `LANE_WAIT`: the default 8 s slot wait applies |
| S2 class | `class SharedBuilds` appended at the end of the file, unchanged | `SharedReads.get` exactly as live has it. `SharedBuilds` needs `OrderedDict`, `Future`, `Lock`, `ADMISSION`, `note`, `stage`: keep live's imports and add any that are missing |

### server.py

| Unit | Add | Keep from the live tree |
|---|---|---|
| R1 wiring | `SharedBuilds` in the `shared_reads` import; `STOCK_DATA` and `STOCK_BUILDS` beside `SNAPSHOTS`; `stock_builds = SharedBuilds()` beside `reads = SharedReads()`; `server.stock_builds = stock_builds` beside `server.reads = reads` | everything else in those lines |
| R2 `plan()` | `built_from(path, args, now, counters, held=True)`, and `plan()` calling it; the lane branch `elif path in STOCK_DATA and args.get("sym", [""])[0]: lane = "stock"` | live's `inputs` logic and live's lane branches, unchanged in behaviour (see the plan rules) |
| R3 `read_data()` | the `elif path in STOCK_BUILDS and symbol:` branch through `stock_builds.get(...)`; `stock_builds.invalidate()` beside every `reads.invalidate()` | live's `DAILY_ONLY` branch and live's general `DashboardData(...)` call |

## Plan rules (R2)

1. **`built_from` is a move, not a rewrite.** Its body must be live's own `inputs` block from `plan()`, moved into a
   function: same branches, same order, same tuples. If live's block differs from PR #49's base, move live's block.
   The only additions are the function's two early returns (`None` outside `SNAPSHOTS`; `None` on a bad date, where
   `read_data` still answers 400) and the `held` parameter, passed through to `prebuild.shown(version) if held else version`.
2. **Lane order.** The stock branch sits after every live branch that already decides a lane for these paths
   (`past` included: an earlier day still uses the past lane) and before the default. `/api/day`, `/api/stock`,
   `/api/scan` and any request without `sym` never reach the stock lane.
3. **Reply cache key: unchanged.** `plan()` still returns live's key: date, `nightly.revision`, path, the query minus
   `revision`, and `inputs` with `held=True`. PR #49 changes no reply key and no TTL.

## Cache key and invalidation of the shared build (R3)

- Paths: `/api/daily`, `/api/oic`, `/api/card` with `sym`. Not `/api/oic_daily` (it builds `DailyData`, unchanged).
- Key: `(generation, (day, symbol, nightly.revision, built_from(path, args, now, counters, held=False)))`.
  `held=False` keys today on the current minute version, not the prebuild's shown version, so a kept build is never
  older than the data: the reply cache can be held, the build cannot.
- The lambda builds exactly what live's general branch builds for these paths. In PR #49's base that is
  `DashboardData(conn, listing, day, now, symbols=[symbol], include_open_slot=False, overview=False,
  compact_history=False, market_history=market_history, counters=counters)`. If live passes other arguments for
  these paths, copy live's.
- Kept: 6 builds, least recently used dropped first. A failed build is never kept. A build overtaken by
  `invalidate()` is handed to its waiters but not kept.
- Invalidation: a new generation at every site where live calls `reads.invalidate()` (in PR #49's base: reference
  reload and delivery upload). New minutes, a new day or a nightly revision change the key by themselves.

## Admission order

- `admission.ORDER` is unchanged: ingest > foreground > snapshot > history > warm > atlas.
- Every stock read is a user request (`ADMISSION.request()`, foreground). Three waits, each inside
  `ADMISSION.waiting()`, so a blocked request never holds back background work: the lane slot (live's), the reply
  single-flight (live's) and the shared-build waiter (PR #49, covered by a test).
- The build owner already holds a stock slot and needs no other; waiters hold their own slot while they wait. So
  there is no deadlock, and three slots let one card's three reads run together. A second card opened at the same
  moment queues for a slot up to 8 s, then answers busy (503), as every other lane does.
- A shared-build waiter gives up after 60 s (`TimeoutError`) and answers 500, as any failed build does.
- The prebuild builds no `sym` products, so it never fills or waits on the stock lane.

## stocks.js (clean in Dot's merge)

PR #49's stocks.js changes are additive: `askStockEarly` and `takeEarly`, `cardTiming`, the `takeEarly(...) ||` in
`oicData` and `oicDaily`, and the `timing(...)` calls in `detailCard`. The live 7D/20D control and the Atlas cleanup
stay as live has them.

## Regression checks after the merge

1. Counts (from the repository root):
   - `grep -c 'reads.invalidate()' src/market_pulse/web/server.py` equals `grep -c 'stock_builds.invalidate()' src/market_pulse/web/server.py`
   - `grep -c '"stock": STOCK_LANE_SLOTS' src/market_pulse/web/shared_reads.py` is 1
   - `grep -n 'built_from(' src/market_pulse/web/server.py` shows the definition, one call in `plan()`, one in `read_data()`
2. Python: `python -B -m unittest tests.test_stock_card_speed tests.test_shared_reads tests.test_day_store tests.test_phase3 tests.test_perf -v`, then the full suite (`python -B -m unittest discover -s tests`).
3. JS: `node --test tests/stock_card_speed.test.mjs tests/approved-pulse.test.mjs tests/rs_browser_flow.test.mjs`,
   plus live's own tests for the 7D/20D control in stocks.js and stockcharts.js.
4. On the isolated copy (port 8768): open one stock card, then `GET /api/perf`. Its requests show `stock_data`
   `built` once per stock, day and version, then `shared` or `kept`. A board request still runs in its own lane.
