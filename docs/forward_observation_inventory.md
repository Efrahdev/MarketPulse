# Forward observation: P02 Swing, P04 Intraday and the observation journal

Inventory and specifications only (14 December 2026, branch `integration/forward-atlas-ui`, draft PR 29).

- Nothing here is implemented, scheduled or stored, and no policy is activated.
- The definitions below are historical. They come from authenticated research records that were checked privately (the hashes of every child file and archive matched their sealed manifests). That is evidence of what was written; it is not approval to run anything.
- Three things are kept apart throughout:
  1. the historical receipt (what the sealed protocol says);
  2. an approved operational choice (none recorded);
  3. live availability (whether the app holds the data today).
- Private locations, file hashes, line numbers and rows stay in the private QA records, not in this public repository.
- All prices named here are reference marks, not fills.

## 1. Sources in this repository

| Need | Source in the app | Maintainer (module) | Qualified read-only route | Status for observation |
|---|---|---|---|---|
| Daily cash OHLC, volume, turnover | `clean.stock_eod_1d` (NSE cash bhavcopy; series rule EQ, then BE, then BZ) | NSE pipeline (`nse/`) | The engine's own reader (single DuckDB owner, `session.py`); immutable copies for research | Present from `history_start` (2026-09-01). Earlier sessions only as the Atlas warm-start reconstruction (assumed reference, not dated observations) |
| Calendar | `ref.trading_day` (`use_in_analysis`, session type) | NSE pipeline | Same | Present |
| Corporate actions (contiguous basis) | `config/quant_corporate_actions_2026_research.json` register; `intel.price_adjustment` | Quant research / intelligence | File read; engine reader | Register is research-scoped; not an approved operational adjustment policy for P02 |
| L / R gate states (known, positive) per freeze | Atlas payload (`atlas.py`, pinned gates, `atlas_warmstart.py`) | Atlas | `/api/rotation/atlas` (live in-process) or the offline view proof (`atlas_view.py`, fixture only) | Daily, retrospective. Ten freezes; no dated decision store |
| Cash one-minute bars with volume | `market.bars_1m`, `instrument_id` `NSE:<symbol>` (Kite websocket; `closed`, `quality`) | Kite collector (`connectors/kite/collector.py`, `history.py`) | Engine / bar store reader only | Configured for the 220 stocks in `config/universe.json`, kept for one expiry cycle. The sealed historical P04 roster used the same 220 names as the frozen panel and config, not a larger universe. Configured membership is not measured coverage: actual eligible identity per date, minute-prefix coverage and receipt coverage still need measuring |
| Prior turnover for P04 baskets | `clean.stock_eod_1d.turnover_rs`, series EQ | NSE pipeline | Engine reader | Present for the database window |
| Observation journal | None. `intel.candidate_event` is the Rotation shortlist journal and is not this journal | — | — | Missing (section 5) |

