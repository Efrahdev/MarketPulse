"""Explicit, evidence-backed retrospective event register (Model 03H).

No inference from prices, implicit DB imports, or claim of historical vintage.
An event is either a rational share-count adjustment, a complex interval to
quarantine, or a corroborated extreme bound to the precise price observation.
"""
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import math
import re

import numpy as np

VERSION = "corporate-actions-research-1.0"
# The one register of corporate actions: Atlas (atlas_inputs) and the end-of-day strategy (nse/adjust.py) both read it.
REGISTER = Path(__file__).resolve().parents[3] / "config" / "quant_corporate_actions_2026_research.json"


@dataclass(frozen=True, slots=True)
class Event:
    symbol: str
    ex_date: date
    kind: str
    evidence: tuple[str, ...]
    numerator: int | None = None
    denominator: int | None = None
    prior_close: float | None = None
    close: float | None = None

    def __post_init__(self):
        if not isinstance(self.symbol, str) or not re.fullmatch(r"[A-Z0-9&._-]+", self.symbol):
            raise ValueError("Invalid event symbol")
        if type(self.ex_date) is not date:
            raise ValueError("Invalid ex-date")
        if not isinstance(self.evidence, tuple) or not self.evidence or any(
            not isinstance(x, str) or not x.startswith("https://") for x in self.evidence
        ):
            raise ValueError("Evidence URLs required")
        if self.kind == "share_count":
            if any(type(v) is not int or v <= 0 for v in (self.numerator, self.denominator)):
                raise ValueError("Positive integer price-factor ratio required")
            if self.numerator == self.denominator or self.prior_close is not None or self.close is not None:
                raise ValueError("Invalid share-count event fields")
            try:
                factor = float(Fraction(self.numerator, self.denominator))
            except OverflowError as e:
                raise ValueError("Unrepresentable factor") from e
            if not math.isfinite(factor) or factor <= 0 or factor == 1:
                raise ValueError("Unrepresentable or trivial factor")
        elif self.kind == "complex":
            if any(x is not None for x in (self.numerator, self.denominator, self.prior_close, self.close)):
                raise ValueError("Complex action cannot carry an adjustment factor")
        elif self.kind == "verified_extreme":
            if self.numerator is not None or self.denominator is not None:
                raise ValueError("Market move cannot carry an adjustment factor")
            if any(type(x) not in (int, float) or not math.isfinite(x) or x <= 0 for x in (self.prior_close, self.close)):
                raise ValueError("Positive corroborated prices required")
        else:
            raise ValueError("Unknown event kind")

    @property
    def factor(self):
        return float(Fraction(self.numerator, self.denominator)) if self.kind == "share_count" else math.nan


@dataclass(frozen=True, slots=True)
class Registry:
    events: tuple[Event, ...]
    coverage: str = "partial_unverified_vintage"

    def __post_init__(self):
        if self.coverage != "partial_unverified_vintage":
            raise ValueError("Only explicitly incomplete retrospective coverage is supported")
        if not isinstance(self.events, tuple) or any(not isinstance(x, Event) for x in self.events):
            raise ValueError("Immutable event tuple required")
        keys = [(e.ex_date, e.symbol) for e in self.events]
        if len(keys) != len(set(keys)):
            raise ValueError("Duplicate/ambiguous same-day action; reconcile evidence first")
        object.__setattr__(self, "events", tuple(sorted(self.events, key=lambda e: (e.ex_date, e.symbol))))

    @property
    def fingerprint(self):
        from dataclasses import asdict
        data = json.dumps({"version": VERSION, "coverage": self.coverage,
                           "events": [asdict(e) for e in self.events]},
                          sort_keys=True, separators=(",", ":"), default=str, allow_nan=False)
        return hashlib.sha256(data.encode()).hexdigest()

    @classmethod
    def load(cls, path):
        def unique(pairs):
            result = {}
            for k, v in pairs:
                if k in result:
                    raise ValueError("Duplicate register key: " + k)
                result[k] = v
            return result
        raw = json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=unique)
        if set(raw) != {"version", "coverage", "events"} or raw["version"] != VERSION:
            raise ValueError("Unknown register schema/version")
        events = []
        for value in raw["events"]:
            v = dict(value)
            v["ex_date"] = date.fromisoformat(v["ex_date"])
            if not isinstance(v["evidence"], list):
                raise ValueError("Evidence list required")
            v["evidence"] = tuple(v["evidence"])
            events.append(Event(**v))
        return cls(tuple(events), raw["coverage"])

    def project(self, sessions, symbols, close, previous):
        """Align events to the exchange axis; never shift an event to a nearby day."""
        days, names = tuple(sessions), tuple(symbols)
        row, col = {v:i for i,v in enumerate(days)}, {v:i for i,v in enumerate(names)}
        c, p = np.asarray(close, float), np.asarray(previous, float)
        shape = (len(days), len(names))
        if (not days or not names or len(row) != len(days) or len(col) != len(names)
            or any(a >= b for a,b in zip(days, days[1:]))
            or c.shape != shape or p.shape != shape):
            raise ValueError("Event projection axis mismatch")
        factor = np.full(shape, np.nan)
        verified = np.zeros(shape, bool)
        blocked = np.full(shape, "", dtype="U40")
        for e in self.events:
            if e.symbol not in col or not days[0] <= e.ex_date <= days[-1]:
                continue
            if e.ex_date not in row:
                raise ValueError(f"Event on missing exchange session: {e.symbol} {e.ex_date}")
            t, j = row[e.ex_date], col[e.symbol]
            if e.kind == "share_count":
                factor[t,j] = e.factor
            elif e.kind == "complex":
                blocked[t,j] = "unresolved_corporate_action"
            else:
                # Exact observation binding (small float representation tolerance only).
                if t and np.isclose(c[t-1,j], e.prior_close, rtol=0, atol=1e-8) and np.isclose(
                    p[t,j], e.prior_close, rtol=0, atol=1e-8
                ) and np.isclose(c[t,j], e.close, rtol=0, atol=1e-8):
                    verified[t,j] = True
                else:
                    blocked[t,j] = "extreme_evidence_mismatch"
        return factor, verified, blocked
