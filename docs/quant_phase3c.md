# Phase 3C — research contract

- Consume accepted Phase 3B output; no new acquisition or live consumers.
- 5/20/60 sessions, 60 consecutive finite daily relative log returns strictly before the entire evaluation horizon. Benchmark identity must be stable across both windows.
- Economic zero centring: cumulative relative log return divided by 1.4826 MAD times sqrt(h). Conventional sample SD diagnostic uses the same window. No claim of a probability or statistical significance. Empirical horizon dispersion remains exploratory (overlap and availability).
- No fitted economic volatility floor; dispersion at or below machine epsilon is unavailable. Revisit numerical/economic stability after replay.
- Rank finite scores independently by horizon and level. Market: universe; sector: same sector; industry: same industry identity; selected peer: same sector and same fallback level. Minimum five valid scores, exact ties receive average percentile, 0–100 inclusive. Sort displayed ties by symbol only, without changing percentile. No mixing fallback populations.
- Peer leader: selected peer percentile >=80, positive absolute and positive peer return. Full hierarchy additionally requires all three positive relative returns, genuine industry peer comparison. Missing hierarchy remains explicit; missing primary rank is unavailable. Threshold is a research convention, not a calibrated entry rule or exact top-20% quota for small populations.
- No beta residuals or composite, no live activation. 60D is context only, not a required gate for 5D/20D.
