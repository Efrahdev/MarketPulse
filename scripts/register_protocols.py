"""Write every pinned research protocol (config/protocols/) into the evidence ledger (plan step B5).

    python -B scripts/register_protocols.py

Run once on the laptop; running it again changes nothing. A protocol whose file no longer matches its pinned
fingerprint is refused: a changed idea needs a new file and a new name.
"""
from __future__ import annotations

from datetime import datetime
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from market_pulse.backtest import evidence, protocols  # noqa: E402


def main() -> int:
    ledger = evidence.Ledger()
    for key, fp in protocols.register(ledger, datetime.now()).items():
        print(f"{key}: registered in {ledger.path} (ledger fingerprint {fp}, file sha256 {protocols.PINNED[key]})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
