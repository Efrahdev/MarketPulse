"""Atomic return mathematics for finite, strictly positive prices.

All outputs are decimal returns, not percentage points.
Missing or unrepresentable returns remain NaN.
"""
import numpy as np


def valid_returns(value):
    """Return domain of the positive-price analytical model."""
    value = np.asarray(value,dtype=float)
    return np.isfinite(value) & (value > -1.0)


def simple_returns(current, previous):
    """Proportional price change, with NumPy broadcasting."""
    current,previous = np.broadcast_arrays(
        np.asarray(current,dtype=float),
        np.asarray(previous,dtype=float)
    )

    valid = (
        np.isfinite(current)
        & np.isfinite(previous)
        & (current > 0)
        & (previous > 0)
    )

    with np.errstate(
        divide="ignore",invalid="ignore",
        over="ignore",under="ignore"
    ):
        result = current / previous - 1.0

    return np.where(
        valid & valid_returns(result),
        result,np.nan
    )


def log_returns(value):
    """Convert valid simple returns into logarithmic growth."""
    value = np.asarray(value,dtype=float)

    with np.errstate(divide="ignore",invalid="ignore"):
        result = np.log1p(value)

    return np.where(
        valid_returns(value) & np.isfinite(result),
        result,np.nan
    )


def simple_from_log(value):
    """Convert logarithmic growth into a simple return."""
    value = np.asarray(value,dtype=float)

    with np.errstate(
        over="ignore",invalid="ignore",under="ignore"
    ):
        result = np.expm1(value)

    return np.where(
        np.isfinite(value) & valid_returns(result),
        result,np.nan
    )


def relative_log_returns(stock,benchmark):
    """Logarithm of the stock-to-benchmark growth ratio.

    Inputs are simple returns; broadcastable shapes are supported.
    """
    result = log_returns(stock) - log_returns(benchmark)

    return np.where(
        np.isfinite(result),result,np.nan
    )


def adjacent_returns(prices):
    """Consecutive price returns along time axis zero.

    The first observation has no preceding price.
    Never bridge missing or invalid observations.
    """
    prices = np.asarray(prices,dtype=float)

    if prices.ndim == 0:
        raise ValueError("Expected a time axis")

    result = np.full(prices.shape,np.nan)

    result[1:] = simple_returns(
        prices[1:],prices[:-1]
    )

    return result


def compound_returns(value):
    """Strict compounded return along time axis zero.

    Empty intervals and intervals containing invalid
    returns have unknown performance.
    """
    value = np.asarray(value,dtype=float)

    if value.ndim == 0:
        raise ValueError("Expected a time axis")

    if value.shape[0] == 0:
        return np.full(value.shape[1:],np.nan)

    logs = log_returns(value)

    with np.errstate(over="ignore",invalid="ignore"):
        total = np.sum(logs,axis=0)

    return simple_from_log(total)


def rolling_log_sum(value,window):
    """Sum exactly window consecutive finite log values.

    The window ends at the current observation.
    Missing observations invalidate only affected windows.
    """
    value = np.asarray(value,dtype=float)

    if value.ndim == 0:
        raise ValueError("Expected a time axis")

    if (
        isinstance(window,(bool,np.bool_))
        or not isinstance(window,(int,np.integer))
        or window < 1
    ):
        raise ValueError("Window must be a positive integer")

    out = np.full(value.shape,np.nan)

    if value.shape[0] < window:
        return out

    windows = np.lib.stride_tricks.sliding_window_view(
        value,window,axis=0
    )

    valid = np.isfinite(windows).all(axis=-1)

    with np.errstate(over="ignore",invalid="ignore"):
        totals = np.sum(windows,axis=-1)

    out[window-1:] = np.where(
        valid & np.isfinite(totals),
        totals,np.nan
    )

    return out


def rolling_compound(value,window):
    """Strict rolling compound return over window intervals."""
    return simple_from_log(
        rolling_log_sum(log_returns(value),window)
    )


def fold_intervals(value,endpoints):
    """Combine exchange returns into analytical intervals.

    Each interval includes exchange rows strictly after its
    previous endpoint, through its current endpoint.

    The first endpoint has no preceding analytical anchor;
    its interval return is unknown.

    The exchange axis must include every expected trading
    session, including explicit NaNs for missing observations.
    """
    value = np.asarray(value,dtype=float)

    if value.ndim == 0:
        raise ValueError("Expected a time axis")

    endpoints = np.asarray(endpoints)

    if endpoints.ndim != 1:
        raise ValueError("Expected one-dimensional endpoints")

    out = np.full(
        (len(endpoints),)+value.shape[1:],
        np.nan
    )

    if not len(endpoints):
        return out

    if endpoints.dtype.kind not in "iu":
        raise ValueError("Endpoints must be integers")

    if (
        np.any(endpoints < 0)
        or np.any(endpoints >= len(value))
    ):
        raise ValueError("Endpoint outside exchange axis")

    if np.any(endpoints[1:] <= endpoints[:-1]):
        raise ValueError("Endpoints must increase strictly")

    for i in range(1,len(endpoints)):

        start = int(endpoints[i-1])+1
        stop = int(endpoints[i])+1

        out[i] = compound_returns(value[start:stop])

    return out


def _aligned_relative_inputs(stock, benchmark):
    """Time is always axis zero; never broadcast across time."""
    stock = np.asarray(stock, dtype=float)
    benchmark = np.asarray(benchmark, dtype=float)

    if stock.ndim not in (1, 2):
        raise ValueError("Expected stock time series or matrix")

    if benchmark.ndim not in (1, 2):
        raise ValueError("Expected benchmark time series or matrix")

    if len(stock) != len(benchmark):
        raise ValueError("Relative-return time axes differ")

    if stock.ndim == 1:
        if benchmark.ndim != 1:
            raise ValueError("Ambiguous benchmark axis")
    else:
        if benchmark.ndim == 1:
            benchmark = benchmark[:, None]

        if benchmark.shape[1] not in (1, stock.shape[1]):
            raise ValueError("Relative-return symbol axes differ")

    return np.broadcast_arrays(stock, benchmark)


def rolling_relative_log(stock, benchmark, window):
    """Compounded relative growth in logarithmic units."""
    stock, benchmark = _aligned_relative_inputs(stock, benchmark)
    return rolling_log_sum(
        relative_log_returns(stock, benchmark), window
    )


def rolling_relative_return(stock, benchmark, window):
    """Geometric relative wealth growth."""
    return simple_from_log(
        rolling_relative_log(stock, benchmark, window)
    )


def rolling_return_spread(stock, benchmark, window):
    """Compounded return difference; multiply by 100 for pp."""
    stock, benchmark = _aligned_relative_inputs(stock, benchmark)
    a = rolling_compound(stock, window)
    b = rolling_compound(benchmark, window)

    with np.errstate(over="ignore", invalid="ignore"):
        spread = a - b

    return np.where(
        np.isfinite(a) & np.isfinite(b) & np.isfinite(spread),
        spread, np.nan
    )
