"""Pre-registered research protocols (plan step B5): written down before any outcome is seen, then frozen.

A protocol is a JSON file in config/protocols/. Its fingerprint is the sha256 of its content (keys starting with
"_" are notes and left out), pinned below: an edit fails tests/test_protocols.py, so a changed idea is a new file
with a new name, never a quiet revision. `register` writes each pinned protocol into the evidence ledger
(backtest/evidence.py) as a hypothesis whose definition carries the fingerprint, so the ledger refuses a changed
definition under the same name. Evidence counts only from the protocol's own first observation (after its
development window and after the first release that passes plan step A2).
"""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
from pathlib import Path

from .evidence import Hypothesis, Ledger

ROOT = Path(__file__).resolve().parents[3]
FOLDER = ROOT / "config" / "protocols"
PINNED = {"h40_v1": "925dfa8353f6d92c1590a506791f6b021224029d340b6f1e8be42393c97aabfb"}


def load(key: str) -> dict:
    return json.loads((FOLDER / f"{key}.json").read_text(encoding="utf-8"))


def fingerprint(key: str) -> str:
    body = {k: v for k, v in load(key).items() if not k.startswith("_")}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
                          .encode("utf-8")).hexdigest()


def check(key: str) -> str:
    """The fingerprint, if the file is exactly the pinned protocol; otherwise ValueError."""
    fp = fingerprint(key)
    if PINNED.get(key) != fp:
        raise ValueError(f"{key} differs from its pinned fingerprint: a changed protocol needs a new name")
    return fp


def hypothesis(key: str) -> Hypothesis:
    p, fp = load(key), check(key)
    return Hypothesis(p["name"], "rank", (5,), 1, rationale=p["question"], data=f"config/protocols/{key}.json sha256={fp}")


def register(ledger: Ledger, now: datetime, keys=None) -> dict:
    """{key: ledger fingerprint} after writing each pinned protocol into the ledger (idempotent)."""
    return {key: ledger.register(hypothesis(key), now) for key in (keys or PINNED)}
