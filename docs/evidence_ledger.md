# Evidence ledger

Tracker item 26. The ledger judges an idea by what prices did next and keeps every attempt, including the failures. It is built and tested on synthetic data only; no backtest has been run. Real data is refused (`real_data_enabled: false` in `config/evidence_ledger.json`) until the owner chooses a data vendor (tracker 28).

Code: `src/market_pulse/backtest/evidence.py` (tests, outcomes, grades, ledger), `src/market_pulse/stats.py` (Beta function, Jeffreys interval, Spearman, bootstrap; shared with the odds engine), `src/market_pulse/backtest/synthetic.py` (a market where the truth is known). Tests: `tests/test_evidence_ledger.py`. Demo: `python scripts/evidence_ledger.py`.

## The steps

1. **Write the idea down first.** `Hypothesis(name, kind, horizons, side, rationale, data)` is registered once with its time. Testing it again with a changed definition under the same name is refused: a new idea gets a new name.
2. **Outcome.** For each stock and day: the log return from the next session's open (a signal seen at a close cannot buy that close) to the close h sessions later, minus the equal-weight return of the stocks that were F&O members at the signal's date over the same window. A missing price is a lost case, never filled.
3. **Count honestly.**
   - *Rank ideas* (a score for every stock every day): the information coefficient (rank correlation of score with outcome) on every h-th date only, because windows that start on neighbouring dates share days.
   - *Event ideas* (a yes/no flag): a stock's flag inside the window of its previous counted flag is the same trade and is dropped; flags whose windows overlap in time form one cluster, and each cluster counts once.
4. **Compare with chance.** The same statistic with the scores shuffled across stocks on each date (or each flag moved to a random member stock that day), 1,000 times. The p-value comes from that shuffled distribution.
5. **Grade** (90% intervals, alpha 0.05):

| Grade | When |
|---|---|
| too few cases | fewer than 30 independent dates or clusters |
| no evidence | the interval covers zero, or p is above 0.05 divided by the number of trials |
| evidence for | right sign, p below 0.05 / trials |
| evidence against | wrong sign, p below 0.05 / trials |

`trials` counts every test the ledger has recorded on the same data source, plus this one. Trying twenty ideas makes each one clear a twenty-times higher bar.

Every result also carries the first-half and second-half estimates (an edge that lives in one half only is fragile), the top-minus-bottom third spread for rank ideas, and the hit rate with its Jeffreys interval for event ideas. Returns are gross; `cost_pct` (a round trip from `backtest/costs.py`) adds the estimate after costs.

## Where it lives

The ledger is its own DuckDB file, `data/research/evidence_ledger.duckdb` (not in git), insert-only (no UPDATE or DELETE in the module). It never opens the live database; real inputs will come from a verified nightly backup (`storage/research.py`) or the vendor files (`docs/backtest_data_model.md`).

## What the synthetic run shows

`scripts/evidence_ledger.py`, 400 sessions by 120 stocks, a planted edge of 0.1 daily standard deviations per unit of score:

| Idea | h | Independent | Estimate | p | Trials | Grade |
|---|---|---|---|---|---|---|
| planted score | 1 | 399 dates | IC 0.098 | 1.8e-104 | 1 | evidence for |
| planted score | 5 | 79 dates | IC 0.030 | 0.0036 | 2 | evidence for |
| planted score, read short | 1 | 399 dates | IC -0.098 | 1.8e-104 | 3 | evidence against |
| planted top-2% flag | 5 | 79 clusters (1,418 flags) | +0.38% | 0.00013 | 6 | evidence for |
| noise score | 5 | 79 dates | IC 0.023 | 0.035 | 8 | no evidence |

The last line is the point of the ledger: pure noise produced an interval clear of zero and p = 0.035, which one test alone would call a find. After eight trials the bar is 0.05 / 8 = 0.006, so it is graded no evidence. On 30 noise panels the shuffled p-value fell below 0.05 about as often as it should (1 to 2 times in 30).
