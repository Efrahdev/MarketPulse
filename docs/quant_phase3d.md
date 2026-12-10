# Phase 3D: stock-sector context (research only)

The intraday snapshot joins prior completed stock leadership with the accepted
Phase 2F sector evidence at a completed checkpoint. No stock intraday impulse,
entry signal or composite score is introduced. The original daily stock ranking
remains independently accessible, including the current close for EOD research.

Session d uses stock output d-1 and membership d-1, never today's close. Stock
benchmark identity can originate from d-2 membership. Preserve both identities
and flag changes; do not relabel a historical stock comparison. Unavailable
sector context never changes an independently available stock classification.

A compact day-by-stock integer index avoids materialising a stock-slot cube.
Gather only one requested checkpoint. Reject unscheduled or future checkpoints.
Caller must verify the ordered session, stock and sector axes against accepted
input identities before assembly. Retrospective publication provenance remains
partly assumed. No production activation or predictive claims.
