# Phase 4B — conditional expected return (research)
Version: conditional-return-0.1-research

M2: simple stock return = intercept + market beta * target-excluded
market return + peer beta * selected target-excluded economic peer
return + residual. Both factors come from accepted Phase 3 leadership.
No fallback to another model or benchmark, no coefficient clipping.
The factors at evaluation t are contemporaneous observed returns;
this is conditional estimation, not a forecast made at t-1.

Training is rows [t-90, t), with the same nonempty economic peer
identity throughout training and evaluation, at least 89 complete
eligible intervals and no imputation. A single missing row is allowed
as observed in Phase 4A.2. The 90-session window trades a small matched
error disadvantage versus 120 for 30 additional calibration sessions.
Standardise training factors, solve by SVD, require full rank and a
standardised condition number <= 10 (provisional research support
boundary, not a universal statistical significance threshold).
Original-unit parameters and conditional estimate are retained.
Fit can exist without evaluation factors or target return. Selection
additionally requires current eligibility. Fit status codes are defined
by STATUS; training counts are zero before an identity-stable window
is available. Provenance is interval aligned. Residuals are decimal
simple returns; multiply by 100 for percentage points.
No claim of causal economic identification, predictive efficacy or
institutional accumulation. All historical reference rows are assumed.
Phase 4A.2 evidence SHA256:
f3b1d427fcfbda9d4ba718e002db41a21ff6624fac57b11df013835a0f422cee

Phase 4C must test stock-specific conditional bias, residual calibration,
stress opportunity and persistence before any resilience label.
