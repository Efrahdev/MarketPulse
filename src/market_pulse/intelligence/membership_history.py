"""Immutable, timestamped observations of the configured reference universe.

An observation describes the complete tracked universe and its available
classification at the time it was recorded. Historical observations are
never overwritten. No observation implies unknown membership, not exclusion.

The observed timestamp is the effective timestamp for this local
configuration policy. It is not an independently verified NSE publication
timestamp. External backdated reference data needs a separate effective date.
"""
from __future__ import annotations

import hashlib
import json

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Literal

from .reference import Classification


DDL = """
CREATE SCHEMA IF NOT EXISTS intel;

CREATE TABLE IF NOT EXISTS intel.reference_observation (
    observed_at TIMESTAMPTZ PRIMARY KEY,
    content_sha256 VARCHAR NOT NULL,
    payload_json VARCHAR NOT NULL
);
"""

Provenance = Literal["verified", "assumed", "unknown"]


def utc(value: datetime) -> datetime:
    """Reject ambiguous naive timestamps."""
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Reference timestamps must be timezone-aware")
    return value.astimezone(timezone.utc)


def digest(payload: str) -> str:
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def encode(symbols, classifications) -> str:
    """Canonical representation, preserving configured symbol order."""
    symbols = tuple(symbols)

    if any(
        not isinstance(s, str)
        or not s
        or s != s.strip()
        or s != s.upper()
        for s in symbols
    ):
        raise ValueError("Invalid configured symbol")

    if len(set(symbols)) != len(symbols):
        raise ValueError("Duplicate configured symbols")

    if not set(classifications).issubset(symbols):
        raise ValueError("Classification outside configured universe")

    for symbol, cls in classifications.items():
        if not isinstance(cls, Classification) or cls.symbol != symbol:
            raise ValueError("Classification identity mismatch")

    data = {
        "schema_version": 1,
        "symbols": list(symbols),
        "classifications": {
            s: asdict(c) for s, c in classifications.items()
        },
    }

    return json.dumps(
        data, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False, allow_nan=False
    )


@dataclass(frozen=True, slots=True)
class Observation:
    observed_at: datetime
    content_sha256: str
    payload_json: str

    def __post_init__(self):
        object.__setattr__(self, "observed_at", utc(self.observed_at))

        if digest(self.payload_json) != self.content_sha256:
            raise ValueError("Reference observation checksum mismatch")

        symbols, classifications = self.decode()

        if encode(symbols, classifications) != self.payload_json:
            raise ValueError("Non-canonical reference observation")

    def decode(self):
        data = json.loads(self.payload_json)

        if data.get("schema_version") != 1:
            raise ValueError("Unsupported reference observation schema")

        return (
            tuple(data["symbols"]),
            {
                s: Classification(**c)
                for s, c in data["classifications"].items()
            }
        )


def capture(observed_at, symbols, classifications) -> Observation:
    """Create an immutable observation without performing database writes."""
    payload = encode(symbols, classifications)

    return Observation(
        utc(observed_at), digest(payload), payload
    )


@dataclass(frozen=True, slots=True)
class ReferenceView:
    provenance: Provenance
    observation: Observation | None

    def membership(self, symbol: str) -> bool | None:
        """True: included; False: excluded; None: unknown."""
        if self.observation is None:
            return None

        symbols, _ = self.observation.decode()
        return symbol in symbols

    def classification(self, symbol: str) -> Classification | None:
        if self.observation is None:
            return None

        _, mapping = self.observation.decode()
        return mapping.get(symbol)


def resolve(observations, decision_time, *, assumed=None) -> ReferenceView:
    """Resolve information available at the decision timestamp.

    Assumptions are opt-in and never presented as verified evidence.
    """
    decision_time = utc(decision_time)

    available = (
        o for o in observations
        if o.observed_at <= decision_time
    )

    latest = max(
        available,
        key=lambda o: o.observed_at,
        default=None
    )

    if latest is not None:
        return ReferenceView("verified", latest)

    if assumed is not None:
        return ReferenceView("assumed", assumed)

    return ReferenceView("unknown", None)


def ensure(conn):
    """Additive schema installation. Existing tables remain untouched."""
    conn.execute(DDL)


def load(conn) -> tuple[Observation, ...]:
    """Read reference history and verify every observation's integrity."""
    rows = conn.execute("""
        SELECT observed_at, content_sha256, payload_json
        FROM intel.reference_observation
        ORDER BY observed_at
    """).fetchall()

    return tuple(Observation(*row) for row in rows)


def record(conn, observation: Observation) -> bool:
    """Append a changed observation under the existing single DB owner.

    Identical successive configurations need not be stored twice.
    Conflicting or out-of-order observations are rejected.
    """
    row = conn.execute("""
        SELECT observed_at, content_sha256, payload_json
        FROM intel.reference_observation
        ORDER BY observed_at DESC
        LIMIT 1
    """).fetchone()

    if row is not None:
        latest = Observation(*row)

        if observation.observed_at < latest.observed_at:
            raise ValueError("Out-of-order reference observation")

        if observation.payload_json == latest.payload_json:
            return False

        if observation.observed_at == latest.observed_at:
            raise ValueError("Conflicting reference observation timestamp")

    conn.execute("""
        INSERT INTO intel.reference_observation
        VALUES (?, ?, ?)
    """, [
        observation.observed_at,
        observation.content_sha256,
        observation.payload_json
    ])

    return True


def runtime_observation(clock):
    """Observe the effective runtime reference configuration.

    Timestamp after reading the configuration. Never backdate
    an observation to a historical trading session.
    """
    from . import reference

    symbols = tuple(reference.configured_universe())
    classifications = dict(reference.taxonomy())

    return capture(clock(), symbols, classifications)
