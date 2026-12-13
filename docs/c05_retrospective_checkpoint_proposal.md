# C05 retrospective checkpoint: proposal v2

Status: **proposed, not approved.** This file and every `retrospective_checkpoint_proposal.json` the standalone
command writes are proposals. Neither approves itself, and G3 stays open.

## Why a proposal is needed

The archived C05 pin (`pin.partial.json`) fixes the accepted file (sha256 `7047ede6…`), its 50,380 cells and its
key set, but its `source_fingerprint` is null. No independently authenticated fingerprint of the original Phase 3B
inputs exists, so no run can show that its inputs are the original ones. The standalone command therefore cannot
pass exact equivalence against that pin, and it does not invent an original pin.

## What this proposal would checkpoint

A retrospective checkpoint of the inputs one standalone run actually consumed, identified by the candidate source
fingerprint (procedure `c05-standalone-source/2`): the start profile (`cold-start/1` for the original window), the scope, and for each of calendar, identities, source,
actions, membership, classification and labels, the file's sha256 and the digest of the rows read from it.

It is **retrospective**: it records inputs assembled after the fact. It is **not** historical point in time, it
does not show what was known on any past date, and it is **not** the original G3 pin.

## How it could be approved

1. An independent reviewer authenticates the source package (actual NSE raw prices and the audited corporate
   actions) separately from this repository.
2. The reviewer runs the standalone command at a named commit on that package and checks that all 50,380 keys and
   25 fields match the accepted panel with zero discrepancies.
3. The reviewer, not this tool, writes a pin for the accepted file that names `source_fingerprint_procedure:
   c05-standalone-source/2`, the start profile and the candidate fingerprint, marked as a retrospective checkpoint, and records who
   approved it and when.
4. Re-running the command with that pin then exits 0. That result means "equivalent to the accepted panel on these
   authenticated retrospective inputs"; it does not upgrade the evidence to point in time.

Until all four steps are done, the checkpoint stays proposed, C05 sign-off stays gated, and nothing here changes
merge, deployment, trading, sizing or thresholds.

## Version history

- v1 (2026-12-13): first proposal, with the standalone command `MarketPulse.C05.standalone/1`.
- v2 (2026-12-13): the fingerprint procedure is `c05-standalone-source/2`, which binds the start profile and scope;
  the original window is checkpointed as `cold-start/1`. A v1 fingerprint is not comparable with a v2 one.
