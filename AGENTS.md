# Project working agreement

All project context and rules for every agent are in [CLAUDE.md](CLAUDE.md). Read it before any work, follow it, and update it after any change.

## Forward Atlas UI integration handoff

Scope: integrate the approved Rotation and Evidence design into the existing app for observation and forward testing. Preserve the existing UI and navigation behind a rollback switch. No order execution, strategy/risk/ranking changes, research PR merges, data-store migrations, or fictional live data.

| Owner | Next deliverable | State |
| --- | --- | --- |
| MPZ ChatGPT | Verified route and read-only field mapping; label unavailable inputs explicitly | Requested |
| Claude | Pin the design revision; produce an isolated implementation and parity checks | Requested |
| Astra reviewer | Independently verify no strategy changes, real-versus-demo states, existing UI smoke and rollback | In progress |
| Coordinator | Relay contracts, run release gates and verify deployed behavior before announcing live | No deployment |

Use this UI integration branch separately from research PRs. Record baseline commit, changed files, verification evidence and rollback result as they become available. Keep private artifact and chat links, user data, credentials and production filesystem details out of this public repository.
