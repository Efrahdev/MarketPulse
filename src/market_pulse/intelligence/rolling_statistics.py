"""Canonical causal rolling statistics for Quant research.

Time is axis zero. Missing and infinite observations are not
economic zeros. Every window has explicit observation-count,
warm-up, exclusion and degrees-of-freedom semantics.
"""
import warnings
import numpy as np

MODEL_VERSION = "rolling-statistics-1.0"

OPERATIONS = frozenset({
    "count", "sum", "mean", "std", "median",
    "median_abs", "mad", "min", "max"
})


def _integer(value, name, minimum):
    if (
        isinstance(value, (bool, np.bool_))
        or not isinstance(value, (int, np.integer))
        or value < minimum
    ):
        raise ValueError(f"{name} must be an integer >= {minimum}")

    return int(value)


def rolling(
    values,
    window,
    operation,
    *,
    min_count=None,
    exclude=0,
    full_window=True,
    ddof=0
):
    """Calculate a rolling statistic along time axis zero.

    For output row t, the last included row is t-exclude.

    Default: exactly `window` consecutive finite observations.
    A partial-observation statistic requires explicit min_count.

    full_window=False permits warm-up windows shorter than
    the requested horizon, still subject to min_count.

    Count reports finite observations, including a genuine
    count of zero, without a minimum-count gate.

    median_abs: median absolute magnitude around zero.
    mad: median absolute deviation around the sample median.

    std: standard deviation with explicit ddof.
    No scale floor or score calibration is applied here.
    """
    x = np.asarray(values, dtype=float)

    if x.ndim == 0:
        raise ValueError("Expected a time axis")

    w = _integer(window, "window", 1)
    exclude = _integer(exclude, "exclude", 0)
    ddof = _integer(ddof, "ddof", 0)

    if operation not in OPERATIONS:
        raise ValueError("Unknown rolling operation")

    if not isinstance(full_window, (bool, np.bool_)):
        raise ValueError("full_window must be boolean")

    if operation == "count" and min_count is not None:
        raise ValueError("Count does not accept a minimum-count gate")

    required = (
        w if min_count is None
        else _integer(min_count, "min_count", 1)
    )

    if required > w:
        raise ValueError("min_count exceeds window")

    if operation != "std" and ddof:
        raise ValueError("ddof applies only to standard deviation")

    if operation == "std" and ddof >= w:
        raise ValueError("ddof must be smaller than window")

    out = np.full(x.shape, np.nan)

    n = len(x) - exclude

    if n <= 0 or x.size == 0:
        return out

    if full_window and n < w:
        return out

    source = x[:n]

    if full_window:
        effective = w
        offset = w - 1
    else:
        effective = min(w, n)
        pad = np.full(
            (effective-1,) + x.shape[1:],
            np.nan
        )
        source = np.concatenate((pad, source), axis=0)
        offset = 0

    windows = np.lib.stride_tricks.sliding_window_view(
        source, effective, axis=0
    )

    # Bound temporary window materialisation. The underlying
    # sliding-window representation itself is a NumPy view.
    # This is an engineering setting, not a strategy parameter.
    columns = max(1, math_product(x.shape[1:]))
    block_rows = max(1, 1_000_000 // (effective * columns))

    for start in range(0, len(windows), block_rows):

        block = windows[start:start+block_rows]
        finite = np.isfinite(block)
        count = finite.sum(axis=-1)

        destination = exclude + offset + start
        end = destination + len(block)

        if operation == "count":
            out[destination:end] = count
            continue

        ok = count >= required

        with warnings.catch_warnings(), np.errstate(
            invalid="ignore", divide="ignore",
            over="ignore", under="ignore"
        ):
            warnings.simplefilter("ignore", RuntimeWarning)

            if operation == "sum":
                statistic = np.sum(
                    np.where(finite, block, 0.0),
                    axis=-1
                )

            elif operation == "mean":
                total = np.sum(
                    np.where(finite, block, 0.0),
                    axis=-1
                )
                statistic = total / count

            elif operation == "std":
                clean = np.where(finite, block, np.nan)
                statistic = np.nanstd(
                    clean, axis=-1, ddof=ddof
                )
                ok &= count > ddof

            elif operation == "median":
                statistic = np.nanmedian(
                    np.where(finite, block, np.nan),
                    axis=-1
                )

            elif operation == "median_abs":
                statistic = np.nanmedian(
                    np.where(finite, np.abs(block), np.nan),
                    axis=-1
                )

            elif operation == "mad":
                clean = np.where(finite, block, np.nan)
                centre = np.nanmedian(clean, axis=-1)

                statistic = np.nanmedian(
                    np.abs(clean-centre[...,None]),
                    axis=-1
                )

            elif operation == "min":
                statistic = np.min(
                    np.where(finite, block, np.inf),
                    axis=-1
                )

            else:
                statistic = np.max(
                    np.where(finite, block, -np.inf),
                    axis=-1
                )

        out[destination:end] = np.where(
            ok & np.isfinite(statistic),
            statistic, np.nan
        )

    return out


def math_product(shape):
    result = 1
    for length in shape:
        result *= length
    return result


def prior_stats(values, history, exclusion, *, ddof=1):
    """Mean and SD calibrated strictly before the target window.

    For target horizon h, use exclusion=h.
    For a current observation alone, use exclusion=1.
    """
    exclusion = _integer(exclusion, "exclusion", 1)

    mean = rolling(
        values, history, "mean",
        exclude=exclusion
    )

    sd = rolling(
        values, history, "std",
        exclude=exclusion, ddof=ddof
    )

    return mean, sd
