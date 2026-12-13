# Standalone G3 / C05 command

`python -m market_pulse.rulebook.c05_standalone` rebuilds the C05 Phase 5 panel (229 analysis sessions,
2026-01-01 to 2026-12-07, 220 securities, 50,380 cells) from named files only, compares every key, field and state
with the accepted panel, and exits non-zero unless an independent pin matches. Research only: nothing in `live/`
reads it, and it changes no live behaviour, sizing or threshold.

## Command

```
PYTHONPATH=src python -m market_pulse.rulebook.c05_standalone --profile cold-start/1 \
  --calendar calendar.csv --identities identity.csv --source source.csv \
  --actions action_evidence.json --membership membership.csv \
  --classification classification.csv --labels crosswalk.csv \
  --accepted accepted_c05.csv --columns columns.json --pin pin.json \
  --out runtime/rulebook/c05_standalone
```

The original C05 window (2026-01-01 to 2026-12-07) has no prior-day file, so it runs with `--profile cold-start/1`.

On Windows PowerShell, set `$env:PYTHONPATH = "src"` first and put each argument on one line.

Exit codes: **0** exact equivalence against an independent pin; **1** the comparison ran but did not pass
(any discrepancy, accepted file or key-set mismatch, missing or mismatched pin); **2** required evidence missing or
invalid, nothing computed. The command deletes only its own five output files in `--out` before any check, so a
failed run never leaves an earlier run's cells behind.

## Input files

All CSV files are UTF-8 with a header row (a `.gz` suffix is read as gzip). Dates are `YYYY-MM-DD`. Extra columns
are ignored. Any input whose header carries a C05 output column (`l_state`, `category`, `l_score` and so on) is
refused, and so is any input whose bytes equal the accepted file: reference outputs are never an input.

| Flag | Columns | Rules |
|---|---|---|
| `--profile` | `predecessor/1` or `cold-start/1` (required) | `predecessor/1`: the calendar declares exactly one predecessor session before the first analysis session and the source has at least one row on it; those rows are hashed into the consumed source rows, but the first analysis row stays unknown. `cold-start/1`: no predecessor is declared and none is fabricated; the first declared session is the first analysis session, and every return that would need the day before it is unavailable. Both profiles give the same cells on the same analysis-session prices; the profile changes the fingerprint. |
| `--calendar` | `session,kind` | `kind` is `predecessor` (predecessor/1 only), `analysis` or `muhurat`. Exactly the 229 analysis sessions from 2026-01-01 to 2026-12-07, and any Muhurat session between them (2026-11-08). Nothing before the predecessor (or, cold start, the first analysis session) or after the last analysis session. |
| `--identities` | `column,security_id` (optional `accepted_symbol`) | Columns 0..219, unique security ids. This is the security axis. `accepted_symbol` is only the display fallback for the crosswalk. |
| `--source` | `session,security_id,symbol,close,prev_close` (optional `open,high,low,volume`, all four or none) | Raw NSE EQ prices exactly as published, one row per security per session. A blank price is unknown. Rows outside the declared sessions or identities are counted and ignored. Under predecessor/1 at least one row on the predecessor is required. `symbol` is the raw source's own dated symbol and is what corporate actions match on. With OHLCV the original price-anchor check applies; without it a positive close is the anchor (the receipt says which). |
| `--actions` | archived `action_evidence.json` or the register format | Applied once. `share_count`: the return is close / (previous close x factor) - 1 on the ex-date; `complex`: unknown; `verified_extreme`: kept only when the raw prior close, previous close and close match the evidence. |
| `--membership` | `session,security_id,eligible` | Every one of the 50,380 cells exactly once, `eligible` is `true` or `false`. Retrospective, not point in time. |
| `--classification` | `session,security_id,sector_id,sector,industry_id,industry,provenance` | Every cell exactly once; one `provenance` value per session. Retrospective labels. |
| `--labels` | `session,security_id,symbol` (optional `source`) | Display-only crosswalk; a full map (one row per cell) is read exactly as given. Sparse rows are also accepted. A row sets the label from its session on, until that security's next row; before a security's first row the identity file's `accepted_symbol` is used. Never used in any calculation. |
| `--accepted`, `--columns` | the accepted C05 panel and its column map | Read only after our cells are written. The receipt's `column_map` records the map's file name, byte length and sha256 (or `supplied: false`). |
| `--pin` | JSON with `accepted_sha256, cells, keys_sha256, first_session, last_session, source_fingerprint, source_fingerprint_procedure` | Must come from an independent reviewer. A pin with no source fingerprint, another procedure, a file or key-set digest as the fingerprint, or a receipt or proposal written by this tool fails. |

