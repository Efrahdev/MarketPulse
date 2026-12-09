"""Exchange-session price continuity and validated returns.

Corporate-action factors must originate from independently
confirmed information available at the relevant decision time.

Never infer a corporate action solely from a price mismatch.
"""
from dataclasses import dataclass

import numpy as np

from .returns import simple_returns


@dataclass(frozen=True,slots=True)
class Continuity:
    official: np.ndarray
    accepted: np.ndarray
    reason: np.ndarray


def reconcile(
    close,
    official_previous,
    *,
    confirmed_factor=None,
    quality_ok=None,
    rtol=1e-10,
    atol=1e-12
):
    """Validate consecutive exchange-session return intervals.

    confirmed_factor is the multiplier converting the previous
    actual close into the current comparable reference price.

    NaN means no confirmed adjustment is available.

    The exchange axis must contain every expected session.
    The first row has no independently validated prior anchor.

    Official returns are preserved separately from accepted
    analytical returns.
    """
    close = np.asarray(close,dtype=float)
    reference = np.asarray(official_previous,dtype=float)

    if close.ndim == 0 or close.shape != reference.shape:
        raise ValueError("Price axis mismatch")

    if (
        not np.isfinite(rtol)
        or not np.isfinite(atol)
        or rtol < 0
        or atol < 0
    ):
        raise ValueError("Invalid continuity tolerance")

    shape = close.shape

    factor = (
        np.full(shape,np.nan)
        if confirmed_factor is None
        else np.asarray(confirmed_factor,dtype=float)
    )

    quality = (
        np.ones(shape,dtype=bool)
        if quality_ok is None
        else np.asarray(quality_ok)
    )

    if factor.shape != shape:
        raise ValueError("Adjustment factor axis mismatch")

    if quality.shape != shape or quality.dtype.kind != "b":
        raise ValueError("Quality mask mismatch")

    official = simple_returns(close,reference)

    prior = np.full(shape,np.nan)
    prior[1:] = close[:-1]

    supplied = ~np.isnan(factor)

    factor_valid = (
        np.isfinite(factor) & (factor > 0)
    )

    known_prices = (
        np.isfinite(official)
        & np.isfinite(prior)
        & (prior > 0)
    )

    with np.errstate(over="ignore",invalid="ignore"):
        expected = prior * np.where(
            supplied,factor,1.0
        )

    matched = (
        np.isfinite(expected)
        & (expected > 0)
        & np.isclose(
            reference,expected,
            rtol=rtol,atol=atol
        )
    )

    reason = np.full(
        shape,"missing_or_invalid_price",
        dtype="U40"
    )

    reason[
        known_prices & supplied & ~factor_valid
    ] = "invalid_confirmed_factor"

    reason[
        known_prices & ~supplied & ~matched
    ] = "unverified_reference_change"

    reason[
        known_prices & supplied & factor_valid & ~matched
    ] = "confirmed_factor_mismatch"

    usable = (
        known_prices
        & matched
        & (~supplied | factor_valid)
    )

    reason[usable & ~quality] = "quality_rejected"

    accepted = usable & quality

    reason[accepted] = "continuous"

    reason[
        accepted & supplied & (factor != 1.0)
    ] = "confirmed_adjustment"

    if len(close):
        reason[0] = "no_prior_anchor"
        accepted[0] = False

    return Continuity(
        official,
        np.where(accepted,official,np.nan),
        reason
    )
