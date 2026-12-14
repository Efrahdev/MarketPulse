"""Evidence ledger demo on synthetic data (tracker 26). No real data: backtests wait for the data vendor.

    python scripts/evidence_ledger.py            # three planted ideas and one noise idea, ledger in a temp folder

It shows what the ledger reports for an idea with a real edge, the same idea read backwards, and pure noise,
and how the grade turns into "no evidence" as the number of trials grows.
"""
from __future__ import annotations

import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.backtest import evidence as ev, synthetic  # noqa: E402


def main() -> int:
    now = datetime.now()
    with tempfile.TemporaryDirectory() as d:
        ledger = ev.Ledger(Path(d) / "evidence_ledger.duckdb")
        cases = [
            (ev.Hypothesis("planted score", "rank", (1, 5)), synthetic.panel(edge=0.1, seed=1), "score"),
            (ev.Hypothesis("planted score read short", "rank", (1, 5), side=-1), synthetic.panel(edge=0.1, seed=1), "score"),
            (ev.Hypothesis("planted top-2% flag", "event", (1, 5)), synthetic.panel(edge=0.1, seed=1), "events"),
            (ev.Hypothesis("noise score", "rank", (1, 5)), synthetic.panel(edge=0.0, seed=9), "score"),
        ]
        print(f"{'hypothesis':28} {'h':>2} {'cases':>6} {'indep':>5} {'estimate':>9} {'90% interval':>20} "
              f"{'p':>8} {'trials':>6}  grade")
        for hyp, p, kind in cases:
            ledger.register(hyp, now)
            extra = {"score": p.score} if kind == "score" else {"events": p.score > 1.8}
            for r in ev.test(hyp, close=p.close, open_=p.open, members=p.members, **extra):
                body = ledger.record(hyp, r, data_source="synthetic", now=now)
                lo, hi = r["interval"]
                print(f"{hyp.name:28} {r['horizon']:>2} {r['cases']:>6} {r['independent']:>5} {r['estimate']:>9.4f} "
                      f"{f'[{lo:.4f}, {hi:.4f}]':>20} {r['p_value']:>8.2g} {body['trials']:>6}  {body['grade']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
