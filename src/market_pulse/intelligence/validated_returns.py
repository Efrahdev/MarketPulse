"""Research-only validated exchange-to-analysis return adapter.

No production mutation, persistence, inferred adjustments or
implicit historical membership reconstruction.
"""
from dataclasses import dataclass
from types import MappingProxyType, SimpleNamespace
import hashlib
import json

import numpy as np

from . import returns as R
from . import return_continuity as C
from . import quality
from .corporate_actions import Registry

MODEL_VERSION = "validated-returns-0.1"
ACTION_MODEL_VERSION = "validated-returns-0.2-research"


def _freeze(value):
    result = np.array(value, copy=True)
    result.setflags(write=False)
    return result


def _ordered_unique(values):
    return all(a < b for a, b in zip(values, values[1:]))


def _mask(value, shape, label):
    value = np.asarray(value)
    if value.shape != shape or value.dtype.kind != "b":
        raise ValueError("Invalid " + label)
    return value


@dataclass(frozen=True, slots=True)
class ValidatedReturns:
    exchange_sessions: tuple
    sessions: tuple
    symbols: tuple
    endpoints: np.ndarray

    official_exchange: np.ndarray
    accepted_exchange: np.ndarray
    exchange_reason: np.ndarray

    official_session: np.ndarray
    accepted_session: np.ndarray
    analytical: np.ndarray
    analytical_reason: np.ndarray

    index_analytical: object
    source_context: str
    fingerprint: str
    model_version: str = MODEL_VERSION
    anchor_session: np.ndarray | None = None


def prepare(
    exchange_sessions,
    sessions,
    symbols,
    close,
    previous,
    *,
    quality_ok,
    anchor_ok,
    confirmed_factor=None,
    index_close=None,
    source_context="caller_supplied_unverified",
    action_aware=False,
    blocked_reason=None,
    verified_extreme=None
):
    """Validate and fold explicitly aligned exchange observations.

    The caller owns calendar completeness and source provenance.
    Confirmed factors must be independently sourced and available
    at the relevant historical decision time for point-in-time use.
    Action-aware research explicitly does not certify that availability.

    anchor_ok evaluates reliability of the actual closing price,
    independently of whether its own preceding return is usable.
    """
    exchange_sessions = tuple(exchange_sessions)
    sessions = tuple(sessions)
    symbols = tuple(symbols)

    if not exchange_sessions or not sessions:
        raise ValueError("Non-empty session axes required")

    if not _ordered_unique(exchange_sessions):
        raise ValueError("Exchange sessions must strictly increase")

    if not _ordered_unique(sessions):
        raise ValueError("Analytical sessions must strictly increase")

    if len(set(symbols)) != len(symbols) or not symbols:
        raise ValueError("Invalid symbol axis")

    position = {
        day: i for i, day in enumerate(exchange_sessions)
    }

    if any(day not in position for day in sessions):
        raise ValueError("Analytical session absent from exchange axis")

    endpoints = np.array(
        [position[day] for day in sessions], dtype=int
    )

    if endpoints[0] != 0 or endpoints[-1] != len(exchange_sessions) - 1:
        raise ValueError("Exchange axis must span analytical endpoints")

    shape = (len(exchange_sessions), len(symbols))

    close = np.asarray(close, dtype=float)
    previous = np.asarray(previous, dtype=float)

    if close.shape != shape or previous.shape != shape:
        raise ValueError("Exchange price axes differ")

    q = _mask(quality_ok, shape, "quality mask")
    anchor = _mask(anchor_ok, shape, "anchor mask")

    factor = (
        np.full(shape, np.nan)
        if confirmed_factor is None
        else np.asarray(confirmed_factor, dtype=float)
    )

    if factor.shape != shape:
        raise ValueError("Adjustment factor axis mismatch")

    if type(action_aware) is not bool:
        raise ValueError("Action-aware mode must be explicit")
    blocked = (np.full(shape, "", dtype="U40") if blocked_reason is None
               else np.asarray(blocked_reason))
    if (blocked.shape != shape or blocked.dtype.kind not in "US" or
        not np.isin(blocked, ("", "unresolved_corporate_action", "extreme_evidence_mismatch")).all()):
        raise ValueError("Invalid event quarantine mask")
    verified = (np.zeros(shape, dtype=bool) if verified_extreme is None else
                _mask(verified_extreme, shape, "verified extreme mask"))
    if not action_aware and (np.any(blocked != "") or verified.any()):
        raise ValueError("Event evidence requires action-aware mode")
    if np.any(verified & ((blocked != "") | ~np.isnan(factor))):
        raise ValueError("Conflicting event evidence")

    anchor = anchor & np.isfinite(close) & (close > 0)

    validated = C.reconcile(
        close, previous,
        confirmed_factor=factor,
        quality_ok=q & anchor,
        allow_unadjusted_reference=action_aware
    )

    accepted = validated.accepted.copy()
    reason = validated.reason.copy()

    if action_aware:
        quarantine = blocked != ""
        quarantine[0] = False  # no return without a prior anchor
        accepted[quarantine] = np.nan
        reason[quarantine] = blocked[quarantine]

    prior_anchor = np.zeros(shape, dtype=bool)
    prior_anchor[1:] = anchor[:-1]

    rejected = np.isfinite(accepted) & ~prior_anchor

    accepted[rejected] = np.nan
    reason[rejected] = "prior_anchor_rejected"
    if action_aware:
        reason[verified & np.isfinite(accepted)] = "corroborated_market_extreme"

    analytical = R.fold_intervals(accepted, endpoints)

    analytical_reason = np.full(
        analytical.shape, "exchange_return_rejected", dtype="U40"
    )

    analytical_reason[0] = "no_prior_anchor"

    for i in range(1, len(endpoints)):
        start, stop = endpoints[i-1] + 1, endpoints[i] + 1

        complete = np.isfinite(
            accepted[start:stop]
        ).all(axis=0)

        analytical_reason[i, complete] = "unrepresentable_interval"
        analytical_reason[i, np.isfinite(analytical[i])] = "accepted"

    index_results = {}
    index_inputs = {}

    for name, values in sorted((index_close or {}).items()):
        values = np.asarray(values, dtype=float)

        if values.shape != (len(exchange_sessions),):
            raise ValueError("Index time axis mismatch")

        index_inputs[name] = values
        index_results[name] = _freeze(
            R.fold_intervals(
                R.adjacent_returns(values), endpoints
            )
        )

    # Fingerprint the inputs, not only the derived output.
    h = hashlib.sha256()

    def put(value):
        data = value if isinstance(value, bytes) else (
            json.dumps(value, sort_keys=True, separators=(",", ":"),
                       default=str).encode("utf-8")
        )
        h.update(len(data).to_bytes(8, "big"))
        h.update(data)

    version = ACTION_MODEL_VERSION if action_aware else MODEL_VERSION
    put(version)
    put(source_context)
    put(exchange_sessions)
    put(sessions)
    put(symbols)

    def put_array(name, values):
        values = np.asarray(values)
        if values.dtype.kind == "b":
            values = values.astype("uint8")
        else:
            values = np.array(values, dtype="<f8", copy=True)
            values[np.isnan(values)] = np.nan

        put(name)
        put(values.shape)
        put(values.dtype.str)
        put(np.ascontiguousarray(values).tobytes())

    for name, values in (
        ("close", close), ("previous", previous),
        ("quality", q), ("anchor", anchor),
        ("confirmed_factor", factor)
    ):
        put_array(name, values)

    if action_aware:
        put("blocked_reason")
        put(blocked.tolist())
        put_array("verified_extreme", verified)

    for name, values in index_inputs.items():
        put_array("index:" + name, values)

    return ValidatedReturns(
        exchange_sessions, sessions, symbols, _freeze(endpoints),
        _freeze(validated.official),
        _freeze(accepted),
        _freeze(reason),
        _freeze(validated.official[endpoints]),
        _freeze(accepted[endpoints]),
        _freeze(analytical),
        _freeze(analytical_reason),
        MappingProxyType(index_results),
        source_context,
        h.hexdigest(),
        model_version=version,
        anchor_session=_freeze(anchor[endpoints]) if action_aware else None
    )


