# Rulebook v3.0: engineering backlog (non-material limitations)

Recorded 12 December 2026 after Track B.2 was provisionally accepted. None of these blocks historical research;
each is to be fixed only if it turns out to matter.

| # | Limitation | Why it is not material now | Fix when |
|---|---|---|---|
| 1 | G2: evidence records row keys and how each was known, not the selected revision's id, receipt time and content hash | Counts already come from the rows each evening used | Before forward paper trading is accepted |
| 2 | Evidence snapshot watermark uses DuckDB's 64-bit `hash`; a collision could hide a change | Chance is about 1 in 10^19 per comparison; full recalculation remains the audit | If snapshots ever drive live decisions |
| 3 | Dividends: research default `strict=False` uses later captures as reconstructed history (marked) | Carry lens is logged, not live | Before carry is promoted |
| 4 | `costs_added_back` keeps the same trades and does not compound saved costs | Labelled; understates gross slightly | If cost drag becomes a decision input |
| 5 | No cost-sensitivity rerun (for example 2x charges and slippage): `live/costs.py` constants are fixed | The net figures already include costs | Before claiming robustness to costs |
| 6 | Benchmarks are price indices and an equal-weight universe with no costs; no total-return index | Dividends are not credited to the strategy either | When a total-return series is captured |
| 7 | Idle cash earns nothing; dividends not credited (replay biases) | Reported in `biases` | With the T-bill series in replay |
| 8 | The signals API HTTP test needs websockets (skipped) | Historical research never needs websockets | Only if Arhaan approves the dependency |
| 9 | H20 gate is the literal `scale / sqrt(20) >= 0.002`: a true 20 bp MAD can round just below after the division | It matches the authenticated kernel, which C05 requires | Only if the kernel's owners change F07 |
| 10 | The gap/1 check covers only the 65-session corpus (1 September to 7 December 2026); earlier gaps rest on the same rule without a corpus to compare | The rule is the same expression the corpus confirmed to 1e-12 | When a longer accepted corpus exists |
| 11 | Multi-session gaps after a halt are excluded from R5's one-session Q99 and only counted (`gap_input_audit`); suspension risk is not modelled separately | The gap study reports where missing gaps fall | If the gap study shows missingness clusters in stress |
| 12 | The nightly paper run does not take the corporate-action register yet; `replay.prepare(actions=)` and `research_run` do | Paper trading is gated; the nightly run is not in use for evaluation | Before the nightly paper era starts |
