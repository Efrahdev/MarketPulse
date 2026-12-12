"""Reproducibility: canonical JSON, SHA-256, model versions and the 23:59 IST freeze.

The same inputs and settings must give byte-identical frozen outputs, so everything that is hashed goes
through one canonical serialisation: keys sorted, no whitespace, UTF-8, floats in Python's shortest exact
round-trip form, and no NaN or infinity (an unknown is written as a Measure, never as NaN).
"""
from dataclasses import fields, is_dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import hashlib
import json
import math

import numpy as np

from .measure import Measure

# India has kept UTC+05:30 without daylight saving since 1945, so a fixed offset is exact and needs no tz files.
IST = timezone(timedelta(hours=5, minutes=30), "IST")
FREEZE_AT = time(23, 59)


def _plain(obj):
    """Convert `obj` into JSON-ready Python values, refusing anything ambiguous."""
    if obj is None or isinstance(obj, (bool, str)):
        return obj
    if isinstance(obj, np.bool_):
        return bool(obj)
    if isinstance(obj, Measure):
        return {"value": obj.value, "unknown": obj.reason}
    if isinstance(obj, (int, np.integer)):
        return int(obj)
    if isinstance(obj, (float, np.floating)):
        value = float(obj)
        if not math.isfinite(value):
            raise ValueError("NaN or infinity cannot be hashed: store unknowns as Measure.unknown(reason)")
        return value
    if isinstance(obj, Decimal):
        raise TypeError("Decimal is ambiguous here: convert it to float or str on purpose before hashing")
    if isinstance(obj, datetime):
        if obj.tzinfo is None:
            raise ValueError("a datetime without a time zone cannot be hashed")
        return obj.astimezone(IST).isoformat()
    if isinstance(obj, date):
        return obj.isoformat()
    if isinstance(obj, dict):
        keys = list(obj)
        if not all(isinstance(k, str) for k in keys):
            raise TypeError("object keys must be strings")
        return {k: _plain(obj[k]) for k in keys}
    if isinstance(obj, (list, tuple)):
        return [_plain(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return [_plain(v) for v in obj.tolist()]
    if is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: _plain(getattr(obj, f.name)) for f in fields(obj)}
    raise TypeError(f"cannot hash a {type(obj).__name__}")


def canonical_json(obj):
    """The one serialisation used for every hash (str)."""
    return json.dumps(_plain(obj), sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def sha256_hex(obj):
    """SHA-256 of the canonical JSON of `obj`, as 64 lower-case hex digits."""
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


def model_version(name, settings):
    """`name+<first 12 hex of the settings hash>`: two runs with different settings never share a version.

    Same convention as intelligence/settings.py, but over the canonical serialisation, so a float written as
    0.1 or 0.10000000000000001 in a settings file is the same setting.
    """
    if not isinstance(name, str) or not name or "+" in name:
        raise ValueError("a model name is a non-empty string without '+'")
    return f"{name}+{sha256_hex(settings)[:12]}"


def freeze_deadline(session_date):
    """The moment after which outputs for `session_date` may no longer be frozen: 23:59:00 IST that day."""
    if isinstance(session_date, datetime) or not isinstance(session_date, date):
        raise TypeError("session_date must be a date")
    return datetime.combine(session_date, FREEZE_AT, tzinfo=IST)


def deadline(session_date) -> datetime:
    """The freeze deadline of a session: 23:59 IST on its day. Also the moment by which an input must have arrived
    to count as point-in-time evidence for that evening (review 3, point 6)."""
    return datetime.combine(session_date, FREEZE_AT, IST)


def may_freeze(session_date, at):
    """True when a freeze at `at` (time-zone aware) is on time for `session_date`: on that day, before 23:59 IST.

    A freeze stamped before the session's own date is refused too: the session's data cannot exist yet.
    """
    if not isinstance(at, datetime) or at.tzinfo is None:
        raise ValueError("the freeze time must be a time-zone aware datetime")
    local = at.astimezone(IST)
    return local.date() == session_date and local < freeze_deadline(session_date)