def load_research(conn, panel, *, allow_unverified_history=False,
                  corporate_actions: Registry | None = None):
    """Read completed EOD observations without claiming historical vintage.

    This is retrospective research over the supplied database.
    Existing publication rules are applied, but actual historical
    ingestion timestamps and later corrections are not verified.

    No inferred corporate-action factors are trusted. An explicitly supplied
    retrospective register enables the new action-aware research mode.
    Omission preserves the original 0.1 model and its fingerprint.
    """
    if not allow_unverified_history:
        raise ValueError("Explicit retrospective research approval required")

    if corporate_actions is not None and not isinstance(corporate_actions, Registry):
        raise TypeError("Explicit corporate-actions Registry required")
    from . import availability

    if panel.provisional or not panel.sessions or panel.as_of_time is None:
        raise ValueError("Completed daily panel required")

    sessions = tuple(panel.sessions)
    symbols = tuple(panel.symbols)

    calendar = conn.execute("""
        SELECT trade_date, session_type, use_in_analysis
        FROM ref.trading_day
        WHERE trade_date BETWEEN ? AND ?
        ORDER BY trade_date
    """, [sessions[0], sessions[-1]]).fetchall()

    exchange = tuple(row[0] for row in calendar)

    if tuple(row[0] for row in calendar if row[2]) != sessions:
        raise ValueError("Analysis calendar mismatch")

    usable = tuple(
        availability.usable_eod_sessions(exchange, panel.as_of_time)
    )

    if usable != exchange:
        raise ValueError("Exchange reports not all usable at decision time")

    row = {day: i for i, day in enumerate(exchange)}
    col = {symbol: j for j, symbol in enumerate(symbols)}

    shape = (len(exchange), len(symbols))

    fields = ("open", "high", "low", "close", "prev_close", "volume")

    data = {
        name: np.full(shape, np.nan) for name in fields
    }

    seen = set()

    records = conn.execute("""
        SELECT trade_date, symbol, open, high, low, close,
               prev_close, volume
        FROM clean.stock_eod_1d
        WHERE trade_date BETWEEN ? AND ?
          AND symbol IN (SELECT unnest(?::VARCHAR[]))
    """, [sessions[0], sessions[-1], list(symbols)]).fetchall()

    for day, symbol, *values in records:

        if day not in row:
            raise ValueError("Stock report outside exchange calendar")

        key = (day, symbol)

        if key in seen:
            raise ValueError("Duplicate or ambiguous stock EOD record: " + str(key))

        seen.add(key)

        for name, value in zip(fields, values):
            if value is not None:
                data[name][row[day], col[symbol]] = value

    endpoint = np.array([row[day] for day in sessions])

    for name in ("close", "prev_close"):
        if not np.array_equal(
            data[name][endpoint], getattr(panel, name),
            equal_nan=True
        ):
            raise ValueError("Loaded panel price mismatch: " + name)

    official = R.simple_returns(
        data["close"], data["prev_close"]
    )

    empty = np.full(shape, np.nan)

    quality_panel = SimpleNamespace(
        T=shape[0], N=shape[1],
        sessions=exchange, symbols=symbols,
        provisional=False,
        ret=official,
        fno=np.zeros(shape, dtype=bool),
        fut_oi=empty,
        delivery_qty=empty,
        **data
    )

    # Reuse existing price-quality policy. Do not allow
    # unverified adjustment records to override extreme moves.
    q, _, _ = quality.panel_checks(
        quality_panel, adjustments=()
    )

    # Conservative research policy: require a complete, positive
    # OHLC observation for an actual close to be a trusted anchor.
    o, h, l, c = (
        data[name] for name in ("open", "high", "low", "close")
    )

    anchor = (
        q & np.isfinite(o) & np.isfinite(h)
        & np.isfinite(l) & np.isfinite(c)
        & (o > 0) & (h > 0) & (l > 0) & (c > 0)
        & (l <= np.minimum(o, c) + 1e-9)
        & (np.maximum(o, c) <= h + 1e-9)
    )

    v = data["volume"]
    q = q & (np.isnan(v) | (np.isfinite(v) & (v >= 0)))

    factor = blocked = verified = None
    if corporate_actions is not None:
        factor, verified, blocked = corporate_actions.project(
            exchange, symbols, c, data["prev_close"]
        )
        # Evaluate the comparable return before applying the outlier gate.
        # The register's verified extreme is bound to exact raw prices.
        candidate = C.reconcile(
            c, data["prev_close"], confirmed_factor=factor,
            allow_unadjusted_reference=True
        ).accepted
        anchor = quality.price_anchor_mask(o, h, l, c, v)
        # A direct conflict with corroborated price evidence also disqualifies
        # the current anchor until investigated.
        anchor &= blocked != "extreme_evidence_mismatch"
        q = (anchor & np.isfinite(candidate)
             & ((np.abs(candidate) <= quality.EXTREME_RETURN) | verified))

    indexes = {
        name: np.full(len(exchange), np.nan)
        for name in panel.index_close
    }

    if indexes:
        from .reference import has_table

        if has_table(conn, "clean", "index_eod_1d"):
            index_seen = set()

            for day, name, value in conn.execute("""
                SELECT trade_date, index_name, close
                FROM clean.index_eod_1d
                WHERE trade_date BETWEEN ? AND ?
                  AND index_name IN (SELECT unnest(?::VARCHAR[]))
            """, [sessions[0], sessions[-1], list(indexes)]).fetchall():

                key = (day, name)

                if key in index_seen:
                    raise ValueError("Duplicate index EOD record")

                if day not in row:
                    raise ValueError("Index report outside exchange calendar")

                index_seen.add(key)

                if value is not None:
                    indexes[name][row[day]] = value

        for name, values in indexes.items():
            if not np.array_equal(
                values[endpoint], panel.index_close[name],
                equal_nan=True
            ):
                raise ValueError("Loaded index panel mismatch: " + name)

    return prepare(
        exchange, sessions, symbols,
        data["close"], data["prev_close"],
        quality_ok=q,
        anchor_ok=anchor if corporate_actions is not None else anchor & q,
        confirmed_factor=factor,
        action_aware=corporate_actions is not None,
        blocked_reason=blocked,
        verified_extreme=verified,
        index_close=indexes,
        source_context=(
            "retrospective_unverified_vintage;"
            + ("no_confirmed_adjustment_factors;conservative_prior_quality;"
               if corporate_actions is None else
               "partial_corporate_action_coverage;structural_price_anchor;"
               "raw_nominal_price_assumption;registry_sha256=" + corporate_actions.fingerprint + ";")
            + "cutoff=" + panel.as_of_time.isoformat()
        )
    )