These are excluded as substitutes, and stay so:
- legacy strategy and signal code (`nse/strategy.py`, `nse/signals.py`, `nse/intraday.py`, `intel.signal`);
- the 15-minute scans (`clean.intraday_scan`, `clean.intraday_value`, Rotation's 15-minute slots);
- F&O and futures data;
- broker, order and trade routes.

## 2. P02 Swing: historical definition

Sources:
- the original protocol (lines 2 to 4);
- the written-clock addendum;
- the sealed reducer (P02 rule block).

Exact locations are in the private receipt.

**Watch formation**
- On the previous freeze, L and R were both known and both not positive. On the discovery freeze, at least one is positive.
- The stock has no active position and no active watch.

**C1: levels**
- U is the high of the prior five sessions and L is their low.
- D is the median daily high−low range of the prior twenty sessions.
- All three exclude the discovery session.
- They are taken only over a valid contiguous price basis (registered corporate actions; no gap).

**C2: immediate comparator**
- The same watch opens on d+1 and closes on d+5.

**C3: before the trigger**
- A strict close below L invalidates the watch.
- A strict close above U triggers it.
- Otherwise the watch expires after the fifth later close.

**Entry**
- The next open must be in [U, U+D], both ends included.
- Otherwise the watch ends as a terminal reject.

**Exit**
- After entry, a close below L marks the exit at the next open.
- Otherwise the exit is the fifth holding close, counting the entry day as day 1.

**Two clocks**
- The archive also evaluated a discovery-close clock; the written protocol uses the next-session trigger.
- They need two separate policy ids, with no silent choice between them.

## 3. P04 Intraday: historical definition (cash only)

Sources:
- the archive and the sealed engine (rule block);
- the independent runner (selection and decision blocks).

Exact locations are in the private receipt.

**Eligibility**
- The prior broad freeze is R-only (emerging) or both-positive (leadership).

**Fixed pre-open baskets (dossier A02 P04)**
- Each target gets 5 same-sector peers and 20 other-sector controls, with the target excluded.
- Each name must be prior-eligible and is ranked by the median positive EQ turnover of the previous 20 regular sessions.
  - A name needs at least 15 such sessions.
  - Ranking is descending, with ties broken by symbol.
- The baskets are fixed before the open and are never replaced, shrunk or imputed.

**Opening range**
- From 09:15 to 09:29.

**Decision clocks**
- Completed five-minute bars, at clocks 09:35 to 14:45.
- At clock 09:35 a decision uses bars through 09:34 only (the 09:30–09:34 bar), and so on for each clock. A clock never reads its own minute or later.

**Entry condition**
- Plain: entry on the first completed five-minute close strictly above the opening-range high.
- Diagnostic short (mirror): the first completed five-minute close strictly below the opening-range low.
- Aligned (peer-confirmed): the same strict close test, and both strength spreads strictly greater than 1e-12.
  - Strength is the simple open-to-clock return.
  - The two spreads are stock minus the same-sector peer mean, and that peer mean minus the other-sector mean.
  - The exact mirrored spread signs for an aligned short are in the sealed engine and are not restated here.
- One first hit per policy and side. Later hits on the same day are ignored.
- Equality never triggers: a close equal to the range high (or low, for the short) is no entry, and a spread equal to 1e-12 is not aligned.
- A fully observed day with no hit through 14:45 is an observed cash outcome ("no entry"), not missing evidence. Only missing or invalid bars make a result incomplete.

**C4: exit by recross**
- Taken at the first completed five-minute close after entry that is strictly below the opening-range high (for the diagnostic short, strictly above the low).
- Equality is not a recross.
- The last recross check is at 14:50; after that a forced decision at 14:55.

**C5: completeness**
- Both plain and aligned need uninterrupted, valid, closed, positive-volume bars through the decision, for the target and all 25 basket names.
- After the decision, only the target is needed, through the proxy exit.
- Missing evidence makes the result incomplete, never rejected and never zero.

**C7: reference mark**
- The open of the exact +1 positive-volume minute.
- If that minute is missing or has zero volume, the entry or exit is unknown. No later minute is substituted.
- +3 minutes is a separate sensitivity, never a fallback.

**C6: comparator naming**
- The names "plain" and "aligned" exist, but no single approved comparator policy id has been assigned.

## 4. Contract items C1 to C8

| Item | Historical definition (receipt) | Operational approval | Exact blocker before any use |
|---|---|---|---|
| C1 | Prior 5 U/L and prior 20 median H−L exclude discovery, valid contiguous basis only | None | Owner approval; an approved contiguous-basis rule (corporate actions) for live use |
| C2 | Same watch opens d+1, closes d+5 | None | Owner approval; a policy id for the comparator |
| C3 | Strict close below L invalidates; strict above U triggers; else expiry after the fifth later close; entry window [U, U+D]; exit rules as in section 2 | None | Owner approval; separate ids for the written next-session clock and the archived discovery-close clock |
| C4 | Strictly below the 09:15–09:29 high (short: above the low); equality is not a recross; last check 14:50, forced 14:55 | None | Owner approval; five-minute bars built from closed one-minute cash bars need a written boundary rule (IST, completed bars only) |
| C5 | Target plus all 25 basket names uninterrupted through the decision, then the target only; no replacement, shrinking or imputation | None | Configured membership is the same 220 names as the sealed roster, not a larger universe. Still to measure: actual eligible identity on each date, minute-prefix coverage from 09:15 through each decision for the target and all 25 names, and receipt coverage. Retention is one expiry cycle |
| C6 | "plain" and "aligned" names exist | None | No approved unique comparator policy id. Unresolved |
| C7 | Exact +1 positive-volume minute open; missing or zero volume = unknown; +3 a separate sensitivity | None | Owner approval; the `closed` and `quality` flags of `market.bars_1m` must be qualified as "valid closed" |
| C8 | P03 resilience-only thresholds | None | Unresolved in the sealed record: no thresholds exist. The resilience-only reading admits nothing |

The Evidence view still shows C1 to C8 as open questions. That stays until approved operational choices exist; a historical definition alone does not change the UI.

## 5. Observation journal: capture and retention specification (no storage work)

**Purpose**
- A point-in-time record of what each policy saw and decided, so that forward results can be audited without hindsight.

**Capture: one immutable record per state change**
- States covered, for every candidate, whatever its outcome:
  - watch formed, invalidated, triggered, expired;
  - rejected (entry window), entered, exited;
  - observed no hit (fully observed through the last clock, no entry), stated explicitly;
  - unknown (missing mark);
  - incomplete (missing evidence).
- "Observed no hit", "unknown" and "incomplete" are three different states and are never merged.
- Fields:
  - policy id and clock id (separate ids for P02's two clocks; P04 plain, aligned and diagnostic short each separate);
  - a stable instrument id (not only the symbol, which can change), the session and the decision clock;
  - a stable event id and decision id, the same on every replay of the same evidence;
  - the evidence cutoff (the last bar time the decision used) and the publication watermark it read (the daily publication id and source fingerprint);
  - for each bar used, its completion time and its receipt time, and the time the record was written;
  - input fingerprints (daily freeze source fingerprint and model version; minute evidence digest);
  - levels (U, L, D or the opening range) and basket membership (the 25 names, as frozen pre-open);
  - the reference mark and its minute (or the reason it is unknown);
  - reason code and the source versions.
- Labelling:
  - historical replays are labelled retrospective;
  - reconstructed inputs are never called dated observations.

**All-state retention**
- Rejects, expiries, unknowns and incomplete records are kept as long as entries, so that no survivorship enters the scorecard.
- Corrections are new records that supersede by id. Nothing is rewritten in place.
- Retention is independent of the one-cycle minute retention: a record must stay verifiable after its minute bars leave the laptop, through archived partitions or digests.

**Before any storage work (each is a separate approval)**
1. Owner approval of the policy ids and clocks (C2, C3, C6).
2. A schema review.
3. A writer that respects the single DuckDB owner (no second live handle, no request-path writes).
4. A backup and archive plan consistent with `docs/storage_policy.md`.
5. Tests below passing on fixtures.

## 6. Tests to write before implementation (fixtures only)

- **P02:**
  - U, L and D exclude the discovery session;
  - a gap or an unregistered price break voids the basis;
  - strict-inequality cases at U and L;
  - [U, U+D] both ends included;
  - expiry on the fifth later close;
  - exit day counting (entry = day 1);
  - the two clocks give separate records.
- **P04:**
  - basket selection with exactly 15 of 20 sessions and with 14;
  - symbol tie-break;
  - target excluded;
  - 09:15–09:29 range;
  - completed five-minute bars only;
  - entry: a close equal to the range high is no entry; strictly above is an entry at that clock;
  - short mirror: a close equal to the range low is no entry;
  - aligned: a spread exactly 1e-12 is not aligned; both spreads must be strictly above it;
  - one first hit per policy and side: a second qualifying clock is ignored;
  - clock 09:35 reads bars through 09:34 only;
  - a fully observed day with no hit through 14:45 is "observed no hit", not missing;
  - one missing prefix minute makes the day incomplete, not "observed no hit";
  - equality at the range high is not a recross;
  - 14:50 last check and 14:55 forced decision;
  - +1 minute with zero volume becomes unknown, with no substitution;
  - +3 reported only as a sensitivity;
  - one missing basket bar makes the result incomplete, not rejected;
  - 1e-12 tolerance at the aligned comparison.
- **Journal:**
  - every state writes one record;
  - "observed no hit", "unknown" and "incomplete" are distinct records;
  - event and decision ids are stable across replays;
  - receipt time and completion time are kept per bar, and the cutoff is never later than the decision clock;
  - corrections supersede and never rewrite;
  - availability time is never later than decision time for a dated observation;
  - retrospective labels hold.