## Return arithmetic

The original Phase 3B path, called through the shared code rather than re-implemented:

1. `return_continuity.reconcile` on the raw close against the published previous close (the original denominator),
   with the audited factor for share-count events, in research mode.
2. The action-aware gate from `validated_returns.load_research`: price anchor, and the 25% extreme limit unless the
   register verifies the move.
3. `validated_returns.prepare`, which folds exchange returns onto the analysis sessions with
   `returns.fold_intervals`: expm1 of the summed log1p for every interval, a single session included. A Muhurat
   session joins the next interval; the first analysis row is warm-up and unknown.

There is no epsilon, no rounding and no special case for any security. ITC on 25 Sep 2026 depends on this: its
accepted H20 absolute log is +7.37257477290143e-18, while an equivalent but differently rounded arithmetic gave
-3.469446951953614e-18. ITC's exact zero on 8 Sep 2026 stays exactly 0.0, TECHM on 30 Nov 2026 is +4.8018% with the
overnight gap left unknown, and VEDL on 30 Apr 2026 stays unresolved.

## Fingerprint serialisation (c05-standalone-source/2)

The candidate source fingerprint is the lowercase hex sha256 of the UTF-8 bytes of

```
json.dumps(doc, sort_keys=True, separators=(",", ":"))
```

with `doc = {"procedure": "c05-standalone-source/2", "profile": <profile>, "scope": {"first": "2026-01-01",
"last": "2026-12-07", "sessions": 229, "identities": 220}, "inputs": {<name>: {"sha256": <file sha256>,
"consumed": <consumed-rows sha256>, "register": <register fingerprint or null>}}}` for the seven names `actions`,
`calendar`, `classification`, `identities`, `labels`, `membership`, `source`. Only `actions` has a register value.

A consumed-rows digest is the sha256 of the concatenation of one line per row, each line ending in `\n`. A line is
its values joined by U+001F, each value in canonical text: a date as `YYYY-MM-DD`, a price as Python `float.hex()`
(`nan` for a blank price), every other value as its stripped text. Per input:

| Input | Line values | Order |
|---|---|---|
| calendar | session, kind (lowercase) | by session |
| identities | column (integer text), security_id, accepted_symbol (empty if absent) | by column |
| source | session, security_id, symbol, close, prev_close, then open, high, low, volume when supplied | sorted lines; the in-window exchange sessions plus, under predecessor/1, the predecessor rows |
| actions | (the register fingerprint itself is the consumed digest) | |
| membership | session, security_id, eligible (`true` or `false`) | session order, then the identity order |
| classification | session, security_id, sector_id, sector, industry_id, industry, provenance | session order, then the identity order |
| labels | session, security_id, symbol, source (empty if absent) | sorted lines |

The receipt repeats every file sha256 and consumed digest, so the serialisation can be checked from the receipt
alone, and each consumed digest from its file.

## Outputs

`cells_ours.csv` and its manifest, `discrepancies.csv` (every key, field and state, unavailable included),
`c05_standalone_receipt.json`, and `retrospective_checkpoint_proposal.json`.

The receipt is a candidate: `accepted` is always false and `role` is "candidate (provenance only)". It records each
input file's sha256 and a digest of the rows actually consumed, the candidate source fingerprint
(`c05-standalone-source/2`, which binds the start profile and scope), the corporate-action counts, the comparison by field, and a code manifest (git commit,
uncommitted changes, engine version, Python and NumPy versions, and the sha256 and git blob of every module loaded).

## What it cannot do

It cannot close G3 on its own. The original G3 pin has no source fingerprint, so against `pin.partial.json` the
command reports `exact_equivalence.passed: false` and exits 1 even when all 50,380 cells match. A candidate
fingerprint can become an anchor only through the separate, independently approved proposal in
[c05_retrospective_checkpoint_proposal.md](c05_retrospective_checkpoint_proposal.md). Prices rebuilt from the
accepted archived returns are a rehearsal only and cannot close G3; only actual NSE raw prices can.
