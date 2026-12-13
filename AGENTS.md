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
